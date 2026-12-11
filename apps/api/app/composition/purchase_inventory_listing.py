"""Identify exactly which resolved purchase owns a customer LIST relationship."""

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, NamedTuple

from app.composition.purchase_late_objects import (
    LateAgreementRead,
    LateSubscriptionCheck,
    read_inventory_agreement,
    retain_late_subscription,
    retain_open_late_agreement,
)
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.late_inventory_rechecks import (
    LateSubscriptionRecheck,
    acknowledge_point_recheck,
    register_rechecks,
    reviewed_late_relationship_owners,
)
from app.domains.billing.late_object_contracts import LateRead
from app.domains.billing.late_purchase_cases import (
    LateOwner,
    late_owner_by_agreement_number,
    observed_late_owners,
    terminal_inventory_history,
)
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.infrastructure.preflight import PreflightBudget, PreflightCleanupPending, PreflightDeadlineExceeded
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import LbxResponseInvalid
from app.integrations.lbx.financial import Agreement, Subscription, agreement_is_closed, subscription_lifecycle
from app.integrations.lbx.financial_points import subscription_list_signals_non_ended
from app.integrations.lbx.reconciliation import MAX_RELEVANT_SUBSCRIPTIONS
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle


@dataclass(frozen=True)
class ListedLateSubscription:
    row: Subscription | None
    owner: LateOwner
    confirmed_pair: bool
    pair: tuple[int, int]
    bound: bool
    proven_pair: bool = False

    @property
    def requires_tariff_check(self) -> bool:
        return str(self.pair[1]) != self.owner.agreement.provider_object_id

    def covered_by_tariff_check(self, point: Subscription | None) -> bool:
        if not self.requires_tariff_check:
            return False
        if self.row is not None:
            return point is None or point.tariff_id == self.row.tariff_id
        return point is not None and point.subscription_id == self.pair[0] and listed_ended(point)


@dataclass
class AttributedListing:
    candidates: list[ListedLateSubscription] = field(default_factory=list)
    pending: set[tuple[int, int]] = field(default_factory=set)
    bound_hints: set[str] = field(default_factory=set)
    owners: dict[tuple[Kind, str], LateOwner] = field(default_factory=dict)


@dataclass
class LateListing:
    verified: bool = False
    bound_hints: set[str] = field(default_factory=set)
    handled_ids: set[str] = field(default_factory=set)
    incomplete_products: set[str] = field(default_factory=set)
    historical_products: dict[tuple[int, int], str] = field(default_factory=dict)
    historical_reads: dict[tuple[int, int], ListedLateSubscription] = field(default_factory=dict)
    early_unproven_points: list[Subscription] = field(default_factory=list)
    owners: dict[tuple[Kind, str], LateOwner] = field(default_factory=dict)
    pending: set[tuple[int, int]] = field(default_factory=set)
    historical_slots: int = MAX_RELEVANT_SUBSCRIPTIONS
    active_products: set[str] = field(default_factory=set)

    def include(self, listing: AttributedListing) -> None:
        self.owners.update(listing.owners)
        self.bound_hints.update(listing.bound_hints)
        self.pending.update(listing.pending)

    def include_tariff_change(self, candidate: ListedLateSubscription, point: Subscription | None) -> None:
        if (
            candidate.requires_tariff_check
            and point is not None
            and point.subscription_id == candidate.pair[0]
            and not candidate.covered_by_tariff_check(point)
        ):
            self.early_unproven_points.append(point)

    def mark_historical_unavailable(self, candidate: ListedLateSubscription) -> None:
        product = candidate.owner.scope.product_id
        self.incomplete_products.add(product)
        if candidate.confirmed_pair and not candidate.requires_tariff_check:
            if candidate.row is not None and not candidate.bound:
                self.handled_ids.add(str(candidate.pair[0]))
            self.historical_products[candidate.pair] = product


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
    if agreement_is_closed(agreement):
        return True
    try:
        return subscription_lifecycle(point)[0] == Lifecycle.ENDED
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


def listed_ended(row: Subscription) -> bool:
    try:
        return subscription_lifecycle(row)[0] == Lifecycle.ENDED
    except LbxResponseInvalid:
        return False


def accept_listing(
    factory: SessionFactory,
    customer: CustomerOpen,
    rows: tuple[Subscription, ...],
    bound_ids: Collection[str],
    held_agreements: Collection[str],
    pending: tuple[LateSubscriptionRecheck, ...] = (),
) -> AttributedListing:
    by_pair = {(str(row.subscription_id), str(row.agreement_id)): row for row in rows}
    queued = {(item.subscription_id, item.agreement_id): item for item in pending}
    pairs = dict.fromkeys((*by_pair, *queued))
    keys = {key for sub, agreement in pairs for key in ((Kind.SUBSCRIPTION, sub), (Kind.AGREEMENT, agreement))}
    recheck_pairs = {pair for pair, row in by_pair.items() if subscription_list_signals_non_ended(row)}
    owners, order = observed_late_owners(factory, customer.customer_id, keys, ordered=bool(recheck_pairs))
    reviewed = reviewed_late_relationship_owners(
        factory,
        customer.customer_id,
        {
            (sub, agreement)
            for sub, agreement in pairs
            if agreement not in held_agreements
            and ((Kind.SUBSCRIPTION, sub) not in owners or (Kind.AGREEMENT, agreement) not in owners)
        },
    )
    result = AttributedListing(owners=owners)
    signals = []
    for pair in pairs:
        subscription_id, agreement_id = pair
        sub = owners.get((Kind.SUBSCRIPTION, subscription_id))
        agreement = owners.get((Kind.AGREEMENT, agreement_id))
        reviewed_pair = reviewed.get((Kind.SUBSCRIPTION, subscription_id, agreement_id))
        reviewed_owner = reviewed_pair
        reviewed_agreement = reviewed.get((Kind.AGREEMENT, agreement_id, agreement_id))
        if reviewed_owner is None and sub in (None, reviewed_agreement):
            # The earlier agreement point scopes the LIST hint. The new
            # subscription still needs an exact point before it can open a case.
            reviewed_owner = reviewed_agreement
        if reviewed_owner is not None:
            if any(item not in (None, reviewed_owner) for item in (sub, agreement, reviewed_agreement)):
                raise PurchaseInventoryIncomplete()
            agreement = reviewed_owner
        owner = agreement or sub
        bound = subscription_id in bound_ids
        saved = queued.get(pair)
        if saved is not None:
            if (
                agreement is None
                or (agreement.scope, agreement.audit_id) != (saved.scope, saved.audit_id)
                or sub not in (None, agreement)
                or agreement_id in held_agreements
            ):
                raise PurchaseInventoryIncomplete()
        if owner is None:
            continue
        proven_pair = agreement is not None and (
            sub == agreement or reviewed_pair is not None or (saved is not None and saved.has_proven_relationship)
        )
        confirmed = (
            agreement is not None
            and agreement_id not in held_agreements
            and (proven_pair or reviewed_owner is not None or saved is not None)
        )
        row = by_pair.get(pair)
        if bound:
            if row is not None:
                result.bound_hints.add(subscription_id)
            if not confirmed or (pair not in queued and pair not in recheck_pairs):
                continue
        result.candidates.append(
            ListedLateSubscription(row, owner, confirmed, (int(subscription_id), int(agreement_id)), bound, proven_pair)
        )
        if confirmed and pair in recheck_pairs:
            if order is None:
                raise PurchaseInventoryIncomplete()
            signals.append(
                LateSubscriptionRecheck(
                    scope=owner.scope,
                    audit_id=owner.audit_id,
                    subscription_id=pair[0],
                    agreement_id=pair[1],
                    listed_order=order,
                    relationship_proven=proven_pair,
                )
            )
    if signals:
        result.pending = register_rechecks(factory, customer, pending=tuple(signals))
    return result


async def disprove_listed_relationship(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    owner: LateOwner,
    listed_agreement_id: int,
    point: Subscription,
    witness: LateRead,
    point_at: datetime,
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
) -> bool:
    """Verify the actual agreement before covering an unproven LIST relationship."""
    agreement = await read_inventory_agreement(
        client,
        factory,
        customer,
        point.agreement_id,
        account_id=owner.scope.account_id,
        budget=budget,
        delegate=delegate,
    )
    if agreement is None or agreement.point.agreement_id != point.agreement_id or agreement.point.is_offer is not False:
        return False
    # A different agreement may itself belong to completed history. Retain that
    # evidence independently before covering the LIST hint.
    check = await retain_late_subscription(
        client,
        factory,
        customer,
        point,
        replace(witness, recheck_order=None),
        point_at,
        budget=budget,
        delegate=delegate,
        work_claim=work_claim,
        agreement_read=agreement,
    )
    if check is LateSubscriptionCheck.NO_HISTORICAL_OWNER:
        # Audited cases can also tie a noncanonical agreement ID to its original.
        if await delegate(
            reviewed_late_relationship_owners,
            factory,
            customer.customer_id,
            {(str(point.subscription_id), str(point.agreement_id))},
        ):
            return False
    elif check not in (LateSubscriptionCheck.PROVEN, LateSubscriptionCheck.NUMBER_MATCH):
        return False
    return await delegate(
        acknowledge_point_recheck,
        factory,
        customer,
        owner,
        str(listed_agreement_id),
        str(point.subscription_id),
        witness,
        point_at,
        work_claim,
        relationship_proven=False,
    )


async def match_unattributed_agreements(
    client: LbxServerClient,
    factory: SessionFactory,
    customer: CustomerOpen,
    rows: tuple[Subscription, ...],
    active_products: set[str],
    *,
    budget: PreflightBudget,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
) -> tuple[list[tuple[ListedLateSubscription, LateAgreementRead]], set[str]]:
    """Check unfamiliar LIST relationships against audited agreement numbers."""
    if not rows:
        return [], set()
    history = await delegate(terminal_inventory_history, factory, customer.customer_id)
    if history is None:
        return [], set()
    account_id, history_products = history
    products = active_products & history_products
    groups: dict[int, list[Subscription]] = {}
    for row in rows[:MAX_RELEVANT_SUBSCRIPTIONS]:
        groups.setdefault(row.agreement_id, []).append(row)
    incomplete = set(products) if len(rows) > MAX_RELEVANT_SUBSCRIPTIONS else set()
    candidates = []
    for index, (agreement_id, subscriptions) in enumerate(groups.items()):
        try:
            with budget.share_remaining(len(groups) - index + 1):
                await budget.wait_for_idle()
                read = await read_inventory_agreement(
                    client, factory, customer, agreement_id, account_id=account_id, budget=budget, delegate=delegate
                )
        except (PreflightDeadlineExceeded, PreflightCleanupPending):
            incomplete.update(products)
            continue
        if read is None or read.point.agreement_id != agreement_id or not read.point.agreement_number:
            incomplete.update(products)
            continue
        owner = await delegate(
            late_owner_by_agreement_number, factory, customer.customer_id, read.point.agreement_number
        )
        if owner is None:
            continue
        try:
            await retain_open_late_agreement(
                factory, customer, read, delegate=delegate, owner=owner, work_claim=work_claim
            )
        except LbxResponseInvalid:
            incomplete.add(owner.scope.product_id)
        # The agreement point has already been handled. Each subscription still
        # needs its own exact read and original-relationship proof.
        candidates.extend(
            (
                ListedLateSubscription(row, owner, False, (row.subscription_id, agreement_id), False),
                LateAgreementRead(read.point),
            )
            for row in subscriptions
        )
    return candidates, incomplete
