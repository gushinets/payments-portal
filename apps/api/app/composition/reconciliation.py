"""Shared claimed read/apply orchestration for HTTP, worker and operator."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from contextlib import asynccontextmanager
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.composition.purchase_late_objects import (
    CanonicalPointObserver,
    LateSubscriptionCheck,
    retain_late_subscription,
)
from app.composition.sources import SourceResources
from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.contracts import BillingRefused, CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact
from app.domains.billing.late_object_contracts import LateRead
from app.domains.billing.late_purchase_cases import start_late_read
from app.domains.billing.paid_allowances import frozen_cycle_offset
from app.domains.billing.paid_policy import MeteringPolicy
from app.domains.billing.reconciliation import apply_reconciliation, claim_reconciliation, read_source_time
from app.domains.billing.reconciliation_evidence import retain_canonical_point
from app.domains.billing.reconciliation_contracts import (
    SUBSCRIPTION_RECONCILIATION_BUSY,
    CommercialProof,
    IdentityProof,
    ReconciliationClaimBusy,
    SubscriptionProof,
    ReconciliationResult,
    ReconciliationSubject,
    SubscriptionCandidateSubject,
)
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import service
from app.domains.purchases.contracts import AcceptedPurchase, Purchase, PurchaseRefused
from app.domains.purchases.inventory_contracts import InventoryStale
from app.domains.purchases.financial_points import retain_original_point
from app.infrastructure.preflight import PreflightAdmission, PreflightBudget, PreflightDeadlineExceeded
from app.domains.billing.work_contracts import WorkClaim
from app.domains.billing.operator_contracts import ReviewResolution
from app.integrations.lbx.calendar import retain_calendar
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.errors import LbxScopeMismatch
from app.integrations.lbx.financial import Subscription
from app.integrations.lbx.reconciliation import SubscriptionPointRead, timely_point
from app.integrations.lbx.reconciliation import read_subscription_proof as read_lbx_subscription_proof
from app.models import (
    BillingStateObservation,
    ExternalSubscription,
    ExternalSubscriptionFinancialAccessStatus as Financial,
)
from app.models import ExternalCreateOperationKind as Kind

type CanonicalProofReader = Callable[[CanonicalPointObserver], Awaitable[SubscriptionProof]]


async def retain_inventory_candidate_point(
    factory: SessionFactory,
    purchase: Purchase,
    customer: CustomerOpen,
    work_claim: WorkClaim | None,
    delegate: Callable[..., Awaitable[Any]],
    read_started_at: datetime,
    point: FinancialPoint,
) -> None:
    if point.point_read_at < read_started_at:
        raise InventoryStale()
    operation = next(op for op in purchase.operations if op.kind == point.kind)
    if await delegate(retain_original_point, factory, purchase, operation, customer, point, work_claim=work_claim):
        raise LbxScopeMismatch()


def _retain_lbx_calendar(
    db: Session,
    subscription: ExternalSubscription,
    accepted: AcceptedPurchase,
    proof: SubscriptionProof,
    latest: BillingStateObservation | None,
) -> SubscriptionProof:
    return retain_calendar(
        proof, accepted.offer.period, latest, partial(frozen_cycle_offset, db, subscription, accepted)
    )


async def read_subscription_proof(
    client: LbxServerClient,
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    configuration: Settings,
    *,
    factory: SessionFactory,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    check_agreement_inventory: bool = False,
    retain_point: Callable[[datetime, FinancialPoint], Awaitable[None]] | None = None,
    read_point: SubscriptionPointRead | None = None,
) -> SubscriptionProof:
    """Persist only the DB-clock interval surrounding this actual source read."""
    started = await delegate(read_source_time, factory)
    subscription_point = None

    async def save_point(provider_id: str, fact: FinancialPointFact) -> None:
        nonlocal subscription_point
        point = FinancialPoint(
            kind=fact.kind,
            provider_object_id=provider_id,
            fact=fact,
            point_read_at=await delegate(read_source_time, factory),
        )
        assert retain_point is not None
        await retain_point(started, point)
        if point.kind == Kind.SUBSCRIPTION:
            subscription_point = point

    proof = await read_lbx_subscription_proof(
        client,
        subject,
        configuration,
        budget=budget,
        check_agreement_inventory=check_agreement_inventory,
        retain_point=save_point if retain_point is not None else None,
        read_point=read_point,
    )
    finished = await delegate(read_source_time, factory)
    return replace(proof, read_started_at=started, read_finished_at=finished, point_fact=subscription_point)


async def reconcile_subscription(
    client: LbxServerClient,
    admission: PreflightAdmission,
    configuration: Settings,
    *,
    factory: SessionFactory,
    subscription_id: UUID,
    work_claim: WorkClaim | None = None,
    budget: PreflightBudget | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    resolution: ReviewResolution | None = None,
    expected: Purchase | None = None,
    check_agreement_inventory: bool = False,
    observe_point: CanonicalPointObserver | None = None,
) -> ReconciliationResult:
    if configuration.lbx_configuration_error is not None:
        raise BillingRefused("billing_not_configured")
    try:
        subject = await delegate(
            claim_reconciliation,
            factory,
            configuration,
            subscription_id,
            io_timeout_seconds=admission.policy.total_timeout_seconds,
            work_claim=work_claim,
        )
    except BillingRefused as error:
        if work_claim is not None and error.code in ("billing_busy", SUBSCRIPTION_RECONCILIATION_BUSY):
            raise ReconciliationClaimBusy(error.code, error.status) from error
        raise
    if expected is not None:
        from app.domains.purchases.inventory import same_purchase

        if not same_purchase(subject.purchase, expected):
            raise PurchaseRefused("purchase_inventory_incomplete", 409)

    # Claim is committed before admission/HTTP; each delegated unit owns its DB.
    # Failure/cancellation leaves a finite lease for safe subsequent reclaim.
    async def read_witness() -> LateRead:
        return await delegate(
            start_late_read,
            factory,
            subject.purchase.account_id,
            Kind.SUBSCRIPTION,
            subject.provider_subscription_id,
            subject.customer.customer_id,
        )

    first_witness = await read_witness()
    apply = partial(
        delegate,
        apply_reconciliation,
        factory,
        subject,
        work_claim=work_claim,
        clock_skew_seconds=configuration.paid_access_clock_skew_seconds,
        metering_policy=MeteringPolicy.for_environment(configuration.app_env),
    )
    proof: SubscriptionProof | None = None

    async def save_point(read_started_at: datetime, point: FinancialPoint) -> None:
        await delegate(retain_canonical_point, factory, subject, read_started_at, point, work_claim=work_claim)

    async def refuse_customer_conflict(proof: SubscriptionProof) -> None:
        if "customer_identity_conflict" in proof.reasons:
            # Keep canonical owner/fence/time checks before any negative write.
            await apply(proof)
            raise InventoryStale()

    try:
        async with _budget(admission, budget) as active_budget:

            async def read_canonical_proof(
                witness: LateRead, observer: CanonicalPointObserver | None
            ) -> SubscriptionProof:
                async def read_canonical_point(user: LbxUser | None) -> Subscription:
                    point = await timely_point(
                        lambda: client.get_subscription(
                            subscription_id=int(subject.provider_subscription_id), budget=active_budget
                        ),
                        active_budget,
                    )
                    historical = False
                    if (
                        str(point.agreement_id) != subject.agreement_id
                        and user is not None
                        and user.outer_id == subject.customer.outer_key
                    ):
                        point_at = await delegate(read_source_time, factory)
                        check = await retain_late_subscription(
                            client,
                            factory,
                            subject.customer,
                            point,
                            witness,
                            point_at,
                            budget=active_budget,
                            delegate=delegate,
                            source=subject,
                            work_claim=work_claim,
                        )
                        historical = check is LateSubscriptionCheck.PROVEN
                    if observer is not None:
                        observer(point, historical)
                    return point

                return await read_subscription_proof(
                    client,
                    subject,
                    configuration,
                    factory=factory,
                    budget=active_budget,
                    delegate=delegate,
                    check_agreement_inventory=check_agreement_inventory,
                    retain_point=save_point,
                    read_point=read_canonical_point,
                )

            proof = await read_canonical_proof(first_witness, observe_point)
            if resolution is not None:
                from app.composition.purchase_inventory import collect_inventory
                from app.domains.purchases.inventory_contracts import InventoryCandidateProof

                async def reread_under_lease(observer: CanonicalPointObserver) -> SubscriptionProof:
                    nonlocal proof
                    proof = await read_canonical_proof(await read_witness(), observer)
                    await refuse_customer_conflict(proof)
                    return proof

                await refuse_customer_conflict(proof)
                inventory = await collect_inventory(
                    client,
                    admission,
                    configuration,
                    factory=factory,
                    customer=subject.customer,
                    budget=active_budget,
                    expected=resolution.purchase,
                    reuse=InventoryCandidateProof(
                        subject.purchase,
                        subject.provider_subscription_id,
                        proof,
                        customer_verified=proof.identity == IdentityProof.MATCH,
                    ),
                    reread_bound=reread_under_lease,
                    delegate=delegate,
                )
                inventory.require_clear(
                    subject.purchase, original=True, primary=resolution.request.resolution == "select-primary"
                )
                resolution = replace(resolution, inventory=inventory)
        return await apply(proof, resolution=resolution, retain_calendar=_retain_lbx_calendar)
    except AppError as error:
        if (
            resolution is not None
            and proof is not None
            and proof.identity == IdentityProof.MATCH
            and proof.financial == Financial.BLOCKED
            and proof.one_time_settlement is not None
            and proof.one_time_settlement.reversed
        ):
            # A proven return is independently authoritative. Apply it under
            # the same source fence while leaving the rejected operator case open.
            await apply(proof)
            if isinstance(error, PreflightDeadlineExceeded):
                raise BillingRefused("billing_review_proof_incomplete", 409) from None
            raise
        if not isinstance(error, PreflightDeadlineExceeded):
            raise
    # Record the failed read when no usable proof survived its budget.
    return await apply(
        SubscriptionProof(
            first_witness.started_at,
            await delegate(read_source_time, factory),
            IdentityProof.INCOMPLETE,
            CommercialProof.INCOMPLETE,
            None,
            None,
            {},
            False,
            False,
            ("read_budget_exhausted",),
            (),
        ),
        resolution=resolution,
        retain_calendar=_retain_lbx_calendar,
    )


async def reconcile_bound_purchase(
    sources: SourceResources,
    configuration: Settings,
    factory: SessionFactory,
    purchase: Purchase,
    budget: PreflightBudget,
    *,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    check_agreement_inventory: bool = False,
) -> ReconciliationResult:
    try:
        subscription_id = await delegate(service.linked_subscription_id, factory, purchase)
        return await reconcile_subscription(
            sources.require_lbx(),
            sources.billing,
            configuration,
            factory=factory,
            subscription_id=subscription_id,
            budget=budget,
            delegate=delegate,
            check_agreement_inventory=check_agreement_inventory,
        )
    except BillingRefused as error:
        if error.code in {
            SUBSCRIPTION_RECONCILIATION_BUSY,
            "subscription_reconciliation_stale",
            "subscription_provenance_changed",
            "billing_busy",
        }:
            raise PurchaseRefused("purchase_pending", 409) from None
        raise


@asynccontextmanager
async def _budget(admission: PreflightAdmission, supplied: PreflightBudget | None) -> AsyncIterator[PreflightBudget]:
    if supplied is not None:
        supplied.check()
        yield supplied
    else:
        # Each source read checks this budget. Keep normalization of timely
        # negative facts outside a scope timeout that would discard them.
        async with admission.operation(bound_scope=False) as budget:
            yield budget
