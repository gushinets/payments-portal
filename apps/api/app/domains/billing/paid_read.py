"""Committed paid state for the cabinet; no source I/O or billing writes."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.core.backend_consumers import BackendConsumer
from app.core.settings import Settings
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.customers import authenticate
from app.domains.billing.first_activation import ActivationWindowKey, ReconciliationQueuePayload, inventory_key
from app.domains.billing.paid_contracts import EffectiveState
from app.domains.billing.paid_deadlines import effective_deadline
from app.domains.billing.paid_policy import MeteringPolicy
from app.domains.billing.reconciliation import SOURCE_TRUST
from app.domains.billing.reconciliation_contracts import (
    RECONCILIATION_READ_SCHEMAS,
    CommercialProof,
    IdentityProof,
    SubscriptionLifecycleReason,
)
from app.domains.billing.work import key
from app.domains.catalog.contracts import SourceProvenance
from app.domains.catalog.publication import SessionFactory
from app.domains.catalog.technical_source import TechnicalOwnership
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import PurchaseRefused
from app.domains.purchases.evidence import accepted
from app.domains.purchases.technical_terms import AcceptedTechnicalTerms
from app.domains.purchases.widget_activation import first_activation_reason
from app.domains.purchases.widget_activation_window import (
    CLOSING_GRACE,
    HANDOFF_PICKUP_GRACE,
    WidgetActivationCompletionReason,
    WidgetActivationWindow,
)
from app.infrastructure.queries import paid_read as queries
from app.infrastructure.queries.backend_policies import BackendPolicyConflict, require_current_policy
from app.infrastructure.queries.billing_reconciliation import database_now, open_review_references, primary_selections
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalBillingCustomerBindingState as Binding,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    PurchaseIntent,
    PurchaseIntentState,
    PurchasedAllowance,
)


class ProductPaidStatus(StrEnum):
    CONFIRMED = "confirmed"
    ABSENT = "no_paid_access"
    UNAVAILABLE = "unavailable"


class ActivationCheckStatus(StrEnum):
    CHECKING = "checking"
    UNCONFIRMED = "unconfirmed"


class PurchaseProgressStatus(StrEnum):
    WAITING = "waiting_for_first_package"
    CONFIRMED = "confirmed_package"


class PurchaseProgress(BaseModel):
    purchase_intent_id: UUID
    status: PurchaseProgressStatus


@dataclass(frozen=True)
class ProductEvidence:
    product_id: str
    status: ProductPaidStatus
    observed_at: datetime | None = None
    effective_until: datetime | None = None
    activation_check: ActivationCheckStatus | None = None
    purchase_progress: PurchaseProgress | None = None


@dataclass(frozen=True)
class PaidRead:
    revision: int
    document: EffectiveState
    provenance: dict[str, SourceProvenance]
    committed_at: datetime | None
    read_at: datetime
    products: tuple[ProductEvidence, ...]
    evidence_complete: bool
    effective_until: datetime | None


@dataclass(frozen=True)
class SnapshotRead:
    revision: int
    document: EffectiveState
    refresh_after: datetime
    expires_at: datetime


@dataclass(frozen=True)
class CommittedPaidState:
    revision: int
    document: EffectiveState
    provenance: dict[str, SourceProvenance]
    committed_at: datetime | None
    scopes: dict[str, BillingProductAccessScope]
    issued_allowances: dict[str, PurchasedAllowance]

    @property
    def effective_until(self) -> datetime | None:
        deadlines = [deadline for scope in self.scopes.values() if (deadline := effective_deadline(scope)) is not None]
        return min(deadlines) if deadlines else None

    def require_current(self, now: datetime, policy: MeteringPolicy) -> None:
        if self.effective_until is not None and self.effective_until <= now:
            raise BillingRefused("paid_access_deadline_pending", 503)
        # Refuse the whole old revision. A GET cannot silently filter its tuples
        # or repair an uncommitted provenance/start-boundary reduction.
        if any(
            not policy.permits(self.provenance.get(item.allowance_id))
            or (item.period_start is not None and datetime.fromisoformat(item.period_start) > now)
            for item in self.document.allowances
        ):
            raise BillingRefused("paid_access_state_pending", 503)


def read_committed_state(
    db: Session, user_id: UUID, tenant: str, region: str, *, consumer: BackendConsumer | None = None
) -> CommittedPaidState:
    if not queries.lock_reader(db, user_id, tenant, region):
        raise BillingRefused("paid_access_user_not_found", 404)
    row = queries.state(db, user_id, tenant, region)
    document = EffectiveState.model_validate(row.effective_state_document) if row else EffectiveState()
    # Select relevance before provenance validation or deadline/completeness checks.
    # The cabinet and writer retain the whole-user view (consumer=None).
    products = consumer.allowed_products if consumer is not None else None
    if products is not None:
        document = EffectiveState(
            grants=tuple(item for item in document.grants if item.product_id in products),
            allowances=tuple(item for item in document.allowances if item.product_id in products),
        )
    ownership = TechnicalOwnership(consumer.technical_source_id, consumer.consumer_id) if consumer is not None else None
    if ownership is not None and document.grants:
        purchases = queries.grant_purchases(db, user_id, [grant.product_id for grant in document.grants])
        for grant in document.grants:
            purchase = purchases.get(grant.product_id)
            if purchase is None:
                raise BillingRefused("paid_access_state_pending", 503)
            try:
                saved_owner = accepted(purchase).ownership
            except PurchaseRefused:
                raise BillingRefused("paid_access_state_pending", 503) from None
            if saved_owner != ownership:
                raise BillingRefused("paid_access_owner_conflict", 503)
    provenance: dict[str, SourceProvenance] = {}
    issued = {
        str(item.allowance_id): item
        for item in queries.allowances(db, [UUID(item.allowance_id) for item in document.allowances])
    }
    for allowance_id, item in issued.items():
        terms = AcceptedTechnicalTerms.model_validate(item.terms_document["technical_terms"])
        # Policy scope cannot transfer an issued allowance away from its usage owner.
        if ownership is not None and terms.ownership != ownership:
            raise BillingRefused("paid_access_owner_conflict", 503)
        provenance[allowance_id] = terms.provenance
    return CommittedPaidState(
        row.access_revision if row else 0,
        document,
        provenance,
        as_utc(row.committed_at) if row else None,
        {
            scope.product_id: scope
            for scope in queries.scopes(db, user_id)
            if products is None or scope.product_id in products
        },
        issued,
    )


def read_access_snapshot(
    factory: SessionFactory, configuration: Settings, user_id: UUID, consumer: BackendConsumer
) -> SnapshotRead:
    budget = configuration.paid_access_clock_skew_seconds
    if budget is None:
        raise BillingRefused("paid_access_clock_unavailable", 503)
    with factory() as db:
        try:
            require_current_policy(db, consumer)
        except BackendPolicyConflict:
            raise BillingRefused("paid_access_policy_unavailable", 503) from None
        state = read_committed_state(db, user_id, consumer.tenant_id, consumer.region, consumer=consumer)
        # Wall time is sampled after every possibly waiting read under the
        # shared user lock. No last_seen bookkeeping or commit occurs here.
        now = as_utc(database_now(db))
        state.require_current(now, MeteringPolicy.for_environment(configuration.app_env))
        bounds = [now + timedelta(seconds=300)]
        if state.effective_until is not None:
            bounds.append(state.effective_until)
        expires = min(bounds) - timedelta(seconds=budget)
        if expires <= now:
            raise BillingRefused("paid_access_deadline_pending", 503)
        return SnapshotRead(state.revision, state.document, min(now + timedelta(seconds=60), expires), expires)


class _RetainedProof(BaseModel):
    read_started_at: datetime
    identity: IdentityProof
    commercial: CommercialProof
    financial: Financial | None
    lifecycle: Lifecycle | None
    reasons: tuple[str, ...] = ()

    def fresh_match(self, now: datetime) -> bool:
        return self.identity == IdentityProof.MATCH and as_utc(self.read_started_at) + SOURCE_TRUST > now


def _retained_proof(observation: BillingStateObservation | None) -> _RetainedProof | None:
    if observation is None or observation.evidence_schema_version not in RECONCILIATION_READ_SCHEMAS:
        return None
    try:
        return _RetainedProof.model_validate(observation.evidence_document)
    except ValidationError:
        return None


def _negative(proof: _RetainedProof | None, now: datetime) -> bool:
    return (
        proof is not None
        and proof.fresh_match(now)
        and (
            proof.commercial == CommercialProof.MISMATCH
            or proof.financial == Financial.BLOCKED
            or proof.lifecycle in (Lifecycle.INACTIVE, Lifecycle.ENDED)
        )
    )


def _handoff_in_progress(job: BillingWorkItem | None, due_at: datetime | None, now: datetime) -> bool:
    # A finished attempt moves the due time past the original hint.
    if job is None or due_at is None or as_utc(job.next_attempt_at) > due_at:
        return False
    if job.work_state == BillingWorkState.RUNNING:
        return job.lease_expires_at is not None and now < as_utc(job.lease_expires_at)
    return job.work_state == BillingWorkState.PENDING and now < due_at + HANDOFF_PICKUP_GRACE


def _activation_status(
    job: BillingWorkItem | None,
    purchase_id: UUID,
    proof: _RetainedProof | None,
    now: datetime,
    *,
    reconciliation: BillingWorkItem | None,
    inventory: BillingWorkItem | None,
) -> ActivationCheckStatus | None:
    if (
        proof is not None
        and proof.identity == IdentityProof.MATCH
        and proof.lifecycle == Lifecycle.INACTIVE
        and SubscriptionLifecycleReason.INACTIVE in proof.reasons
    ):
        return None
    if job is not None:
        try:
            window = WidgetActivationWindow.from_work(job)
        except ValueError:
            window = None
        if window is not None and window.purchase_id == purchase_id:
            completion = window.completion
            if completion is not None and completion.reason == WidgetActivationCompletionReason.PURCHASE_INELIGIBLE:
                return None
            window_key = ActivationWindowKey.from_job(job)
            reconciliation_payload = ReconciliationQueuePayload.from_job(reconciliation)
            link = reconciliation_payload.first_primary
            if link is not None and link.purchase_id == purchase_id and link.window == window_key:
                phase = link.phase(inventory, now)
                if phase == BillingWorkState.RUNNING or (
                    phase == BillingWorkState.PENDING and now < link.queued_at + HANDOFF_PICKUP_GRACE
                ):
                    return ActivationCheckStatus.CHECKING
            if completion is None:
                if now < window.deadline_at + CLOSING_GRACE:
                    return ActivationCheckStatus.CHECKING
            elif completion.reason == WidgetActivationCompletionReason.ACTIVATION_DETECTED:
                handoff_window, ordinary_due = (
                    reconciliation_payload.activation_schedule(reconciliation.enqueue_generation)
                    if reconciliation is not None
                    else (None, None)
                )
                # A pending job would be picked up at the current time.
                pickup_at = (
                    reconciliation.last_attempt_started_at
                    if reconciliation is not None and reconciliation.work_state == BillingWorkState.RUNNING
                    else now
                )
                if (
                    handoff_window == window_key
                    and (ordinary_due is None or pickup_at is None or as_utc(pickup_at) < ordinary_due)
                    and not reconciliation_payload.was_reclaimed_since(completion.at)
                    and _handoff_in_progress(reconciliation, completion.at, now)
                ) or _handoff_in_progress(inventory, completion.inventory_due_at, now):
                    return ActivationCheckStatus.CHECKING
            return ActivationCheckStatus.UNCONFIRMED
    if (
        proof is not None
        and proof.fresh_match(now)
        and proof.commercial == CommercialProof.MATCH
        and proof.lifecycle == Lifecycle.INACTIVE
        and proof.financial == Financial.BLOCKED
        and SubscriptionLifecycleReason.WAITING in proof.reasons
    ):
        return ActivationCheckStatus.UNCONFIRMED
    return None


def _metered_terms(purchase: PurchaseIntent) -> AcceptedTechnicalTerms | None:
    try:
        return accepted(purchase).technical_terms
    except PurchaseRefused:
        return None


def _granted_purchase_progress(
    state: CommittedPaidState,
    product: str,
    purchase: PurchaseIntent,
    *,
    held_purchase: PurchaseIntent | None,
) -> PurchaseProgress | None:
    terms = _metered_terms(purchase)
    if terms is None or purchase.state != PurchaseIntentState.LINKED:
        return None
    if held_purchase is not None and held_purchase.purchase_intent_id != purchase.purchase_intent_id:
        return None
    primary = state.scopes[product].primary_subscription_id
    allowances = [item for item in state.document.allowances if item.product_id == product]
    if not allowances and held_purchase is not None:
        # The client can only keep an existing wait from this value.
        return PurchaseProgress(purchase_intent_id=purchase.purchase_intent_id, status=PurchaseProgressStatus.WAITING)
    if len(allowances) != 1:
        return None
    allowance = allowances[0]
    issued = state.issued_allowances.get(allowance.allowance_id)
    offer = terms.offer
    expected = (offer.metric_key, offer.unit, offer.quantity)
    if (
        issued is None
        or issued.subscription_id != primary
        or issued.product_id != product
        or (issued.metric_key, issued.unit, issued.quantity) != expected
        or (allowance.metric_key, allowance.unit, allowance.quantity) != expected
    ):
        return None
    return PurchaseProgress(purchase_intent_id=purchase.purchase_intent_id, status=PurchaseProgressStatus.CONFIRMED)


def read_paid_access(factory: SessionFactory, configuration: Settings, token: str) -> PaidRead:
    with factory() as db:
        # Identity owns last_seen bookkeeping/commit before the paid read boundary.
        user = authenticate(db, configuration, token)
        state = read_committed_state(db, user.id, user.tenant_id, user.region)
        scopes = state.scopes
        ids = queries.product_ids(db, user.id)
        visible = ids[: queries.MAX_EVIDENCE_PRODUCTS]
        sources = {
            purchase.product_id: (purchase, sub, observation, binding)
            for purchase, sub, observation, binding in queries.sources(db, user.id, visible)
        }
        granted = {grant.product_id for grant in state.document.grants}
        visible_grants = [product for product in visible if product in granted]
        grant_purchases = queries.grant_purchases(db, user.id, visible_grants) if visible_grants else {}
        candidates = {
            product: (purchase.purchase_intent_id, sub)
            for product, (purchase, sub, _, binding) in sources.items()
            if product not in granted
            and purchase.state == PurchaseIntentState.LINKED
            and binding == Binding.BOUND
            and sub is not None
            and sub.commercial_access_status == Commercial.ELIGIBLE
            and sub.lifecycle_status != Lifecycle.ENDED
            and product in scopes
            and scopes[product].primary_subscription_id is None
        }
        subscription_ids = {sub.subscription_id for _, sub in candidates.values()}
        selected = primary_selections(db, subscription_ids) if subscription_ids else set()
        review_ids = subscription_ids | {
            primary for product in grant_purchases if (primary := scopes[product].primary_subscription_id) is not None
        }
        reviews = open_review_references(db, review_ids) if review_ids else set()
        subscription_keys = {key(sub) for _, sub in candidates.values()}
        customer_keys = {inventory_key(sub) for _, sub in candidates.values()}
        jobs = queries.activation_jobs(db, subscription_keys, customer_keys) if subscription_keys else {}
        # Sample database time after the local reads, which may themselves wait.
        # Never omit an overdue tuple while returning its old revision.
        now = as_utc(database_now(db))
        state.require_current(now, MeteringPolicy.for_environment(configuration.app_env))
        products = []
        for product in visible:
            purchase, sub, observation, binding = sources.get(product, (None, None, None, None))
            scope = scopes.get(product)
            proof = _retained_proof(observation)
            if product in granted:
                status = ProductPaidStatus.CONFIRMED
            elif _negative(proof, now):
                status = ProductPaidStatus.ABSENT
            else:
                status = ProductPaidStatus.UNAVAILABLE
            activation_check = None
            progress = None
            if (
                scope is not None
                and str(scope.primary_subscription_id) not in reviews
                and (grant_purchase := grant_purchases.get(product)) is not None
                and (purchase is None or binding == Binding.BOUND)
            ):
                progress = _granted_purchase_progress(state, product, grant_purchase, held_purchase=purchase)
            if candidate := candidates.get(product):
                purchase_id, pending = candidate
                active_block = pending.lifecycle_status == Lifecycle.ACTIVE and (
                    pending.financial_access_status == Financial.BLOCKED
                )
                if (
                    (
                        not active_block
                        or (proof is not None and SubscriptionLifecycleReason.FINANCIAL_BLOCK in proof.reasons)
                    )
                    and pending.subscription_id not in selected
                    and str(pending.subscription_id) not in reviews
                ):
                    subscription_key = key(pending)
                    activation_check = _activation_status(
                        jobs.get((BillingWorkKind.WIDGET_ACTIVATION_CHECK, subscription_key)),
                        purchase_id,
                        proof,
                        now,
                        reconciliation=jobs.get((BillingWorkKind.SUBSCRIPTION_RECONCILIATION, subscription_key)),
                        inventory=jobs.get((BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(pending))),
                    )
                    expected_reason = first_activation_reason(pending, existing_window=True)
                    if (
                        purchase is not None
                        and not active_block
                        and proof is not None
                        and proof.fresh_match(now)
                        and proof.commercial == CommercialProof.MATCH
                        and expected_reason in proof.reasons
                        and _metered_terms(purchase) is not None
                    ):
                        progress = PurchaseProgress(
                            purchase_intent_id=purchase_id, status=PurchaseProgressStatus.WAITING
                        )
            products.append(
                ProductEvidence(
                    product,
                    status,
                    as_utc(observation.observed_at)
                    if status == ProductPaidStatus.ABSENT and observation
                    else (
                        as_utc(sub.last_authoritative_read_at)
                        if sub and sub.projection_valid_until > sub.last_authoritative_read_at
                        else None
                    ),
                    effective_deadline(scope) if scope else None,
                    activation_check,
                    progress,
                )
            )
        return PaidRead(
            state.revision,
            state.document,
            state.provenance,
            state.committed_at,
            now,
            tuple(products),
            len(ids) <= queries.MAX_EVIDENCE_PRODUCTS,
            state.effective_until,
        )
