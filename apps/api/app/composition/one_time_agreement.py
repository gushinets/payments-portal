"""Original agreement and ledger reads shared by one-time checkout and operator resolution."""

from datetime import date, timedelta

from starlette.concurrency import run_in_threadpool

from app.composition.purchase_recovery import original_command, read_purchase_customer
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.operator_contracts import ClosedCheckoutProof
from app.domains.billing.reconciliation import read_source_time
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import FinancialOperation, FinancialRequestDocument, Purchase, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.current_offer import current_billing_date
from app.integrations.lbx.errors import LbxScopeMismatch
from app.integrations.lbx.financial import Agreement, Subscription, agreement_is_closed, prove_agreement
from app.integrations.lbx.one_time import OneTimeLedger, provider_payment_day
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State


async def dedicated_agreement(
    client: LbxServerClient,
    purchase: Purchase,
    customer: CustomerOpen,
    budget: PreflightBudget,
    *,
    require_open: bool = True,
) -> tuple[Agreement, date]:
    op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if (
        purchase.customer_id != customer.customer_id
        or op.state != State.BOUND
        or op.bound_id is None
        or op.agreement_create_date is None
    ):
        raise PurchaseRefused("purchase_not_prepared", 409)
    agreement = await client.get_agreement(agreement_id=int(op.bound_id), budget=budget)
    prove_agreement(agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=op.key)
    if agreement.agreement_id != int(op.bound_id):
        raise LbxScopeMismatch()
    closed = agreement_is_closed(agreement)
    if (
        agreement.create_date != op.agreement_create_date.isoformat()
        or (require_open and closed)
        or (op.agreement_closed and not closed)
    ):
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


async def find_original_subscription(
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


async def closed_checkout_proof(
    client: LbxServerClient,
    purchase: Purchase,
    customer: CustomerOpen,
    factory: SessionFactory,
    budget: PreflightBudget,
    operation: FinancialOperation,
    saved_request: FinancialRequestDocument | None,
) -> ClosedCheckoutProof:
    await read_purchase_customer(client, customer, budget, factory=factory)
    point, since = await dedicated_agreement(client, purchase, customer, budget, require_open=False)
    today = current_billing_date()
    if not agreement_is_closed(point) or point.close_date is None:
        raise PurchaseRefused("billing_review_proof_incomplete", 409)
    closed_on = date.fromisoformat(point.close_date[:10])
    if not since <= closed_on <= today:
        raise PurchaseRefused("billing_review_proof_incomplete", 409)
    agreement_id = point.agreement_id
    subscription = await find_original_subscription(client, point, operation.key, budget)
    if saved_request is not None:
        if saved_request != original_command(purchase, operation, customer):
            raise PurchaseRefused("purchase_history_unproven", 409)
        selected = purchase.accepted.selection
        if (
            subscription is None
            or (operation.candidate_id is not None and str(subscription.subscription_id) != operation.candidate_id)
            or subscription.tariff_id != selected.tariff_id
            or subscription.period_id != selected.period_id
            or subscription.services != []
            or subscription.total_price != 0
            or subscription.is_demo is not False
            or subscription.is_offer_agrm is not False
            or operation.one_time_start_date is None
            or not subscription.subscription_start_date
            or provider_payment_day(subscription.subscription_start_date) != operation.one_time_start_date
        ):
            raise PurchaseRefused("billing_review_proof_incomplete", 409)
    elif subscription is not None:
        raise PurchaseRefused("billing_review_proof_incomplete", 409)
    if await client.one_time_assignments(agreement_id, budget=budget):
        raise PurchaseRefused("billing_review_proof_incomplete", 409)
    ledger = await read_ledger(client, point, since, today, budget)
    returned = ledger.returned_payments(point, since, today)
    if returned is None or await client.get_agreement(agreement_id=agreement_id, budget=budget) != point:
        raise PurchaseRefused("billing_review_proof_incomplete", 409)
    budget.check()
    return ClosedCheckoutProof(
        str(agreement_id),
        closed_on,
        str(subscription.subscription_id) if subscription else None,
        returned,
        await run_in_threadpool(read_source_time, factory),
    )
