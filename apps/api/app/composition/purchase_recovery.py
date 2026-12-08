"""Shared original proof and binding, with a worker-only subscription repeat."""

from asyncio import CancelledError, ensure_future, shield
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from app.composition.purchase_discovery import find_financial, original_command, subscription_command
from app.composition.purchase_late_objects import (
    LateAgreementRead,
    recover_late_original,
    retain_late_subscription,
    retain_open_late_agreement,
)
from app.composition.purchase_observation import prepared_subscription_observation
from app.composition.purchase_offer import matches_billing_offer, require_configured_seller
from app.composition.sources import SourceResources
from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.late_purchase_cases import late_original, start_late_read
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact as Fact
from app.domains.billing.work_contracts import WorkClaim
from app.domains.billing.customer_conflicts import record_customer_conflict
from app.domains.billing.operator_contracts import OriginalOperationProof, ReviewResolution
from app.domains.billing.operator_review import digest
from app.domains.billing.one_time_settlement import confirmed_refund
from app.domains.billing.reconciliation_contracts import CommercialProof, IdentityProof, SubscriptionCandidateSubject
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import FinancialOperation, Purchase, PurchaseRefused
from app.domains.purchases.financial_points import (
    FinancialPointBoundElsewhere,
    FinancialRecoverySubject,
    retain_original_point,
)
from app.domains.purchases.preparation import preserve_original_refund, resume_original_assignment
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.errors import LbxCreateCancelledNotSent, LbxCreateNotSent, LbxError, LbxScopeMismatch, LbxResponseInvalid
from app.integrations.lbx.financial import (
    Agreement,
    NewAgreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_effective_terms,
    subscription_lifecycle,
)
from app.integrations.lbx.financial_points import is_non_ended_original_subscription
from app.integrations.lbx.reconciliation import normalize_subscription, prove_one_time_settlement, timely_point
from app.models import (
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)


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


async def send_claimed(
    client: LbxServerClient,
    factory: SessionFactory,
    purchase: Purchase,
    operation: FinancialOperation,
    command: NewAgreement | NewSubscription,
    budget: PreflightBudget,
    *,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> bool | None:
    """Send once and return the receipt writer's result, or None to stop this attempt."""
    try:
        if isinstance(command, NewAgreement):
            provider_id = await client.create_agreement(command, budget=budget)
        else:
            provider_id = await client.create_subscription(command, budget=budget)
        return await delegate(financial.record_receipt, factory, purchase, operation, provider_id)
    except LbxCreateCancelledNotSent:
        if work_claim is None:
            await delegate(financial.proven_not_sent, factory, purchase, operation)
        raise
    except AppError as error:
        if isinstance(error, LbxCreateNotSent) and work_claim is None:
            await delegate(financial.proven_not_sent, factory, purchase, operation)
            return None
        # A repeat that never left Portal cannot disprove the original send.
        facts = error.response_facts if isinstance(error, LbxError) else None
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            operation,
            work_claim=work_claim,
            interruption=error.interruption if isinstance(error, LbxError) else None,
            failure_facts={
                "code": error.code,
                "http_status": facts.http_status if facts else None,
                "lbx_code": facts.lbx_code if facts else None,
                "reason": facts.reason if facts else "unknown",
            },
        )
        return None


async def retain_financial_point(
    factory: SessionFactory,
    purchase: Purchase,
    customer: CustomerOpen,
    provider_id: str,
    fact: Fact,
    *,
    work_claim: WorkClaim | None = None,
    recovery_operation: FinancialOperation | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> None:
    point = FinancialPoint(
        kind=fact.kind,
        provider_object_id=provider_id,
        fact=fact,
        point_read_at=await delegate(read_source_time, factory),
    )
    operation = next(op for op in purchase.operations if op.kind == point.kind)
    if await delegate(
        retain_original_point,
        factory,
        purchase,
        operation,
        customer,
        point,
        work_claim=work_claim,
        recovery_operation=recovery_operation,
    ):
        raise LbxScopeMismatch()


async def _repeat_subscription(
    sources: SourceResources,
    configuration: Settings,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    factory: SessionFactory,
    budget: PreflightBudget,
    claim: WorkClaim,
    delegate: Callable[..., Awaitable[Any]],
) -> bool:
    from app.composition.purchase_inventory import collect_inventory
    from app.domains.purchases.inventory_contracts import InventoryCandidateProof

    client = sources.require_lbx()
    require_configured_seller(configuration)
    if purchase.accepted.seller_id != int(configuration.lbx_seller_organization_id) or not await matches_billing_offer(
        sources, configuration, purchase, budget
    ):
        raise LbxScopeMismatch()
    inventory = await collect_inventory(
        client,
        sources.billing,
        configuration,
        factory=factory,
        customer=customer,
        budget=budget,
        expected=purchase,
        reuse=InventoryCandidateProof(purchase, None, None, customer_verified=True),
        delegate=delegate,
    )
    inventory.require_clear(purchase)
    command = subscription_command(purchase, operation)
    await client.prepare_customer_create(budget=budget)
    budget.check()
    claimed = await delegate(
        financial.claim_subscription_repeat, factory, purchase, operation, command.request_document(), inventory, claim
    )
    receipt_recorded = await send_claimed(
        client, factory, purchase, claimed, command, budget, work_claim=claim, delegate=delegate
    )
    if receipt_recorded is None:
        return False
    if not receipt_recorded:
        return True
    current = await delegate(service.read_purchase, factory, purchase.user_id, purchase.id)
    saved = next(item for item in current.operations if item.id == operation.id)
    return await recover_one(
        sources, configuration, current, saved, customer, factory, budget=budget, work_claim=claim, delegate=delegate
    )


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
    agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)

    async def retain_point(provider_id: str, fact: Fact) -> None:
        try:
            await retain_financial_point(
                factory,
                purchase,
                customer,
                provider_id,
                fact,
                work_claim=work_claim,
                recovery_operation=operation,
                delegate=delegate,
            )
        except PurchaseRefused as error:
            if resolution is not None and error.code == "purchase_pending":
                raise PurchaseRefused("billing_review_stale", 409) from None
            raise

    async def read_agreement(provider_id: int) -> Agreement:
        witness = await delegate(
            start_late_read, factory, purchase.account_id, Kind.AGREEMENT, str(provider_id), customer.customer_id
        )
        point = await timely_point(lambda: client.get_agreement(agreement_id=provider_id, budget=budget), budget)
        if point.agreement_id == provider_id:
            at = await delegate(read_source_time, factory)
            await retain_open_late_agreement(
                factory,
                customer,
                LateAgreementRead(point, witness, at),
                delegate=delegate,
                source=FinancialRecoverySubject(purchase, operation, str(provider_id)),
                work_claim=work_claim,
            )
        return point

    async def read_subscription(provider_id: int) -> Subscription:
        witness = await delegate(
            start_late_read, factory, purchase.account_id, Kind.SUBSCRIPTION, str(provider_id), customer.customer_id
        )
        point = await timely_point(lambda: client.get_subscription(subscription_id=provider_id, budget=budget), budget)
        if point.subscription_id == provider_id and str(point.agreement_id) != agreement_op.bound_id:
            await retain_late_subscription(
                client,
                factory,
                customer,
                point,
                witness,
                await delegate(read_source_time, factory),
                budget=budget,
                delegate=delegate,
                source=FinancialRecoverySubject(purchase, operation, str(provider_id)),
                work_claim=work_claim,
            )
        return point

    try:
        user = await read_purchase_customer(
            client, customer, budget, factory=factory, work_claim=work_claim, delegate=delegate
        )
        repeat = work_claim is not None and resolution is None and operation.repeat_candidate
        found = await find_financial(
            client,
            purchase,
            operation,
            customer,
            budget=budget,
            require_discovery=resolution is not None,
            repeat_search=repeat,
            retain_agreement=retain_point,
            read_agreement=read_agreement,
            read_subscription=read_subscription,
        )
        if found is None:
            if resolution is not None:
                raise PurchaseRefused("billing_review_proof_incomplete", 409)
            if repeat and work_claim is not None:
                return await _repeat_subscription(
                    sources, configuration, purchase, operation, customer, factory, budget, work_claim, delegate
                )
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
            subject = SubscriptionCandidateSubject(
                purchase, customer, agreement_op.bound_id, agreement_op.key, str(provider_id)
            )
            if operation.interrupted_send is not None:
                # A later policy outage cannot erase an identified original or
                # turn a proven effective-term conflict into permission to send.
                prove_effective_terms(
                    point,
                    agreement_id=int(agreement_op.bound_id),
                    selection=purchase.accepted.selection,
                    offer=purchase.accepted.offer,
                )
                if (
                    agreement_op.agreement_create_date is None
                    or agreement.create_date != agreement_op.agreement_create_date.isoformat()
                ):
                    raise LbxResponseInvalid()
                ended = subscription_lifecycle(point)[0] == Lifecycle.ENDED
                if (
                    not ended
                    and operation.point_history
                    and operation.point_history.latest.fact == Fact.SUBSCRIPTION_ENDED
                ):
                    raise LbxScopeMismatch()
                await retain_point(str(provider_id), Fact.SUBSCRIPTION_ENDED if ended else Fact.SUBSCRIPTION_NON_ENDED)
            elif is_non_ended_original_subscription(subject, user, agreement, point):
                await retain_point(str(provider_id), Fact.SUBSCRIPTION_NON_ENDED)
            tariff = await timely_point(
                lambda: client.get_tariff(tariff_id=purchase.accepted.selection.tariff_id, budget=budget), budget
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
                reuse=InventoryCandidateProof(
                    purchase, str(provider_id) if proof is not None else None, proof, customer_verified=True
                ),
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
    except FinancialPointBoundElsewhere:
        if resolution is not None:
            raise PurchaseRefused("billing_review_proof_incomplete", 409) from None
        # This candidate supplies no evidence about the original operation.
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            operation,
            work_claim=work_claim,
            failure_facts={"code": LbxScopeMismatch().code},
        )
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
    """Explicit recovery is GET-only. Completed jobs skip bound subscriptions."""
    from app.composition.reconciliation import _budget
    from app.composition.purchases import _connection

    purchase = await delegate(service.inspect_purchase, factory, configuration, user_id, purchase_id)
    _connection(purchase, configuration)
    if sources.billing is None or (not purchase.held and (operation_id is not None or work_claim is not None)):
        raise PurchaseRefused("purchase_scope_released", 409)
    if not purchase.held:
        owner = await delegate(late_original, factory, configuration, user_id, purchase_id)
        if owner is None:
            raise PurchaseRefused("purchase_scope_released", 409)
        await delegate(service.verify_original_consent, factory, purchase)
        customer = await delegate(service.customer_for_purchase, factory, configuration, purchase)
        async with _budget(sources.billing, budget) as active_budget:
            await recover_late_original(
                sources.require_lbx(), factory, owner, customer, budget=active_budget, delegate=delegate
            )
        return await delegate(service.read_purchase, factory, user_id, purchase_id)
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
