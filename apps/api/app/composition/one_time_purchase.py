"""Agreement-first Widget checkout and recoverable one-time provisioning."""

from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Any

from app.composition.purchase_recovery import recover_one
from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.billing import work
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.work_contracts import WorkAttemptOutcome, WorkClaim
from app.domains.catalog.commercial_offer import SelectedOfferRefused
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import ONE_TIME_WORK_SCHEMA, FinancialOperation, Purchase, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget
from app.infrastructure.queries import purchases as purchase_queries
from app.infrastructure.queries.billing_reconciliation import database_now
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.current_offer import current_billing_date, read_current_offer
from app.integrations.lbx.errors import LbxCreateNotSent, LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import (
    Agreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_agreement,
)
from app.integrations.lbx.one_time import NewAssignment, OneTimeLedger, provider_payment_day
from app.models import (
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
)
from app.models import PurchaseIntent, PurchaseIntentState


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
    user = await client.get_user(user_id=int(customer.provider_id), budget=budget)
    if user.outer_id != customer.outer_key:
        raise LbxScopeMismatch()
    agreement = await client.get_agreement(agreement_id=int(op.bound_id), budget=budget)
    prove_agreement(agreement, user_id=user.user_id, seller_id=purchase.accepted.seller_id, number=op.key)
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
    client: LbxServerClient, configuration: Settings, purchase: Purchase, budget: PreflightBudget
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
    except SelectedOfferRefused:
        raise PurchaseRefused("purchase_offer_unavailable", 409) from None
    if offer.fingerprint != purchase.accepted.offer.fingerprint:
        raise PurchaseRefused("purchase_terms_changed_after_preparation", 409)


async def verify_widget_purchase(
    client: LbxServerClient,
    configuration: Settings,
    purchase: Purchase,
    customer: CustomerOpen,
    budget: PreflightBudget,
) -> None:
    amount = purchase.accepted.offer.one_time_amount
    if amount is None or not purchase.one_time_payment_ready:
        raise PurchaseRefused("purchase_not_prepared", 409)
    await verify_live_price(client, configuration, purchase, budget)
    agreement, since = await dedicated_agreement(client, purchase, customer, budget)
    rows = await client.discover_subscriptions(
        user_id=agreement.user_id, agreement_id=agreement.agreement_id, budget=budget
    )
    ledger = await read_ledger(client, agreement, since, current_billing_date(), budget)
    if rows or not ledger.awaiting_widget(agreement, amount):
        raise PurchaseRefused("purchase_pending", 409)


def _target(factory: SessionFactory, claim: WorkClaim) -> tuple[Purchase, bool]:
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
        return purchase, "assignment" in job.payload_document


def _finish(factory: SessionFactory, claim: WorkClaim, *, done: bool) -> WorkAttemptOutcome:
    with factory() as db:
        job = work.verify_claim(db, claim)
        interval = 30 if job.attempt_count <= 20 else 300
        due = None if done else database_now(db) + timedelta(seconds=interval)
        work.finish(db, job, claim, due=due)
        db.commit()
    return WorkAttemptOutcome.COMPLETED if done else WorkAttemptOutcome.RETRY


def _claim_assignment(
    factory: SessionFactory,
    claim: WorkClaim,
    purchase: Purchase,
    expected: FinancialOperation,
    instance: int,
    today: date,
) -> bool:
    with factory() as db:
        row = service._locked(db, purchase)
        service._verify_original_consent(db, row, purchase.accepted)
        operation = next(
            op
            for op in purchase_queries.operations(db, purchase.id, lock=True)
            if op.create_operation_id == expected.id
        )
        job = work.verify_claim(db, claim)
        if (
            "assignment" in job.payload_document
            or row.state == PurchaseIntentState.MANUAL_REVIEW
            or operation.send_fence != expected.fence
            or operation.bound_external_object_id is not None
            or operation.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN}
        ):
            return False
        job.payload_document = {"assignment": {"instance_id": instance, "started_on": today.isoformat()}}
        db.commit()
        return True


def _record_assignment_not_sent(factory: SessionFactory, claim: WorkClaim) -> None:
    with factory() as db:
        job = work.verify_claim(db, claim)
        # Only this leased attempt can prove that its reserved POST never left Portal.
        job.payload_document = {}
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
    if point.agreement_id != agreement.agreement_id or point.outer_id not in {None, key}:
        raise LbxScopeMismatch()
    return point


async def provision_one_time_purchase(
    sources: SourceResources,
    configuration: Settings,
    *,
    factory: SessionFactory,
    claim: WorkClaim,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> WorkAttemptOutcome:
    purchase, attempted_assignment = await delegate(_target, factory, claim)
    op = next(op for op in purchase.operations if op.id == claim.id)
    amount = purchase.accepted.offer.one_time_amount
    if amount is None:
        raise PurchaseRefused("purchase_history_unproven", 409)
    if not purchase.held or op.state in {State.BOUND, State.MANUAL_REVIEW}:
        return await delegate(_finish, factory, claim, done=True)
    client = sources.require_lbx()
    customer = await delegate(service.customer_for_purchase, factory, configuration, purchase)
    agreement, since = await dedicated_agreement(client, purchase, customer, budget)
    today = current_billing_date()
    ledger = await read_ledger(client, agreement, since, today, budget)
    selected = purchase.accepted.selection

    if op.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        if not ledger.funded(agreement, amount, since, today):
            return await delegate(_finish, factory, claim, done=False)
        if await _find_subscription(client, agreement, op.key, budget) is not None:
            raise LbxScopeMismatch()
        await verify_live_price(client, configuration, purchase, budget)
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
        op = await delegate(
            financial.claim_financial,
            factory,
            purchase,
            op,
            command.request_document(),
            configuration=configuration,
            one_time_claim=claim,
        )
        if op.may_send:
            try:
                provider_id = await client.create_subscription(command, budget=budget)
            except LbxCreateNotSent:
                await delegate(financial.proven_not_sent, factory, purchase, op)
                return await delegate(_finish, factory, claim, done=False)
            await delegate(financial.record_receipt, factory, purchase, op, provider_id)
        return await delegate(_finish, factory, claim, done=False)

    point = await _find_subscription(client, agreement, op.key, budget)
    if point is None:
        return await delegate(_finish, factory, claim, done=False)
    if op.candidate_id is not None and point.subscription_id != int(op.candidate_id):
        raise LbxScopeMismatch()
    if point.tariff_id != selected.tariff_id or point.period_id != selected.period_id:
        raise LbxScopeMismatch()
    if point.services:
        bound = await recover_one(
            sources, configuration, purchase, op, customer, factory, budget=budget, delegate=delegate
        )
        return await delegate(_finish, factory, claim, done=bound)
    if attempted_assignment or not ledger.funded(agreement, amount, since, today):
        return await delegate(_finish, factory, claim, done=False)
    if (
        point.state != 2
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
    instances = await client.subscription_instances(point.subscription_id, budget=budget)
    if len(instances) != 1 or instances[0].state != 2:
        raise LbxResponseInvalid()
    instance = instances[0].subscription_instance_id
    if point.subscription_instance_id not in {None, instance}:
        raise LbxScopeMismatch()
    if await client.one_time_assignments(agreement.agreement_id, budget=budget):
        raise LbxScopeMismatch()
    await verify_live_price(client, configuration, purchase, budget)
    await client.prepare_customer_create(budget=budget)
    if await delegate(_claim_assignment, factory, claim, purchase, op, instance, today):
        try:
            await client.create_one_time_assignment(
                instance,
                NewAssignment(
                    tariff_id=selected.tariff_id, tariff_service_id=selected.tariff_service_id, service_start_date=today
                ),
                budget=budget,
            )
        except LbxCreateNotSent:
            await delegate(_record_assignment_not_sent, factory, claim)
    return await delegate(_finish, factory, claim, done=False)
