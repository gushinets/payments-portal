"""Identify exactly which resolved purchase owns a customer LIST relationship."""

from collections.abc import Collection
from dataclasses import dataclass, field

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.late_inventory_rechecks import LateSubscriptionRecheck, register_rechecks
from app.domains.billing.late_purchase_cases import LateOwner, known_late_subscription_pairs, observed_late_owners
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import PurchaseInventoryIncomplete
from app.integrations.lbx.financial import Subscription
from app.integrations.lbx.financial_points import subscription_list_signals_non_ended
from app.models import ExternalCreateOperationKind as Kind


@dataclass(frozen=True)
class ListedLateSubscription:
    row: Subscription | None
    owner: LateOwner
    confirmed_pair: bool
    pair: tuple[int, int]


@dataclass
class AttributedListing:
    candidates: list[ListedLateSubscription] = field(default_factory=list)
    pending: set[tuple[int, int]] = field(default_factory=set)
    bound_hints: set[str] = field(default_factory=set)
    owners: dict[tuple[Kind, str], LateOwner] = field(default_factory=dict)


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
    result = AttributedListing(owners=owners)
    possible = {}
    review_pairs = {}
    confirmed = set()
    for pair in pairs:
        subscription_id, agreement_id = pair
        sub = owners.get((Kind.SUBSCRIPTION, subscription_id))
        agreement = owners.get((Kind.AGREEMENT, agreement_id))
        owner = agreement or sub
        if pair in queued:
            saved = queued[pair]
            if (
                agreement is None
                or (agreement.scope, agreement.audit_id) != (saved.scope, saved.audit_id)
                or sub not in (None, agreement)
                or subscription_id in bound_ids
                or agreement_id in held_agreements
            ):
                raise PurchaseInventoryIncomplete()
            confirmed.add(pair)
        if owner is None:
            continue
        if subscription_id in bound_ids:
            result.bound_hints.add(subscription_id)
            continue
        possible[pair] = owner
        if agreement is not None and agreement_id not in held_agreements:
            if sub == agreement:
                confirmed.add(pair)
            elif sub is None and pair not in queued:
                review_pairs[pair] = agreement
    confirmed.update(known_late_subscription_pairs(factory, review_pairs))
    signals = []
    for pair, owner in possible.items():
        row = by_pair.get(pair)
        result.candidates.append(ListedLateSubscription(row, owner, pair in confirmed, (int(pair[0]), int(pair[1]))))
        if pair in confirmed and pair in recheck_pairs:
            if order is None:
                raise PurchaseInventoryIncomplete()
            signals.append(
                LateSubscriptionRecheck(
                    scope=owner.scope,
                    audit_id=owner.audit_id,
                    subscription_id=pair[0],
                    agreement_id=pair[1],
                    listed_order=order,
                )
            )
    if signals:
        result.pending = register_rechecks(factory, customer, pending=tuple(signals))
    return result
