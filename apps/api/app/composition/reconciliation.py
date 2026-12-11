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

from app.composition.purchase_inventory_bindings import reconcile_bound_point_conflict
from app.composition.purchase_late_objects import (
    CanonicalPointObserver,
    LateAgreementRead,
    LateSubscriptionCheck,
    retain_canonical_history,
    retain_late_subscription,
    retain_open_late_agreement,
)
from app.composition.sources import SourceResources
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
from app.domains.purchases.financial_points import FinancialPointBoundElsewhere, retain_original_point
from app.infrastructure.preflight import PreflightAdmission, PreflightBudget, PreflightDeadlineExceeded
from app.domains.billing.work_contracts import WorkClaim
from app.domains.billing.operator_contracts import ReviewResolution
from app.integrations.lbx.calendar import retain_calendar
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.errors import LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import Agreement, Subscription, agreement_has_no_close_date, prove_effective_terms
from app.integrations.lbx.financial_points import is_non_ended_subscription, is_original_agreement
from app.integrations.lbx.reconciliation import AgreementPointRead, SubscriptionPointRead, timely_point
from app.integrations.lbx.reconciliation import read_subscription_proof as read_lbx_subscription_proof
from app.models import BillingStateObservation, ExternalSubscription
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State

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


def inventory_original_subscription_point(
    purchase: Purchase | None,
    candidate: Subscription,
    candidate_id: str,
    point_at: datetime | None,
) -> FinancialPoint | None:
    if purchase is None or point_at is None:
        return None
    subscription = next(op for op in purchase.operations if op.kind == Kind.SUBSCRIPTION)
    agreement = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if (
        not (subscription.state in {State.PENDING, State.PROVEN_NOT_SENT} or subscription.pre_send_review)
        or agreement.bound_id is None
        or not is_non_ended_subscription(candidate)
    ):
        return None
    try:
        prove_effective_terms(
            candidate,
            agreement_id=int(agreement.bound_id),
            selection=purchase.accepted.selection,
            offer=purchase.accepted.offer,
        )
    except (LbxScopeMismatch, LbxResponseInvalid):
        return None
    return FinancialPoint(
        kind=Kind.SUBSCRIPTION,
        provider_object_id=candidate_id,
        fact=FinancialPointFact.SUBSCRIPTION_NON_ENDED,
        point_read_at=point_at,
    )


async def retain_inventory_original_points(
    factory: SessionFactory,
    purchase: Purchase,
    customer: CustomerOpen,
    work_claim: WorkClaim | None,
    delegate: Callable[..., Awaitable[Any]],
    read_started_at: datetime,
    agreement: Agreement,
    *,
    requested_agreement_id: int,
    retain_agreement_point: bool,
    subscription_point: FinancialPoint | None,
) -> None:
    original = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    provider_id = str(requested_agreement_id)
    if provider_id != original.bound_id or not is_original_agreement(
        agreement,
        user_id=int(customer.provider_id),
        seller_id=purchase.accepted.seller_id,
        number=original.key,
        original_date=original.agreement_create_date,
    ):
        return
    retain = partial(
        retain_inventory_candidate_point, factory, purchase, customer, work_claim, delegate, read_started_at
    )
    if retain_agreement_point and agreement_has_no_close_date(agreement):
        await retain(
            FinancialPoint(
                kind=Kind.AGREEMENT,
                provider_object_id=provider_id,
                fact=FinancialPointFact.AGREEMENT_OPEN,
                point_read_at=await delegate(read_source_time, factory),
            )
        )
    if subscription_point is not None:
        try:
            await retain(subscription_point)
        except (FinancialPointBoundElsewhere, LbxScopeMismatch):
            return  # Inventory still blocks admission on the existing conflict.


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
    read_agreement: AgreementPointRead | None = None,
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
        read_agreement=read_agreement,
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
        if work_claim is not None and error.code == "billing_busy":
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

    async def save_point(read_started_at: datetime, point: FinancialPoint) -> None:
        await delegate(retain_canonical_point, factory, subject, read_started_at, point, work_claim=work_claim)

    async def refuse_customer_conflict(proof: SubscriptionProof) -> None:
        if "customer_identity_conflict" in proof.reasons:
            # Keep canonical owner/fence/time checks before any negative write.
            await delegate(
                apply_reconciliation,
                factory,
                subject,
                proof,
                work_claim=work_claim,
                clock_skew_seconds=configuration.paid_access_clock_skew_seconds,
                metering_policy=MeteringPolicy.for_environment(configuration.app_env),
            )
            raise InventoryStale()

    try:
        async with _budget(admission, budget) as active_budget:

            async def read_canonical_agreement(user: LbxUser | None) -> Agreement:
                agreement_id = int(subject.agreement_id)
                verified_user = user is not None and user.outer_id == subject.customer.outer_key
                witness = (
                    await retain_canonical_history(
                        delegate(
                            start_late_read,
                            factory,
                            subject.purchase.account_id,
                            Kind.AGREEMENT,
                            subject.agreement_id,
                            subject.customer.customer_id,
                        )
                    )
                    if verified_user
                    else None
                )
                point = await timely_point(
                    lambda: client.get_agreement(agreement_id=agreement_id, budget=active_budget), active_budget
                )
                if (
                    witness is not None
                    and point.agreement_id == agreement_id
                    and point.agreement_number != subject.agreement_key
                ):
                    read = LateAgreementRead(point, witness, await delegate(read_source_time, factory))
                    await retain_canonical_history(
                        retain_open_late_agreement(
                            factory,
                            subject.customer,
                            read,
                            delegate=delegate,
                            source=subject,
                            work_claim=work_claim,
                        )
                    )
                return point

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
                        historical = (
                            await retain_canonical_history(
                                retain_late_subscription(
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
                                    lookup_account_id=subject.purchase.account_id,
                                )
                            )
                            is LateSubscriptionCheck.PROVEN
                        )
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
                    read_agreement=read_canonical_agreement,
                    read_point=read_canonical_point,
                )

            proof = await read_canonical_proof(first_witness, observe_point)
            if resolution is not None:
                from app.composition.purchase_inventory import collect_inventory
                from app.domains.purchases.inventory_contracts import InventoryCandidateProof

                deferred_conflict = None

                async def reread_under_lease(observer: CanonicalPointObserver) -> SubscriptionProof:
                    nonlocal proof
                    proof = await read_canonical_proof(await read_witness(), observer)
                    await refuse_customer_conflict(proof)
                    return proof

                async def reconcile_under_lease(
                    point: Subscription, started: datetime, finished: datetime
                ) -> ReconciliationResult | None:
                    nonlocal deferred_conflict
                    if deferred_conflict is None:
                        deferred_conflict = await reconcile_bound_point_conflict(
                            factory,
                            configuration,
                            subject,
                            point,
                            started,
                            finished,
                            delegate=delegate,
                            work_claim=work_claim,
                        )
                    return deferred_conflict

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
                    reconcile_reused_point=reconcile_under_lease,
                    delegate=delegate,
                )
                if deferred_conflict is not None:
                    raise BillingRefused("billing_review_proof_incomplete", 409)
                inventory.require_clear(
                    subject.purchase, original=True, primary=resolution.request.resolution == "select-primary"
                )
                resolution = replace(resolution, inventory=inventory)
    except PreflightDeadlineExceeded:
        # Record a failed attempt, never apply facts returned after its budget.
        # Preflight retains any unfinished HTTP/cleanup resource ownership.
        proof = SubscriptionProof(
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
        )
    return await delegate(
        apply_reconciliation,
        factory,
        subject,
        proof,
        work_claim=work_claim,
        resolution=resolution,
        clock_skew_seconds=configuration.paid_access_clock_skew_seconds,
        metering_policy=MeteringPolicy.for_environment(configuration.app_env),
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
            "subscription_reconciliation_busy",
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
