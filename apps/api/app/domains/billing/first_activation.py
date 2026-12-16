"""First activation status and Widget reconciliation handoff."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.first_activation_contracts import (
    ActivationDecision,
    ActivationWindowKey,
    FirstPrimaryAttempt,
    InventoryAttempt,
    InventorySourceProof,
    ReconciliationAttempt,
    ReconciliationQueuePayload,
    ActivationWakeup,
    WidgetInventoryCoverage,
    WidgetInventoryWait,
    WidgetReconciliationWakeup,
    inventory_is_running,
    inventory_key as inventory_key,
)
from app.domains.billing.paid_contracts import EffectiveState
from app.domains.billing.paid_deadlines import effective_deadline
from app.domains.billing.work_contracts import WorkAttemptOutcome, WorkClaim
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.widget_activation_window import (
    CLOSING_GRACE,
    WidgetActivationCompletionReason,
    WidgetActivationWindow,
)
from app.infrastructure.queries import billing_reconciliation, billing_work
from app.models import (
    BillingProductAccessScope,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalSubscription,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)


def _reusable_subscription_source(db: Session, subscription: ExternalSubscription, now: datetime) -> bool:
    return (
        subscription.commercial_access_status == Commercial.ELIGIBLE
        and subscription.lifecycle_status == Lifecycle.ACTIVE
        and subscription.financial_access_status == Financial.ALLOWED
        and as_utc(subscription.projection_valid_until) > now
        and not billing_reconciliation.open_reviews(db, subscription.subscription_id)
    )


def hint_reconciliation(
    db: Session,
    sub: ExternalSubscription,
    *,
    window: ActivationWindowKey | None = None,
    receipt_id: UUID | None = None,
    received_at: datetime | None = None,
    coalesce_signals: bool = False,
) -> ActivationDecision:
    """Attach both signals to the exact subscription even when its worker owns the lease."""
    from app.domains.billing import work

    row = billing_work.by_key(db, work.RECONCILIATION, work.key(sub), lock=True)
    payload = ReconciliationQueuePayload.from_job(row)
    now = as_utc(billing_reconciliation.database_now(db))
    if row is not None and row.work_state == BillingWorkState.INVALID:
        return ActivationDecision.IGNORED
    coverage = payload.first_activation_inventory
    combined = coalesce_signals or receipt_id is not None or payload.activation_wakeup is not None
    if combined and coverage is not None and _reusable_activation_inventory(db, sub, coverage, now):
        return ActivationDecision.INVENTORY
    legacy = payload.widget_wakeup
    if combined and legacy is not None and widget_wakeup_is_covered(db, sub, legacy, payload.first_primary, now):
        return ActivationDecision.INVENTORY

    signal = payload.activation_wakeup
    pending = row is not None and row.work_state == BillingWorkState.PENDING
    ordinary_due = as_utc(row.next_attempt_at) if pending else None
    advance = ordinary_due is not None and ordinary_due > now
    if combined:
        join = row is not None and (
            row.work_state == BillingWorkState.RUNNING or (pending and (legacy is not None or not advance))
        )
        generation = row.enqueue_generation + int(not join) if row is not None else 0
        signal_at = received_at or now
        if signal is None:
            widget_at = _widget_signal_at(db, sub, work.key(sub), legacy.window) if legacy else None
            signal = ActivationWakeup(
                receipt_id=receipt_id,
                received_at=received_at,
                generation=generation,
                latest_signal_at=max(signal_at, widget_at) if widget_at is not None else signal_at,
                widget_window=legacy.window if legacy else window,
                ordinary_due_at=legacy.original_due_at if legacy else ordinary_due if advance else None,
                ordinary_priority=legacy.original_priority if legacy else row.priority if row else 1,
            )
        else:
            updates = {
                "latest_signal_at": max(signal_at, signal.latest_signal_at),
                "widget_window": window or signal.widget_window,
            }
            if receipt_id is not None:
                updates.update(receipt_id=receipt_id, received_at=signal_at)
            signal = signal.model_copy(update=updates)
            if not join:
                signal = signal.model_copy(update={"generation": generation})
        payload = payload.model_copy(update={"activation_wakeup": signal, "widget_wakeup": None})
        if join and row is not None:
            row.payload_document = payload.model_dump(mode="json")
            return ActivationDecision.JOINED
        work.enroll_subscription(db, sub, hint=row is not None, payload=payload)
        return ActivationDecision.ADVANCED

    assert window is not None
    # Keep the in-flight ANY-897 representation readable. A later webhook can
    # absorb this wakeup without taking over the preceding attempt or its schedule.
    if row is None or not pending or advance:
        wakeup = WidgetReconciliationWakeup(
            window=window,
            generation=row.enqueue_generation + 1 if row is not None else 0,
            running_attempt=ReconciliationAttempt(generation=row.enqueue_generation, number=row.attempt_count)
            if row is not None and row.work_state == BillingWorkState.RUNNING
            else None,
            original_due_at=ordinary_due,
            original_priority=row.priority if row is not None else 1,
        )
        payload = payload.model_copy(update={"widget_wakeup": wakeup})
    work.enroll_subscription(db, sub, hint=row is not None, payload=payload)
    return ActivationDecision.ADVANCED


def _reusable_activation_inventory(
    db: Session, subscription: ExternalSubscription, coverage: WidgetInventoryCoverage, now: datetime
) -> bool:
    if (
        subscription.reconciliation_fencing_token != coverage.source.subscription_fence
        or not _reusable_subscription_source(db, subscription, now)
    ):
        return False
    inventory = billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(subscription))
    if inventory is None or (inventory.work_item_id, inventory.enqueue_generation) != (
        coverage.work_item_id,
        coverage.source.generation,
    ):
        return False
    return (inventory.attempt_count == coverage.attempt and inventory_is_running(inventory, now)) or (
        inventory.attempt_count + 1 == coverage.attempt
        and inventory.work_state in (BillingWorkState.PENDING, BillingWorkState.RUNNING)
        and as_utc(inventory.next_attempt_at) <= now
    )


def settle_activation_wakeup(
    row: BillingWorkItem,
    payload: ReconciliationQueuePayload,
    claim: WorkClaim,
    *,
    now: datetime,
    due: datetime,
    priority: int,
    covered: bool,
) -> None:
    signal = payload.activation_wakeup
    assert signal is not None
    if row.enqueue_generation == signal.generation:
        if signal.ordinary_due_at is not None and signal.ordinary_due_at > claim.started_at:
            due = min(due, signal.ordinary_due_at)
            priority = max(priority, signal.ordinary_priority)
        row.next_attempt_at, row.priority = (due, priority) if covered else (now, 1)
        if not covered:
            signal = signal.model_copy(update={"ordinary_due_at": due, "ordinary_priority": priority})
    # A newer independent enrollment owns the due time and priority.
    row.payload_document = payload.model_copy(update={"activation_wakeup": None if covered else signal}).model_dump(
        mode="json"
    )


def reusable_first_primary(
    db: Session,
    subscription: ExternalSubscription,
    link: FirstPrimaryAttempt | None,
    window: ActivationWindowKey,
    now: datetime,
) -> bool:
    if (
        link is None
        or link.purchase_id != subscription.purchase_intent_id
        or link.window != window
        or not _reusable_subscription_source(db, subscription, now)
    ):
        return False
    if (
        link.inventory_proof is not None
        and subscription.reconciliation_fencing_token != link.inventory_proof.subscription_fence
    ):
        return False
    inventory = billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(subscription))
    return link.phase(inventory, now) is not None


def _reusable_widget_inventory(
    db: Session,
    subscription: ExternalSubscription,
    coverage: WidgetInventoryCoverage,
    now: datetime,
) -> bool:
    if (
        subscription.reconciliation_fencing_token != coverage.source.subscription_fence
        or not _reusable_subscription_source(db, subscription, now)
    ):
        return False
    inventory = billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(subscription))
    return (
        inventory is not None
        and (inventory.work_item_id, inventory.attempt_count, inventory.enqueue_generation)
        == (coverage.work_item_id, coverage.attempt, coverage.source.generation)
        and inventory_is_running(inventory, now)
    )


def widget_wakeup_is_covered(
    db: Session,
    subscription: ExternalSubscription,
    wakeup: WidgetReconciliationWakeup,
    first_primary: FirstPrimaryAttempt | None,
    now: datetime,
) -> bool:
    if (
        wakeup.running_attempt is None
        and wakeup.original_due_at is not None
        and wakeup.inventory_coverage is not None
        and _reusable_widget_inventory(db, subscription, wakeup.inventory_coverage, now)
    ):
        return True
    return (
        first_primary is not None
        and (wakeup.running_attempt is None or first_primary.reconciliation_attempt == wakeup.running_attempt)
        and reusable_first_primary(db, subscription, first_primary, wakeup.window, now)
    )


def _widget_signal_at(
    db: Session, sub: ExternalSubscription, subscription_key: str, window_key: ActivationWindowKey
) -> datetime | None:
    widget = billing_work.by_key(db, BillingWorkKind.WIDGET_ACTIVATION_CHECK, subscription_key)
    if widget is None or ActivationWindowKey.from_job(widget) != window_key:
        return None
    try:
        window = WidgetActivationWindow.from_work(widget)
    except ValueError:
        return None
    completion = window.completion
    if (
        window.purchase_id != sub.purchase_intent_id
        or completion is None
        or completion.reason != WidgetActivationCompletionReason.ACTIVATION_DETECTED
    ):
        return None
    return completion.at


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


def handle_widget_wakeup(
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
        if queued.wakeup_for_generation(claim.generation) is None:
            return None
    row = work.verify_claim(db, claim)
    subscription_key = work.key(sub)
    if claim.kind != work.RECONCILIATION or row.coalescing_key != subscription_key:
        raise BillingRefused("billing_work_stale", 409)
    payload = ReconciliationQueuePayload.from_job(row)
    wakeup = payload.wakeup_for_generation(row.enqueue_generation)
    if wakeup is None or row.enqueue_generation != claim.generation:
        return None
    now = as_utc(billing_reconciliation.database_now(db))
    if wakeup.ordinary_check_due(now):
        row.payload_document = payload.model_copy(update={"widget_wakeup": None}).model_dump(mode="json")
        return None
    signal_at = _widget_signal_at(db, sub, subscription_key, wakeup.window)
    if signal_at is None:
        return None

    covered = False
    if scope.primary_subscription_id is None:
        covered = not source_busy and widget_wakeup_is_covered(db, sub, wakeup, payload.first_primary, now)
    elif scope.primary_subscription_id == sub.subscription_id and wakeup.original_due_at is not None:
        # A committed first grant covers the wakeup independently of the source lease.
        deadline = effective_deadline(scope)
        covered = (
            deadline is not None
            and deadline > now
            and any(
                grant.product_id == scope.product_id
                for grant in EffectiveState.model_validate(scope.effective_access_document).grants
            )
        )
    if not covered:
        if scope.primary_subscription_id is not None:
            return None
        live_inventory = billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, inventory_key(sub))
        current_wait = _live_inventory_wait(live_inventory, now, signal_at)
        inventory_busy = current_wait is not None and wakeup.inventory_wait in (None, current_wait)
        if not source_busy and not inventory_busy:
            return None
        wakeup = wakeup.model_copy(
            update={
                "inventory_wait": current_wait if inventory_busy else wakeup.inventory_wait,
                "source_wait_fence": sub.reconciliation_fencing_token if source_busy else None,
            }
        )
        row.payload_document = payload.model_copy(update={"widget_wakeup": wakeup}).model_dump(mode="json")
        work.finish(db, row, claim, due=row.next_attempt_at, error=row.last_error_classification)
        return WorkAttemptOutcome.PARKED

    if wakeup.original_due_at is None:
        work.schedule_reconciliation(db, sub, claim, complete=True)
    else:
        work.finish(db, row, claim, due=wakeup.original_due_at, error=row.last_error_classification)
        row.priority = wakeup.original_priority
        row.payload_document = payload.model_copy(update={"widget_wakeup": None}).model_dump(mode="json")
    return WorkAttemptOutcome.COMPLETED


def retain_widget_schedule(
    db: Session, sub: ExternalSubscription, subscription_key: str, inventory_claim: WorkClaim | None, due: datetime
) -> bool:
    """Merge a future follow-up into the schedule suspended by a Widget wakeup."""
    # The locked read refreshes the ORM row, so flush any pending schedule updates first.
    db.flush()
    row = billing_work.by_key(db, BillingWorkKind.SUBSCRIPTION_RECONCILIATION, subscription_key, lock=True)
    if row is None or row.work_state not in (BillingWorkState.PENDING, BillingWorkState.RUNNING):
        return False
    payload = ReconciliationQueuePayload.from_job(row)
    wakeup = payload.wakeup_for_generation(row.enqueue_generation)
    if wakeup is None:
        return False
    signal_at = _widget_signal_at(db, sub, subscription_key, wakeup.window)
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


def _cabinet_inventory_link(
    window: WidgetActivationWindow,
    window_key: ActivationWindowKey,
    previous: FirstPrimaryAttempt | None,
    inventory: InventoryAttempt,
    reconciliation_window: ActivationWindowKey | None,
    reconciliation_attempt: ReconciliationAttempt | None,
) -> FirstPrimaryAttempt | None:
    completion = window.completion
    if completion is None or reconciliation_attempt is None:
        inventory_at = inventory.started_at if inventory.started_at is not None else inventory.queued_at
        belongs = inventory_at < window.deadline_at + CLOSING_GRACE
    else:
        belongs = reconciliation_window == window_key
    if not belongs:
        return None
    if inventory.source_proof is not None:
        if previous is not None and (previous.window, previous.work_item_id) != (window_key, inventory.work_item_id):
            previous = None
        if previous is not None and previous.attempt == inventory.attempt:
            # Preserve the reconciliation that queued this attempt for covered Widget wakeups.
            reconciliation_attempt = previous.reconciliation_attempt
        elif completion is not None and (
            inventory.queued_at > completion.at or (previous is not None and previous.attempt < inventory.attempt)
        ):
            # A reclaimed job can retain its original due time after the linked attempt expires.
            return None
    return FirstPrimaryAttempt(
        purchase_id=window.purchase_id,
        window=window_key,
        work_item_id=inventory.work_item_id,
        attempt=inventory.attempt,
        queued_at=inventory.queued_at,
        reconciliation_attempt=reconciliation_attempt,
        inventory_proof=inventory.source_proof,
    )


def record_first_activation_inventory(
    db: Session,
    *,
    subscription_key: str,
    purchase_id: UUID,
    inventory: InventoryAttempt,
    reconciliation_window: ActivationWindowKey | None,
    reconciliation_attempt: ReconciliationAttempt | None,
    subscription_fence: int,
) -> None:
    # schedule_reconciliation already owns this row in the same transaction.
    job = billing_work.by_key(db, BillingWorkKind.SUBSCRIPTION_RECONCILIATION, subscription_key)
    if job is None:
        return
    payload = ReconciliationQueuePayload.from_job(job)
    inventory_row = db.get(BillingWorkItem, inventory.work_item_id)
    if inventory_row is not None:
        source = inventory.source_proof or InventorySourceProof(
            generation=inventory_row.enqueue_generation, subscription_fence=subscription_fence
        )
        coverage = WidgetInventoryCoverage(
            work_item_id=inventory.work_item_id, attempt=inventory.attempt, source=source
        )
        payload = payload.model_copy(update={"first_activation_inventory": coverage})
        job.payload_document = payload.model_dump(mode="json")

    # The user lock stabilizes the window definition. A claim can lock the Widget row without changing it.
    widget = billing_work.by_key(db, BillingWorkKind.WIDGET_ACTIVATION_CHECK, subscription_key)
    if widget is None:
        return
    try:
        window = WidgetActivationWindow.from_work(widget)
    except ValueError:
        return
    if window.purchase_id != purchase_id:
        return
    completion = window.completion
    if completion is not None and completion.reason != WidgetActivationCompletionReason.ACTIVATION_DETECTED:
        return
    window_key = ActivationWindowKey.from_job(widget)
    wakeup = payload.widget_wakeup
    # Inventory that was already due can cover a pending Widget wakeup even if the cabinet's linked attempt ended.
    if (
        wakeup is not None
        and wakeup.window == window_key
        and wakeup.generation == job.enqueue_generation
        and wakeup.running_attempt is None
        and wakeup.original_due_at is not None
        and completion is not None
        and inventory.queued_at <= completion.at
        and inventory.source_proof is not None
    ):
        coverage = WidgetInventoryCoverage(
            work_item_id=inventory.work_item_id,
            attempt=inventory.attempt,
            source=inventory.source_proof,
        )
        wakeup = wakeup.model_copy(update={"inventory_coverage": coverage})
    link = None
    if reconciliation_attempt is None or completion is None or not payload.was_reclaimed_since(completion.at):
        link = _cabinet_inventory_link(
            window, window_key, payload.first_primary, inventory, reconciliation_window, reconciliation_attempt
        )
    if link is not None or wakeup is not payload.widget_wakeup:
        job.payload_document = payload.model_copy(
            update={"first_primary": link if link is not None else payload.first_primary, "widget_wakeup": wakeup}
        ).model_dump(mode="json")
