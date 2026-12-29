"""Provider-neutral proof handed from Integration to shared Application apply."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, Field, StrictBool, StrictStr, with_config

from app.domains.billing.contracts import BillingRefused, CustomerOpen
from app.domains.billing.financial_point import FinancialPoint
from app.domains.billing.paid_cycles import CalendarEvidence
from app.domains.billing.work_contracts import WorkAttemptOutcome
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import Purchase
from app.models import (
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.domains.purchases.contracts import AcceptedPurchase
    from app.models import BillingStateObservation, ExternalSubscription

SUBSCRIPTION_RECONCILIATION_BUSY = "subscription_reconciliation_busy"
RECONCILIATION_SCHEMA = "subscription-reconciliation:v2"
RECONCILIATION_READ_SCHEMAS = ("subscription-reconciliation:v1", RECONCILIATION_SCHEMA)


class CommercialProof(StrEnum):
    MATCH = "COMPLETE_MATCH"
    MISMATCH = "COMPLETE_MISMATCH"
    INCOMPLETE = "INCOMPLETE"


class IdentityProof(StrEnum):
    MATCH = "match"
    CONFLICT = "conflict"
    INCOMPLETE = "incomplete"


def _iso_payment_day(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected canonical payment date")
    return value


@with_config(ConfigDict(extra="forbid"))
@dataclass(frozen=True)
class OneTimeSettlement:
    payment_id: Annotated[int, Field(strict=True, gt=0)]
    charge_id: Annotated[int, Field(strict=True, gt=0)]
    service_id: Annotated[int, Field(strict=True, gt=0)]
    paid_on: Annotated[StrictStr, AfterValidator(_iso_payment_day)]
    reversed: StrictBool


class SubscriptionLifecycleReason(StrEnum):
    WAITING = "waiting"
    INACTIVE = "inactive"
    ACTIVE = "active"
    FINANCIAL_BLOCK = "financial_block"
    ADMINISTRATIVE_BLOCK = "administrative_block"
    ENDED = "ended"


@dataclass(frozen=True)
class SubscriptionCandidateSubject:
    """Original possible-send candidate; no canonical local subscription yet."""

    purchase: Purchase
    customer: CustomerOpen
    agreement_id: str
    agreement_key: str
    provider_subscription_id: str
    subscription_key: str | None = None


@dataclass(frozen=True)
class ReconciliationSubject:
    subscription_id: UUID
    purchase: Purchase
    customer: CustomerOpen
    agreement_id: str
    agreement_key: str
    provider_subscription_id: str
    owner: str
    fence: int
    lease_expires_at: datetime
    claimed_at: datetime

    def accepts_read(
        self, subscription: "ExternalSubscription", started_at: datetime, finished_at: datetime, now: datetime
    ) -> bool:
        """Check a source read against the current locked subscription lease."""
        lease_expires_at = subscription.reconciliation_lease_expires_at
        return (
            subscription.reconciliation_lease_owner == self.owner
            and subscription.reconciliation_fencing_token == self.fence
            and lease_expires_at is not None
            and as_utc(lease_expires_at) > now
            and self.claimed_at <= started_at <= finished_at <= now
            and finished_at < self.lease_expires_at
        )


@dataclass(frozen=True)
class SubscriptionProof:
    read_started_at: datetime
    read_finished_at: datetime
    identity: IdentityProof
    commercial: CommercialProof
    lifecycle: Lifecycle | None
    financial: Financial | None
    calendar: dict[str, str | None]
    calendar_complete: bool
    complete: bool
    reasons: tuple[str, ...]
    # Names of successful point reads, never payloads or credentials.
    reads: tuple[str, ...]
    cycle: CalendarEvidence | None = None
    access_end_at: datetime | None = None
    existing_allowance_only: bool = False
    preserved_close_day: date | None = None
    reencoded_close_restricted_cycle: CalendarEvidence | None = None
    point_fact: FinancialPoint | None = None
    one_time_settlement: OneTimeSettlement | None = None
    # Retain a verified inventory lifecycle when the ledger cannot establish its paid meaning.
    source_lifecycle: Lifecycle | None = None

    def document(self) -> dict[str, object]:
        """Redacted JSON evidence shared by preparation and authoritative apply."""
        fields = asdict(self)
        if self.source_lifecycle is None:
            fields.pop("source_lifecycle")
        fields.pop("existing_allowance_only")
        fields.pop("preserved_close_day")
        if self.preserved_close_day is not None:
            fields["preserved_close_day"] = self.preserved_close_day.isoformat()
        fields.pop("reencoded_close_restricted_cycle")
        if self.one_time_settlement is None:
            fields.pop("one_time_settlement")
        if self.reencoded_close_restricted_cycle is not None:
            fields["reencoded_close_restricted_cycle"] = self.reencoded_close_restricted_cycle.model_dump(mode="json")
        return {
            **fields,
            "read_started_at": self.read_started_at.isoformat(),
            "read_finished_at": self.read_finished_at.isoformat(),
            "cycle": self.cycle.model_dump(mode="json") if self.cycle else None,
            "access_end_at": self.access_end_at.isoformat() if self.access_end_at else None,
            "point_fact": self.point_fact.model_dump(mode="json") if self.point_fact else None,
        }


type RetainCalendar = Callable[
    [Session, ExternalSubscription, AcceptedPurchase, SubscriptionProof, BillingStateObservation | None],
    SubscriptionProof,
]


@dataclass(frozen=True)
class ReconciliationResult:
    """Returned only after the shared observation/fact transaction commits."""

    observation_id: UUID
    subject: ReconciliationSubject
    proof: SubscriptionProof
    purchase: Purchase


class ReconciliationClaimBusy(BillingRefused):
    """Local contention prevented the attempt from acquiring its source lease."""


class ReconciliationWakeupHandled(Exception):
    """A covered or deferred Widget claim ended without a source read."""

    def __init__(self, outcome: WorkAttemptOutcome) -> None:
        self.outcome = outcome
        super().__init__(outcome)
