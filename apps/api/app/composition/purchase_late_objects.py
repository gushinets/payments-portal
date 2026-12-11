"""Prove exact late associations without creating or rebinding financial objects."""

from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterator
from datetime import datetime
from enum import StrEnum
from typing import Any, NamedTuple

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact as Fact
from app.domains.billing.late_inventory_rechecks import acknowledge_point_recheck
from app.domains.billing.late_object_contracts import LateCaseClaimSuperseded, LateCaseScopeMismatch, LateRead
from app.domains.billing.late_purchase_cases import (
    MAX_LATE_AGREEMENT_NUMBER_LENGTH,
    LateOwner,
    late_owner_by_agreement_number,
    late_owners,
    record_late_point,
    reviewed_late_relationships,
    start_late_read,
)
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.reconciliation_contracts import ReconciliationSubject
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import (
    HistoricalRecoveryIncomplete,
    Purchase,
    PurchaseInventoryIncomplete,
    PurchaseRefused,
)
from app.domains.purchases.financial_points import FinancialRecoverySubject
from app.infrastructure.preflight import PreflightBudget, PreflightCleanupPending, PreflightDeadlineExceeded
from app.integrations.lbx import financial
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import (
    LbxAttemptsExhausted,
    LbxAuthenticationFailed,
    LbxError,
    LbxProviderRejected,
    LbxRateLimited,
    LbxResponseInvalid,
    LbxScopeForbidden,
    LbxScopeMismatch,
    LbxTimeout,
    LbxUnavailable,
)
from app.integrations.lbx.financial import Agreement, Subscription
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle

_TEMPORARY_POINT_FAILURES = (LbxUnavailable, LbxTimeout, LbxRateLimited, LbxAttemptsExhausted)


async def retain_canonical_history[T](retention: Awaitable[T]) -> T | None:
    """Keep the canonical conflict decision when historical attribution fails."""
    try:
        return await retention
    except (
        LbxAuthenticationFailed,
        LbxResponseInvalid,
        LbxScopeForbidden,
        LateCaseClaimSuperseded,
        LateCaseScopeMismatch,
    ):
        return None
    except PurchaseRefused as error:
        if error.code not in ("purchase_resolution_history_unproven", "purchase_late_case_history_unproven"):
            raise
        return None


def compare_inventory_lists(
    first: tuple[Subscription, ...],
    second: tuple[Subscription, ...],
    *,
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    historical_products: dict[tuple[int, int], str],
    purchases: tuple[Purchase, ...],
    unproven: tuple[Subscription, ...],
) -> tuple[bool, set[str]]:
    """Compare ordinary rows globally and assign historical rows only to their proven scope."""
    tariffs: dict[int, set[str]] = {}
    for purchase in purchases:
        selection = purchase.accepted.selection
        tariffs.setdefault(selection.tariff_id, set()).add(selection.product_id)

    ordinary_changes: Counter[tuple[int, int, int]] = Counter()
    product_changes: dict[str, Counter[tuple[int, int, int]]] = {}
    for rows, delta in ((first, 1), (second, -1)):
        for row in rows:
            identity = (row.subscription_id, row.agreement_id, row.tariff_id)
            bound = bindings.get(str(row.subscription_id)) or agreements.get(str(row.agreement_id))
            historical = historical_products.get((row.subscription_id, row.agreement_id))
            if bound is not None:
                products = {bound.accepted.selection.product_id}
            elif historical is not None:
                products = {historical}
            else:
                products = tariffs.get(row.tariff_id, set())
            if bound is not None or historical is None:
                ordinary_changes[identity] += delta
            for product in products:
                product_changes.setdefault(product, Counter())[identity] += delta
    unproven_products = set()
    for row in unproven:
        bound = bindings.get(str(row.subscription_id)) or agreements.get(str(row.agreement_id))
        unproven_products.update({bound.accepted.selection.product_id} if bound else tariffs.get(row.tariff_id, ()))
    changed_products = {product for product, changes in product_changes.items() if any(changes.values())}
    return bool(unproven_products) or any(ordinary_changes.values()), changed_products | unproven_products


class LateSubscriptionCheck(StrEnum):
    PROVEN = "proven"
    NUMBER_MATCH = "number_match"
    NO_HISTORICAL_OWNER = "no_historical_owner"
    UNPROVEN = "unproven"
    AGREEMENT_UNAVAILABLE = "agreement_unavailable"


class LateAgreementRead(NamedTuple):
    point: Agreement
    witness: LateRead | None = None
    point_at: datetime | None = None


def _matches_audited_agreement_details(agreement: Agreement, owner: LateOwner, customer: CustomerOpen) -> bool:
    expected = owner.agreement
    # The caller proves the observed GET identity separately from the frozen request.
    if (customer.provider_id, agreement.create_date) != (
        expected.provider_customer_id,
        expected.create_date.isoformat(),
    ):
        return False
    try:
        financial.prove_agreement(
            agreement,
            user_id=int(expected.provider_customer_id),
            seller_id=expected.seller_id,
            number=expected.agreement_number,
        )
    except LbxError:
        return False
    return True


async def retain_open_late_agreement(
    factory: SessionFactory,
    customer: CustomerOpen,
    read: LateAgreementRead,
    *,
    delegate: Callable[..., Awaitable[Any]],
    owner: LateOwner | None = None,
    source: ReconciliationSubject | FinancialRecoverySubject | None = None,
    work_claim: WorkClaim | None = None,
) -> None:
    """Record an exact open point, resolving the historical owner when needed."""
    if read.witness is None or read.point_at is None or financial.agreement_is_closed(read.point):
        return
    agreement = read.point
    agreement_id = str(agreement.agreement_id)
    if owner is None:
        key = (Kind.AGREEMENT, agreement_id)
        owners = await delegate(late_owners, factory, customer.customer_id, {key})
        owner = owners.get(key)
        if owner is None and agreement.agreement_number:
            owner = await delegate(
                late_owner_by_agreement_number, factory, customer.customer_id, agreement.agreement_number
            )
    if owner is None or not _matches_audited_agreement_details(agreement, owner, customer):
        return
    await delegate(
        record_late_point,
        factory,
        owner,
        customer,
        read.witness,
        FinancialPoint(
            kind=Kind.AGREEMENT, provider_object_id=agreement_id, fact=Fact.AGREEMENT_OPEN, point_read_at=read.point_at
        ),
        observed_agreement_id=agreement_id,
        source=source,
        work_claim=work_claim,
    )


async def retain_late_subscription(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    point: Subscription,
    read: LateRead,
    point_at: datetime,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    owners: dict[tuple[Kind, str], LateOwner] | None = None,
    source: ReconciliationSubject | FinancialRecoverySubject | None = None,
    work_claim: WorkClaim | None = None,
    agreement_read: LateAgreementRead | None = None,
    lookup_account_id: str | None = None,
) -> LateSubscriptionCheck:
    """Retain live points with exact IDs or matching agreement details."""
    subscription_id, agreement_id = str(point.subscription_id), str(point.agreement_id)
    keys = {(Kind.SUBSCRIPTION, subscription_id), (Kind.AGREEMENT, agreement_id)}
    if owners is None:
        owners = await delegate(late_owners, factory, customer.customer_id, keys)
    owner = owners.get((Kind.AGREEMENT, agreement_id))
    subscription_owner = owners.get((Kind.SUBSCRIPTION, subscription_id))
    agreement, agreement_witness, agreement_at = agreement_read or (None, None, None)
    if agreement is None:
        account_id = owner.scope.account_id if owner is not None else lookup_account_id
        if account_id is None:
            return LateSubscriptionCheck.UNPROVEN
        agreement_witness = await delegate(
            start_late_read, factory, account_id, Kind.AGREEMENT, agreement_id, customer.customer_id
        )
        try:
            # Searching by number is optional once the canonical relationship is known.
            with budget.share_remaining(2 if owner is None else 1):
                agreement = await timely_point(
                    lambda: client.get_agreement(agreement_id=point.agreement_id, budget=budget), budget
                )
        except (*_TEMPORARY_POINT_FAILURES, PreflightDeadlineExceeded, PreflightCleanupPending):
            return LateSubscriptionCheck.AGREEMENT_UNAVAILABLE
        except (LbxResponseInvalid, LbxProviderRejected):
            return LateSubscriptionCheck.UNPROVEN
        agreement_at = await delegate(read_source_time, factory)
    if str(agreement.agreement_id) != agreement_id:
        return LateSubscriptionCheck.UNPROVEN
    number = agreement.agreement_number
    if owner is None and number and len(number) <= MAX_LATE_AGREEMENT_NUMBER_LENGTH and number == number.strip():
        owner = await delegate(late_owner_by_agreement_number, factory, customer.customer_id, number)
        if (
            owner is None
            and subscription_owner is None
            and agreement.user_id == int(customer.provider_id)
            and agreement.is_offer is False
        ):
            return LateSubscriptionCheck.NO_HISTORICAL_OWNER
    if owner is None or not _matches_audited_agreement_details(agreement, owner, customer):
        return LateSubscriptionCheck.UNPROVEN
    lifecycle = None
    if subscription_owner is None or subscription_owner == owner:
        try:
            lifecycle, _, _ = financial.subscription_lifecycle(point)
        except LbxResponseInvalid:
            pass
    try:
        await retain_open_late_agreement(
            factory,
            customer,
            LateAgreementRead(agreement, agreement_witness, agreement_at),
            delegate=delegate,
            owner=owner,
            source=source,
            work_claim=work_claim,
        )
    except LbxResponseInvalid:
        return LateSubscriptionCheck.UNPROVEN
    finally:
        # Each GET has its own witness and can be retained independently.
        if lifecycle is not None and lifecycle != Lifecycle.ENDED:
            await delegate(
                record_late_point,
                factory,
                owner,
                customer,
                read,
                FinancialPoint(
                    kind=Kind.SUBSCRIPTION,
                    provider_object_id=subscription_id,
                    fact=Fact.SUBSCRIPTION_NON_ENDED,
                    point_read_at=point_at,
                ),
                observed_agreement_id=agreement_id,
                source=source,
                work_claim=work_claim,
            )
    if lifecycle == Lifecycle.ENDED and read.recheck_order is not None:
        await delegate(
            acknowledge_point_recheck,
            factory,
            customer,
            owner,
            agreement_id,
            subscription_id,
            read,
            point_at,
            work_claim,
        )
    if lifecycle is None:
        return LateSubscriptionCheck.UNPROVEN
    if agreement_id != owner.agreement.provider_object_id:
        return LateSubscriptionCheck.NUMBER_MATCH
    return LateSubscriptionCheck.PROVEN


async def recover_late_original(
    client: LbxServerClient,
    factory: SessionFactory,
    owner: LateOwner,
    customer: CustomerOpen,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> None:
    user = await timely_point(lambda: client.get_user(user_id=int(customer.provider_id), budget=budget), budget)
    if user.outer_id != customer.outer_key:
        raise LbxScopeMismatch()

    async def read_agreement(agreement_id: str) -> Agreement:
        witness = await delegate(
            start_late_read, factory, owner.scope.account_id, Kind.AGREEMENT, agreement_id, customer.customer_id
        )
        agreement = await timely_point(
            lambda: client.get_agreement(agreement_id=int(agreement_id), budget=budget), budget
        )
        at = await delegate(read_source_time, factory)
        if str(agreement.agreement_id) != agreement_id or not _matches_audited_agreement_details(
            agreement, owner, customer
        ):
            raise LbxScopeMismatch()
        await retain_open_late_agreement(
            factory, customer, LateAgreementRead(agreement, witness, at), delegate=delegate, owner=owner
        )
        return agreement

    original_id = owner.agreement.provider_object_id
    original = await read_agreement(original_id)
    relationships: dict[str, dict[str, None]] = {original_id: {}}
    if owner.subscription is not None:
        relationships[original_id][owner.subscription.provider_object_id] = None
    # A case for the original agreement adds no read beyond the one already completed.
    review_limit = MAX_RELEVANT_SUBSCRIPTIONS + 2
    reviewed = await delegate(reviewed_late_relationships, factory, owner, limit=review_limit)
    if len(reviewed) == review_limit:
        raise PurchaseInventoryIncomplete()
    for agreement_id, subscription_id in reviewed:
        subscriptions = relationships.setdefault(agreement_id, {})
        if subscription_id is not None:
            subscriptions[subscription_id] = None
    additional_reads = len(relationships) - 1 + sum(len(subscriptions) for subscriptions in relationships.values())
    if additional_reads > MAX_RELEVANT_SUBSCRIPTIONS:
        raise PurchaseInventoryIncomplete()

    incomplete_subscription_ids = []
    for agreement_id, subscriptions in relationships.items():
        agreement = original if agreement_id == original_id else await read_agreement(agreement_id)
        owners = {(Kind.AGREEMENT, agreement_id): owner}
        for subscription_id in subscriptions:
            witness = await delegate(
                start_late_read,
                factory,
                owner.scope.account_id,
                Kind.SUBSCRIPTION,
                subscription_id,
                customer.customer_id,
                order_recheck=True,
            )
            subscription = await read_inventory_point(
                lambda: client.get_subscription(subscription_id=int(subscription_id), budget=budget), budget
            )
            if subscription is None:
                incomplete_subscription_ids.append(subscription_id)
                continue
            if str(subscription.subscription_id) != subscription_id or str(subscription.agreement_id) != agreement_id:
                raise LbxScopeMismatch()
            check = await retain_late_subscription(
                client,
                factory,
                customer,
                subscription,
                witness,
                await delegate(read_source_time, factory),
                budget=budget,
                delegate=delegate,
                owners=owners,
                agreement_read=LateAgreementRead(agreement),
            )
            if check not in (LateSubscriptionCheck.PROVEN, LateSubscriptionCheck.NUMBER_MATCH):
                raise LbxScopeMismatch()
    if incomplete_subscription_ids:
        raise HistoricalRecoveryIncomplete(tuple(incomplete_subscription_ids))


async def read_inventory_point[T](read: Callable[[], Awaitable[T]], budget: PreflightBudget) -> T | None:
    """A timely object-local failure preserves its INCOMPLETE candidates only.

    Authentication/scope errors, stale ownership and shared budget/cleanup
    failures retain the outer customer-wide failure boundary.
    """
    try:
        return await timely_point(read, budget)
    except (*_TEMPORARY_POINT_FAILURES, LbxResponseInvalid, LbxProviderRejected):
        return None


async def read_inventory_agreement(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    agreement_id: int,
    *,
    account_id: str | None,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> LateAgreementRead | None:
    witness = (
        await delegate(start_late_read, factory, account_id, Kind.AGREEMENT, str(agreement_id), customer.customer_id)
        if account_id is not None
        else None
    )
    point = await read_inventory_point(lambda: client.get_agreement(agreement_id=agreement_id, budget=budget), budget)
    # The authenticated point URL selects the agreement for ordinary inventory.
    if point is None or point.user_id != int(customer.provider_id):
        return None
    return LateAgreementRead(point, witness, await delegate(read_source_time, factory) if witness is not None else None)


type CanonicalPointObserver = Callable[[Subscription, bool], None]


class InventorySubscriptionRead(NamedTuple):
    point: Subscription | None
    witness: LateRead | None = None
    point_at: datetime | None = None


def bound_inventory_rechecks(
    relevant: dict[str, Subscription | None],
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    conflicting_bindings: set[str],
) -> Iterator[str]:
    """Schedule contradicted bindings before optional historical reads."""
    for provider_id, candidate in relevant.items():
        known = bindings.get(provider_id)
        if known is None:
            continue
        owner = agreements.get(str(candidate.agreement_id)) if candidate is not None else None
        if provider_id in conflicting_bindings or (candidate is not None and (owner is None or owner.id != known.id)):
            yield provider_id


async def read_bound_inventory_subscription(
    reconcile: Callable[[str, CanonicalPointObserver], Awaitable[bool]],
    read_candidate: Callable[[str], Awaitable[InventorySubscriptionRead]],
    held_agreement_ids: Collection[str],
    retain_late: Callable[[Subscription, LateRead, datetime], Awaitable[LateSubscriptionCheck]],
    provider_id: str,
) -> InventorySubscriptionRead | None:
    observation = None

    def observe(point: Subscription, historical: bool) -> None:
        nonlocal observation
        if not historical:
            observation = InventorySubscriptionRead(point)

    if await reconcile(provider_id, observe):
        return observation  # The canonical path owns any already retained historical case.
    reading = await read_candidate(provider_id)
    point, witness, point_at = reading
    if point is not None and witness is not None and point_at is not None:
        if str(point.agreement_id) not in held_agreement_ids:
            if await retain_late(point, witness, point_at) is LateSubscriptionCheck.PROVEN:
                return None
            return InventorySubscriptionRead(point)  # Already checked for late evidence.
    return reading


async def read_inventory_subscription(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    provider_id: str,
    *,
    account_id: str | None,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
) -> InventorySubscriptionRead:
    witness = (
        await delegate(start_late_read, factory, account_id, Kind.SUBSCRIPTION, provider_id, customer.customer_id)
        if account_id is not None
        else None
    )
    point = await read_inventory_point(
        lambda: client.get_subscription(subscription_id=int(provider_id), budget=budget), budget
    )
    point_at = await delegate(read_source_time, factory) if point is not None and witness is not None else None
    return InventorySubscriptionRead(point, witness, point_at)
