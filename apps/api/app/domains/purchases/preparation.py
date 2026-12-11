"""Preparation state and initial facts inside the original financial bind transaction."""

from dataclasses import asdict, replace
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.domains.billing.customer_reviews import customer_admission_reviews
from app.domains.billing.customers import lock_customer
from app.domains.billing.one_time_settlement import confirmed_refund, record_original_refund, retain_original_refund
from app.domains.billing.operator_cases import digest, original_possible_send, unknown_outcome_reason
from app.domains.billing.operator_contracts import OriginalOperationProof
from app.domains.billing.reconciliation_contracts import CommercialProof, IdentityProof
from app.domains.billing.work import enroll_subscription, verify_claim, verify_operation_claim
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import (
    ONE_TIME_WORK_SCHEMA,
    RECOVERY_WINDOW,
    CheckoutPayment,
    FinancialOperation,
    FinancialRequestDocument,
    OneTimeFundingMismatch,
    PreparedSubscriptionObservation,
    Purchase,
    PurchaseRefused,
)
from app.domains.purchases.evidence import accepted
from app.infrastructure.queries import purchases as queries
from app.infrastructure.queries.billing_work import item as lock_work_item
from app.infrastructure.queries.billing_customers import customer_operation, open_customer_reviews, recovery_work
from app.infrastructure.queries.billing_reconciliation import database_now, scope as access_scope
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingStateObservationKind,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkScope,
    BillingWorkState,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscription,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState as IntentState,
)


FINANCIAL_HINT_SCHEMA = "financial-create:v1"


def saved_financial_request(
    operation: ExternalCreateOperation, purchase: Purchase, *, allow_bound: bool = False
) -> FinancialRequestDocument:
    hint = operation.recovery_hint_document
    if (
        (
            operation.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN, State.MANUAL_REVIEW}
            and not (allow_bound and operation.operation_state == State.BOUND)
        )
        or operation.unknown_since is None
        or operation.unknown_recovery_deadline_at is None
        or operation.send_fence is None
        or operation.recovery_hint_schema_version != FINANCIAL_HINT_SCHEMA
        or not isinstance(hint, dict)
        or hint.get("purchase_intent_id") != str(purchase.id)
        or hint.get("accepted_fingerprint") != purchase.accepted.offer.fingerprint
        or not isinstance(hint.get("request"), dict)
    ):
        raise PurchaseRefused("purchase_history_unproven", 409)
    return hint["request"]


def saved_one_time_funding(operation: ExternalCreateOperation) -> CheckoutPayment:
    hint = operation.recovery_hint_document
    try:
        return CheckoutPayment.model_validate(hint.get("funding") if isinstance(hint, dict) else None)
    except ValidationError:
        raise PurchaseRefused("purchase_history_unproven", 409) from None


def verify_binding_proof(
    db: Session,
    row: PurchaseIntent,
    op: ExternalCreateOperation,
    purchase: Purchase,
    proof: OriginalOperationProof,
    *,
    allow_bound: bool = False,
) -> datetime:
    if proof.request_digest != digest(saved_financial_request(op, purchase, allow_bound=allow_bound)):
        raise PurchaseRefused("purchase_history_unproven", 409)
    now = as_utc(database_now(db))
    if proof.read_started_at < as_utc(op.unknown_since) or not proof.read_started_at <= proof.read_finished_at <= now:
        raise PurchaseRefused("purchase_history_unproven", 409)
    customer = lock_customer(db, row.customer_id)
    customer_create = customer_operation(db, customer.customer_id)
    if (
        customer.customer_id != proof.customer.customer_id
        or customer.binding_state != Binding.BOUND
        or customer.provider_customer_id != proof.customer.provider_id
        or customer.billing_customer_key != proof.customer.outer_key
        or customer.provider_origin != purchase.accepted.provider_origin
        or customer_create is None
        or customer_create.create_operation_id != proof.customer.operation_id
        or customer_create.request_correlation_key != proof.customer.outer_key
        or customer_create.send_fence != proof.customer.fence
        or customer_create.operation_state != State.BOUND
        or customer_create.bound_external_object_id != proof.customer.provider_id
    ):
        raise PurchaseRefused("billing_identity_unproven", 409)
    customer_admission_reviews(db, customer, customer_create)
    settlement = proof.subscription.one_time_settlement if proof.subscription is not None else None
    if settlement is not None and saved_one_time_funding(op).payment_id != settlement.payment_id:
        raise OneTimeFundingMismatch()
    return now


def preserve_original_refund(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    provider_id: int,
    proof: OriginalOperationProof,
) -> None:
    from app.domains.purchases.service import _locked, _verify_original_consent

    subscription_proof = proof.subscription
    refund = confirmed_refund(subscription_proof)
    if (
        purchase.accepted.offer.one_time_amount is None
        or expected.kind != Kind.SUBSCRIPTION
        or refund is None
        or subscription_proof is None
        or subscription_proof.identity != IdentityProof.MATCH
        or subscription_proof.commercial != CommercialProof.MATCH
    ):
        raise PurchaseRefused("purchase_history_unproven", 409)
    with factory() as db:
        row = _locked(db, purchase)
        _verify_original_consent(db, row, purchase.accepted)
        op = next(op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id)
        saved_id = str(provider_id)
        already_bound = op.bound_external_object_id == saved_id
        if not already_bound:
            if op.bound_external_object_id is not None:
                raise PurchaseRefused("purchase_pending", 409)
            if op.send_fence != expected.fence:
                # An open review can rotate the fence again without authorizing a new send.
                cases = open_customer_reviews(db, op.create_operation_id)
                if (
                    op.operation_state != State.MANUAL_REVIEW
                    or expected.fence is None
                    or not any(
                        original_possible_send(case, cases, purchase)
                        and (
                            expected.state == State.MANUAL_REVIEW
                            or case.evidence_document.get("send_fence_at_conflict") == str(expected.fence)
                        )
                        for case in cases
                    )
                ):
                    raise PurchaseRefused("purchase_pending", 409)
        verify_binding_proof(db, row, op, purchase, proof, allow_bound=already_bound)
        recovery = recovery_work(db, op.create_operation_id)
        if recovery is None or recovery.payload_document.get("candidate_id") not in {None, saved_id}:
            raise PurchaseRefused("purchase_history_unproven", 409)
        sub = queries.linked_subscription(db, purchase.id) if already_bound else None
        if already_bound and (sub is None or sub.external_subscription_id != saved_id):
            raise PurchaseRefused("purchase_history_unproven", 409)
        record_original_refund(db, purchase, saved_id, refund, subscription_proof, subscription=sub)
        db.commit()


def require_one_time_claim(
    db: Session, row: PurchaseIntent, purchase: Purchase, expected: FinancialOperation, claim: WorkClaim | None
) -> BillingWorkItem:
    if (
        claim is None
        or claim.kind != BillingWorkKind.ONE_TIME_PURCHASE
        or claim.reference != str(expected.id)
        or expected.kind != Kind.SUBSCRIPTION
        or purchase.accepted.offer.one_time_amount is None
    ):
        raise PurchaseRefused("purchase_not_prepared", 409)
    from app.domains.purchases.service import _verify_original_consent

    job = verify_claim(db, claim)
    _verify_original_consent(db, row, purchase.accepted)
    return job


def verify_financial_worker(
    db: Session, row: PurchaseIntent, purchase: Purchase, expected: FinancialOperation, claim: WorkClaim
) -> BillingWorkItem:
    if claim.kind == BillingWorkKind.ONE_TIME_PURCHASE:
        return require_one_time_claim(db, row, purchase, expected, claim)
    return verify_operation_claim(db, claim, expected.id)


def one_time_discovery_expired(db: Session, operation: ExternalCreateOperation) -> bool:
    if operation.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN, State.MANUAL_REVIEW}:
        return False
    recovery = recovery_work(db, operation.create_operation_id)
    if recovery is not None and recovery.payload_document.get("candidate_id") is not None:
        return False
    deadline = queries.financial_recovery_deadline(operation, recovery)
    return deadline is None or as_utc(deadline) <= as_utc(database_now(db))


def verify_automatic_bind(
    db: Session,
    row: PurchaseIntent,
    purchase: Purchase,
    expected: FinancialOperation,
    operation: ExternalCreateOperation,
    claim: WorkClaim,
) -> None:
    from app.domains.billing.background_recovery import pause_expired_recovery

    job = verify_financial_worker(db, row, purchase, expected, claim)
    if job.work_kind == BillingWorkKind.ONE_TIME_PURCHASE:
        if one_time_discovery_expired(db, operation):
            raise PurchaseRefused("one_time_discovery_expired", 409)
        deadline = job.active_recovery_deadline_at
        if deadline is not None and as_utc(deadline) <= as_utc(database_now(db)):
            raise PurchaseRefused("one_time_readback_expired", 409)
    elif pause_expired_recovery(db, operation, row.external_billing_account_id):
        db.commit()
        raise PurchaseRefused("billing_work_stale", 409)


def one_time_deadline_review(db: Session, operation_id: UUID, operation_ids: tuple[UUID, ...]) -> UUID | None:
    cases = [case for identity in operation_ids for case in open_customer_reviews(db, identity)]
    if len(cases) == 1 and (cases[0].scope_reference, cases[0].reason_code) == (
        str(operation_id),
        unknown_outcome_reason(Kind.SUBSCRIPTION),
    ):
        return cases[0].review_case_id
    return None


def pending_one_time_recovery(
    db: Session, operations: tuple[FinancialOperation, ...], cases: list[ManualReviewCase]
) -> bool:
    if len(cases) != 1 or cases[0].reason_code != unknown_outcome_reason(Kind.SUBSCRIPTION):
        return False
    subscription = next((op for op in operations if op.kind == Kind.SUBSCRIPTION), None)
    if (
        subscription is None
        or cases[0].scope_reference != str(subscription.id)
        or subscription.state != State.MANUAL_REVIEW
        or subscription.candidate_id is None
    ):
        return False
    job = db.get(BillingWorkItem, subscription.id)
    return (
        job is not None
        and job.work_kind == BillingWorkKind.ONE_TIME_PURCHASE
        and job.payload_schema_version == ONE_TIME_WORK_SCHEMA
        and job.work_state in {BillingWorkState.PENDING, BillingWorkState.RUNNING}
    )


def remember_subscription_candidate(db: Session, operation_id: UUID, provider_id: int) -> bool:
    """Record the proven original ID. Return whether it was already recorded."""
    recovery = recovery_work(db, operation_id)
    candidate_id = str(provider_id)
    if recovery is None or recovery.payload_document.get("candidate_id") not in {None, candidate_id}:
        raise PurchaseRefused("purchase_history_unproven", 409)
    if recovery.payload_document.get("candidate_id") == candidate_id:
        return True
    recovery.payload_document = {**recovery.payload_document, "candidate_id": candidate_id}
    return False


def resume_original_assignment(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    provider_id: int,
    proof: OriginalOperationProof,
) -> None:
    from app.domains.purchases.service import _locked, _verify_original_consent

    with factory() as db:
        row = _locked(db, purchase)
        operations = queries.operations(db, purchase.id, lock=True)
        op = next(item for item in operations if item.create_operation_id == expected.id)
        if op.operation_state == State.BOUND:
            return
        case = one_time_deadline_review(db, expected.id, tuple(item.create_operation_id for item in operations))
        if (
            expected.kind != Kind.SUBSCRIPTION
            or purchase.accepted.offer.one_time_amount is None
            or row.state != IntentState.MANUAL_REVIEW
            or op.operation_state != State.MANUAL_REVIEW
            or op.send_fence != expected.fence
            or op.bound_external_object_id is not None
            or case is None
        ):
            raise PurchaseRefused("purchase_review_required", 409)
        _verify_original_consent(db, row, purchase.accepted)
        now = verify_binding_proof(db, row, op, purchase, proof)
        job = lock_work_item(db, op.create_operation_id)
        if (
            job is None
            or job.work_kind != BillingWorkKind.ONE_TIME_PURCHASE
            or job.payload_schema_version != ONE_TIME_WORK_SCHEMA
            or job.work_state == BillingWorkState.INVALID
        ):
            raise PurchaseRefused("purchase_history_unproven", 409)
        if "assignment" in job.payload_document:
            reservation = job.payload_document["assignment"]
            if (
                job.work_state != BillingWorkState.PAUSED
                or not isinstance(reservation, dict)
                or reservation.get("deadline_review_case_id") != str(case)
            ):
                return
            # Explicit recovery of this case reopens only reads of the reserved assignment.
            job.active_recovery_deadline_at = now + RECOVERY_WINDOW
        elif remember_subscription_candidate(db, op.create_operation_id, provider_id) and job.work_state in {
            BillingWorkState.PENDING,
            BillingWorkState.RUNNING,
        }:
            return
        job.work_state = BillingWorkState.PENDING
        job.next_attempt_at = now
        job.lease_owner = None
        job.lease_expires_at = None
        job.last_error_classification = None
        db.commit()


def record_first_binding(
    db: Session,
    row: PurchaseIntent,
    op: ExternalCreateOperation,
    operations: list[ExternalCreateOperation],
    provider_id: int,
    observation: PreparedSubscriptionObservation | None,
    proof: OriginalOperationProof,
) -> ExternalSubscription | None:
    sub = None
    if op.operation_kind == Kind.AGREEMENT and accepted(row).offer.one_time_amount is not None:
        # A recovered closed agreement still needs the worker's ledger check for release.
        subscription_op = next(item for item in operations if item.operation_kind == Kind.SUBSCRIPTION)
        db.add(
            BillingWorkItem(
                work_item_id=subscription_op.create_operation_id,
                work_kind=BillingWorkKind.ONE_TIME_PURCHASE,
                scope_kind=BillingWorkScope.CREATE_OPERATION,
                scope_reference=str(subscription_op.create_operation_id),
                coalescing_key=f"{row.external_billing_account_id}:{row.purchase_intent_id}",
                payload_schema_version=ONE_TIME_WORK_SCHEMA,
                payload_document={},
                next_attempt_at=proof.read_finished_at,
                work_state="pending",
            )
        )
    if op.operation_kind == Kind.SUBSCRIPTION:
        agreement = next(item for item in operations if item.operation_kind == Kind.AGREEMENT)
        original = proof.subscription
        if accepted(row).offer.one_time_amount is not None:
            job = db.get(BillingWorkItem, op.create_operation_id)
            if (
                job is None
                or job.work_kind != BillingWorkKind.ONE_TIME_PURCHASE
                or job.payload_schema_version != ONE_TIME_WORK_SCHEMA
                or "assignment" not in job.payload_document
                or original is None
                or original.one_time_settlement is None
            ):
                raise PurchaseRefused("purchase_history_unproven", 409)
        if (
            agreement.operation_state != State.BOUND
            or observation is None
            or original is None
            or original.identity != IdentityProof.MATCH
            or original.commercial != CommercialProof.MATCH
            or original.lifecycle is None
            or not proof.read_started_at
            <= original.read_started_at
            <= original.read_finished_at
            <= proof.read_finished_at
        ):
            raise PurchaseRefused("purchase_history_unproven", 409)
        if accepted(row).offer.one_time_amount is not None:
            original = retain_original_refund(db, row.purchase_intent_id, str(provider_id), original)
            settlement = original.one_time_settlement
            if settlement is not None and settlement.payment_id != saved_one_time_funding(op).payment_id:
                raise OneTimeFundingMismatch()
            proof = replace(proof, subscription=original)
        sub = ExternalSubscription(
            subscription_id=uuid4(),
            external_billing_account_id=row.external_billing_account_id,
            customer_id=row.customer_id,
            user_id=row.user_id,
            product_id=row.product_id,
            purchase_intent_id=row.purchase_intent_id,
            mapping_revision_id=row.mapping_revision_id,
            external_subscription_id=str(provider_id),
            external_agreement_id=agreement.bound_external_object_id,
            lifecycle_status=original.lifecycle,
            financial_access_status=Financial.BLOCKED
            if original.financial == Financial.BLOCKED
            else Financial.UNVERIFIED,
            commercial_access_status=Commercial.ELIGIBLE,
            last_authoritative_read_at=proof.read_started_at,
            projection_valid_until=proof.read_started_at,
        )
        db.add(sub)
        db.flush()
        row.state = IntentState.LINKED
        row.state_updated_at = proof.read_finished_at
    elif (
        op.operation_kind == Kind.AGREEMENT
        and row.state == IntentState.AWAITING_EXTERNAL_RESULT
        and proof.agreement_close_date is None
        and any(
            item.operation_kind == Kind.SUBSCRIPTION and item.operation_state in {State.PENDING, State.PROVEN_NOT_SENT}
            for item in operations
        )
    ):
        # The original agreement is known. Only explicit advance can send the subscription.
        row.state = IntentState.PREPARING
        row.state_updated_at = proof.read_finished_at
    if sub is not None or proof.agreement_close_date is not None:
        document = asdict(observation) if observation else {"agreement_id": str(provider_id)}
        if proof.subscription is not None and proof.subscription.one_time_settlement is not None:
            document["one_time_settlement"] = asdict(proof.subscription.one_time_settlement)
        document["original_proof"] = {
            "request_digest": proof.request_digest,
            "read_started_at": proof.read_started_at.isoformat(),
            "read_finished_at": proof.read_finished_at.isoformat(),
            "agreement_close_date": proof.agreement_close_date,
            "subscription": proof.subscription.document() if proof.subscription else None,
        }
        scope = None
        if sub is None:
            scope = access_scope(db, row.user_id, row.product_id)
            if scope is None:
                scope = BillingProductAccessScope(user_id=row.user_id, product_id=row.product_id)
                db.add(scope)
                db.flush()
        evidence = BillingStateObservation(
            observation_kind=BillingStateObservationKind.AUTHORITATIVE_SUBSCRIPTION_READ
            if sub
            else BillingStateObservationKind.TARGET_PRODUCT_DISCOVERY,
            external_billing_account_id=row.external_billing_account_id,
            user_id=row.user_id,
            product_id=row.product_id,
            subscription_id=sub.subscription_id if sub else None,
            access_scope_id=scope.access_scope_id if scope else None,
            purchase_intent_id=row.purchase_intent_id if scope else None,
            observed_at=proof.read_finished_at,
            evidence_schema_version="prepared-subscription:v1" if sub else "prepared-agreement:v1",
            evidence_document=document,
            completeness_classification="preparation_only",
            result_classification="source_negative"
            if proof.agreement_close_date or (proof.subscription and proof.subscription.financial == Financial.BLOCKED)
            else "not_paid_verified",
        )
        db.add(evidence)
        db.flush()
        if sub is not None:
            sub.latest_observation_id = evidence.observation_id
            enroll_subscription(db, sub)
    return sub
