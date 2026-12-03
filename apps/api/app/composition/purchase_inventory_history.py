"""Attribute listed subscription history without starving ordinary inventory."""

from collections import Counter
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from app.composition.purchase_late_objects import (
    LateSubscriptionCheck,
    bound_inventory_rechecks,
    read_inventory_point,
    retain_late_subscription,
)
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.late_purchase_cases import (
    LateOwner,
    known_late_subscription_pairs,
    late_owners,
    start_late_read,
)
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.infrastructure.preflight import (
    PreflightBudget,
    PreflightCleanupPending,
    PreflightDeadlineExceeded,
    PreflightSaturated,
)
from app.integrations.lbx import financial
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import (
    LbxAttemptsExhausted,
    LbxRateLimited,
    LbxResponseInvalid,
    LbxTimeout,
    LbxUnavailable,
)
from app.integrations.lbx.financial import Agreement, Subscription
from app.integrations.lbx.financial_points import is_non_ended_subscription
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS, timely_point
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle


@dataclass(frozen=True)
class ListedLateSubscription:
    row: Subscription
    owner: LateOwner
    confirmed_pair: bool


@dataclass(frozen=True)
class LateListing:
    bound_hints: set[str] = field(default_factory=set)
    handled_ids: set[str] = field(default_factory=set)
    incomplete_products: set[str] = field(default_factory=set)
    historical_products: dict[tuple[int, int], str] = field(default_factory=dict)
    historical_reads: list[ListedLateSubscription] = field(default_factory=list)
    owners: dict[tuple[Kind, str], LateOwner] = field(default_factory=dict)

    def mark_historical_unavailable(self, candidate: ListedLateSubscription) -> None:
        product = candidate.owner.scope.product_id
        self.incomplete_products.add(product)
        if candidate.confirmed_pair:
            row = candidate.row
            self.handled_ids.add(str(row.subscription_id))
            self.historical_products[row.subscription_id, row.agreement_id] = product


class InventoryListing(NamedTuple):
    rows: tuple[Subscription, ...]
    relevant: dict[str, Subscription | None]
    late: LateListing


def ordinary_ineligible(
    agreement: Agreement,
    point: Subscription,
    purchases: tuple[Purchase, ...],
    *,
    known: Purchase | None,
    owner: Purchase | None,
) -> bool | None:
    """Return None when a verified unbound point has an unknown lifecycle scoped to one product."""
    if financial.agreement_is_closed(agreement):
        return True
    try:
        return financial.subscription_lifecycle(point)[0] == Lifecycle.ENDED
    except LbxResponseInvalid:
        tariff_products = {
            purchase.accepted.selection.product_id
            for purchase in purchases
            if purchase.accepted.selection.tariff_id == point.tariff_id
        }
        if (
            known is not None
            or len(tariff_products) != 1
            or (owner is not None and owner.accepted.selection.product_id not in tariff_products)
        ):
            raise
        return None


async def read_inventory_listing(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    purchases: tuple[Purchase, ...],
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    conflicting_bindings: set[str],
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    prioritize_bound: Callable[[str], Awaitable[None]],
    customer_verified: bool,
) -> InventoryListing:
    rows = await timely_point(
        lambda: client.discover_subscriptions(user_id=int(customer.provider_id), budget=budget), budget
    )
    tariffs = {purchase.accepted.selection.tariff_id for purchase in purchases}
    relevant: dict[str, Subscription | None] = {
        str(row.subscription_id): row
        for row in rows
        if row.tariff_id in tariffs or str(row.subscription_id) in bindings or str(row.agreement_id) in agreements
    }
    for provider_id in conflicting_bindings:
        relevant.setdefault(provider_id, None)
    for provider_id in bound_inventory_rechecks(relevant, bindings, agreements, conflicting_bindings):
        await prioritize_bound(provider_id)
    late = LateListing()
    if customer_verified:
        late = await _retain_listed_late_subscriptions(
            client,
            factory,
            customer,
            rows,
            set(relevant),
            budget=budget,
            delegate=delegate,
            work_claim=work_claim,
            bound_ids=bindings.keys(),
            held_agreement_ids=agreements.keys(),
            prioritize_bound=prioritize_bound,
        )
        for provider_id in late.handled_ids:
            relevant.pop(provider_id, None)
        for candidate in late.historical_reads:
            relevant.pop(str(candidate.row.subscription_id), None)
    if len(relevant) > MAX_RELEVANT_SUBSCRIPTIONS:
        raise PurchaseInventoryIncomplete()
    return InventoryListing(rows, relevant, late)


async def verify_inventory_listing(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    listing: InventoryListing,
    purchases: tuple[Purchase, ...],
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    target_product: str | None,
) -> tuple[bool, set[str]]:
    try:
        again = await timely_point(
            lambda: client.discover_subscriptions(user_id=int(customer.provider_id), budget=budget), budget
        )
    except (LbxUnavailable, LbxTimeout, LbxRateLimited, LbxAttemptsExhausted):
        again = None
    unproven = await retain_historical_inventory(
        client,
        factory,
        customer,
        listing.late,
        budget=budget,
        delegate=delegate,
        work_claim=work_claim,
        target_product=target_product,
        repeated_rows=again or (),
    )
    if again is None:
        raise PurchaseInventoryIncomplete()
    return _compare_inventory_lists(
        listing.rows,
        again,
        bindings=bindings,
        agreements=agreements,
        historical_products=listing.late.historical_products,
        purchases=purchases,
        unproven=unproven,
    )


def _compare_inventory_lists(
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


async def _retain_listed_late_subscriptions(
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
    result = LateListing(owners=owners)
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
        candidate = ListedLateSubscription(row, owner, confirmed_pair=pair in confirmed)
        if pair in historical_only:
            if historical_slots == 0:
                result.handled_ids.add(provider_id)
                result.mark_historical_unavailable(candidate)
                continue
            historical_slots -= 1
            try:
                listed_ended = financial.subscription_lifecycle(row)[0] == Lifecycle.ENDED
            except LbxResponseInvalid:
                listed_ended = False
            if listed_ended:
                # Scheduling hint only. A LIST state never proves terminality.
                result.historical_reads.append(candidate)
                continue
        await _retain_listed_late_subscription(
            client, factory, customer, result, candidate, budget=budget, delegate=delegate, work_claim=work_claim
        )
    return result


async def _retain_listed_late_subscription(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    result: LateListing,
    candidate: ListedLateSubscription,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
) -> Subscription | None:
    row, owner = candidate.row, candidate.owner
    provider_id = str(row.subscription_id)
    witness = await delegate(
        start_late_read, factory, owner.scope.account_id, Kind.SUBSCRIPTION, provider_id, customer.customer_id
    )
    point = await read_inventory_point(
        lambda: client.get_subscription(subscription_id=row.subscription_id, budget=budget), budget
    )
    check = LateSubscriptionCheck.UNPROVEN
    exact_pair = point is not None and point.agreement_id == row.agreement_id
    if point is not None and point.subscription_id == row.subscription_id:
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
            owners=result.owners if exact_pair else None,
        )
    if check is LateSubscriptionCheck.PROVEN:
        result.handled_ids.add(provider_id)
        if exact_pair:
            result.historical_products[row.subscription_id, row.agreement_id] = owner.scope.product_id
    elif point is None or (exact_pair and check is LateSubscriptionCheck.AGREEMENT_UNAVAILABLE):
        result.mark_historical_unavailable(candidate)
    else:
        result.incomplete_products.add(owner.scope.product_id)
    return point


async def retain_historical_inventory(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    result: LateListing,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    target_product: str | None,
    repeated_rows: tuple[Subscription, ...] = (),
) -> tuple[Subscription, ...]:
    """Read historical pairs after ordinary inventory and report contradictory list hints."""
    repeated_by_pair = {(row.subscription_id, row.agreement_id): row for row in repeated_rows}
    unproven = []
    for candidate in result.historical_reads:
        row = candidate.row
        if target_product is not None and candidate.owner.scope.product_id != target_product:
            repeated = repeated_by_pair.get((row.subscription_id, row.agreement_id))
            if repeated is None or not is_non_ended_subscription(repeated):
                # The worker owns unrelated history unless the repeated list now reports it live.
                result.mark_historical_unavailable(candidate)
                continue
        try:
            budget.check()
            point = await _retain_listed_late_subscription(
                client, factory, customer, result, candidate, budget=budget, delegate=delegate, work_claim=work_claim
            )
        except (PreflightDeadlineExceeded, PreflightCleanupPending, PreflightSaturated):
            result.mark_historical_unavailable(candidate)
            continue
        if str(row.subscription_id) in result.handled_ids:
            continue
        unproven.append(row)
        if point is not None and point.subscription_id == row.subscription_id:
            unproven.append(point)
    return tuple(unproven)
