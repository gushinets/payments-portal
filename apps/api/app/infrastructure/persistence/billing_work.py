"""Atomic recurring-work upsert mechanics; caller owns the transaction."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import case, false, func, or_, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import BillingWorkItem, BillingWorkKind, BillingWorkState

RECURRING_INDEX = (
    "work_kind IN ('subscription_reconciliation', 'subscription_trust_expiry', "
    "'billing_enrollment_sweep', 'customer_inventory', 'external_create_deadline', "
    f"'{BillingWorkKind.ACCESS_INVALIDATION.value}', '{BillingWorkKind.ALLOWANCE_EXHAUSTION.value}')"
)


def coalesce(
    db: Session,
    *,
    kind: str,
    key: str,
    scope_kind: str,
    reference: str,
    due: datetime,
    priority: int,
    payload: dict | None,
    hint: bool = False,
    replace_deadline: bool = False,
    revive_completed: bool = False,
    recipient_id: str | None = None,
) -> None:
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(BillingWorkItem).values(
        work_item_id=uuid4(),
        work_kind=kind,
        scope_kind=scope_kind,
        scope_reference=reference,
        recipient_id=recipient_id,
        coalescing_key=key,
        payload_schema_version="billing-work:v1",
        payload_document={} if payload is None else payload,
        priority=priority,
        next_attempt_at=due,
        work_state="pending",
        enqueue_generation=0,
        attempt_count=0,
    )
    table = BillingWorkItem.__table__.c
    updates = {
        "updated_at": func.now(),
        "work_state": case((table.work_state == "completed", "pending"), else_=table.work_state),
        "next_attempt_at": due
        if replace_deadline
        else case(
            (or_(table.work_state == "completed", table.next_attempt_at > due), due), else_=table.next_attempt_at
        ),
        "enqueue_generation": table.enqueue_generation + 1,
        "priority": priority,
    }
    if payload is not None:
        updates["payload_document"] = payload
    statement = statement.on_conflict_do_update(
        index_elements=["work_kind", "coalescing_key"],
        index_where=text(RECURRING_INDEX),
        set_=updates,
        where=or_(
            table.payload_document != payload if payload is not None else false(),
            table.next_attempt_at != due,
            (table.work_state == "completed") & revive_completed,
        )
        if replace_deadline
        else None
        if hint
        else table.work_state == "completed",
    )
    db.execute(statement)


def ensure_recovery(db: Session, operation_id: str, due: datetime, *, bound: bool = False) -> None:
    """Preserve receipt payload and send lease when repairing a missing queue row."""
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(
        insert(BillingWorkItem)
        .values(
            work_item_id=uuid4(),
            work_kind="external_create_recovery",
            scope_kind="create_operation",
            scope_reference=operation_id,
            coalescing_key=operation_id,
            payload_schema_version="billing-recovery:v1",
            payload_document={},
            priority=0,
            next_attempt_at=due,
            work_state=BillingWorkState.DONE if bound else BillingWorkState.PENDING,
            enqueue_generation=0,
            attempt_count=0,
        )
        .on_conflict_do_nothing(
            index_elements=["coalescing_key"],
            index_where=text("work_kind = 'external_create_recovery'"),
        )
    )
