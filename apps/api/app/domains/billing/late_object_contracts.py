"""Evidence retained by the two late-object readers and the local closure command."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.domains.billing.financial_point import FinancialPoint, ProviderObjectId
from app.domains.billing.purchase_resolution_contracts import (
    ExactTime,
    PositiveId,
    Reference,
    ResolutionModel,
    ResolutionScope,
    StateDigest,
    TerminalConfirmation,
)
from app.domains.purchases.contracts import PurchaseRefused
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle

LATE_CASE_SCOPE = "late_financial_object"
LATE_CASE_REASON = "purchase_late_external_object"
LATE_CASE_SCHEMA = "any821-late-object:v1"
LATE_CLOSURE_SCHEMA = "any821-late-object-closure:v1"
LATE_EVIDENCE_SCHEMA = "any821-late-object-evidence:v1"
LATE_DISPROOF_SCHEMA = "any821-late-object-disproof:v1"
LATE_DISPROOF_EVIDENCE_SCHEMA = "any821-late-object-disproof-evidence:v1"


class LateCaseClaimSuperseded(PurchaseRefused):
    """The historical write requires the current generation of an otherwise valid claim."""

    def __init__(self) -> None:
        super().__init__("billing_work_stale", 409)


class LateCaseScopeMismatch(PurchaseRefused):
    """An exact point cannot be attributed to this historical object."""

    def __init__(self) -> None:
        super().__init__("purchase_late_case_scope_mismatch", 409)


@dataclass(frozen=True)
class LateRead:
    object_reference: str
    started_at: datetime
    committed_closures: dict[UUID, UUID]
    recheck_order: int | None = None


class LateCaseEvidence(ResolutionModel):
    scope: ResolutionScope
    purchase_audit_id: UUID
    # Observed relationship, which can have a different ID from the terminal audit.
    agreement_id: ProviderObjectId
    # Mutable agreement details justify scoped review. Retirement requires the audited ID.
    agreement_number_match_only: bool = False
    point: FinancialPoint
    latest_point_at: ExactTime

    @model_validator(mode="after")
    def exact_object(self) -> Self:
        if self.latest_point_at < self.point.point_read_at or (
            self.point.kind == Kind.AGREEMENT and self.point.provider_object_id != self.agreement_id
        ):
            raise ValueError("inconsistent late-object history")
        return self


class LateCaseInspection(ResolutionModel):
    case_id: UUID
    expected_case_digest: StateDigest
    evidence: LateCaseEvidence


class LateTerminalPoint(ResolutionModel):
    provider_object_id: ProviderObjectId
    provider_customer_id: ProviderObjectId
    point_read_at: ExactTime
    confirmation: TerminalConfirmation


class LateTerminalAgreement(LateTerminalPoint):
    kind: Literal[Kind.AGREEMENT]
    seller_id: PositiveId
    agreement_number: Reference
    is_offer: Literal[False]
    create_date: date
    close_date: date


class LateTerminalSubscription(LateTerminalPoint):
    kind: Literal[Kind.SUBSCRIPTION]
    agreement_id: ProviderObjectId
    lifecycle: Literal[Lifecycle.ENDED]


class LateClosureEvidence(ResolutionModel):
    schema_version: Literal[LATE_EVIDENCE_SCHEMA]
    scope: ResolutionScope
    case_id: UUID
    drained_at: ExactTime
    point: Annotated[LateTerminalAgreement | LateTerminalSubscription, Field(discriminator="kind")]

    @property
    def observed_through(self) -> datetime:
        return max(self.point.point_read_at, self.point.confirmation.confirmed_at)

    @property
    def audit_schema(self) -> str:
        return LATE_CLOSURE_SCHEMA


class LateAgreementPoint(ResolutionModel):
    provider_object_id: ProviderObjectId
    provider_customer_id: ProviderObjectId
    seller_id: PositiveId
    agreement_number: Reference
    is_offer: Literal[False]
    create_date: date
    point_read_at: ExactTime


class LateClosedAgreementPoint(LateAgreementPoint):
    close_date: date


class LateSubscriptionRelationship(ResolutionModel):
    provider_object_id: ProviderObjectId
    agreement_id: ProviderObjectId
    point_read_at: ExactTime


class LateDisproofEvidence(ResolutionModel):
    schema_version: Literal[LATE_DISPROOF_EVIDENCE_SCHEMA]
    scope: ResolutionScope
    case_id: UUID
    drained_at: ExactTime
    original_agreement: LateClosedAgreementPoint
    observed_agreement: LateAgreementPoint
    subscription: LateSubscriptionRelationship | None = None

    @property
    def point_times(self) -> tuple[datetime, ...]:
        times = (self.original_agreement.point_read_at, self.observed_agreement.point_read_at)
        return (*times, self.subscription.point_read_at) if self.subscription is not None else times

    @property
    def observed_through(self) -> datetime:
        return max(self.point_times)

    @property
    def audit_schema(self) -> str:
        return LATE_DISPROOF_SCHEMA


type LateCaseClosureEvidence = Annotated[
    LateClosureEvidence | LateDisproofEvidence, Field(discriminator="schema_version")
]


class LateClosureRequest(ResolutionModel):
    user_id: UUID
    purchase_id: UUID
    case_id: UUID
    expected_case_digest: StateDigest
    evidence: LateCaseClosureEvidence
    reason: Reference
    reference: Reference


class LateClosureResult(ResolutionModel):
    scope: ResolutionScope
    case_id: UUID
    point: FinancialPoint
    closed_at: ExactTime


class LateClosureAudit(ResolutionModel):
    request_digest: StateDigest
    request: LateClosureRequest
    before: LateCaseEvidence
    result: LateClosureResult
