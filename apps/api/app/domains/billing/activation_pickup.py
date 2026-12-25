"""Recheck first-activation coverage and preserve leases at reconciliation pickup."""

from datetime import datetime

from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.first_activation import widget_signal_at, widget_wakeup_is_covered
from app.domains.billing.first_activation_contracts import (
    ReconciliationQueuePayload,
    WidgetInventoryWait,
    inventory_is_running,
    inventory_key,
)
from app.domains.billing.paid_contracts import EffectiveState
from app.domains.billing.paid_deadlines import effective_deadline
from app.domains.billing.work_contracts import WorkAttemptOutcome, WorkClaim
from app.domains.identity.services.auth import as_utc
from app.infrastructure.queries import billing_reconciliation, billing_work
from app.models import (
    BillingProductAccessScope,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalSubscription,
)


def _live_inventory_wait(
    inventory: BillingWorkItem | None, now: datetime, signal_at: datetime
) -> WidgetInventoryWait | None:
    if (
        inventory is None
        or not inventory_is_running(inventory, now)
        or inventory.coalescing_key is None
        or inventory.lease_owner is None
        or as_utc(inventory.next_attempt_at) > signal_at
    ):
        return None
    return WidgetInventoryWait(
        key=inventory.coalescing_key, owner=inventory.lease_owner, generation=inventory.enqueue_generation
    )


def _has_current_grant(scope: BillingProductAccessScope, now: datetime) -> bool:
    deadline = effective_deadline(scope)
    if deadline is None or deadline <= now:
        return False
    state = EffectiveState.model_validate(scope.effective_access_document)
    return any(grant.product_id == scope.product_id for grant in state.grants)


def handle_activation_wakeup(
    db: Session,
    sub: ExternalSubscription,
    scope: BillingProductAccessScope,
    claim: WorkClaim,
    *,
    source_busy: bool,
) -> WorkAttemptOutcome | None:
    from app.domains.billing import work

    if source_busy:
        # A busy ordinary attempt keeps its source refusal without locking the queue.
        queued = ReconciliationQueuePayload.from_job(db.get(BillingWorkItem, claim.id))
        if (
            queued.wakeup_for_generation(claim.generation) is None
            and queued.signal_for_generation(claim.generation) is None
        ):
            return None
    row = work.verify_claim(db, claim)
    subscription_key = work.key(sub)
    if claim.kind != work.RECONCILIATION or row.coalescing_key != subscription_key:
        raise BillingRefused("billing_work_stale", 409)
    if row.enqueue_generation != claim.generation:
        return None
    payload = ReconciliationQueuePayload.from_job(row)
    signal = payload.signal_for_generation(claim.generation)
    wakeup = payload.wakeup_for_generation(claim.generation)
    if signal is None and wakeup is None:
        return None
    now = as_utc(billing_reconciliation.database_now(db))
    if signal is not None:
        ordinary_due = signal.ordinary_due_at
        if ordinary_due is None or ordinary_due <= now:
            return None
        covered = signal.covered_through is not None and signal.covered_through >= signal.latest_signal_at
        priority = signal.ordinary_priority
        signal_at = signal.latest_signal_at
        previous_wait = signal.inventory_wait
    else:
        assert wakeup is not None
        if wakeup.ordinary_check_due(now):
            row.payload_document = payload.model_copy(update={"widget_wakeup": None}).model_dump(mode="json")
            return None
        signal_at = widget_signal_at(db, sub, subscription_key, wakeup.window)
        if signal_at is None:
            return None
        ordinary_due, priority = wakeup.original_due_at, wakeup.original_priority
        previous_wait = wakeup.inventory_wait
        covered = (
            scope.primary_subscription_id is None
            and not source_busy
            and widget_wakeup_is_covered(db, sub, wakeup, payload.first_primary, now)
        )
        if scope.primary_subscription_id == sub.subscription_id and ordinary_due is not None:
            covered = _has_current_grant(scope, now)

    if covered:
        if ordinary_due is None:
            work.schedule_reconciliation(db, sub, claim, complete=True)
        else:
            work.finish(db, row, claim, due=ordinary_due, error=row.last_error_classification)
            row.priority = priority
            row.payload_document = payload.model_copy(
                update={"activation_wakeup": None, "widget_wakeup": None}
            ).model_dump(mode="json")
        return WorkAttemptOutcome.COMPLETED

    if scope.primary_subscription_id is not None:
        return None
    inventory = billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(sub))
    wait = _live_inventory_wait(inventory, now, signal_at)
    inventory_busy = wait is not None and previous_wait in (None, wait)
    if not inventory_busy and not (wakeup is not None and source_busy):
        return None
    if signal is not None:
        signal = signal.model_copy(update={"inventory_wait": wait})
    else:
        assert wakeup is not None
        wakeup = wakeup.model_copy(
            update={
                "inventory_wait": wait if inventory_busy else previous_wait,
                "source_wait_fence": sub.reconciliation_fencing_token if source_busy else None,
            }
        )
    row.payload_document = payload.model_copy(update={"activation_wakeup": signal, "widget_wakeup": wakeup}).model_dump(
        mode="json"
    )
    work.finish(db, row, claim, due=row.next_attempt_at, error=row.last_error_classification)
    return WorkAttemptOutcome.PARKED


def retain_widget_schedule(
    db: Session,
    sub: ExternalSubscription,
    row: BillingWorkItem | None,
    payload: ReconciliationQueuePayload,
    inventory_claim: WorkClaim | None,
    due: datetime,
) -> bool:
    """Merge a future follow-up into the Widget schedule on the caller's locked row."""
    if row is None or row.work_state not in (BillingWorkState.PENDING, BillingWorkState.RUNNING):
        return False
    wakeup = payload.wakeup_for_generation(row.enqueue_generation)
    if wakeup is None:
        return False
    signal_at = widget_signal_at(db, sub, billing_work.subscription_key(sub), wakeup.window)
    now = as_utc(billing_reconciliation.database_now(db))
    if signal_at is None or wakeup.ordinary_check_due(now):
        return False
    inventory_wait = wakeup.inventory_wait
    if inventory_claim is not None:
        # Only the verified inventory claim can establish an inventory wait before worker pickup.
        observed = _live_inventory_wait(db.get(BillingWorkItem, inventory_claim.id), now, signal_at)
        expected = WidgetInventoryWait(
            key=inventory_key(sub), owner=inventory_claim.owner, generation=inventory_claim.generation
        )
        if observed == expected and inventory_wait in (None, observed):
            inventory_wait = observed
    regular_due, regular_priority = wakeup.ordinary_schedule(due, 1)
    wakeup = wakeup.model_copy(
        update={
            "original_due_at": regular_due,
            "original_priority": regular_priority,
            "inventory_wait": inventory_wait,
        }
    )
    row.next_attempt_at = min(as_utc(row.next_attempt_at), regular_due)
    row.payload_document = payload.model_copy(update={"widget_wakeup": wakeup}).model_dump(mode="json")
    return True
