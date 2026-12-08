"""Transport-neutral immutable purchase evidence and preparation snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.financial_point import FinancialPointHistory
from app.domains.billing.work_contracts import SendInterruption
from app.domains.catalog.product_link import CurrentOffer, OfferKind, ProductLinkRequest
from app.domains.catalog.mapping_evidence import Digest
from app.domains.purchases.technical_terms import AcceptedTechnicalTerms
from app.domains.catalog.technical_source import LEGACY_KERNEL_OWNERSHIP, TechnicalOwnership
from app.models import ExternalCreateOperationKind, ExternalCreateOperationState, PurchaseIntentState

type FinancialRequestDocument = dict[str, str | int | bool | list[dict[str, int]]]
RECOVERY_WINDOW = timedelta(hours=2)
MAX_PURCHASE_LEGAL_DOCUMENTS = 20
ONE_TIME_PAYMENT_REVIEW = "one_time_payment_review"
ONE_TIME_WORK_SCHEMA = "one-time-purchase:v1"


class FinancialFailureFacts(TypedDict):
    code: str
    http_status: NotRequired[int | None]
    lbx_code: NotRequired[int | None]
    reason: NotRequired[str]


class InterruptedSend(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fence: UUID
    reason: SendInterruption


class CheckoutPayment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    payment_id: StrictInt
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class EffectiveServiceEvidence:
    tariff_service_id: int
    quantity: str
    effective_unit_amount: str


@dataclass(frozen=True)
class PreparedSubscriptionObservation:
    subscription_id: str
    agreement_id: str
    state: int | None
    current_blocking: int | None
    accepted_fingerprint: str
    period_id: int
    period_type: int
    period_length: int
    currency: str
    effective_recurring_amount: str
    services: tuple[EffectiveServiceEvidence, ...]
    calendar: dict[str, str | None]
    paid_verified: Literal[False] = False


class PurchaseRefused(BillingRefused):
    pass


PREPARATION_INCIDENT = "purchase_inventory_incomplete"


class PurchaseInventoryIncomplete(PurchaseRefused):
    """Absence of complete inventory proof permits a later read, never a send."""

    def __init__(self) -> None:
        super().__init__(PREPARATION_INCIDENT, 409)


class LegalSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    document_version_id: UUID
    acceptance_text_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class LegalEvidence(LegalSelection):
    doc_type: str
    version: str
    content_hash: str
    title: str
    url_path: str
    acceptance_text: str


class PurchaseMeaning(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: str
    revision_id: UUID
    expected_fingerprint: str
    expected_technical_terms_digest: Digest | None = None
    documents: tuple[LegalSelection, ...]


class AcceptedPurchase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[
        "accepted-purchase:v1", "accepted-purchase:v2", "accepted-purchase:v3", "accepted-purchase:v4"
    ] = "accepted-purchase:v1"
    meaning: PurchaseMeaning
    selection: ProductLinkRequest
    offer: CurrentOffer
    documents: tuple[LegalEvidence, ...]
    provider_origin: str
    seller_id: int
    technical_terms: AcceptedTechnicalTerms | None = None

    @property
    def ownership(self) -> TechnicalOwnership:
        return self.technical_terms.ownership if self.technical_terms else LEGACY_KERNEL_OWNERSHIP

    @model_validator(mode="after")
    def verify_technical_meaning(self) -> AcceptedPurchase:
        terms = self.technical_terms
        one_time = self.selection.offer_kind == OfferKind.ONE_TIME
        if (
            one_time != (self.offer.one_time_amount is not None)
            or (terms is not None and terms.offer.is_one_time != one_time)
            or (
                one_time
                and (
                    terms is None
                    or terms.offer.quantity <= 0
                    or self.offer.one_time_amount is None
                    or self.offer.one_time_amount <= 0
                )
            )
        ):
            raise ValueError("inconsistent accepted offer kind")
        if self.schema_version == "accepted-purchase:v1" and (terms or self.meaning.expected_technical_terms_digest):
            raise ValueError("legacy purchase has no technical evidence")
        if self.schema_version in ("accepted-purchase:v3", "accepted-purchase:v4"):
            expected = (
                "purchased-technical-terms:v3"
                if self.schema_version == "accepted-purchase:v4"
                else "purchased-technical-terms:v2"
            )
            if terms is None or terms.schema_version != expected:
                raise ValueError("configured purchase requires published technical terms")
        elif terms is not None and terms.schema_version != "purchased-technical-terms:v1":
            raise ValueError("historical purchase cannot acquire configured technical terms")
        # Existing v2 history pinned the whole-source digest. New confirmations
        # pin selected meaning; both retain the independently verified audit hash.
        digests = (
            {terms.confirmation_digest()}
            if self.schema_version in ("accepted-purchase:v3", "accepted-purchase:v4")
            else {terms.digest, terms.confirmation_digest()}
            if terms
            else {None}
        )
        if self.meaning.expected_technical_terms_digest not in digests:
            raise ValueError("technical acceptance mismatch")
        if terms and (
            terms.revision_id != self.meaning.revision_id
            or terms.selection != self.selection
            or terms.offer.product_id != self.meaning.product_id
            or terms.commercial_fingerprint != self.offer.fingerprint
        ):
            raise ValueError("technical binding mismatch")
        return self


@dataclass(frozen=True)
class FinancialOperation:
    id: UUID
    kind: ExternalCreateOperationKind
    state: ExternalCreateOperationState
    key: str
    fence: UUID | None
    bound_id: str | None
    candidate_id: str | None
    # Active send's recovery window; first-send history remains on the DB operation.
    deadline: datetime | None
    may_send: bool = False
    last_failure: tuple[int | None, int | None, str] | None = None
    last_failure_code: str | None = None
    agreement_create_date: date | None = None
    agreement_closed: bool = False
    one_time_start_date: date | None = None
    point_history: FinancialPointHistory | None = field(default=None, compare=False, repr=False)
    interrupted_send: InterruptedSend | None = None

    @property
    def repeat_candidate(self) -> bool:
        return (
            self.kind == ExternalCreateOperationKind.SUBSCRIPTION
            and self.state == ExternalCreateOperationState.UNKNOWN
            and self.interrupted_send is not None
            and self.interrupted_send.fence == self.fence
            and self.candidate_id is None
            and self.point_history is None
            and self.bound_id is None
        )

    def admission_snapshot(self) -> FinancialOperation:
        """Keep every admission field except mutable failure observations."""
        return replace(self, last_failure=None, last_failure_code=None)


@dataclass(frozen=True)
class Purchase:
    id: UUID
    user_id: UUID
    customer_id: UUID
    account_id: str
    state: PurchaseIntentState
    accepted: AcceptedPurchase
    created_at: datetime
    held: bool
    operations: tuple[FinancialOperation, ...]
    reason: str | None = None

    @property
    def one_time_payment_ready(self) -> bool:
        return (
            self.accepted.offer.one_time_amount is not None
            and self.held
            and self.state == PurchaseIntentState.PREPARING
            and len(self.operations) == 2
            and all(
                op.state == ExternalCreateOperationState.BOUND and not op.agreement_closed
                if op.kind == ExternalCreateOperationKind.AGREEMENT
                else op.state == ExternalCreateOperationState.PENDING
                for op in self.operations
            )
        )
