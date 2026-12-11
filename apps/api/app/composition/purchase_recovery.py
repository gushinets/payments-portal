"""One GET-only original-operation proof and transactional binding path."""

from asyncio import CancelledError, ensure_future, shield
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from app.composition.purchase_observation import prepared_subscription_observation
from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.work_contracts import WorkClaim
from app.domains.billing.customer_conflicts import record_customer_conflict
from app.domains.billing.operator_contracts import OriginalOperationProof, ReviewResolution
from app.domains.billing.operator_review import digest
from app.domains.billing.one_time_settlement import confirmed_refund
from app.domains.billing.reconciliation_contracts import CommercialProof, IdentityProof, SubscriptionCandidateSubject
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import (
    FinancialOperation,
    FinancialRequestDocument,
    OneTimeFundingMismatch,
    Purchase,
    PurchaseRefused,
)
from app.domains.purchases.preparation import preserve_original_refund, resume_original_assignment
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.errors import LbxError, LbxScopeMismatch, LbxResponseInvalid
from app.integrations.lbx.financial import (
    Agreement,
    NewAgreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_agreement,
    prove_effective_terms,
)
from app.integrations.lbx.reconciliation import normalize_subscription, prove_one_time_settlement, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State


async def claim_before_financial_send(
    claim: Awaitable[FinancialOperation],
    factory: SessionFactory,
    purchase: Purchase,
    *,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    one_time_claim: WorkClaim | None = None,
) -> FinancialOperation:
    # The DB unit may commit after cancellation. Drain its result before
    # deciding whether the original attempt needs a proven-no-send transition.
    claiming = ensure_future(claim)
    try:
        return await shield(claiming)
    except CancelledError:
        operation = await claiming
        if operation.may_send:
            await delegate(financial.proven_not_sent, factory, purchase, operation, one_time_claim=one_time_claim)
        raise


def original_command(
    purchase: Purchase, operation: FinancialOperation, customer: CustomerOpen
) -> FinancialRequestDocument:
    if operation.kind == Kind.AGREEMENT:
        if operation.agreement_create_date is None:
            raise PurchaseRefused("purchase_history_unproven", 409)
        return NewAgreement(
            user_id=int(customer.provider_id),
            organization_id=purchase.accepted.seller_id,
            agreement_number=operation.key,
            create_date=operation.agreement_create_date,
        ).request_document()
    agreement = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if agreement.state != State.BOUND or agreement.bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    selection = purchase.accepted.selection
    return NewSubscription(
        agreement_id=int(agreement.bound_id),
        tariff_id=selection.tariff_id,
        period_id=selection.period_id,
        tariff_service_id=selection.tariff_service_id,
        quantity=selection.quantity,
        outer_id=operation.key,
        blank_starts_on=operation.one_time_start_date,
    ).request_document()


async def find_financial(
    client: LbxServerClient,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    *,
    budget: PreflightBudget,
    require_discovery: bool = False,
) -> tuple[int, Agreement, Subscription | None] | None:
    """Discovery selects candidates; neither a receipt nor a listing binds them."""
    if operation.bound_id is not None:
        return None
    saved = operation.candidate_id
    if operation.kind == Kind.AGREEMENT:
        ids = (
            (int(saved),)
            if saved and not require_discovery
            else await timely_point(
                lambda: client.discover_agreements(
                    user_id=int(customer.provider_id), number=operation.key, budget=budget
                ),
                budget,
            )
        )
        if len(ids) > 1 or (require_discovery and saved and ids != (int(saved),)):
            raise LbxScopeMismatch()
        if not ids:
            return None
        agreement = await timely_point(lambda: client.get_agreement(agreement_id=ids[0], budget=budget), budget)
        prove_agreement(
            agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=operation.key
        )
        if (
            operation.agreement_create_date is not None
            and agreement.create_date != operation.agreement_create_date.isoformat()
        ):
            raise LbxResponseInvalid()
        agreement_is_closed(agreement)
        return ids[0], agreement, None
    agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if agreement_op.bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    agreement_id = int(agreement_op.bound_id)
    agreement = await timely_point(lambda: client.get_agreement(agreement_id=agreement_id, budget=budget), budget)
    prove_agreement(
        agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=agreement_op.key
    )
    one_time = purchase.accepted.offer.one_time_amount is not None
    if agreement_is_closed(agreement) and operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        raise PurchaseRefused("purchase_not_prepared", 409)
    rows = await timely_point(
        lambda: client.discover_subscriptions(
            user_id=int(customer.provider_id), agreement_id=agreement_id, budget=budget
        ),
        budget,
    )
    if one_time:
        if not rows:
            return None
        if any(row.outer_id != operation.key for row in rows):
            raise LbxScopeMismatch()
    ids = tuple(row.subscription_id for row in rows)
    if saved:
        if any(value != int(saved) for value in ids) or (require_discovery and ids != (int(saved),)):
            raise LbxScopeMismatch()
        ids = (int(saved),)
    if len(ids) > 1:
        raise LbxScopeMismatch()
    if not ids:
        return None
    point = await timely_point(lambda: client.get_subscription(subscription_id=ids[0], budget=budget), budget)
    if one_time and (point.agreement_id != agreement_id or point.outer_id not in {None, operation.key}):
        raise LbxScopeMismatch()
    if operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        prove_effective_terms(
            point, agreement_id=agreement_id, selection=purchase.accepted.selection, offer=purchase.accepted.offer
        )
    return ids[0], agreement, point


async def read_purchase_customer(
    client: LbxServerClient,
    customer: CustomerOpen,
    budget: PreflightBudget,
    *,
    factory: SessionFactory,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> LbxUser:
    try:
        user = await timely_point(lambda: client.get_user(user_id=int(customer.provider_id), budget=budget), budget)
    except LbxScopeMismatch:
        await delegate(record_customer_conflict, factory, customer, work_claim)
        raise PurchaseRefused("billing_identity_conflict", 409) from None
    if user.outer_id is None:
        raise LbxResponseInvalid()
    if user.outer_id != customer.outer_key:
        await delegate(record_customer_conflict, factory, customer, work_claim, provider_id=customer.provider_id)
        raise PurchaseRefused("billing_identity_conflict", 409)
    return user


async def recover_one(
    sources: SourceResources,
    configuration: Settings,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    factory: SessionFactory,
    *,
    budget: PreflightBudget,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    resolution: ReviewResolution | None = None,
    allow_assignment_resume: bool = False,
) -> bool:
    """Recover the original binding or validate a late blank for the provisioning worker."""
    command = original_command(purchase, operation, customer)
    pending = await delegate(financial.original_request, factory, purchase, operation, command, resolution=resolution)
    if not pending:
        return await _already_bound(sources, configuration, factory, purchase, operation, budget, delegate)
    client = sources.require_lbx()
    started = await delegate(read_source_time, factory)
    try:
        user = await read_purchase_customer(
            client, customer, budget, factory=factory, work_claim=work_claim, delegate=delegate
        )
        found = await find_financial(
            client, purchase, operation, customer, budget=budget, require_discovery=resolution is not None
        )
        if found is None:
            if resolution is not None:
                raise PurchaseRefused("billing_review_proof_incomplete", 409)
            await delegate(financial.financial_pending, factory, purchase, operation, work_claim=work_claim)
            return False
        provider_id, agreement, point = found
        if (
            point is not None
            and point.services == []
            and operation.state == State.MANUAL_REVIEW
            and purchase.accepted.offer.one_time_amount is not None
        ):
            if resolution is not None:
                raise PurchaseRefused("billing_review_proof_incomplete", 409)
            if allow_assignment_resume and not agreement_is_closed(agreement):
                from app.composition.one_time_purchase import require_blank_subscription

                require_blank_subscription(point, operation, purchase.accepted.selection)
                finished = await delegate(read_source_time, factory)
                budget.check()
                original = OriginalOperationProof(started, finished, digest(command), customer, None, None)
                await delegate(resume_original_assignment, factory, purchase, operation, provider_id, original)
                return False
        proof = None
        if point is not None:
            agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
            tariff = await timely_point(
                lambda: client.get_tariff(tariff_id=purchase.accepted.selection.tariff_id, budget=budget), budget
            )
            subject = SubscriptionCandidateSubject(
                purchase, customer, agreement_op.bound_id, agreement_op.key, str(provider_id)
            )
            proof = normalize_subscription(
                subject, configuration, user=user, agreement=agreement, tariff=tariff, subscription=point
            )
            if proof.identity == IdentityProof.CONFLICT or proof.commercial == CommercialProof.MISMATCH:
                raise LbxScopeMismatch()
            if proof.identity != IdentityProof.MATCH or proof.commercial != CommercialProof.MATCH:
                raise LbxResponseInvalid()
            reads = ("customer", "agreement", "subscription", "tariff_policy")
            if purchase.accepted.offer.one_time_amount is not None:
                proof = await prove_one_time_settlement(client, subject, configuration, proof, agreement, point, budget)
                if proof.one_time_settlement is None:
                    raise LbxResponseInvalid()
                reads += ("one_time_ledger",)
            finished = await delegate(read_source_time, factory)
            proof = replace(
                proof,
                read_started_at=started,
                read_finished_at=finished,
                reads=reads,
            )
        if proof is None:
            finished = await delegate(read_source_time, factory)
        original = OriginalOperationProof(
            started,
            finished,
            digest(command),
            customer,
            proof,
            agreement.close_date if agreement_is_closed(agreement) else None,
        )
        if confirmed_refund(proof) is not None:
            # The ledger proof was timely. Persist it before the remaining
            # budget or an operator's inventory check can reject the bind.
            await delegate(preserve_original_refund, factory, purchase, operation, provider_id, original)
        if proof is not None and proof.lifecycle is None:
            raise LbxResponseInvalid()
        budget.check()
        if resolution is not None:
            from app.composition.purchase_inventory import collect_inventory
            from app.domains.purchases.inventory_contracts import InventoryCandidateProof

            inventory = await collect_inventory(
                client,
                sources.billing,
                configuration,
                factory=factory,
                customer=customer,
                budget=budget,
                expected=purchase,
                reuse=InventoryCandidateProof(purchase, str(provider_id) if proof is not None else None, proof),
                delegate=delegate,
            )
            inventory.require_clear(purchase, original=True)
            resolution = replace(resolution, inventory=inventory)
        bound = await delegate(
            financial.bind_financial,
            factory,
            purchase,
            operation,
            provider_id,
            observation=prepared_subscription_observation(point, purchase) if point is not None else None,
            proof=original,
            work_claim=work_claim,
            resolution=resolution,
        )
        return (
            True
            if bound
            else await _already_bound(sources, configuration, factory, purchase, operation, budget, delegate)
        )
    except OneTimeFundingMismatch:
        if resolution is not None:
            raise
        await delegate(financial.financial_pending, factory, purchase, operation, work_claim=work_claim, conflict=True)
        return False
    except LbxError as error:
        if resolution is not None:
            raise
        facts = error.response_facts
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            operation,
            work_claim=work_claim,
            conflict=isinstance(error, LbxScopeMismatch),
            failure_facts={
                "code": error.code,
                "http_status": facts.http_status if facts else None,
                "lbx_code": facts.lbx_code if facts else None,
                "reason": facts.reason if facts else "unknown",
            },
        )
        return False


async def _already_bound(
    sources: SourceResources,
    configuration: Settings,
    factory: SessionFactory,
    purchase: Purchase,
    operation: FinancialOperation,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> bool:
    from app.composition.reconciliation import reconcile_bound_purchase

    current = await delegate(service.read_purchase, factory, purchase.user_id, purchase.id)
    if next(op for op in current.operations if op.id == operation.id).bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    if operation.kind == Kind.SUBSCRIPTION:
        await reconcile_bound_purchase(sources, configuration, factory, current, budget, delegate=delegate)
    return True


async def recover_financial(
    sources: SourceResources,
    configuration: Settings,
    *,
    factory: SessionFactory,
    user_id: UUID,
    purchase_id: UUID,
    operation_id: UUID | None = None,
    work_claim: WorkClaim | None = None,
    budget: PreflightBudget | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> Purchase:
    """GET-only; completed recovery jobs do not re-observe bound subscriptions."""
    from app.composition.reconciliation import _budget
    from app.composition.purchases import _connection

    purchase = await delegate(service.inspect_purchase, factory, configuration, user_id, purchase_id)
    _connection(purchase, configuration)
    if not purchase.held or sources.billing is None:
        raise PurchaseRefused("purchase_scope_released", 409)
    await delegate(service.verify_original_consent, factory, purchase)
    async with _budget(sources.billing, budget) as active_budget:
        for kind in (Kind.AGREEMENT, Kind.SUBSCRIPTION):
            purchase = await delegate(service.read_purchase, factory, user_id, purchase_id)
            operation = next(op for op in purchase.operations if op.kind == kind)
            if operation_id is not None and operation.id != operation_id:
                continue
            if operation.bound_id is not None or operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
                continue
            current = await delegate(service.customer_for_purchase, factory, configuration, purchase)
            if not await recover_one(
                sources,
                configuration,
                purchase,
                operation,
                current,
                factory,
                budget=active_budget,
                work_claim=work_claim,
                delegate=delegate,
                allow_assignment_resume=work_claim is None,
            ):
                break
        return await delegate(service.read_purchase, factory, user_id, purchase_id)
