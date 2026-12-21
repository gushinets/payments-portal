"""Frozen financial requests and original candidate discovery for preparation, inventory and recovery."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import partial
from typing import Any

from app.composition.reconciliation import read_subscription_proof, retain_inventory_candidate_point
from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.financial_point import FinancialPointFact as Fact
from app.domains.billing.one_time_settlement import confirmed_refund
from app.domains.billing.operator_cases import digest
from app.domains.billing.operator_contracts import OriginalOperationProof
from app.domains.billing.reconciliation_contracts import (
    CommercialProof,
    IdentityProof,
    SubscriptionCandidateSubject,
    SubscriptionProof,
)
from app.domains.purchases.preparation import preserve_original_refund
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial
from app.domains.purchases.contracts import FinancialOperation, FinancialRequestDocument, Purchase, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import (
    Agreement,
    NewAgreement,
    NewSubscription,
    Subscription,
    agreement_is_closed,
    prove_agreement,
    prove_effective_terms,
)
from app.integrations.lbx.financial_points import RetainPoint
from app.integrations.lbx.reconciliation import timely_point
from app.models import (
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
)


def bound_owners(purchases: tuple[Purchase, ...], kind: Kind) -> dict[str, Purchase]:
    return {
        operation.bound_id: purchase
        for purchase in purchases
        for operation in purchase.operations
        if operation.kind == kind and operation.bound_id is not None
    }


def one_time_discovery_paused(owner: Purchase, operation: FinancialOperation, started: datetime) -> bool:
    return (
        owner.accepted.offer.one_time_amount is not None
        and operation.bound_id is None
        and (
            operation.state == State.MANUAL_REVIEW or (operation.deadline is not None and operation.deadline <= started)
        )
    )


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
        blank_starts_on=operation.one_time_start_date,
    )


async def find_financial(
    client: LbxServerClient,
    purchase: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    *,
    budget: PreflightBudget,
    require_discovery: bool = False,
    repeat_search: bool = False,
    retain_agreement: RetainPoint | None = None,
    read_agreement: Callable[[int], Awaitable[Agreement]] | None = None,
    read_subscription: Callable[[int], Awaitable[Subscription]] | None = None,
) -> tuple[int, Agreement, Subscription | None] | None:
    """Discovery selects candidates; neither a receipt nor a listing binds them."""
    if operation.bound_id is not None:
        return None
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
        agreement = (
            await read_agreement(ids[0])
            if read_agreement is not None
            else await timely_point(lambda: client.get_agreement(agreement_id=ids[0], budget=budget), budget)
        )
        prove_agreement(
            agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=operation.key
        )
        if (
            operation.agreement_create_date is not None
            and agreement.create_date != operation.agreement_create_date.isoformat()
        ):
            raise LbxResponseInvalid()
        if not agreement_is_closed(agreement) and retain_agreement is not None and operation.agreement_create_date:
            await retain_agreement(str(ids[0]), Fact.AGREEMENT_OPEN)
        return ids[0], agreement, None
    agreement_op = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
    if agreement_op.bound_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    agreement_id = int(agreement_op.bound_id)
    agreement = await timely_point(lambda: client.get_agreement(agreement_id=agreement_id, budget=budget), budget)
    prove_agreement(
        agreement, user_id=int(customer.provider_id), seller_id=purchase.accepted.seller_id, number=agreement_op.key
    )
    one_time = purchase.accepted.offer.one_time_amount is not None
    closed = agreement_is_closed(agreement)
    if closed and operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        raise PurchaseRefused("purchase_not_prepared", 409)
    if (
        not closed
        and retain_agreement is not None
        and agreement_op.agreement_create_date is not None
        and agreement.create_date == agreement_op.agreement_create_date.isoformat()
    ):
        await retain_agreement(str(agreement_id), Fact.AGREEMENT_OPEN)
    candidate_ids: set[int] = set()
    if repeat_search:
        narrow = await timely_point(
            lambda: client.discover_subscriptions(
                user_id=int(customer.provider_id), agreement_id=agreement_id, outer_id=operation.key, budget=budget
            ),
            budget,
        )
        candidate_ids.update(row.subscription_id for row in narrow)
        if len(candidate_ids) > 1:
            raise LbxScopeMismatch()
    rows = await timely_point(
        lambda: client.discover_subscriptions(
            user_id=int(customer.provider_id), agreement_id=agreement_id, budget=budget
        ),
        budget,
    )
    if one_time:
        if not rows:
            return None
        if any(row.outer_id != operation.key for row in rows):
            raise LbxScopeMismatch()
    candidate_ids.update(row.subscription_id for row in rows)
    ids = tuple(candidate_ids)
    if saved:
        if any(value != int(saved) for value in ids) or (require_discovery and ids != (int(saved),)):
            raise LbxScopeMismatch()
        ids = (int(saved),)
    if len(ids) > 1:
        raise LbxScopeMismatch()
    if not ids and not require_discovery and operation.point_history is not None:
        ids = (int(operation.point_history.latest.provider_object_id),)
    if not ids:
        if repeat_search and (
            closed
            or agreement_op.agreement_create_date is None
            or agreement.create_date != agreement_op.agreement_create_date.isoformat()
        ):
            raise LbxResponseInvalid()
        return None
    point = (
        await read_subscription(ids[0])
        if read_subscription is not None
        else await timely_point(lambda: client.get_subscription(subscription_id=ids[0], budget=budget), budget)
    )
    if one_time and (point.agreement_id != agreement_id or point.outer_id not in {None, operation.key}):
        raise LbxScopeMismatch()
    if operation.state in {State.PENDING, State.PROVEN_NOT_SENT}:
        prove_effective_terms(
            point, agreement_id=agreement_id, selection=purchase.accepted.selection, offer=purchase.accepted.offer
        )
    return ids[0], agreement, point


async def read_inventory_original(
    client: LbxServerClient,
    configuration: Settings,
    owner: Purchase,
    operation: FinancialOperation,
    customer: CustomerOpen,
    candidate: Subscription,
    *,
    factory: SessionFactory,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
) -> SubscriptionProof | None:
    provider_id = str(candidate.subscription_id)
    if owner.accepted.offer.one_time_amount is not None and candidate.outer_id != operation.key:
        raise LbxScopeMismatch()
    try:
        command = original_command(owner, operation, customer)
        pending = await delegate(financial.original_request, factory, owner, operation, command)
    except AppError:
        return None
    if not pending:
        return None
    if operation.candidate_id not in {None, provider_id}:
        raise LbxScopeMismatch()
    agreement = next(op for op in owner.operations if op.kind == Kind.AGREEMENT)
    proof = await read_subscription_proof(
        client,
        SubscriptionCandidateSubject(
            owner,
            customer,
            agreement.bound_id,
            agreement.key,
            provider_id,
            subscription_key=operation.key if owner.accepted.offer.one_time_amount is not None else None,
        ),
        configuration,
        factory=factory,
        budget=budget,
        delegate=delegate,
        retain_point=partial(retain_inventory_candidate_point, factory, owner, customer, work_claim, delegate),
    )
    if (
        confirmed_refund(proof) is not None
        and proof.identity == IdentityProof.MATCH
        and proof.commercial == CommercialProof.MATCH
    ):
        original = OriginalOperationProof(
            proof.read_started_at, proof.read_finished_at, digest(command), customer, proof, None
        )
        await delegate(preserve_original_refund, factory, owner, operation, int(provider_id), original)
    return proof
