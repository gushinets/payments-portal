"""Attribute listed subscription history without starving ordinary inventory."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from functools import partial
from time import monotonic
from typing import Any

from app.composition.purchase_inventory_listing import (
    AttributedListing,
    InventoryListing,
    LateListing,
    ListedLateSubscription,
    accept_listing,
    disprove_listed_relationship,
    listed_ended,
    match_unattributed_agreements,
)
from app.composition.purchase_late_objects import (
    LateAgreementRead,
    LateSubscriptionCheck,
    bound_inventory_rechecks,
    compare_inventory_lists,
    read_inventory_point,
    retain_late_subscription,
)
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.late_inventory_rechecks import pending_rechecks
from app.domains.billing.late_purchase_cases import start_late_read
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.infrastructure.preflight import (
    PreflightAdmission,
    PreflightBudget,
    PreflightCleanupPending,
    PreflightDeadlineExceeded,
    PreflightSaturated,
)
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import (
    LbxAttemptsExhausted,
    LbxRateLimited,
    LbxResponseInvalid,
    LbxTimeout,
    LbxUnavailable,
)
from app.integrations.lbx.financial import Subscription
from app.integrations.lbx.financial_points import subscription_list_signals_non_ended
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS, timely_point
from app.models import ExternalCreateOperationKind as Kind

_MAX_UNRELATED_HISTORY_SECONDS = 1.0
type ObserveBoundPoint = Callable[[str, Subscription, datetime, datetime], Awaitable[None]]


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
    pending = await delegate(pending_rechecks, factory, customer) if customer_verified else ()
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
    late = LateListing(
        verified=customer_verified,
        pending={item.pair for item in pending},
        active_products={p.accepted.selection.product_id for p in purchases},
    )
    attributed = AttributedListing()
    if customer_verified:
        attributed = await delegate(
            accept_listing, factory, customer, rows, bindings.keys(), agreements.keys(), pending
        )
        late.include(attributed)
    for provider_id in dict.fromkeys(
        (*bound_inventory_rechecks(relevant, bindings, agreements, conflicting_bindings), *late.bound_hints)
    ):
        await prioritize_bound(provider_id)
    early = []
    for candidate in attributed.candidates:
        provider_id = str(candidate.pair[0])
        if candidate.confirmed_pair or provider_id not in relevant:
            if candidate.row is not None and not candidate.bound and not candidate.requires_tariff_check:
                relevant.pop(provider_id, None)
            if candidate.confirmed_pair or candidate.row is None or listed_ended(candidate.row):
                late.historical_reads[candidate.pair] = candidate
                continue
        early.append(candidate)
    if len(relevant) > MAX_RELEVANT_SUBSCRIPTIONS:
        raise PurchaseInventoryIncomplete()
    late.historical_slots -= len(relevant)
    for candidate in early:
        provider_id = str(candidate.pair[0])
        ordinary_candidate = provider_id in relevant
        if not ordinary_candidate:
            if not late.historical_slots:
                late.mark_historical_unavailable(candidate)
                continue
            late.historical_slots -= 1
        point = await _retain_listed_late_subscription(
            client, factory, customer, late, candidate, budget=budget, delegate=delegate, work_claim=work_claim
        )
        if (
            not ordinary_candidate
            and provider_id not in late.handled_ids
            and point is not None
            and point.subscription_id == candidate.pair[0]
        ):
            late.early_unproven_points.append(point)
    for provider_id in late.handled_ids:
        relevant.pop(provider_id, None)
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
    admission: PreflightAdmission,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    target_product: str | None,
    reconcile_bound: ObserveBoundPoint,
) -> tuple[bool, set[str]]:
    retain_unattributed = partial(
        _retain_unattributed_listing,
        client,
        factory,
        customer,
        purchases=purchases,
        bindings=bindings,
        agreements=agreements,
        late=listing.late,
        budget=budget,
        delegate=delegate,
        work_claim=work_claim,
        target_product=target_product,
    )
    first_pairs = {(row.subscription_id, row.agreement_id) for row in listing.rows}
    with budget.share_remaining(2):
        await retain_unattributed(listing.rows)
    try:
        again = await timely_point(
            lambda: client.discover_subscriptions(user_id=int(customer.provider_id), budget=budget), budget
        )
    except (
        LbxUnavailable,
        LbxTimeout,
        LbxRateLimited,
        LbxAttemptsExhausted,
        LbxResponseInvalid,
        PreflightDeadlineExceeded,
        PreflightCleanupPending,
    ):
        again = None
    if again is not None and listing.late.verified:
        attributed = await delegate(accept_listing, factory, customer, again, bindings.keys(), agreements.keys())
        listing.late.include(attributed)
        for candidate in attributed.candidates:
            row = candidate.row
            if row is None or str(row.subscription_id) in listing.late.handled_ids:
                continue
            # A new relationship to a retired agreement still needs exact point proof.
            if not candidate.confirmed_pair and (
                candidate.pair in first_pairs or candidate.owner.agreement.provider_object_id != str(row.agreement_id)
            ):
                continue
            if subscription_list_signals_non_ended(row):
                listing.late.historical_reads[candidate.pair] = candidate
            else:
                # Keep any earlier live hint until the exact point is checked.
                listing.late.historical_reads.setdefault(candidate.pair, candidate)
    unproven = await retain_historical_inventory(
        client,
        factory,
        customer,
        listing.late,
        admission=admission,
        budget=budget,
        delegate=delegate,
        work_claim=work_claim,
        target_product=target_product,
        reconcile_bound=reconcile_bound,
    )
    if again is None:
        raise PurchaseInventoryIncomplete()
    await retain_unattributed(
        tuple(row for row in again if (row.subscription_id, row.agreement_id) not in first_pairs), repeat=True
    )
    return compare_inventory_lists(
        listing.rows,
        again,
        bindings=bindings,
        agreements=agreements,
        historical_products=listing.late.historical_products,
        purchases=purchases,
        unproven=(*listing.late.early_unproven_points, *unproven),
    )


async def _retain_unattributed_listing(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    rows: tuple[Subscription, ...],
    purchases: tuple[Purchase, ...],
    bindings: dict[str, Purchase],
    agreements: dict[str, Purchase],
    late: LateListing,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    target_product: str | None,
    repeat: bool = False,
) -> None:
    if not late.verified:
        return
    tariffs = {purchase.accepted.selection.tariff_id for purchase in purchases}
    unfamiliar = tuple(
        row
        for row in rows
        if (repeat or row.tariff_id not in tariffs)
        and str(row.subscription_id) not in bindings
        and str(row.agreement_id) not in agreements
        and (row.subscription_id, row.agreement_id) not in late.historical_reads
        and (Kind.AGREEMENT, str(row.agreement_id)) not in late.owners
    )
    matched, incomplete = await match_unattributed_agreements(
        client,
        factory,
        customer,
        unfamiliar,
        {target_product} if target_product is not None else late.active_products,
        budget=budget,
        delegate=delegate,
        work_claim=work_claim,
    )
    late.incomplete_products.update(incomplete)
    for candidate, read in matched:
        try:
            await budget.wait_for_idle()
            point = await _retain_listed_late_subscription(
                client,
                factory,
                customer,
                late,
                candidate,
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
                agreement_read=read,
            )
            late.include_tariff_change(candidate, point)
        except (PreflightDeadlineExceeded, PreflightCleanupPending, PreflightSaturated):
            late.mark_historical_unavailable(candidate)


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
    reconcile_bound: ObserveBoundPoint | None = None,
    agreement_read: LateAgreementRead | None = None,
) -> Subscription | None:
    owner = candidate.owner
    subscription_id, agreement_id = candidate.pair
    provider_id = str(subscription_id)
    witness = await delegate(
        start_late_read,
        factory,
        owner.scope.account_id,
        Kind.SUBSCRIPTION,
        provider_id,
        customer.customer_id,
        order_recheck=candidate.confirmed_pair,
    )
    point = await read_inventory_point(
        lambda: client.get_subscription(subscription_id=subscription_id, budget=budget), budget
    )
    check = LateSubscriptionCheck.UNPROVEN
    exact_pair = point is not None and point.agreement_id == agreement_id
    if point is not None and (candidate.bound or point.subscription_id == subscription_id):
        point_at = await delegate(read_source_time, factory)
        if candidate.bound:
            assert reconcile_bound is not None
            # The same authenticated point can contradict the canonical binding
            # independently of whether it answers this historical LIST hint.
            await reconcile_bound(provider_id, point, witness.started_at, point_at)
        if (
            candidate.confirmed_pair
            and not candidate.proven_pair
            and not exact_pair
            and point.subscription_id == subscription_id
            and await disprove_listed_relationship(
                client,
                factory,
                customer,
                owner,
                agreement_id,
                point,
                witness,
                point_at,
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
            )
        ):
            return point
        if candidate.bound:
            if not exact_pair or point.subscription_id != subscription_id:
                result.mark_historical_unavailable(candidate)
                return None
        owners = result.owners if exact_pair else None
        if exact_pair and (candidate.confirmed_pair or agreement_read is not None):
            owners = result.owners | {(Kind.AGREEMENT, str(agreement_id)): owner}
        check = await retain_late_subscription(
            client,
            factory,
            customer,
            point,
            witness if exact_pair else replace(witness, recheck_order=None),
            point_at,
            budget=budget,
            delegate=delegate,
            work_claim=work_claim,
            owners=owners,
            agreement_read=agreement_read if exact_pair else None,
        )
    if check is LateSubscriptionCheck.PROVEN:
        if not candidate.bound:
            result.handled_ids.add(provider_id)
        if exact_pair:
            result.historical_products[candidate.pair] = owner.scope.product_id
    elif check is LateSubscriptionCheck.NUMBER_MATCH:
        return point
    elif candidate.bound or point is None or (exact_pair and check is LateSubscriptionCheck.AGREEMENT_UNAVAILABLE):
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
    admission: PreflightAdmission,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    target_product: str | None,
    reconcile_bound: ObserveBoundPoint,
) -> tuple[Subscription, ...]:
    """Service bounded point checks after mandatory discovery and its repeat."""
    groups: dict[str, list[ListedLateSubscription]] = {}
    unrelated = []
    ordinary_slots = result.historical_slots
    # Already saved IDs have a bounded point-read allowance independent of ordinary discovery.
    direct_slots = MAX_RELEVANT_SUBSCRIPTIONS
    for candidate in sorted(
        result.historical_reads.values(),
        key=lambda c: (
            target_product is not None and c.owner.scope.product_id != target_product,
            c.owner.scope.product_id not in result.active_products,
            c.pair not in result.pending,
        ),
    ):
        product = candidate.owner.scope.product_id
        required = product == target_product if target_product is not None else product in result.active_products
        # Both CREATEs run discovery. A covered ID still listed on the second
        # pass can use its durable exact relationship at the ordinary limit.
        if direct_slots and (
            candidate.pair in result.pending or not ordinary_slots and candidate.confirmed_pair and required
        ):
            direct_slots -= 1
        elif ordinary_slots:
            ordinary_slots -= 1
        else:
            result.mark_historical_unavailable(candidate)
            continue
        if target_product is None or product == target_product:
            groups.setdefault(product, []).append(candidate)
        elif candidate.row is None or not listed_ended(candidate.row):
            unrelated.append(candidate)
        else:
            result.mark_historical_unavailable(candidate)

    unproven = ()
    for index, group in enumerate(groups.values()):
        with budget.share_remaining(len(groups) - index):
            unproven += await _retain_historical_reads(
                client,
                factory,
                customer,
                result,
                group,
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
                reconcile_bound=reconcile_bound,
            )
    if unrelated:
        try:
            time_limit = min(_MAX_UNRELATED_HISTORY_SECONDS, budget.remaining_seconds() / 4)
            deadline = monotonic() + time_limit
            async with admission.operation(bound_scope=False, wait_for_slot=False) as history_budget:
                history_budget.limit_deadline(deadline, max_cleanup_seconds=time_limit / 2)
                unproven += await _retain_historical_reads(
                    client,
                    factory,
                    customer,
                    result,
                    unrelated,
                    budget=history_budget,
                    delegate=delegate,
                    work_claim=work_claim,
                    reconcile_bound=reconcile_bound,
                )
        except (PreflightDeadlineExceeded, PreflightSaturated):
            for candidate in unrelated:
                result.mark_historical_unavailable(candidate)
    return unproven


async def _retain_historical_reads(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    result: LateListing,
    candidates: list[ListedLateSubscription],
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    reconcile_bound: ObserveBoundPoint,
) -> tuple[Subscription, ...]:
    unproven = []
    for candidate in candidates:
        try:
            await budget.wait_for_idle()
            point = await _retain_listed_late_subscription(
                client,
                factory,
                customer,
                result,
                candidate,
                budget=budget,
                delegate=delegate,
                work_claim=work_claim,
                reconcile_bound=reconcile_bound,
            )
        except (PreflightDeadlineExceeded, PreflightCleanupPending, PreflightSaturated):
            result.mark_historical_unavailable(candidate)
            continue
        if candidate.bound or str(candidate.pair[0]) in result.handled_ids:
            continue
        if candidate.covered_by_tariff_check(point):
            continue
        if candidate.row is not None:
            unproven.append(candidate.row)
        if point is not None and point.subscription_id == candidate.pair[0]:
            unproven.append(point)
    return tuple(unproven)
