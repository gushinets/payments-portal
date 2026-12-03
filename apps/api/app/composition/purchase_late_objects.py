"""Prove exact late associations without creating or rebinding financial objects."""

from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, NamedTuple

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact as Fact
from app.domains.billing.late_object_contracts import LateRead
from app.domains.billing.late_purchase_cases import (
    LateOwner,
    late_owner_by_agreement_number,
    late_owners,
    known_late_subscription_pairs,
    record_late_point,
    reviewed_subscription_ids,
    start_late_read,
)
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.reconciliation_contracts import ReconciliationSubject
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.domains.purchases.financial_points import FinancialRecoverySubject
from app.infrastructure.preflight import PreflightBudget, PreflightCleanupPending, PreflightDeadlineExceeded
from app.integrations.lbx import financial
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import (
    LbxAttemptsExhausted,
    LbxError,
    LbxProviderRejected,
    LbxRateLimited,
    LbxResponseInvalid,
    LbxScopeMismatch,
    LbxTimeout,
    LbxUnavailable,
)
from app.integrations.lbx.financial import Agreement, Subscription
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle

_TEMPORARY_POINT_FAILURES = (LbxUnavailable, LbxTimeout, LbxRateLimited, LbxAttemptsExhausted)


class LateSubscriptionCheck(StrEnum):
    PROVEN = "proven"
    UNPROVEN = "unproven"
    AGREEMENT_UNAVAILABLE = "agreement_unavailable"


class LateAgreementRead(NamedTuple):
    point: Agreement
    witness: LateRead | None = None
    point_at: datetime | None = None


def _original_agreement(agreement: Agreement, owner: LateOwner, customer: CustomerOpen) -> bool:
    expected = owner.agreement
    if (str(agreement.agreement_id), customer.provider_id, agreement.create_date) != (
        expected.provider_object_id,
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
    if read.witness is None or read.point_at is None:
        return
    agreement = read.point
    agreement_id = str(agreement.agreement_id)
    if owner is None:
        key = (Kind.AGREEMENT, agreement_id)
        owners = await delegate(late_owners, factory, customer.customer_id, {key})
        owner = owners.get(key)
    if owner is None or not _original_agreement(agreement, owner, customer) or financial.agreement_is_closed(agreement):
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
) -> LateSubscriptionCheck:
    """Verify the historical relationship and retain any proven live point."""
    subscription_id, agreement_id = str(point.subscription_id), str(point.agreement_id)
    keys = {(Kind.SUBSCRIPTION, subscription_id), (Kind.AGREEMENT, agreement_id)}
    if owners is None:
        owners = await delegate(late_owners, factory, customer.customer_id, keys)
    owner = owners.get((Kind.AGREEMENT, agreement_id))
    subscription_owner = owners.get((Kind.SUBSCRIPTION, subscription_id))
    agreement, agreement_witness, agreement_at = agreement_read or (None, None, None)
    if owner is None and agreement is not None and agreement.agreement_number:
        owner = await delegate(
            late_owner_by_agreement_number, factory, customer.customer_id, agreement_id, agreement.agreement_number
        )
    if owner is None:
        return LateSubscriptionCheck.UNPROVEN
    if agreement is None:
        agreement_witness = await delegate(
            start_late_read, factory, owner.scope.account_id, Kind.AGREEMENT, agreement_id, customer.customer_id
        )
        try:
            agreement = await timely_point(
                lambda: client.get_agreement(agreement_id=point.agreement_id, budget=budget), budget
            )
        except _TEMPORARY_POINT_FAILURES:
            return LateSubscriptionCheck.AGREEMENT_UNAVAILABLE
        except (LbxResponseInvalid, LbxProviderRejected, PreflightDeadlineExceeded, PreflightCleanupPending):
            return LateSubscriptionCheck.UNPROVEN
        agreement_at = await delegate(read_source_time, factory)
    if not _original_agreement(agreement, owner, customer):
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
    return LateSubscriptionCheck.PROVEN if lifecycle is not None else LateSubscriptionCheck.UNPROVEN


@dataclass(frozen=True)
class LateListing:
    bound_hints: set[str] = field(default_factory=set)
    handled_ids: set[str] = field(default_factory=set)
    incomplete_products: set[str] = field(default_factory=set)
    historical_products: dict[tuple[int, int], str] = field(default_factory=dict)


def compare_inventory_lists(
    first: tuple[Subscription, ...],
    second: tuple[Subscription, ...],
    *,
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    historical_products: dict[tuple[int, int], str],
    purchases: tuple[Purchase, ...],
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
    return any(ordinary_changes.values()), {
        product for product, changes in product_changes.items() if any(changes.values())
    }


async def retain_listed_late_subscriptions(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    rows: tuple[Subscription, ...],
    relevant_ids: set[str],
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    bound_ids: Collection[str],
    held_agreement_ids: Collection[str],
    prioritize_bound: Callable[[str], Awaitable[None]],
) -> LateListing:
    keys = {
        key
        for row in rows
        for key in ((Kind.SUBSCRIPTION, str(row.subscription_id)), (Kind.AGREEMENT, str(row.agreement_id)))
    }
    owners = await delegate(late_owners, factory, customer.customer_id, keys)
    result = LateListing()
    candidates: dict[tuple[str, str], tuple[Subscription, LateOwner]] = {}
    confirmed: set[tuple[str, str]] = set()
    case_candidates: dict[tuple[str, str], LateOwner] = {}
    for row in rows:
        provider_id, agreement_id = str(row.subscription_id), str(row.agreement_id)
        pair = (provider_id, agreement_id)
        subscription_owner = owners.get((Kind.SUBSCRIPTION, provider_id))
        agreement_owner = owners.get((Kind.AGREEMENT, agreement_id))
        owner = agreement_owner or subscription_owner
        if owner is None:
            continue
        if provider_id in bound_ids:
            result.bound_hints.add(provider_id)
            await prioritize_bound(provider_id)
            continue
        candidates[pair] = (row, owner)
        if agreement_owner is not None and agreement_id not in held_agreement_ids:
            if subscription_owner == agreement_owner:
                confirmed.add(pair)
            elif subscription_owner is None and provider_id in relevant_ids:
                case_candidates[pair] = agreement_owner
    if case_candidates:
        confirmed.update(await delegate(known_late_subscription_pairs, factory, case_candidates))
    historical_only = {pair for pair in candidates if pair[0] not in relevant_ids or pair in confirmed}
    ordinary_count = len(relevant_ids - {provider_id for provider_id, _ in historical_only})
    if ordinary_count > MAX_RELEVANT_SUBSCRIPTIONS:
        raise PurchaseInventoryIncomplete()
    historical_slots = MAX_RELEVANT_SUBSCRIPTIONS - ordinary_count
    for pair, (row, owner) in sorted(candidates.items(), key=lambda item: item[0] in historical_only):
        provider_id, _ = pair
        if pair in historical_only:
            if historical_slots == 0:
                result.handled_ids.add(provider_id)
                result.incomplete_products.add(owner.scope.product_id)
                if pair in confirmed:
                    result.historical_products[(row.subscription_id, row.agreement_id)] = owner.scope.product_id
                continue
            historical_slots -= 1
        witness = await delegate(
            start_late_read, factory, owner.scope.account_id, Kind.SUBSCRIPTION, provider_id, customer.customer_id
        )
        point = await read_inventory_point(
            lambda: client.get_subscription(subscription_id=row.subscription_id, budget=budget), budget
        )
        check = LateSubscriptionCheck.UNPROVEN
        exact_pair = False
        if point is not None and point.subscription_id == row.subscription_id:
            exact_pair = point.agreement_id == row.agreement_id
            check = await retain_late_subscription(
                client,
                factory,
                customer,
                point,
                witness,
                await delegate(read_source_time, factory),
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
                owners=owners if exact_pair else None,
            )
        if check is LateSubscriptionCheck.PROVEN:
            result.handled_ids.add(provider_id)
            if exact_pair:
                # Retention proved this exact agreement from the supplied owners.
                result.historical_products[(row.subscription_id, row.agreement_id)] = owner.scope.product_id
            continue
        result.incomplete_products.add(owner.scope.product_id)
        if pair in confirmed and (
            point is None or (exact_pair and check is LateSubscriptionCheck.AGREEMENT_UNAVAILABLE)
        ):
            # Preserve the proven pair while its historical point is unavailable.
            result.handled_ids.add(provider_id)
            result.historical_products[(row.subscription_id, row.agreement_id)] = owner.scope.product_id
    return result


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
    agreement_id = owner.agreement.provider_object_id
    witness = await delegate(
        start_late_read, factory, owner.scope.account_id, Kind.AGREEMENT, agreement_id, customer.customer_id
    )
    agreement = await timely_point(lambda: client.get_agreement(agreement_id=int(agreement_id), budget=budget), budget)
    at = await delegate(read_source_time, factory)
    if not _original_agreement(agreement, owner, customer):
        raise LbxScopeMismatch()
    await retain_open_late_agreement(
        factory, customer, LateAgreementRead(agreement, witness, at), delegate=delegate, owner=owner
    )
    subscription_ids = dict.fromkeys((owner.subscription.provider_object_id,) if owner.subscription is not None else ())
    reviewed = await delegate(reviewed_subscription_ids, factory, owner, limit=MAX_RELEVANT_SUBSCRIPTIONS + 1)
    subscription_ids.update(dict.fromkeys(reviewed))
    if len(subscription_ids) > MAX_RELEVANT_SUBSCRIPTIONS:
        raise PurchaseInventoryIncomplete()
    owners = {(Kind.AGREEMENT, agreement_id): owner}
    for subscription_id in subscription_ids:
        witness = await delegate(
            start_late_read, factory, owner.scope.account_id, Kind.SUBSCRIPTION, subscription_id, customer.customer_id
        )
        subscription = await read_inventory_point(
            lambda: client.get_subscription(subscription_id=int(subscription_id), budget=budget), budget
        )
        if subscription is None:
            continue
        at = await delegate(read_source_time, factory)
        check = await retain_late_subscription(
            client,
            factory,
            customer,
            subscription,
            witness,
            at,
            budget=budget,
            delegate=delegate,
            owners=owners,
            agreement_read=LateAgreementRead(agreement),  # The agreement was handled above.
        )
        if check is not LateSubscriptionCheck.PROVEN:
            raise LbxScopeMismatch()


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
    if point is None or (point.agreement_id, point.user_id) != (agreement_id, int(customer.provider_id)):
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
