"""Original-operation proof, binding and worker-owned subscription replay."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from app.composition.purchase_financial_source import (
    ClosedBoundAgreement as ClosedBoundAgreement,
    find_financial as find_financial,
    financial_failure_facts as financial_failure_facts,
    original_command as original_command,
    subscription_command,
    subscription_send_interruption as subscription_send_interruption,
)
from app.composition.purchase_late_objects import (
    LateAgreementRead,
    recover_late_original,
    retain_canonical_history,
    retain_late_subscription,
    retain_open_late_agreement,
)
from app.composition.purchase_observation import prepared_subscription_observation
from app.composition.purchase_offer import original_lbx_terms_match, require_configured_seller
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
from app.domains.billing.reconciliation_contracts import CommercialProof, IdentityProof, SubscriptionCandidateSubject
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import (
    EmptySubscriptionLookup,
    FinancialOperation,
    Purchase,
    PurchaseRefused,
)
from app.domains.purchases.financial_points import (
    FinancialPointBoundElsewhere,
    FinancialRecoverySubject,
    retain_original_point,
)
from app.infrastructure.preflight import PreflightBudget, PreflightSaturated
from app.integrations.lbx.errors import LbxCreateNotSent, LbxError, LbxScopeMismatch, LbxResponseInvalid
from app.integrations.lbx.financial import (
    Subscription,
    agreement_is_closed,
)
from app.integrations.lbx.financial_points import original_subscription_point_fact
from app.integrations.lbx.reconciliation import normalize_subscription, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State


async def retain_financial_point(
    factory: SessionFactory,
    purchase: Purchase,
    customer: CustomerOpen,
    provider_id: str,
    fact: Fact,
    point_read_at: datetime | None = None,
    *,
    work_claim: WorkClaim | None = None,
    recovery_operation: FinancialOperation | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> FinancialPoint:
    point = FinancialPoint(
        kind=fact.kind,
        provider_object_id=provider_id,
        fact=fact,
        point_read_at=point_read_at if point_read_at is not None else await delegate(read_source_time, factory),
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
    return point


async def _replay_subscription(
    sources: SourceResources,
    configuration: Settings,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    lookup: EmptySubscriptionLookup,
    factory: SessionFactory,
    *,
    work_claim: WorkClaim,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> bool:
    from app.composition.purchase_inventory import collect_inventory

    require_configured_seller(configuration)
    if purchase.accepted.seller_id != int(
        configuration.lbx_seller_organization_id
    ) or not await original_lbx_terms_match(sources, configuration, purchase, budget=budget):
        await delegate(financial.changed_unsent_terms, factory, purchase, work_claim=work_claim)
        return False
    client = sources.require_lbx()
    inventory = await collect_inventory(
        client,
        sources.billing,
        configuration,
        factory=factory,
        customer=customer,
        expected=purchase,
        budget=budget,
        delegate=delegate,
    )
    command = subscription_command(purchase, operation)
    await client.prepare_customer_create(budget=budget)
    replay = await delegate(
        financial.claim_subscription_replay,
        factory,
        purchase,
        operation,
        lookup,
        command.request_document(),
        inventory,
        work_claim,
    )
    if replay is None:
        return False
    budget.limit_deadline(
        replay.monotonic_deadline, max_cleanup_seconds=configuration.preflight_cleanup_timeout_seconds
    )
    try:
        provider_id = await client.create_subscription(command, budget=budget)
    except AppError as error:
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            replay.operation,
            work_claim=work_claim,
            failure_facts=financial_failure_facts(error),
            subscription_interruption=subscription_send_interruption(error),
            replay_not_sent=isinstance(error, LbxCreateNotSent),
        )
        return False
    recorded = await delegate(
        financial.record_receipt, factory, purchase, replay.operation, provider_id, work_claim=work_claim
    )
    if not recorded:
        return True
    current = await delegate(service.read_purchase, factory, purchase.user_id, purchase.id)
    saved = next(op for op in current.operations if op.id == operation.id)
    return await recover_one(
        sources,
        configuration,
        current,
        saved,
        customer,
        factory,
        budget=budget,
        work_claim=work_claim,
        delegate=delegate,
    )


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
) -> bool:
    """Prove the original once; operator authorization/audit share its binder."""
    command = original_command(purchase, operation, customer)
    pending = await delegate(financial.original_request, factory, purchase, operation, command, resolution=resolution)
    if not pending:
        return await _already_bound(sources, configuration, factory, purchase, operation, budget, delegate)
    client = sources.require_lbx()
    started = await delegate(read_source_time, factory)
    agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    exact_subscription = (
        work_claim is not None
        and resolution is None
        and operation.can_replay_subscription
        and operation.candidate_id is None
        and operation.point_history is None
    )

    async def retain_point(provider_id: str, fact: Fact, point_read_at: datetime | None = None) -> FinancialPoint:
        try:
            return await retain_financial_point(
                factory,
                purchase,
                customer,
                provider_id,
                fact,
                point_read_at,
                work_claim=work_claim,
                recovery_operation=operation,
                delegate=delegate,
            )
        except PurchaseRefused as error:
            if resolution is not None and error.code == "purchase_pending":
                raise PurchaseRefused("billing_review_stale", 409) from None
            raise

    async def read_agreement(provider_id: int) -> LateAgreementRead:
        witness = await retain_canonical_history(
            delegate(
                start_late_read, factory, purchase.account_id, Kind.AGREEMENT, str(provider_id), customer.customer_id
            )
        )
        point = await timely_point(lambda: client.get_agreement(agreement_id=provider_id, budget=budget), budget)
        if witness is None or point.agreement_id != provider_id:
            return LateAgreementRead(point)
        read = LateAgreementRead(point, witness, await delegate(read_source_time, factory))
        if operation.kind == Kind.AGREEMENT or point.agreement_number != agreement_op.key:
            await retain_canonical_history(
                retain_open_late_agreement(
                    factory,
                    customer,
                    read,
                    delegate=delegate,
                    source=FinancialRecoverySubject(
                        purchase, operation, str(provider_id) if operation.kind == Kind.AGREEMENT else None
                    ),
                    work_claim=work_claim,
                )
            )
        return read

    async def read_subscription(provider_id: int) -> Subscription:
        witness = await delegate(
            start_late_read, factory, purchase.account_id, Kind.SUBSCRIPTION, str(provider_id), customer.customer_id
        )
        point = await timely_point(lambda: client.get_subscription(subscription_id=provider_id, budget=budget), budget)
        if str(point.agreement_id) == agreement_op.bound_id:
            return point
        if point.subscription_id == provider_id:
            try:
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
                    lookup_account_id=purchase.account_id,
                )
            except (LbxError, PreflightSaturated) as error:
                # The exact point already proves the conflict. The optional lookup only attributes late evidence.
                raise LbxScopeMismatch() from error
        raise LbxScopeMismatch()

    try:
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
        found = await find_financial(
            client,
            purchase,
            operation,
            customer,
            budget=budget,
            require_discovery=resolution is not None,
            exact_subscription=exact_subscription,
            retain_agreement=retain_point,
            read_agreement=read_agreement,
            read_subscription=read_subscription,
        )
        if found is None:
            if resolution is not None:
                raise PurchaseRefused("billing_review_proof_incomplete", 409)
            if exact_subscription and work_claim is not None and agreement_op.bound_id is not None:
                lookup = EmptySubscriptionLookup(customer.provider_id, agreement_op.bound_id, operation.key)
                return await _replay_subscription(
                    sources,
                    configuration,
                    purchase,
                    operation,
                    customer,
                    lookup,
                    factory,
                    work_claim=work_claim,
                    budget=budget,
                    delegate=delegate,
                )
            await delegate(financial.financial_pending, factory, purchase, operation, work_claim=work_claim)
            return False
        provider_id, agreement, point = found
        proof = None
        if point is not None:
            subject = SubscriptionCandidateSubject(
                purchase, customer, agreement_op.bound_id, agreement_op.key, str(provider_id)
            )
            subscription_point = None
            fact = original_subscription_point_fact(subject, user, agreement, point)
            if fact is not None:
                retained = await retain_point(str(provider_id), fact)
                if fact.is_live:
                    subscription_point = retained
            tariff = await timely_point(
                lambda: client.get_tariff(tariff_id=purchase.accepted.selection.tariff_id, budget=budget), budget
            )
            proof = normalize_subscription(
                subject, configuration, user=user, agreement=agreement, tariff=tariff, subscription=point
            )
            identity, commercial = proof.identity, proof.commercial
            if identity == IdentityProof.CONFLICT or commercial == CommercialProof.MISMATCH:
                raise LbxScopeMismatch()
            if identity != IdentityProof.MATCH or commercial != CommercialProof.MATCH or proof.lifecycle is None:
                raise LbxResponseInvalid()
            finished = await delegate(read_source_time, factory)
            proof = replace(
                proof,
                read_started_at=started,
                read_finished_at=finished,
                reads=("customer", "agreement", "subscription", "tariff_policy"),
                point_fact=subscription_point,
            )
        if proof is None:
            finished = await delegate(read_source_time, factory)
        budget.check()
        original = OriginalOperationProof(
            started,
            finished,
            digest(command),
            customer,
            proof,
            agreement.close_date if agreement_is_closed(agreement) else None,
        )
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
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            operation,
            work_claim=work_claim,
            conflict=isinstance(error, LbxScopeMismatch),
            failure_facts=financial_failure_facts(error),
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
    """Recover the original. Only the current worker may replay a subscription."""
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
            ):
                break
        return await delegate(service.read_purchase, factory, user_id, purchase_id)
