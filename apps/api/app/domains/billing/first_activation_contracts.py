"""First-activation event correlation and durable queue metadata."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.domains.billing.work_contracts import WorkClaim
from app.domains.identity.services.auth import as_utc
from app.models import BillingWorkItem, BillingWorkState, ExternalSubscription


class ActivationDecision(StrEnum):
    IGNORED = "ignored"
    INVENTORY = "inventory"
    JOINED = "joined"
    ADVANCED = "advanced"
    DUPLICATE = "duplicate"


class ActivationPair(BaseModel):
    agreement_id: int = Field(strict=True, gt=0, lt=10**20)
    subscription_id: int = Field(strict=True, gt=0, lt=10**20)


class ActivationWindowKey(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    work_item_id: UUID
    generation: int

    @classmethod
    def from_job(cls, job: BillingWorkItem) -> "ActivationWindowKey":
        return cls(work_item_id=job.work_item_id, generation=job.enqueue_generation)


class InventorySourceProof(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    generation: int
    subscription_fence: int


@dataclass(frozen=True)
class InventoryAttempt:
    work_item_id: UUID
    attempt: int
    queued_at: datetime
    source_proof: InventorySourceProof | None = None
    started_at: datetime | None = None

    @classmethod
    def from_claim(cls, row: BillingWorkItem, claim: WorkClaim, subscription_fence: int) -> "InventoryAttempt | None":
        if row.enqueue_generation != claim.generation:
            return None
        return cls(
            work_item_id=row.work_item_id,
            attempt=row.attempt_count,
            # The queue keeps this due time while a worker owns the attempt.
            queued_at=as_utc(row.next_attempt_at),
            source_proof=InventorySourceProof(generation=claim.generation, subscription_fence=subscription_fence),
            started_at=claim.started_at,
        )


class ReconciliationAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    generation: int
    number: int

    @classmethod
    def from_claim(cls, row: BillingWorkItem, claim: WorkClaim) -> "ReconciliationAttempt":
        return cls(generation=claim.generation, number=row.attempt_count)


class FirstPrimaryAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    purchase_id: UUID
    window: ActivationWindowKey
    work_item_id: UUID
    attempt: int
    queued_at: AwareDatetime
    reconciliation_attempt: ReconciliationAttempt | None
    inventory_proof: InventorySourceProof | None = Field(default=None, exclude_if=lambda value: value is None)

    def phase(self, inventory: BillingWorkItem | None, now: datetime) -> BillingWorkState | None:
        if inventory is None or inventory.work_item_id != self.work_item_id:
            return None
        if self.inventory_proof is not None and inventory.enqueue_generation != self.inventory_proof.generation:
            return None
        if inventory.attempt_count == self.attempt:
            if inventory_is_running(inventory, now):
                return BillingWorkState.RUNNING
        elif inventory.attempt_count + 1 == self.attempt and inventory.work_state in (
            BillingWorkState.PENDING,
            BillingWorkState.RUNNING,
        ):
            # An older inventory claim can still be running when hint_inventory advances its generation.
            return BillingWorkState.PENDING
        return None


class WidgetInventoryCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    work_item_id: UUID
    attempt: int
    source: InventorySourceProof


class WidgetInventoryWait(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    owner: str
    generation: int


class WidgetReconciliationWakeup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    window: ActivationWindowKey
    generation: int
    running_attempt: ReconciliationAttempt | None
    original_due_at: AwareDatetime | None
    original_priority: int
    inventory_coverage: WidgetInventoryCoverage | None = Field(default=None, exclude_if=lambda value: value is None)
    inventory_wait: WidgetInventoryWait | None = Field(default=None, exclude_if=lambda value: value is None)
    source_wait_fence: int | None = Field(default=None, exclude_if=lambda value: value is None)

    def ordinary_schedule(self, due: datetime, priority: int) -> tuple[datetime, int]:
        if self.original_due_at is None:
            return due, priority
        return min(self.original_due_at, due), max(self.original_priority, priority)

    def ordinary_check_due(self, at: datetime | None) -> bool:
        return at is not None and self.original_due_at is not None and self.original_due_at <= as_utc(at)


class ActivationWakeup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: UUID | None
    received_at: AwareDatetime | None
    generation: int
    latest_signal_at: AwareDatetime
    widget_window: ActivationWindowKey | None
    ordinary_due_at: AwareDatetime | None
    ordinary_priority: int
    covered_through: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)
    followup_due_at: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)
    inventory_wait: WidgetInventoryWait | None = Field(default=None, exclude_if=lambda value: value is None)

    def covered(self, read_started_at: datetime | None, first_primary_proof: bool) -> bool:
        return first_primary_proof or (read_started_at is not None and read_started_at >= self.latest_signal_at)


class FirstActivationInventory(WidgetInventoryCoverage):
    # Retain the covered signal only until the linked inventory applies its own proof.
    activation: ActivationWakeup | None = Field(default=None, exclude_if=lambda value: value is None)


class ReconciliationQueuePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    first_primary: FirstPrimaryAttempt | None = Field(default=None, exclude_if=lambda value: value is None)
    widget_wakeup: WidgetReconciliationWakeup | None = Field(default=None, exclude_if=lambda value: value is None)
    activation_wakeup: ActivationWakeup | None = Field(default=None, exclude_if=lambda value: value is None)
    first_activation_inventory: FirstActivationInventory | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    last_reclaimed_at: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)

    def with_inventory_activation(self, row: BillingWorkItem, claim: WorkClaim) -> "ReconciliationQueuePayload":
        """Use the same settlement path even if the next check has already been picked up."""
        inventory = self.first_activation_inventory
        if (
            inventory is not None
            and inventory.work_item_id == claim.id
            and inventory.source.generation == claim.generation
            and inventory.activation is not None
            and inventory.activation.generation == row.enqueue_generation
            and self.activation_wakeup is None
            and self.widget_wakeup is None
        ):
            return self.model_copy(update={"activation_wakeup": inventory.activation})
        return self

    def wakeup_for_generation(self, generation: int) -> WidgetReconciliationWakeup | None:
        wakeup = self.widget_wakeup
        return wakeup if wakeup is not None and wakeup.generation == generation else None

    def signal_for_generation(self, generation: int) -> ActivationWakeup | None:
        signal = self.activation_wakeup
        return signal if signal is not None and signal.generation == generation else None

    def activation_schedule(self, generation: int) -> tuple[ActivationWindowKey | None, datetime | None]:
        signal = self.signal_for_generation(generation)
        if signal is not None:
            return signal.widget_window, signal.ordinary_due_at
        wakeup = self.wakeup_for_generation(generation)
        return (wakeup.window, wakeup.original_due_at) if wakeup is not None else (None, None)

    def window_for_attempt(
        self, generation: int, attempt: ReconciliationAttempt, *, source_claimed_at: datetime
    ) -> ActivationWindowKey | None:
        # Capture the Widget link before applying the read consumes the trigger.
        wakeup = self.wakeup_for_generation(generation)
        if wakeup and (wakeup.generation == attempt.generation or wakeup.running_attempt == attempt):
            return wakeup.window
        signal = self.activation_wakeup
        if signal is not None and (signal.ordinary_due_at is None or source_claimed_at < signal.ordinary_due_at):
            return signal.widget_window
        return None

    def wakeup_supersedes_attempt(self, job: BillingWorkItem) -> bool:
        wakeup = self.wakeup_for_generation(job.enqueue_generation)
        prior = wakeup.running_attempt if wakeup is not None else None
        return prior is not None and prior.generation < job.enqueue_generation and prior.number == job.attempt_count

    def was_reclaimed_since(self, handoff_at: datetime) -> bool:
        return self.last_reclaimed_at is not None and self.last_reclaimed_at >= handoff_at

    @classmethod
    def from_job(cls, job: BillingWorkItem | None) -> "ReconciliationQueuePayload":
        if job is not None and job.payload_schema_version == "billing-work:v1":
            try:
                return cls.model_validate(job.payload_document)
            except ValidationError:
                pass
        return cls()


def inventory_is_running(inventory: BillingWorkItem, now: datetime) -> bool:
    return (
        inventory.work_state == BillingWorkState.RUNNING
        and inventory.lease_expires_at is not None
        and as_utc(inventory.lease_expires_at) > now
    )


def inventory_key(subscription: ExternalSubscription) -> str:
    return f"{subscription.external_billing_account_id}:{subscription.customer_id}"
