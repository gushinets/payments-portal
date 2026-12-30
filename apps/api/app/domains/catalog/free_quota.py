"""Public policy values, independent of commercial admission and personal usage."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError
from app.domains.catalog.contracts import SourceProvenance


class FreeQuotaSource(StrEnum):
    KERNEL = "kernel"
    PROMPT_TUNE = "prompt_tune"


FREE_QUOTA_SOURCES = {
    "brief_decoder": FreeQuotaSource.KERNEL,
    "proposal_ai": FreeQuotaSource.KERNEL,
    "acceptance_builder": FreeQuotaSource.KERNEL,
    "client_update_writer": FreeQuotaSource.KERNEL,
    "prompt_optimizer": FreeQuotaSource.PROMPT_TUNE,
}


class KernelQuotaPeriod(StrEnum):
    LIFETIME = "lifetime"
    DAY = "calendar_day"
    WEEK = "calendar_week"
    MONTH = "calendar_month"


class KernelQuotaDimension(StrEnum):
    PRODUCT = "product"
    SCENARIO = "scenario"


# Free grants are positive and must round-trip exactly through the web client.
FreeCount = Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]


class KernelFreeQuota(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    quota_policy_id: str = Field(pattern=r"\S")
    unit: Literal["scenario_run"]
    limit_count: FreeCount
    period: KernelQuotaPeriod
    dimension: KernelQuotaDimension


class PromptTuneFreeQuota(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    limit_count: FreeCount
    unit: Literal["improvement"]
    period: Literal["monthly"]
    scope: Literal["installation"]


@dataclass(frozen=True)
class FreeQuotaResult:
    source: FreeQuotaSource
    provenance: SourceProvenance
    quota: KernelFreeQuota | PromptTuneFreeQuota | None


class FreeQuotaError(AppError):
    """Semantic failures only. Never carry source URLs, headers or response bodies."""


class FreeQuotaUnsupported(FreeQuotaError):
    pass


class FreeQuotaNotConfigured(FreeQuotaError):
    pass


class FreeQuotaSourceNotFound(FreeQuotaError):
    pass


class FreeQuotaInvalid(FreeQuotaError):
    pass


class FreeQuotaUnavailable(FreeQuotaError):
    pass
