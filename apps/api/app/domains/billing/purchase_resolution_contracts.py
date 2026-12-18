"""Allowlisted local evidence, state digest and terminal purchase audit."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.domains.billing.financial_point import FinancialPoint, FinancialPointHistory, ProviderObjectId
from app.domains.catalog.contracts import MAX_PRODUCT_ID_LENGTH
from app.models import BillingWorkKind, ExternalCreateOperationKind as Kind, ExternalCreateOperationState as State
from app.models import ExternalSubscriptionLifecycleStatus as Lifecycle, PurchaseIntentState as Intent

AUDIT_SCHEMA = "any821-terminal-purchase:v1"
OBJECT_SCHEMA = "any821-terminal-object:v1"
AUDIT_REASON = "original_purchase_resolved"
OBJECT_SCOPE = "terminal_financial_object"
MAX_EVIDENCE_BYTES = 24 * 1024

type AccountId = Annotated[str, Field(min_length=1, max_length=255)]
type ProductId = Annotated[str, Field(min_length=1, max_length=MAX_PRODUCT_ID_LENGTH)]
type Reference = Annotated[str, Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")]
type StateDigest = Annotated[str, Field(pattern=r"^sha256:[a-f0-9]{64}$")]
type ExactTime = Annotated[AwareDatetime, BeforeValidator(FinancialPoint.require_timestamp)]
type PositiveId = Annotated[int, Field(strict=True, gt=0, lt=10**20)]


def exact_amount(value: object) -> object:
    if type(value) is int or isinstance(value, (str, Decimal)):
        return value
    raise ValueError("effective amounts must be exact decimals")


type Amount = Annotated[Decimal, BeforeValidator(exact_amount), Field(ge=0, max_digits=24, decimal_places=10)]
type FinancialKind = Literal[Kind.AGREEMENT, Kind.SUBSCRIPTION]
type ResolvedState = Literal[Intent.RESOLVED_NO_EXTERNAL_EFFECT, Intent.RESOLVED_EXTERNAL_TERMINAL]


class ResolutionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ResolutionScope(ResolutionModel):
    account_id: AccountId
    customer_id: UUID
    user_id: UUID
    product_id: ProductId
    purchase_id: UUID


class ConfirmationMeaning(StrEnum):
    AGREEMENT = "closed_irreversibly"
    SUBSCRIPTION = "cannot_reactivate_or_bill"


class TerminalConfirmation(ResolutionModel):
    confirmed_at: ExactTime
    reference: Reference
    meaning: ConfirmationMeaning


class NotSent(ResolutionModel):
    operation_id: UUID
    kind: FinancialKind
    outcome: Literal["not_sent"]


class TerminalPoint(ResolutionModel):
    operation_id: UUID
    outcome: Literal["external_terminal"]
    provider_object_id: ProviderObjectId
    provider_customer_id: ProviderObjectId
    point_read_at: ExactTime
    confirmation: TerminalConfirmation
    discovered_ids: Annotated[tuple[ProviderObjectId, ...], Field(max_length=8)] | None = None


class TerminalAgreement(TerminalPoint):
    kind: Literal[Kind.AGREEMENT]
    seller_id: PositiveId
    agreement_number: Reference
    is_offer: Literal[False]
    create_date: date
    close_date: date


class TerminalServiceTerms(ResolutionModel):
    tariff_service_id: PositiveId
    multiplicator: Amount
    price: Amount
    connection_price: Amount | None = None
    periodic_service: Literal[1]
    bulk_service: Literal[False]
    bulk_price: Amount | None = None
    bulk_include_amount: Amount | None = None


class TerminalSubscription(TerminalPoint):
    kind: Literal[Kind.SUBSCRIPTION]
    agreement_id: ProviderObjectId
    lifecycle: Literal[Lifecycle.ENDED]
    tariff_id: PositiveId
    period_id: PositiveId
    period_type: Literal[1, 2, 3, 4]
    period_length: PositiveId
    is_demo: Literal[False]
    is_offer_agrm: Literal[False]
    currency_symbol: Literal["RUB", "rub", "руб", "₽"]
    total_price: Amount
    service: TerminalServiceTerms


type AgreementProof = Annotated[NotSent | TerminalAgreement, Field(discriminator="outcome")]
type SubscriptionProof = Annotated[NotSent | TerminalSubscription, Field(discriminator="outcome")]


class PurchaseResolutionEvidence(ResolutionModel):
    schema_version: Literal["any821-purchase-evidence:v1"]
    scope: ResolutionScope
    drained_at: ExactTime
    agreement: AgreementProof
    subscription: SubscriptionProof

    @model_validator(mode="after")
    def original_pair(self) -> Self:
        if (
            self.agreement.kind != Kind.AGREEMENT
            or self.subscription.kind != Kind.SUBSCRIPTION
            or self.agreement.operation_id == self.subscription.operation_id
            or isinstance(self.subscription, TerminalSubscription)
            and not isinstance(self.agreement, TerminalAgreement)
        ):
            raise ValueError("invalid original operation pair")
        return self


class PurchaseResolutionRequest(ResolutionModel):
    user_id: UUID
    purchase_id: UUID
    expected_digest: StateDigest
    evidence: PurchaseResolutionEvidence
    reason: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00-\x1f\x7f]+$")]
    reference: Reference


class ResolutionOperation(ResolutionModel):
    operation_id: UUID
    kind: FinancialKind
    state: State
    fence: UUID | None
    correlation_key: str
    bound_id: ProviderObjectId | None
    receipt_id: ProviderObjectId | None
    unknown_since: ExactTime | None
    recovery_deadline_at: ExactTime | None
    request_digest: StateDigest | None
    point_history: FinancialPointHistory | None
    work_id: UUID | None
    work_generation: int | None
    work_attempt_count: int | None
    work_active_deadline_at: ExactTime | None
    last_failure_code: str | None


class ResolutionWorkVersion(ResolutionModel):
    work_id: UUID
    kind: BillingWorkKind
    generation: int


class PriorFinancialReview(ResolutionModel):
    purchase_intent_id: UUID
    create_operation_id: UUID
    operation_state_at_conflict: State
    send_fence_at_conflict: UUID | None


class ResolutionSubscription(ResolutionModel):
    subscription_id: UUID
    agreement_id: ProviderObjectId
    provider_id: ProviderObjectId
    fence: int
    observation_id: UUID | None
    lifecycle: Lifecycle
    latest_live_point: FinancialPoint | None


class ResolutionSnapshot(ResolutionModel):
    scope: ResolutionScope
    state: Intent
    state_updated_at: ExactTime
    hold_purchase_id: UUID | None
    accepted_digest: StateDigest
    provider_customer_id: ProviderObjectId | None
    customer_operation_id: UUID | None
    customer_fence: UUID | None
    operations: tuple[ResolutionOperation, ResolutionOperation]
    work_versions: tuple[ResolutionWorkVersion, ...]
    subscription: ResolutionSubscription | None
    review_digests: tuple[StateDigest, ...]
    primary_subscription_id: UUID | None
    primary_retired_at: ExactTime | None


class PurchaseResolutionResult(ResolutionModel):
    scope: ResolutionScope
    review_case_id: UUID
    state: ResolvedState
    resolved_at: ExactTime
    retired_primary_subscription_id: UUID | None
    access_revision: int


class PurchaseResolutionAudit(ResolutionModel):
    request_digest: StateDigest
    request: PurchaseResolutionRequest
    before: ResolutionSnapshot
    result: PurchaseResolutionResult
    operation_fences: tuple[UUID, UUID]
    subscription_fence: int | None
    invalidated_work_ids: tuple[UUID, ...]


class RetiredObject(ResolutionModel):
    scope: ResolutionScope
    audit_id: UUID
    kind: FinancialKind
    provider_object_id: ProviderObjectId
