"""Source-backed discovery and current selected commercial values. Always no-store."""

from __future__ import annotations

import asyncio
from enum import StrEnum

from typing import Annotated, Literal
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

from app.composition.catalog import catalog_preview

from app.core.errors import AppError
from app.core.settings import settings
from app.domains.catalog.commercial_offer import CommercialEvidenceMode
from app.domains.catalog.contracts import SourceProvenance
from app.domains.catalog.preview import (
    Availability,
    CatalogCompleteness,
    CatalogProductNotFound,
    CatalogUnavailable,
    ProductPreview,
)
from app.domains.catalog.publication import SessionFactory
from app.http.dependencies import get_session_factory


router = APIRouter(prefix="/api/catalog", tags=["catalog"])
ExactAmount = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")]


class CatalogMoney(BaseModel):
    recurring_amount: ExactAmount
    connection_amount: ExactAmount
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    units: Literal["major"] = "major"
    decimal_places: Annotated[int, Field(strict=True, ge=0, le=36)]

    @model_validator(mode="after")
    def require_proven_scale(self) -> CatalogMoney:
        for amount in (self.recurring_amount, self.connection_amount):
            if len(amount.partition(".")[2]) != self.decimal_places:
                raise ValueError("catalog money must retain the proven scale")
        return self


class CatalogPeriod(BaseModel):
    unit: Literal["day", "week", "month", "year"]
    length: Annotated[int, Field(strict=True, gt=0)]
    anchor: Literal["calendar_month", "instance_start", "first_instance_start"]


class CatalogOneTimePackage(BaseModel):
    product_name: str
    amount: ExactAmount
    quantity: int = Field(strict=True, gt=0)
    unit: str


class CatalogOffer(BaseModel):
    revision_id: UUID
    revision_number: Annotated[int, Field(strict=True, gt=0)]
    billing_provenance: CommercialEvidenceMode
    money: CatalogMoney
    period: CatalogPeriod
    commercial_quantity: Annotated[str, Field(pattern=r"^[1-9][0-9]*$")]
    prepaid: bool
    full_funding_required: bool
    one_time: CatalogOneTimePackage | None = Field(default=None, exclude_if=lambda value: value is None)


class CatalogProductResponse(BaseModel):
    product_id: str
    kernel_provenance: SourceProvenance
    availability: Availability
    availability_reason: str | None
    offer: CatalogOffer | None


class CatalogProductsResponse(BaseModel):
    products: list[CatalogProductResponse]
    completeness: CatalogCompleteness = CatalogCompleteness.COMPLETE


class CatalogListFailureReason(StrEnum):
    KERNEL_NOT_CONFIGURED = "kernel_not_configured"
    SOURCES_UNAVAILABLE = "catalog_sources_unavailable"


class CatalogListErrorDetail(BaseModel):
    code: Literal["catalog_unavailable"] = "catalog_unavailable"
    reason: CatalogListFailureReason


class CatalogListErrorResponse(BaseModel):
    detail: CatalogListErrorDetail


def present_product(product: ProductPreview) -> CatalogProductResponse:
    offer = product.offer
    presented = None
    if offer is not None:
        if product.link is None:
            raise CatalogUnavailable()
        money, period = offer.money, offer.period
        technical = product.link.document.technical_offer
        if offer.one_time_amount is not None and (technical is None or not technical.is_one_time):
            raise CatalogUnavailable()
        # Normalization already proved exact divisibility at this currency scale.
        presented = CatalogOffer(
            revision_id=product.link.mapping_revision_id,
            revision_number=product.link.revision_number,
            billing_provenance=offer.evidence_mode,
            money=CatalogMoney(
                recurring_amount=format(money.recurring_amount, f".{money.decimal_places}f"),
                connection_amount=format(money.connection_amount, f".{money.decimal_places}f"),
                currency=money.currency,
                decimal_places=money.decimal_places,
            ),
            period=CatalogPeriod(unit=period.unit, length=period.length, anchor=period.anchor),
            commercial_quantity=str(offer.quantity.selected),
            prepaid=offer.prepaid,
            full_funding_required=offer.full_funding_required,
            one_time=CatalogOneTimePackage(
                product_name=product.link.document.selection.product_name,
                amount=format(offer.one_time_amount, f".{money.decimal_places}f"),
                quantity=technical.quantity,
                unit=technical.unit,
            )
            if offer.one_time_amount is not None and technical is not None
            else None,
        )
    return CatalogProductResponse(
        product_id=product.product_id,
        kernel_provenance=product.kernel_provenance,
        availability=product.availability,
        availability_reason=product.reason,
        offer=presented,
    )


async def read_preview(
    request: Request, session_factory: SessionFactory, product_id: str
) -> tuple[ProductPreview, ...]:
    try:
        return await catalog_preview(
            request.app.state.sources, settings, session_factory=session_factory, product_id=product_id
        )
    except CatalogProductNotFound:
        raise HTTPException(
            status_code=404, detail={"code": "catalog_product_not_found"}, headers={"Cache-Control": "no-store"}
        ) from None
    except AppError as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "catalog_unavailable", "reason": error.code},
            headers={"Cache-Control": "no-store"},
        ) from None


async def _wait_for_disconnect(request: Request, cancel_scope: CancelScope) -> None:
    # Starlette receive crosses AnyIO task groups in BaseHTTPMiddleware.
    with cancel_scope:
        while (await request.receive())["type"] != "http.disconnect":
            pass


def _list_unavailable(reason: CatalogListFailureReason) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=CatalogListErrorDetail(reason=reason).model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/products", response_model=CatalogProductsResponse, responses={503: {"model": CatalogListErrorResponse}})
async def list_products(request: Request, response: Response) -> CatalogProductsResponse | Response:

    response.headers["Cache-Control"] = "no-store"
    discovery = request.app.state.sources.discovery
    if discovery is None:
        raise _list_unavailable(CatalogListFailureReason.KERNEL_NOT_CONFIGURED)
    read = asyncio.create_task(discovery.read())
    watcher_scope = CancelScope()
    disconnected = asyncio.create_task(_wait_for_disconnect(request, watcher_scope))
    try:
        done, _ = await asyncio.wait((read, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            disconnected.result()
            return Response(status_code=499, headers={"Cache-Control": "no-store"})
        result = read.result()
    except CatalogUnavailable:
        raise _list_unavailable(CatalogListFailureReason.SOURCES_UNAVAILABLE) from None
    finally:
        watcher_scope.cancel()
        if not read.done():
            read.cancel()
        await asyncio.gather(read, disconnected, return_exceptions=True)
    return CatalogProductsResponse(
        products=[present_product(item) for item in result.products], completeness=result.completeness
    )


@router.get("/products/{product_id:path}", response_model=CatalogProductResponse)
async def product_detail(
    product_id: str,
    request: Request,
    response: Response,
    session_factory: Annotated[SessionFactory, Depends(get_session_factory)],
) -> CatalogProductResponse:
    response.headers["Cache-Control"] = "no-store"
    return present_product((await read_preview(request, session_factory, product_id))[0])
