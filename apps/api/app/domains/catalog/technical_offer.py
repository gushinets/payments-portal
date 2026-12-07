"""Exact purchased technical meaning, independent of LBX commercial quantity."""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.domains.catalog.mapping_evidence import Nonempty

# Exact in JavaScript/JSON and within PostgreSQL BIGINT.
TechnicalQuantity = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]


class TechnicalQuantityMode(StrEnum):
    FIXED_PER_CYCLE = "fixed_per_cycle"
    FIXED_PER_PURCHASE = "fixed_per_purchase"


class TechnicalOffer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: Nonempty
    metric_key: Nonempty
    unit: Nonempty
    quantity: TechnicalQuantity
    quantity_mode: TechnicalQuantityMode

    @property
    def is_one_time(self) -> bool:
        return self.quantity_mode == TechnicalQuantityMode.FIXED_PER_PURCHASE
