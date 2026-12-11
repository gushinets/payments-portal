"""Apply a local, quiesced resolution over two exactly owned financial operations."""

from datetime import datetime
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.domains.billing import paid_access
from app.domains.billing.operator_cases import digest
from app.domains.billing.purchase_resolution_audit import object_reference, purchase_audit, require_available_object
from app.domains.billing.purchase_resolution_contracts import (
    AUDIT_REASON,
    AUDIT_SCHEMA,
    OBJECT_SCHEMA,
    OBJECT_SCOPE,
    ConfirmationMeaning,
    NotSent,
    PriorFinancialReview,
    PurchaseResolutionAudit,
    PurchaseResolutionRequest,
    PurchaseResolutionResult,
    ResolutionOperation,
    RetiredObject,
    TerminalAgreement,
    TerminalSubscription,
)
from app.domains.billing.purchase_resolution_state import (
    ResolutionState,
    check_maintenance_drain,
    require_local_maintenance,
    resolution_state,
    scoped_purchase,
)
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.contracts import (
    ACCEPTED_TERMS_CHANGED_AFTER_PREPARATION,
    PreparationIncident,
    Purchase,
    PurchaseRefused,
)
from app.domains.purchases.financial_points import frozen_financial_request
from app.infrastructure.queries import purchases
from app.infrastructure.queries.billing_customers import BillingRowLockBusy
from app.integrations.lbx.calendar import agreement_close_date_matches
from app.integrations.lbx.errors import LbxError
from app.integrations.lbx.financial import (
    Agreement,
    NewAgreement,
    NewSubscription,
    Subscription,
    prove_agreement,
    prove_effective_terms,
)
from app.models import (
    BillingStateObservation,
    BillingStateObservationKind,
    BillingWorkState as WorkState,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation as Operation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ManualReviewCase,
    PurchaseIntentState as Intent,
)


def _reviewed_operation(case: ManualReviewCase, op: Operation) -> PriorFinancialReview | None:
    if (
        case.scope_kind != "create_operation"
        or case.scope_reference != str(op.create_operation_id)
        or case.reason_code
        not in {
            f"external_create_outcome_unknown:{op.operation_kind.value}",
            "financial_binding_conflict",
            ACCEPTED_TERMS_CHANGED_AFTER_PREPARATION,
        }
        or case.evidence_schema_version != "financial-review:v1"
    ):
        return None
    try:
        prior = PriorFinancialReview.model_validate(case.evidence_document)
    except ValidationError:
        return None
    return (
        prior
        if (prior.purchase_intent_id, prior.create_operation_id) == (op.purchase_intent_id, op.create_operation_id)
        else None
    )


def _prior_not_sent(target: ResolutionState, op: Operation) -> State | None:
    priors = set()
    for case in target.reviews:
        review = _reviewed_operation(case, op)
        if not review:
            continue
        prior, fence = review.operation_state_at_conflict, review.send_fence_at_conflict
        if prior == State.PENDING and op.send_fence is not None and fence != op.send_fence:
            priors.add(State.PENDING)
        elif prior == State.PROVEN_NOT_SENT and fence is not None and fence != op.send_fence:
            priors.add(State.PROVEN_NOT_SENT)
        else:
            return None
    return next(iter(priors)) if len(priors) == 1 else None


def _require_not_sent(target: ResolutionState, op: Operation, snapshot: ResolutionOperation) -> None:
    state = _prior_not_sent(target, op) if op.operation_state == State.MANUAL_REVIEW else op.operation_state
    if snapshot.bound_id or snapshot.receipt_id or snapshot.point_history or target.subscription:
        raise PurchaseRefused("purchase_resolution_not_sent_unproven", 409)
    if state == State.PENDING and (
        op.unknown_since is None
        and op.recovery_hint_document is None
        and snapshot.work_attempt_count in {None, 0}
        and snapshot.work_active_deadline_at is None
    ):
        return
    if state == State.PROVEN_NOT_SENT and (
        op.send_fence is not None
        and op.unknown_since is not None
        and snapshot.last_failure_code == "lbx_create_not_sent"
    ):
        return
    raise PurchaseRefused("purchase_resolution_not_sent_unproven", 409)


def _require_incident(db: Session, target: ResolutionState, request: PurchaseResolutionRequest) -> None:
    intent = target.row.state
    if target.hold is None or (target.hold.purchase_intent_id, target.hold.external_billing_account_id) != (
        target.row.purchase_intent_id,
        target.row.external_billing_account_id,
    ):
        raise PurchaseRefused("purchase_scope_released", 409)
    if any(not any(_reviewed_operation(case, op) for op in target.operations) for case in target.reviews):
        raise PurchaseRefused("purchase_resolution_unrelated_review", 409)
    if (
        intent == Intent.LINKED
        and isinstance(request.evidence.subscription, TerminalSubscription)
        and target.subscription
    ):
        return
    if intent not in {Intent.AWAITING_EXTERNAL_RESULT, Intent.MANUAL_REVIEW, Intent.PREPARING} or (
        intent == Intent.MANUAL_REVIEW and not target.reviews
    ):
        raise PurchaseRefused("purchase_resolution_ineligible", 409)
    if any(
        operation.state != State.BOUND
        and (operation.unknown_since is not None or operation.last_failure_code in PreparationIncident)
        for operation in target.snapshot.operations
    ):
        return
    agreement, subscription = target.operations
    if (
        isinstance(request.evidence.agreement, TerminalAgreement)
        and isinstance(request.evidence.subscription, NotSent)
        and agreement.operation_state == State.BOUND
        and agreement.bound_external_object_id is not None
    ):
        if purchases.closed_original_agreement(db, target.row.purchase_intent_id, agreement.bound_external_object_id):
            return
        if (
            intent == Intent.MANUAL_REVIEW
            and subscription.operation_state == State.MANUAL_REVIEW
            and any(
                case.reason_code == ACCEPTED_TERMS_CHANGED_AFTER_PREPARATION and _reviewed_operation(case, subscription)
                for case in target.reviews
            )
        ):
            return  # The recorded interruption qualifies; both operations still require independent proof.
    raise PurchaseRefused("purchase_resolution_ineligible", 409)


def _verify_terminal_terms(
    purchase: Purchase,
    op: Operation,
    proof: TerminalAgreement | TerminalSubscription,
    agreement_id: str,
) -> None:
    frozen = frozen_financial_request(op, purchase)
    if isinstance(proof, TerminalAgreement):
        expected = NewAgreement(
            user_id=int(proof.provider_customer_id),
            organization_id=purchase.accepted.seller_id,
            agreement_number=op.request_correlation_key,
            create_date=proof.create_date,
        )
        point = Agreement(
            agreement_id=int(proof.provider_object_id),
            user_id=int(proof.provider_customer_id),
            organization_id=proof.seller_id,
            agreement_number=proof.agreement_number,
            is_offer=proof.is_offer,
        )
        prove_agreement(
            point,
            user_id=expected.user_id,
            seller_id=expected.organization_id,
            number=expected.agreement_number,
        )
        if frozen == expected.request_document() and agreement_close_date_matches(
            proof.create_date, proof.close_date, proof.point_read_at
        ):
            return
    else:
        selection = purchase.accepted.selection
        expected_subscription = NewSubscription(
            agreement_id=int(agreement_id),
            tariff_id=selection.tariff_id,
            period_id=selection.period_id,
            tariff_service_id=selection.tariff_service_id,
            quantity=selection.quantity,
            outer_id=op.request_correlation_key,
        )
        point_subscription = Subscription(
            subscription_id=int(proof.provider_object_id),
            agreement_id=int(proof.agreement_id),
            tariff_id=proof.tariff_id,
            period_id=proof.period_id,
            period_type=proof.period_type,
            period_length=proof.period_length,
            is_demo=proof.is_demo,
            is_offer_agrm=proof.is_offer_agrm,
            currency_symbol=proof.currency_symbol,
            total_price=proof.total_price,
            services=[proof.service.model_dump()],
        )
        prove_effective_terms(
            point_subscription,
            agreement_id=int(agreement_id),
            selection=selection,
            offer=purchase.accepted.offer,
        )
        if frozen == expected_subscription.request_document():
            return
    raise PurchaseRefused("purchase_resolution_proof_unproven", 409)


def _validate_proofs(
    db: Session,
    target: ResolutionState,
    request: PurchaseResolutionRequest,
    now: datetime,
) -> tuple[TerminalAgreement | TerminalSubscription, ...]:
    purchase = service._snapshot(db, target.row)
    service._verify_original_consent(db, target.row, purchase.accepted)
    evidence = request.evidence
    if not as_utc(target.row.state_updated_at) <= evidence.drained_at < now:
        raise PurchaseRefused("purchase_resolution_evidence_time_invalid", 409)
    terminal = []
    for op, snapshot, proof in zip(
        target.operations,
        target.snapshot.operations,
        (evidence.agreement, evidence.subscription),
        strict=True,
    ):
        if proof.operation_id != op.create_operation_id:
            raise PurchaseRefused("purchase_resolution_scope_mismatch", 409)
        if isinstance(proof, NotSent):
            _require_not_sent(target, op, snapshot)
            if op.unknown_since is not None:
                frozen_financial_request(op, purchase)
            continue
        customer, customer_op = target.customer, target.customer_op
        if (
            customer.binding_state != Binding.BOUND
            or proof.provider_customer_id != customer.provider_customer_id
            or customer_op is None
            or customer_op.operation_state != State.BOUND
            or customer_op.bound_external_object_id != customer.provider_customer_id
            or customer_op.request_correlation_key != customer.billing_customer_key
        ):
            raise PurchaseRefused("purchase_resolution_scope_mismatch", 409)
        if (
            not (
                evidence.drained_at < proof.point_read_at <= now
                and evidence.drained_at < proof.confirmation.confirmed_at <= now
            )
            or op.unknown_since is None
            or as_utc(op.unknown_since) > evidence.drained_at
        ):
            raise PurchaseRefused("purchase_resolution_evidence_time_invalid", 409)
        meaning = ConfirmationMeaning.AGREEMENT if proof.kind == Kind.AGREEMENT else ConfirmationMeaning.SUBSCRIPTION
        if proof.confirmation.meaning != meaning:
            raise PurchaseRefused("purchase_resolution_proof_unproven", 409)
        latest = snapshot.point_history.latest if snapshot.point_history else None
        linked = target.snapshot.subscription
        retained_id = (
            (linked.provider_id if proof.kind == Kind.SUBSCRIPTION else linked.agreement_id) if linked else None
        )
        if (
            any(
                proof.provider_object_id != known
                for known in (snapshot.bound_id, snapshot.receipt_id, retained_id)
                if known
            )
            or snapshot.point_history is not None
            and snapshot.point_history.conflict is not None
            or latest is not None
            and latest.provider_object_id != proof.provider_object_id
            or (snapshot.bound_id is None and snapshot.receipt_id is None or proof.discovered_ids is not None)
            and proof.discovered_ids != (proof.provider_object_id,)
        ):
            raise PurchaseRefused("purchase_resolution_identity_conflict", 409)
        canonical = linked.latest_live_point if linked and proof.kind == Kind.SUBSCRIPTION else None
        if any(
            point and point.fact.is_live and point.point_read_at >= proof.confirmation.confirmed_at
            for point in (latest, canonical)
        ):
            raise PurchaseRefused("purchase_resolution_terminal_confirmation_stale", 409)
        try:
            _verify_terminal_terms(purchase, op, proof, evidence.agreement.provider_object_id)
        except LbxError:
            raise PurchaseRefused("purchase_resolution_proof_unproven", 409) from None
        terminal.append(proof)
    return tuple(terminal)


def _save_audit(
    db: Session,
    target: ResolutionState,
    terminal: tuple[TerminalAgreement | TerminalSubscription, ...],
    principal: str,
    now: datetime,
) -> ManualReviewCase:
    scope = target.snapshot.scope
    audit = ManualReviewCase(
        review_case_id=uuid4(),
        reason_code=AUDIT_REASON,
        scope_kind="purchase_intent",
        scope_reference=str(scope.purchase_id),
        evidence_schema_version=AUDIT_SCHEMA,
        evidence_document=scope.model_dump(mode="json"),
        case_state="resolved",
        resolved_at=now,
        resolved_by_principal=principal,
        resolution_schema_version=AUDIT_SCHEMA,
    )
    db.add(audit)
    for proof in terminal:
        marker = RetiredObject(
            scope=scope, audit_id=audit.review_case_id, kind=proof.kind, provider_object_id=proof.provider_object_id
        )
        db.add(
            ManualReviewCase(
                reason_code=AUDIT_REASON,
                scope_kind=OBJECT_SCOPE,
                scope_reference=object_reference(scope.account_id, proof.kind, proof.provider_object_id),
                evidence_schema_version=OBJECT_SCHEMA,
                evidence_document=marker.model_dump(mode="json"),
                case_state="resolved",
                resolved_at=now,
                resolved_by_principal=principal,
            )
        )
    db.flush()
    return audit


def _apply(
    db: Session,
    target: ResolutionState,
    request: PurchaseResolutionRequest,
    principal: str,
    request_digest: str,
    now: datetime,
    terminal: tuple[TerminalAgreement | TerminalSubscription, ...],
) -> PurchaseResolutionResult:
    row, sub, scope = target.row, target.subscription, target.snapshot.scope
    audit = _save_audit(db, target, terminal, principal, now)
    row.state = Intent.RESOLVED_EXTERNAL_TERMINAL if terminal else Intent.RESOLVED_NO_EXTERNAL_EFFECT
    row.state_updated_at = row.resolved_at = now
    db.delete(target.hold)
    fences = (uuid4(), uuid4())
    for op, fence in zip(target.operations, fences, strict=True):
        op.send_fence = fence
    for item in target.own_work:
        item.enqueue_generation += 1
        item.work_state = WorkState.COMPLETED
        item.lease_owner = item.lease_expires_at = None
    for case in target.reviews:
        case.case_state, case.resolved_at, case.resolved_by_principal = "resolved", now, principal
        case.resolution_schema_version = AUDIT_SCHEMA
        case.resolution_document = {"review_case_id": str(audit.review_case_id)}
    retired = None
    cause = None
    if sub is not None:
        sub.reconciliation_fencing_token += 1
        sub.reconciliation_lease_owner = sub.reconciliation_lease_expires_at = None
        if target.access and paid_access.retire_primary(target.access, sub.subscription_id, now):
            retired = sub.subscription_id
            cause = BillingStateObservation(
                observation_kind=BillingStateObservationKind.DETERMINISTIC_ACCESS_BOUNDARY,
                external_billing_account_id=scope.account_id,
                user_id=scope.user_id,
                product_id=scope.product_id,
                access_scope_id=target.access.access_scope_id,
                subscription_id=sub.subscription_id,
                basis_observation_id=target.access.access_basis_observation_id,
                observed_at=now,
                effective_at=now,
                evidence_schema_version=AUDIT_SCHEMA,
                evidence_document={"review_case_id": str(audit.review_case_id)},
                completeness_classification="complete",
                result_classification=AUDIT_REASON,
            )
            db.add(cause)
            target.access.effective_access_document = None
            target.access.effective_access_until = None
    db.flush()
    result = PurchaseResolutionResult(
        scope=scope,
        review_case_id=audit.review_case_id,
        state=row.state,
        resolved_at=now,
        retired_primary_subscription_id=retired,
        access_revision=paid_access.reduce_paid_access(db, row.user_id, cause=cause),
    )
    audit.resolution_document = PurchaseResolutionAudit(
        request_digest=request_digest,
        request=request,
        before=target.snapshot,
        result=result,
        operation_fences=fences,
        subscription_fence=sub.reconciliation_fencing_token if sub else None,
        invalidated_work_ids=tuple(item.work_item_id for item in target.own_work),
    ).model_dump(mode="json")
    return result


def resolve_purchase(
    factory: SessionFactory,
    configuration: Settings,
    request: PurchaseResolutionRequest,
    principal: str,
) -> PurchaseResolutionResult:
    try:
        with factory() as db:
            require_local_maintenance(db, configuration)
            row = scoped_purchase(db, configuration, request.user_id, request.purchase_id, lock=True)
            scope = request.evidence.scope
            if (scope.account_id, scope.customer_id, scope.user_id, scope.product_id, scope.purchase_id) != (
                row.external_billing_account_id,
                row.customer_id,
                row.user_id,
                row.product_id,
                row.purchase_intent_id,
            ):
                raise PurchaseRefused("purchase_resolution_scope_mismatch", 409)
            request_digest = digest((principal, request.model_dump(mode="json")))
            saved = purchase_audit(db, row.purchase_intent_id)
            if saved:
                if saved.request_digest != request_digest or saved.result.state != row.state:
                    raise PurchaseRefused("purchase_resolution_replay_mismatch", 409)
                return saved.result
            target = resolution_state(db, configuration, row, lock=True)
            if digest(target.snapshot.model_dump(mode="json")) != request.expected_digest:
                raise PurchaseRefused("purchase_resolution_stale", 409)
            now = check_maintenance_drain(db, target)
            _require_incident(db, target, request)
            terminal = _validate_proofs(db, target, request, now)
            for proof in sorted(terminal, key=lambda item: (item.kind, item.provider_object_id)):
                require_available_object(db, scope.account_id, proof.kind, proof.provider_object_id)
                op = target.operations[0 if proof.kind == Kind.AGREEMENT else 1]
                if purchases.financial_object_bound_elsewhere(db, op, proof.provider_object_id):
                    raise PurchaseRefused("purchase_resolution_identity_conflict", 409)
            result = _apply(db, target, request, principal, request_digest, now, terminal)
            db.commit()
            return result
    except BillingRowLockBusy:
        raise PurchaseRefused("purchase_resolution_busy", 409) from None
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise PurchaseRefused("purchase_resolution_busy", 409) from None
        raise
