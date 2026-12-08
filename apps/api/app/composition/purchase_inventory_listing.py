"""Identify exactly which resolved purchase owns a customer LIST relationship."""

from collections.abc import Collection
from dataclasses import dataclass, field

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.late_inventory_rechecks import (
    LateSubscriptionRecheck,
    register_rechecks,
    reviewed_late_subscription_owners,
)
from app.domains.billing.late_purchase_cases import LateOwner, observed_late_owners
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
    bound: bool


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
    reviewed = reviewed_late_subscription_owners(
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
        reviewed_owner = reviewed.get(pair)
        if reviewed_owner is not None:
            if sub not in (None, reviewed_owner) or agreement not in (None, reviewed_owner):
                raise PurchaseInventoryIncomplete()
            agreement = reviewed_owner
        owner = agreement or sub
        bound = subscription_id in bound_ids
        if pair in queued:
            saved = queued[pair]
            if (
                agreement is None
                or (agreement.scope, agreement.audit_id) != (saved.scope, saved.audit_id)
                or sub not in (None, agreement)
                or agreement_id in held_agreements
            ):
                raise PurchaseInventoryIncomplete()
        if owner is None:
            continue
        confirmed = (
            agreement is not None
            and agreement_id not in held_agreements
            and (sub == agreement or reviewed_owner is not None or pair in queued)
        )
        row = by_pair.get(pair)
        if bound:
            if row is not None:
                result.bound_hints.add(subscription_id)
            if not confirmed or (pair not in queued and pair not in recheck_pairs):
                continue
        result.candidates.append(
            ListedLateSubscription(row, owner, confirmed, (int(subscription_id), int(agreement_id)), bound)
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
                )
            )
    if signals:
        result.pending = register_rechecks(factory, customer, pending=tuple(signals))
    return result
