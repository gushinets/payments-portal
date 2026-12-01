"""One bounded inventory scan for admission, customer work and operator proof."""

from collections import Counter
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.composition.purchase_late_objects import (
    CanonicalPointObserver,
    InventorySubscriptionRead,
    LateListing,
    LateSubscriptionCheck,
    bound_inventory_rechecks,
    compare_inventory_lists,
    read_bound_inventory_subscription,
    read_inventory_agreement,
    read_inventory_subscription,
    retain_late_subscription,
    retain_listed_late_subscriptions,
)
from app.composition.reconciliation import (
    CanonicalProofReader,
    read_subscription_proof,
    reconcile_subscription,
    retain_inventory_candidate_point,
)
from app.domains.billing.reconciliation import read_source_time
from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.discovery import (
    DiscoveredCandidate,
    ProductDiscovery,
    bound_inventory_proven,
    canonical_candidate,
    scope_versions,
)
from app.domains.billing.paid_policy import CandidateConclusion as Conclusion
from app.domains.billing.background_recovery import customer_snapshot
from app.domains.billing.contracts import BillingRefused, CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact
from app.domains.billing.customer_conflicts import record_customer_conflict
from app.domains.billing.reconciliation_contracts import (
    CommercialProof,
    IdentityProof,
    ReconciliationResult,
    SubscriptionCandidateSubject,
    SubscriptionProof,
)
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.domains.purchases.financial_points import FinancialPointBoundElsewhere
from app.domains.purchases.inventory import same_purchase
from app.domains.purchases.inventory_contracts import InventoryCandidateProof, InventoryResult, InventoryStale
from app.infrastructure.preflight import (
    PreflightAdmission,
    PreflightBudget,
    PreflightCleanupPending,
    PreflightDeadlineExceeded,
)
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import Subscription, agreement_is_closed, subscription_lifecycle
from app.integrations.lbx.financial_points import is_open_original_agreement
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State
from app.models import ExternalSubscriptionLifecycleStatus as Lifecycle


async def collect_inventory(
    client: LbxServerClient,
    admission: PreflightAdmission,
    configuration: Settings,
    *,
    factory: SessionFactory,
    customer: CustomerOpen,
    budget: PreflightBudget,
    expected: Purchase | None = None,
    reuse: InventoryCandidateProof | None = None,
    reread_bound: CanonicalProofReader | None = None,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> InventoryResult:
    budget.check()
    started = await delegate(read_source_time, factory)
    current, initial = await delegate(customer_snapshot, factory, configuration, customer.customer_id)
    if (current.operation_id, current.fence, current.provider_id, current.outer_key) != (
        customer.operation_id,
        customer.fence,
        customer.provider_id,
        customer.outer_key,
    ):
        raise InventoryStale()
    versions = {purchase.id: purchase for purchase in initial}
    if expected is not None and (expected.id not in versions or not same_purchase(versions[expected.id], expected)):
        raise InventoryStale()
    if reuse is not None and not same_purchase(versions[reuse.purchase.id], reuse.purchase):
        raise InventoryStale()
    scope_state = await delegate(scope_versions, factory, initial[0]) if initial else {}
    candidates = {purchase.accepted.selection.product_id: [] for purchase in initial}
    product_complete = dict.fromkeys(candidates, True)
    sources: dict[str, ReconciliationResult] = {}
    bound_candidates: dict[str, dict[str, DiscoveredCandidate]] = {product: {} for product in candidates}
    unproven_bindings: set[str] = set()
    late = LateListing()
    conflicts, pending = set(), set()
    complete = True
    localized_unknown_lifecycle = False
    conflicting_bindings: set[str] = set()
    bindings = {
        operation.bound_id: purchase
        for purchase in initial
        for operation in purchase.operations
        if operation.kind == Kind.SUBSCRIPTION and operation.bound_id is not None
    }
    agreements = {
        operation.bound_id: purchase
        for purchase in initial
        for operation in purchase.operations
        if operation.kind == Kind.AGREEMENT and operation.bound_id is not None
    }
    if len(bindings) > MAX_RELEVANT_SUBSCRIPTIONS:
        return InventoryResult(current, initial, (), (), False)
    retain_late_point = partial(
        retain_late_subscription, client, factory, current, budget=budget, delegate=delegate, work_claim=work_claim
    )

    def record_bound(
        provider_id: str,
        purchase: Purchase,
        proof: SubscriptionProof | None,
        result: ReconciliationResult | None = None,
    ) -> None:
        product = purchase.accepted.selection.product_id
        bound_candidates[product][provider_id] = canonical_candidate(provider_id, purchase, proof, result)
        if (
            proof is not None
            and proof.identity == IdentityProof.CONFLICT
            and "subscription_identity_conflict" in proof.reasons
        ):
            conflicting_bindings.add(provider_id)
        if bound_inventory_proven(proof):
            unproven_bindings.discard(provider_id)
        else:
            unproven_bindings.add(provider_id)

    async def read_bound(provider_id: str, observe_point: CanonicalPointObserver | None = None) -> bool:
        purchase = versions[bindings[provider_id].id]
        try:
            if reuse is not None and purchase.id == reuse.purchase.id:
                # Only the enclosing audited reconciliation can read under this lease.
                proof = reuse.proof if observe_point is None else None
                if observe_point is not None and reread_bound is not None:
                    proof = await reread_bound(observe_point)
                record_bound(provider_id, purchase, proof)
                return proof is not None
            identity = await delegate(service.linked_subscription_id, factory, purchase)
            result = await reconcile_subscription(
                client,
                admission,
                configuration,
                factory=factory,
                subscription_id=identity,
                budget=budget,
                work_claim=work_claim,
                delegate=delegate,
                expected=purchase,
                observe_point=observe_point,
            )
            versions[purchase.id] = result.purchase
            sources[provider_id] = result
            record_bound(provider_id, result.purchase, result.proof, result)
        except InventoryStale:
            raise
        except AppError:
            record_bound(provider_id, purchase, None)
            return False  # Try to retain scoped historical evidence independently.
        return True

    # Canonical reads belong to their existing lease, including when absent from
    # discovery or already in review. Commit timely negatives before later I/O.
    for provider_id in bindings:
        await read_bound(provider_id)
    try:
        if reuse is None:
            try:
                user = await timely_point(
                    lambda: client.get_user(user_id=int(current.provider_id), budget=budget), budget
                )
            except LbxScopeMismatch:
                await delegate(record_customer_conflict, factory, current, work_claim)
                raise
            if user.outer_id is None:
                raise LbxResponseInvalid()
            if user.outer_id != current.outer_key:
                await delegate(record_customer_conflict, factory, current, work_claim, provider_id=current.provider_id)
                raise LbxScopeMismatch()
        customer_verified = reuse is None or reuse.customer_verified
        verified_account = initial[0].account_id if customer_verified and initial else None
        read_candidate = partial(
            read_inventory_subscription,
            client,
            factory,
            current,
            budget=budget,
            delegate=delegate,
            account_id=verified_account,
        )
        read_bound_candidate = partial(
            read_bound_inventory_subscription, read_bound, read_candidate, agreements.keys(), retain_late_point
        )
        priority_reads: dict[str, InventorySubscriptionRead | None] = {}

        async def prioritize_bound(provider_id: str) -> None:
            if provider_id not in priority_reads:
                priority_reads[provider_id] = await read_bound_candidate(provider_id)

        rows = await timely_point(
            lambda: client.discover_subscriptions(user_id=int(current.provider_id), budget=budget), budget
        )
        tariffs = {purchase.accepted.selection.tariff_id for purchase in initial}
        relevant: dict[str, Subscription | None] = {
            str(row.subscription_id): row
            for row in rows
            if row.tariff_id in tariffs or str(row.subscription_id) in bindings or str(row.agreement_id) in agreements
        }
        for provider_id in conflicting_bindings:
            relevant.setdefault(provider_id, None)
        for provider_id in bound_inventory_rechecks(relevant, bindings, agreements, conflicting_bindings):
            await prioritize_bound(provider_id)
        if customer_verified:
            late = await retain_listed_late_subscriptions(
                client,
                factory,
                current,
                rows,
                set(relevant),
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
                bound_ids=bindings.keys(),
                held_agreement_ids=agreements.keys(),
                prioritize_bound=prioritize_bound,
            )
            for provider_id in late.handled_ids:
                relevant.pop(provider_id, None)
            for product in candidates.keys() & late.incomplete_products:
                product_complete[product] = False
        if len(relevant) > MAX_RELEVANT_SUBSCRIPTIONS:
            raise PurchaseInventoryIncomplete()
        counts = Counter(row.agreement_id for row in rows)
        for provider_id, candidate in relevant.items():
            budget.check()
            known = bindings.get(provider_id)
            owner = agreements.get(str(candidate.agreement_id)) if candidate is not None else None
            point, witness, point_at = None, None, None
            if known is not None:
                reading = priority_reads.get(provider_id)
                if reading is None:
                    continue
                point, witness, point_at = reading
                historical_hint = provider_id in late.bound_hints
                if point is not None and candidate is not None and (owner is None or historical_hint):
                    proven_owner = agreements.get(str(point.agreement_id))
                    if proven_owner is not None:
                        if proven_owner.id == known.id:
                            continue
                        owner, candidate = proven_owner, point
                    elif historical_hint:
                        continue
            affected = (
                {owner.accepted.selection.product_id}
                if owner is not None
                else {
                    item.accepted.selection.product_id
                    for item in initial
                    if candidate is not None and item.accepted.selection.tariff_id == candidate.tariff_id
                }
            )
            for product in affected:
                candidates[product].append(
                    DiscoveredCandidate(
                        identity=provider_id,
                        agreement_id=str(candidate.agreement_id),
                        purchase_id=owner.id if owner else None,
                        conclusion=Conclusion.INCOMPLETE,
                    )
                )
            # A permanently bound sibling can never be this purchase's original
            # UNKNOWN candidate, even when LBX now places it on this agreement.
            if candidate is not None and known is None and owner is not None:
                operation = next(op for op in owner.operations if op.kind == Kind.SUBSCRIPTION)
                if counts[candidate.agreement_id] == 1 and operation.bound_id is None:
                    if (
                        reuse is not None
                        and owner.id == reuse.purchase.id
                        and str(candidate.subscription_id) == reuse.provider_id
                    ):
                        proof = reuse.proof
                    elif operation.state in {State.POSSIBLE_SEND, State.UNKNOWN, State.MANUAL_REVIEW}:
                        from app.composition.purchase_recovery import original_command

                        try:
                            original_pending = await delegate(
                                financial.original_request,
                                factory,
                                owner,
                                operation,
                                original_command(owner, operation, current),
                            )
                        except AppError:
                            complete = False
                            continue
                        if not original_pending:
                            complete = False
                            continue
                        if operation.candidate_id not in {None, str(candidate.subscription_id)}:
                            conflicts.add(owner.id)
                            complete = False
                            continue
                        agreement = next(op for op in owner.operations if op.kind == Kind.AGREEMENT)
                        try:
                            proof = await read_subscription_proof(
                                client,
                                SubscriptionCandidateSubject(
                                    owner, current, agreement.bound_id, agreement.key, str(candidate.subscription_id)
                                ),
                                configuration,
                                factory=factory,
                                budget=budget,
                                delegate=delegate,
                                retain_point=partial(
                                    retain_inventory_candidate_point, factory, owner, current, work_claim, delegate
                                ),
                            )
                        except (LbxScopeMismatch, FinancialPointBoundElsewhere):
                            conflicts.add(owner.id)
                            complete = False
                            continue
                        except BillingRefused as error:
                            if error.code != "billing_busy":
                                raise
                            complete = False
                            product_complete[owner.accepted.selection.product_id] = False
                            continue
                    else:
                        proof = None
                    if proof is not None:
                        if (
                            "customer_identity_conflict" in proof.reasons
                            or "customer_original_key_mismatch" in proof.reasons
                        ):
                            await delegate(
                                record_customer_conflict,
                                factory,
                                current,
                                work_claim,
                                provider_id=current.provider_id
                                if "customer_original_key_mismatch" in proof.reasons
                                else None,
                            )
                            # The customer writer invalidated every source fence.
                            # Never apply this snapshot as a purchase-only review.
                            raise InventoryStale()
                        if (
                            proof.identity == IdentityProof.MATCH
                            and proof.commercial == CommercialProof.MATCH
                            and proof.lifecycle is not None
                        ):
                            # Stage 3 alone may bind this original. Its existence is
                            # never a foreign product, nor authority for another POST.
                            pending.add(owner.id)
                        elif proof.identity == IdentityProof.CONFLICT or proof.commercial == CommercialProof.MISMATCH:
                            conflicts.add(owner.id)
                            complete = False
                        else:
                            complete = False
                        continue
            if known is None:
                point, witness, point_at = await read_candidate(provider_id)
            if point is None:
                complete = False
                continue
            listing_changed = candidate is not None and (point.agreement_id, point.tariff_id) != (
                candidate.agreement_id,
                candidate.tariff_id,
            )
            if listing_changed:
                complete = False
            owner = agreements.get(str(point.agreement_id))
            if (known is None and listing_changed) or (known is not None and owner is None):
                if witness is not None and point_at is not None:
                    await retain_late_point(point, witness, point_at)
                continue
            if known is not None and (owner is None or owner.id == known.id):
                continue
            account = verified_account if witness is not None and owner is None else None
            agreement_read = await read_inventory_agreement(
                client, factory, current, point.agreement_id, budget=budget, delegate=delegate, account_id=account
            )
            if agreement_read is None:
                complete = False
                continue
            if (
                witness is not None
                and point_at is not None
                and await retain_late_point(point, witness, point_at, agreement_read=agreement_read)
                is LateSubscriptionCheck.PROVEN
            ):
                for product in affected:
                    candidates[product].pop()
                continue
            agreement = agreement_read.point
            if owner is not None and customer_verified:
                original = next(op for op in owner.operations if op.kind == Kind.AGREEMENT)
                if is_open_original_agreement(
                    agreement,
                    user_id=int(current.provider_id),
                    seller_id=owner.accepted.seller_id,
                    number=original.key,
                    original_date=original.agreement_create_date,
                ):
                    agreement_point = FinancialPoint(
                        kind=Kind.AGREEMENT,
                        provider_object_id=str(point.agreement_id),
                        fact=FinancialPointFact.AGREEMENT_OPEN,
                        point_read_at=await delegate(read_source_time, factory),
                    )
                    try:
                        await retain_inventory_candidate_point(
                            factory, owner, current, work_claim, delegate, started, agreement_point
                        )
                    except BillingRefused as error:
                        if error.code != "billing_busy":
                            raise
                        complete = False
                        product_complete[owner.accepted.selection.product_id] = False
            ended = agreement_is_closed(agreement)
            if not ended:
                try:
                    ended = subscription_lifecycle(point)[0] == Lifecycle.ENDED
                except LbxResponseInvalid:
                    # An unbound candidate already passed the list/point pair check.
                    # A unique tariff identifies the product and must agree with any local agreement binding.
                    tariff_products = {
                        purchase.accepted.selection.product_id
                        for purchase in initial
                        if purchase.accepted.selection.tariff_id == point.tariff_id
                    }
                    if (
                        known is not None
                        or len(tariff_products) != 1
                        or (owner is not None and owner.accepted.selection.product_id not in tariff_products)
                    ):
                        raise
                    localized_unknown_lifecycle = True
                    continue
            if ended:
                for product in affected:
                    candidates[product][-1] = candidates[product][-1].model_copy(
                        update={"conclusion": Conclusion.INELIGIBLE}
                    )
                continue
            if owner is not None:
                conflicts.add(owner.id)
            if known is not None:
                conflicts.add(known.id)
            conflicts.update(
                purchase.id for purchase in initial if purchase.accepted.selection.tariff_id == point.tariff_id
            )
        again = await timely_point(
            lambda: client.discover_subscriptions(user_id=int(current.provider_id), budget=budget), budget
        )
        ordinary_changed, changed_products = compare_inventory_lists(
            rows,
            again,
            bindings=bindings,
            agreements=agreements,
            historical_products=late.historical_products,
            purchases=initial,
        )
        complete &= not ordinary_changed
        for product in product_complete.keys() & changed_products:
            product_complete[product] = False
    except InventoryStale:
        raise
    except (AppError, PreflightDeadlineExceeded, PreflightCleanupPending):
        complete = False
        product_complete = dict.fromkeys(product_complete, False)
    if localized_unknown_lifecycle:
        # Keep product-scoped proof only after an otherwise complete, stable scan.
        if not complete or pending:
            product_complete = dict.fromkeys(product_complete, False)
        complete = False
    for purchase in initial:
        if purchase.id in conflicts:
            product_complete[purchase.accepted.selection.product_id] = False
    for product, observed in bound_candidates.items():
        candidates[product][:0] = observed.values()
    finished = await delegate(read_source_time, factory)
    products = tuple(
        ProductDiscovery(
            product_id=product,
            read_started_at=started,
            read_finished_at=finished,
            primary_subscription_id=scope_state.get(product, (None, None))[0],
            primary_retired_at=scope_state.get(product, (None, None))[1],
            complete=product_complete[product] and all(item.conclusion != Conclusion.INCOMPLETE for item in observed),
            candidates=tuple(observed),
        )
        for product, observed in sorted(candidates.items())
    )
    return InventoryResult(
        current,
        tuple(versions.values()),
        tuple(sorted(conflicts)),
        tuple(sorted(pending)),
        complete and not unproven_bindings,
        products=products,
        sources=tuple(sources.values()),
        late_incomplete_products=frozenset(late.incomplete_products),
    )
