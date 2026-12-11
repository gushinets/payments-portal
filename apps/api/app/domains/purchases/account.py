"""Owned accepted purchases for the cabinet, independent of source availability."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.settings import Settings
from app.domains.billing.customers import authenticate
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import one_time_operations_ready
from app.domains.purchases.evidence import accepted
from app.infrastructure.queries import purchases as queries
from app.models import PurchaseIntentState


@dataclass(frozen=True)
class AccountPurchase:
    id: UUID
    product_id: str
    state: PurchaseIntentState
    created_at: datetime
    one_time_payment_ready: bool | None


def list_account_purchases(
    factory: SessionFactory, configuration: Settings, token: str, *, after: UUID | None, limit: int
) -> tuple[tuple[AccountPurchase, ...], UUID | None]:
    with factory() as db:
        user = authenticate(db, configuration, token)
        rows = queries.account_purchases(db, user.id, after=after, limit=limit + 1)
        page = [(row, accepted(row)) for row in rows[:limit]]
        preparing = tuple(
            row.purchase_intent_id
            for row, evidence in page
            if evidence.offer.one_time_amount is not None and row.state == PurchaseIntentState.PREPARING
        )
        operations = queries.preparing_payment_operations(db, preparing) if preparing else {}
        items: list[AccountPurchase] = []
        for row, evidence in page:
            ready = None
            if evidence.offer.one_time_amount is not None:
                ready = one_time_operations_ready(operations.get(row.purchase_intent_id, []))
            items.append(
                AccountPurchase(row.purchase_intent_id, evidence.selection.product_id, row.state, row.created_at, ready)
            )
        return tuple(items), items[-1].id if len(rows) > limit else None
