"""Exact, owned financial point evidence without payment or access authority."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from datetime import datetime

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    field_validator,
    model_validator,
    ValidationError,
)

from app.models import BillingWorkItem, ExternalCreateOperationKind as Kind

type ProviderObjectId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,19}$", strict=True)]


class FinancialPointFact(StrEnum):
    AGREEMENT_OPEN = "agreement_open"
    SUBSCRIPTION_NON_ENDED = "subscription_non_ended"
    SUBSCRIPTION_ENDED = "subscription_ended"

    @property
    def kind(self) -> Kind:
        if self is FinancialPointFact.AGREEMENT_OPEN:
            return Kind.AGREEMENT
        return Kind.SUBSCRIPTION

    @property
    def is_live(self) -> bool:
        return self in (FinancialPointFact.AGREEMENT_OPEN, FinancialPointFact.SUBSCRIPTION_NON_ENDED)


class FinancialPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Kind
    provider_object_id: ProviderObjectId
    fact: FinancialPointFact
    point_read_at: AwareDatetime

    @field_validator("point_read_at", mode="before")
    @classmethod
    def require_timestamp(cls, value: object) -> object:
        if isinstance(value, str) and "T" in value and len(value) <= 40 or isinstance(value, datetime):
            return value
        raise ValueError("point time must be a timezone-aware timestamp")

    @model_validator(mode="after")
    def validate_kind(self) -> Self:
        if self.kind != self.fact.kind:
            raise ValueError("point fact does not match operation kind")
        return self

    def supersedes(self, previous: Self) -> bool:
        # Keep the latest live evidence for terminal-proof freshness when both facts describe one ID.
        if self.provider_object_id == previous.provider_object_id and self.fact.is_live != previous.fact.is_live:
            return self.fact.is_live
        return self.point_read_at > previous.point_read_at


class FinancialPointHistory(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["financial-point:v1"] = "financial-point:v1"
    latest: FinancialPoint
    conflict: FinancialPoint | None = None

    @model_validator(mode="after")
    def validate_conflict(self) -> Self:
        if self.conflict is not None and (
            self.conflict.kind != self.latest.kind or self.conflict.provider_object_id == self.latest.provider_object_id
        ):
            raise ValueError("invalid point identity conflict")
        return self

    def retain(self, point: FinancialPoint) -> "FinancialPointHistory":
        if point.kind != self.latest.kind:
            raise ValueError("point history belongs to another operation kind")
        if point.provider_object_id == self.latest.provider_object_id:
            if point.supersedes(self.latest):
                return self.model_copy(update={"latest": point})
        elif self.conflict is None or point.supersedes(self.conflict):
            # Two incompatible IDs suffice to retain ambiguity.
            return self.model_copy(update={"conflict": point})
        return self


def financial_point_history(work: BillingWorkItem | None, kind: Kind) -> FinancialPointHistory | None:
    if work is None or "point_facts" not in work.payload_document:
        return None
    history = work.payload_document["point_facts"]
    if not isinstance(history, dict) or "version" not in history:
        raise ValueError("invalid financial work point history")
    try:
        points = FinancialPointHistory.model_validate(history)
    except ValidationError:
        raise ValueError("invalid financial work point history") from None
    if points.latest.kind != kind:
        raise ValueError("financial work point history belongs to another operation kind")
    return points
