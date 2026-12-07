"""Agreement-first Widget checkout and recoverable one-time provisioning."""

from asyncio import CancelledError
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.composition.purchase_recovery import claim_before_financial_send, original_command, recover_one
from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.billing import work
from app.domains.billing.background_recovery import pause_recovery_work
from app.domains.billing.contracts import BillingRefused, CustomerOpen
from app.domains.billing.customer_reviews import customer_admission_reviews
from app.domains.billing.customers import lock_customer
from app.domains.billing.operator_cases import original_possible_send, unknown_outcome_reason
from app.domains.billing.paid_access import reduce_paid_access
from app.domains.billing.work_contracts import WorkAttemptOutcome, WorkClaim
from app.domains.catalog.commercial_offer import OfferRefusalKind, SelectedOfferRefused
from app.domains.catalog.product_link import ProductLinkRequest
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import ONE_TIME_WORK_SCHEMA, FinancialOperation, Purchase, PurchaseRefused
from app.domains.purchases.preparation import (
    one_time_deadline_review,
    remember_subscription_candidate,
    require_one_time_claim,
    saved_financial_request,
)
from app.infrastructure.preflight import PreflightBudget
from app.infrastructure.queries import purchases as purchase_queries
from app.infrastructure.queries.billing_customers import customer_operation, open_customer_reviews
from app.infrastructure.queries.billing_reconciliation import database_now
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.current_offer import current_billing_date, read_current_offer
from app.integrations.lbx.errors import (
    LbxCreateCancelledNotSent,
    LbxCreateNotSent,
    LbxResponseInvalid,
    LbxScopeMismatch,
)
from app.integrations.lbx.financial import (
    Agreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_agreement,
)
from app.integrations.lbx.one_time import NewAssignment, OneTimeLedger, provider_payment_day
from app.models import (
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
)
from app.models import PurchaseIntent, PurchaseIntentState as IntentState


TERMS_CHANGED = "purchase_terms_changed_after_preparation"


@dataclass(frozen=True)
class _ProvisioningTarget:
    purchase: Purchase
    operation: FinancialOperation
    assignment_attempted: bool
    can_recover: bool
    deadline_review: bool


async def verify_purchase_customer(client: LbxServerClient, customer: CustomerOpen, budget: PreflightBudget) -> None:
    user = await client.get_user(user_id=int(customer.provider_id), budget=budget)
    if user.user_id != int(customer.provider_id):
        raise LbxScopeMismatch()
    if user.outer_id is None:
        raise LbxResponseInvalid()
    if user.outer_id != customer.outer_key:
        raise LbxScopeMismatch()


async def dedicated_agreement(
    client: LbxServerClient, purchase: Purchase, customer: CustomerOpen, budget: PreflightBudget
) -> tuple[Agreement, date]:
    op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if (
        purchase.customer_id != customer.customer_id
        or op.state != State.BOUND
        or op.bound_id is None
        or op.agreement_closed
        or op.agreement_create_date is None
    ):
        raise PurchaseRefused("purchase_not_prepared", 409)
    agreement = await client.get_agreement(agreement_id=int(op.bound_id), budget=budget)
    if agreement.agreement_id != int(op.bound_id):
        raise LbxScopeMismatch()
    prove_agreement(agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=op.key)
    if agreement.create_date != op.agreement_create_date.isoformat() or agreement_is_closed(agreement):
        raise PurchaseRefused("purchase_not_prepared", 409)
    return agreement, op.agreement_create_date


async def read_ledger(
    client: LbxServerClient, agreement: Agreement, since: date, today: date, budget: PreflightBudget
) -> OneTimeLedger:
    return await client.one_time_ledger(
        agreement_id=agreement.agreement_id,
        user_id=agreement.user_id,
        since=since,
        through=today + timedelta(days=1),
        budget=budget,
    )


async def verify_live_price(
    client: LbxServerClient,
    configuration: Settings,
    purchase: Purchase,
    budget: PreflightBudget,
    *,
    funded: bool = False,
) -> None:
    if (
        purchase.accepted.provider_origin != configuration.lbx_provider_origin
        or purchase.account_id != configuration.lbx_external_billing_account_id
    ):
        raise PurchaseRefused("billing_connection_conflict", 409)
    try:
        offer = await read_current_offer(
            client, selection=purchase.accepted.selection, configuration=configuration, budget=budget
        )
    except SelectedOfferRefused as error:
        if funded and error.kind == OfferRefusalKind.NOT_SELLABLE:
            raise PurchaseRefused(TERMS_CHANGED, 409) from None
        raise PurchaseRefused("purchase_offer_unavailable", 409) from None
    if offer.fingerprint != purchase.accepted.offer.fingerprint:
        raise PurchaseRefused(TERMS_CHANGED, 409)


def _target(factory: SessionFactory, claim: WorkClaim) -> _ProvisioningTarget:
    with factory() as db:
        job = work.verify_claim(db, claim)
        if job.payload_schema_version != ONE_TIME_WORK_SCHEMA:
            raise PurchaseRefused("purchase_history_unproven", 409)
        op = db.get(ExternalCreateOperation, claim.id)
        if op is None or op.operation_kind != Kind.SUBSCRIPTION or op.purchase_intent_id is None:
            raise PurchaseRefused("purchase_history_unproven", 409)
        row = db.get(PurchaseIntent, op.purchase_intent_id)
        if row is None:
            raise PurchaseRefused("purchase_not_found", 404)
        purchase = service._snapshot(db, row)
        service._verify_original_consent(db, row, purchase.accepted)
        if purchase.accepted.offer.one_time_amount is None:
            raise PurchaseRefused("purchase_history_unproven", 409)
        operation = next(item for item in purchase.operations if item.id == claim.id)
        can_recover = row.state != IntentState.MANUAL_REVIEW and operation.state != State.MANUAL_REVIEW
        deadline_review = (
            row.state == IntentState.MANUAL_REVIEW
            and operation.state == State.MANUAL_REVIEW
            and one_time_deadline_review(db, operation.id, tuple(item.id for item in purchase.operations)) is not None
        )
        return _ProvisioningTarget(
            purchase, operation, "assignment" in job.payload_document, can_recover, deadline_review
        )


def _finish(factory: SessionFactory, claim: WorkClaim, *, done: bool) -> WorkAttemptOutcome:
    with factory() as db:
        job = work.verify_claim(db, claim)
        interval = 30 if job.attempt_count <= 20 else 300
        due = None if done else database_now(db) + timedelta(seconds=interval)
        work.finish(db, job, claim, due=due)
        db.commit()
    return WorkAttemptOutcome.COMPLETED if done else WorkAttemptOutcome.RETRY


def _pause(factory: SessionFactory, claim: WorkClaim) -> WorkAttemptOutcome:
    with factory() as db:
        job = work.verify_claim(db, claim)
        pause_recovery_work(job)
        db.commit()
    return WorkAttemptOutcome.PARKED


def _park_purchase(
    factory: SessionFactory, purchase: Purchase, expected: FinancialOperation, claim: WorkClaim, *, conflict: bool
) -> WorkAttemptOutcome:
    with factory() as db:
        row = service._locked(db, purchase)
        op = next(
            op
            for op in purchase_queries.operations(db, purchase.id, lock=True)
            if op.create_operation_id == expected.id
        )
        reason = "financial_binding_conflict" if conflict else "accepted_terms_changed_after_preparation"
        # Deadline escalation may rotate the fence while this same source read
        # is in progress. Its recorded previous fence identifies the original send.
        current = op.bound_external_object_id is None and (
            op.send_fence == expected.fence
            or (
                expected.fence is not None
                and op.operation_state == State.MANUAL_REVIEW
                and any(
                    case.reason_code == unknown_outcome_reason(op.operation_kind)
                    and original_possible_send(case, [], purchase)
                    and case.evidence_document.get("send_fence_at_conflict") == str(expected.fence)
                    for case in open_customer_reviews(db, op.create_operation_id)
                )
            )
        )
        if current:
            financial._review(db, row, op, reason)
            reduce_paid_access(db, row.user_id)
        job = require_one_time_claim(db, row, purchase, expected, claim)
        work.finish(db, job, claim, due=None if current else database_now(db), error=reason if current else None)
        db.commit()
    return WorkAttemptOutcome.PARKED if current else WorkAttemptOutcome.RETRY


def _claim_assignment(
    factory: SessionFactory,
    claim: WorkClaim,
    purchase: Purchase,
    expected: FinancialOperation,
    customer: CustomerOpen,
    subscription_id: int,
    instance: int,
    today: date,
) -> bool:
    with factory() as db:
        row = service._locked(db, purchase)
        service._verify_original_consent(db, row, purchase.accepted)
        operations = purchase_queries.operations(db, purchase.id, lock=True)
        operation = next(op for op in operations if op.create_operation_id == expected.id)
        owner = lock_customer(db, row.customer_id)
        owner_op = customer_operation(db, owner.customer_id)
        if (
            owner.binding_state != Binding.BOUND
            or owner.provider_customer_id != customer.provider_id
            or owner_op is None
            or owner_op.create_operation_id != customer.operation_id
            or owner_op.send_fence != customer.fence
            or owner_op.operation_state != State.BOUND
        ):
            raise PurchaseRefused("billing_identity_unproven", 409)
        customer_admission_reviews(db, owner, owner_op)
        job = work.verify_claim(db, claim)
        if (
            "assignment" in job.payload_document
            or operation.send_fence != expected.fence
            or operation.bound_external_object_id is not None
        ):
            return False
        assignment = {"instance_id": instance, "started_on": today.isoformat()}
        if row.state == IntentState.MANUAL_REVIEW and operation.operation_state == State.MANUAL_REVIEW:
            case = one_time_deadline_review(
                db, operation.create_operation_id, tuple(op.create_operation_id for op in operations)
            )
            if case is None:
                return False
            assignment["deadline_review_case_id"] = str(case)
        elif row.state == IntentState.MANUAL_REVIEW or operation.operation_state not in {
            State.POSSIBLE_SEND,
            State.UNKNOWN,
        }:
            return False
        if saved_financial_request(operation, purchase) != original_command(purchase, expected, customer):
            raise PurchaseRefused("purchase_history_unproven", 409)
        # After the general discovery deadline the worker can only continue
        # recovery of this already identified original subscription.
        remember_subscription_candidate(db, operation.create_operation_id, subscription_id)
        job.payload_document = {"assignment": assignment}
        db.commit()
        return True


def _record_assignment_not_sent(
    factory: SessionFactory, claim: WorkClaim, *, cancelled_before_dispatch: bool = False
) -> None:
    with factory() as db:
        try:
            job = work.verify_claim(db, claim)
        except BillingRefused as error:
            if cancelled_before_dispatch and error.code == "billing_work_stale":
                return  # The next owner may only recover an uncertain reservation by reading LBX.
            raise
        # Only this leased attempt can prove that its reserved POST never left Portal.
        job.payload_document = {}
        if cancelled_before_dispatch:
            # Revoke this lease under the same row lock. A still-running reservation
            # either committed before this cleanup or now fails its ownership check.
            work.finish(db, job, claim, due=database_now(db))
        db.commit()


async def _find_subscription(
    client: LbxServerClient, agreement: Agreement, key: str, budget: PreflightBudget
) -> Subscription | None:
    rows = await client.discover_subscriptions(
        user_id=agreement.user_id, agreement_id=agreement.agreement_id, budget=budget
    )
    if len(rows) > 1 or any(row.outer_id != key for row in rows):
        raise LbxScopeMismatch()
    if not rows:
        return None
    point = await client.get_subscription(subscription_id=rows[0].subscription_id, budget=budget)
    if (
        point.subscription_id != rows[0].subscription_id
        or point.agreement_id != agreement.agreement_id
        or point.outer_id not in {None, key}
    ):
        raise LbxScopeMismatch()
    return point


def require_blank_subscription(point: Subscription, op: FinancialOperation, selected: ProductLinkRequest) -> None:
    if point.tariff_id != selected.tariff_id or point.period_id not in {None, selected.period_id}:
        raise LbxScopeMismatch()
    if (
        point.period_id is None
        or point.state != 2
        or point.current_blocking != 0
        or point.services != []
        or point.total_price != 0
        or point.is_demo is not False
        or point.is_offer_agrm is not False
        or point.subscription_start_date is None
        or op.one_time_start_date is None
        or provider_payment_day(point.subscription_start_date) != op.one_time_start_date
    ):
        raise LbxResponseInvalid()


async def provision_one_time_purchase(
    sources: SourceResources,
    configuration: Settings,
    *,
    factory: SessionFactory,
    claim: WorkClaim,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> WorkAttemptOutcome:
    target: _ProvisioningTarget = await delegate(_target, factory, claim)
    purchase, op = target.purchase, target.operation
    if not purchase.held or op.state == State.BOUND or not (target.can_recover or target.deadline_review):
        return await delegate(_finish, factory, claim, done=True)
    if target.deadline_review and op.candidate_id is None:
        return await delegate(_pause, factory, claim)
    try:
        return await _provision(
            sources, configuration, factory, claim, budget, delegate, purchase, op, target.assignment_attempted
        )
    except LbxScopeMismatch:
        return await delegate(_park_purchase, factory, purchase, op, claim, conflict=True)
    except PurchaseRefused as error:
        if error.code != TERMS_CHANGED:
            raise
        return await delegate(_park_purchase, factory, purchase, op, claim, conflict=False)


async def _provision(
    sources: SourceResources,
    configuration: Settings,
    factory: SessionFactory,
    claim: WorkClaim,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    purchase: Purchase,
    op: FinancialOperation,
    attempted_assignment: bool,
) -> WorkAttemptOutcome:
    amount = purchase.accepted.offer.one_time_amount
    if amount is None:
        raise PurchaseRefused("purchase_history_unproven", 409)
    client = sources.require_lbx()
    customer = await delegate(service.customer_for_purchase, factory, configuration, purchase)
    await verify_purchase_customer(client, customer, budget)
    agreement, since = await dedicated_agreement(client, purchase, customer, budget)
    today = current_billing_date()
    ledger = await read_ledger(client, agreement, since, today, budget)
    selected = purchase.accepted.selection

    if op.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        if not ledger.funded(agreement, amount, since, today):
            return await delegate(_finish, factory, claim, done=False)
        if await _find_subscription(client, agreement, op.key, budget) is not None:
            raise LbxScopeMismatch()
        await verify_live_price(client, configuration, purchase, budget, funded=True)
        command = NewSubscription(
            agreement_id=agreement.agreement_id,
            tariff_id=selected.tariff_id,
            period_id=selected.period_id,
            tariff_service_id=selected.tariff_service_id,
            quantity=selected.quantity,
            outer_id=op.key,
            blank_starts_on=op.one_time_start_date or today,
        )
        await client.prepare_customer_create(budget=budget)
        op = await claim_before_financial_send(
            delegate(
                financial.claim_financial,
                factory,
                purchase,
                op,
                command.request_document(),
                configuration=configuration,
                one_time_claim=claim,
            ),
            factory,
            purchase,
            delegate=delegate,
            one_time_claim=claim,
        )
        if op.may_send:
            try:
                provider_id = await client.create_subscription(command, budget=budget)
            except LbxCreateCancelledNotSent:
                await delegate(financial.proven_not_sent, factory, purchase, op, one_time_claim=claim)
                raise
            except LbxCreateNotSent:
                await delegate(financial.proven_not_sent, factory, purchase, op)
                return await delegate(_finish, factory, claim, done=False)
            await delegate(financial.record_receipt, factory, purchase, op, provider_id)
        return await delegate(_finish, factory, claim, done=False)

    point = await _find_subscription(client, agreement, op.key, budget)
    if point is None:
        # A resumed deadline case already has a candidate. Retry without changing the assignment reservation.
        return await delegate(_finish, factory, claim, done=False)
    if op.candidate_id is not None and point.subscription_id != int(op.candidate_id):
        raise LbxScopeMismatch()
    if point.tariff_id != selected.tariff_id or point.period_id not in {None, selected.period_id}:
        raise LbxScopeMismatch()
    if point.period_id is None:
        raise LbxResponseInvalid()
    if point.services:
        bound = await recover_one(
            sources, configuration, purchase, op, customer, factory, budget=budget, delegate=delegate
        )
        return await delegate(_finish, factory, claim, done=bound)
    if attempted_assignment or not ledger.funded(agreement, amount, since, today):
        if op.state == State.MANUAL_REVIEW:
            return await delegate(_pause, factory, claim)
        return await delegate(_finish, factory, claim, done=False)
    require_blank_subscription(point, op, selected)
    instances = await client.subscription_instances(point.subscription_id, budget=budget)
    if len(instances) != 1 or instances[0].state != 2:
        raise LbxResponseInvalid()
    instance = instances[0].subscription_instance_id
    if point.subscription_instance_id not in {None, instance}:
        raise LbxScopeMismatch()
    if await client.one_time_assignments(agreement.agreement_id, budget=budget):
        raise LbxScopeMismatch()
    await verify_live_price(client, configuration, purchase, budget, funded=True)
    await client.prepare_customer_create(budget=budget)
    try:
        reserved = await delegate(
            _claim_assignment, factory, claim, purchase, op, customer, point.subscription_id, instance, today
        )
    except CancelledError:
        await delegate(_record_assignment_not_sent, factory, claim, cancelled_before_dispatch=True)
        raise
    if reserved:
        try:
            await client.create_one_time_assignment(
                instance,
                NewAssignment(
                    tariff_id=selected.tariff_id, tariff_service_id=selected.tariff_service_id, service_start_date=today
                ),
                budget=budget,
            )
        except LbxCreateCancelledNotSent:
            await delegate(_record_assignment_not_sent, factory, claim, cancelled_before_dispatch=True)
            raise
        except LbxCreateNotSent:
            await delegate(_record_assignment_not_sent, factory, claim)
    return await delegate(_finish, factory, claim, done=False)
