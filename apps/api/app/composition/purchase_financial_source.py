"""Construct original financial requests and discover LBX candidates."""

from collections.abc import Awaitable, Callable
from datetime import datetime

from app.core.errors import AppError
from app.composition.purchase_late_objects import LateAgreementRead
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact as Fact
from app.domains.purchases.contracts import (
    FinancialFailureFacts,
    FinancialOperation,
    FinancialRequestDocument,
    Purchase,
    PurchaseRefused,
    SubscriptionSendInterruption,
)
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import LbxCreateNotSent, LbxError, LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import (
    Agreement,
    NewAgreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_agreement,
    prove_effective_terms,
)
from app.integrations.lbx.reconciliation import timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State


class ClosedBoundAgreement(PurchaseRefused):
    """The exact bound agreement stopped preparation before subscription dispatch."""

    def __init__(self) -> None:
        super().__init__("purchase_not_prepared", 409)


def original_command(
    purchase: Purchase, operation: FinancialOperation, customer: CustomerOpen
) -> FinancialRequestDocument:
    if operation.kind == Kind.AGREEMENT:
        if operation.agreement_create_date is None:
            raise PurchaseRefused("purchase_history_unproven", 409)
        return NewAgreement(
            user_id=int(customer.provider_id),
            organization_id=purchase.accepted.seller_id,
            agreement_number=operation.key,
            create_date=operation.agreement_create_date,
        ).request_document()
    return subscription_command(purchase, operation).request_document()


def subscription_command(purchase: Purchase, operation: FinancialOperation) -> NewSubscription:
    agreement = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if agreement.state != State.BOUND or agreement.bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    selection = purchase.accepted.selection
    return NewSubscription(
        agreement_id=int(agreement.bound_id),
        tariff_id=selection.tariff_id,
        period_id=selection.period_id,
        tariff_service_id=selection.tariff_service_id,
        quantity=selection.quantity,
        outer_id=operation.key,
    )


async def find_financial(
    client: LbxServerClient,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    *,
    budget: PreflightBudget,
    require_discovery: bool = False,
    exact_subscription: bool = False,
    retain_agreement: Callable[[str, Fact, datetime | None], Awaitable[FinancialPoint]] | None = None,
    read_agreement: Callable[[int], Awaitable[LateAgreementRead]] | None = None,
    read_subscription: Callable[[int], Awaitable[Subscription]] | None = None,
) -> tuple[int, Agreement, Subscription | None] | None:
    """Discovery selects candidates; neither a receipt nor a listing binds them."""
    if operation.bound_id is not None:
        return None

    async def fetch_agreement(provider_id: int) -> LateAgreementRead:
        if read_agreement is not None:
            return await read_agreement(provider_id)
        return LateAgreementRead(
            await timely_point(lambda: client.get_agreement(agreement_id=provider_id, budget=budget), budget)
        )

    saved = operation.candidate_id
    if operation.kind == Kind.AGREEMENT:
        ids = (
            (int(saved),)
            if saved and not require_discovery
            else await timely_point(
                lambda: client.discover_agreements(
                    user_id=int(customer.provider_id), number=operation.key, budget=budget
                ),
                budget,
            )
        )
        if len(ids) > 1 or (require_discovery and saved and ids != (int(saved),)):
            raise LbxScopeMismatch()
        if not ids:
            return None
        read = await fetch_agreement(ids[0])
        agreement = read.point
        prove_agreement(
            agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=operation.key
        )
        if (
            operation.agreement_create_date is not None
            and agreement.create_date != operation.agreement_create_date.isoformat()
        ):
            raise LbxResponseInvalid()
        if not agreement_is_closed(agreement) and retain_agreement is not None and operation.agreement_create_date:
            await retain_agreement(str(ids[0]), Fact.AGREEMENT_OPEN, read.point_at)
        return ids[0], agreement, None
    agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if agreement_op.bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    agreement_id = int(agreement_op.bound_id)
    read = await fetch_agreement(agreement_id)
    agreement = read.point
    prove_agreement(
        agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=agreement_op.key
    )
    closed = agreement_is_closed(agreement)
    if closed and operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        raise ClosedBoundAgreement()
    if (
        not closed
        and retain_agreement is not None
        and agreement_op.agreement_create_date is not None
        and agreement.create_date == agreement_op.agreement_create_date.isoformat()
    ):
        await retain_agreement(str(agreement_id), Fact.AGREEMENT_OPEN, read.point_at)

    async def discover_agreement_subscriptions() -> tuple[Subscription, ...]:
        return await client.discover_subscriptions(
            user_id=int(customer.provider_id), agreement_id=agreement_id, budget=budget
        )

    exact_ids: tuple[int, ...] = ()
    if exact_subscription:
        exact_rows = await timely_point(
            lambda: client.discover_subscriptions(
                user_id=int(customer.provider_id), agreement_id=agreement_id, outer_id=operation.key, budget=budget
            ),
            budget,
        )
        exact_ids = tuple(row.subscription_id for row in exact_rows)
        if len(exact_ids) > 1:
            raise LbxScopeMismatch()
    # The correlation filter authorizes an empty-result replay. The dedicated
    # agreement remains the discovery scope for binding, even if the hint changed.
    rows = await timely_point(discover_agreement_subscriptions, budget)
    ids = tuple(row.subscription_id for row in rows)
    if exact_ids and not ids:
        raise LbxResponseInvalid()
    if exact_ids and ids != exact_ids:
        raise LbxScopeMismatch()
    if saved:
        if any(value != int(saved) for value in ids) or (require_discovery and ids != (int(saved),)):
            raise LbxScopeMismatch()
        ids = (int(saved),)
    if len(ids) > 1:
        raise LbxScopeMismatch()
    if not ids:
        if exact_subscription and closed:
            raise ClosedBoundAgreement()
        return None
    point = (
        await read_subscription(ids[0])
        if read_subscription is not None
        else await timely_point(lambda: client.get_subscription(subscription_id=ids[0], budget=budget), budget)
    )
    if operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        prove_effective_terms(
            point, agreement_id=agreement_id, selection=purchase.accepted.selection, offer=purchase.accepted.offer
        )
    return ids[0], agreement, point


def financial_failure_facts(error: AppError) -> FinancialFailureFacts:
    facts = error.response_facts if isinstance(error, LbxError) else None
    return {
        "code": error.code,
        "http_status": facts.http_status if facts else None,
        "lbx_code": facts.lbx_code if facts else None,
        "reason": facts.reason if facts else "unknown",
    }


def subscription_send_interruption(error: AppError) -> SubscriptionSendInterruption | None:
    facts = error.response_facts if isinstance(error, LbxError) else None
    if (
        facts is None
        or isinstance(error, LbxCreateNotSent)
        or (facts.method, facts.endpoint) != ("POST", "/subscriptions")
        or facts.http_status not in {None, 200, 201}
    ):
        return None
    if facts.failure_kind == "timeout":
        return SubscriptionSendInterruption.TIMEOUT
    if facts.connection_lost:
        return SubscriptionSendInterruption.CONNECTION_LOST
    return None
