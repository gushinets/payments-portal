"""Explicit account or verified-purchase Widget open; no implicit GET mutation."""

from __future__ import annotations

from functools import partial
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.composition.billing import bootstrap_account
from app.core.errors import AppError
from app.core.observability import request_id_context
from app.core.settings import settings
from app.domains.billing.contracts import BillingAccountFailure, BillingRefused
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.widget_activation import WidgetActivationWriter, enqueue_widget_activation
from app.domains.purchases.widget_activation_window import save_widget_activation_window
from app.http.dependencies import get_session_factory
from app.infrastructure.sentry import FailureCategory, Operation, report_exception

router = APIRouter(prefix="/api/billing", tags=["billing"])


class WidgetBootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purchase_intent_id: UUID | None = None


class WidgetPaymentTarget(BaseModel):
    purchase_intent_id: UUID
    agreement_reference: str
    seller_reference: str
    first_activation_pending: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class WidgetBootstrapResponse(BaseModel):
    presentation: Literal["account", "payment"]
    payment_target: WidgetPaymentTarget | None = None
    credential: str = Field(repr=False)
    widget_origin: str
    sdk_url: str
    serviceBaseUrl: str
    disableCreateSubscription: bool
    disableEditSubscription: bool
    disableStopSubscription: bool
    disableAutopayments: bool
    disablePayments: bool
    disableInvoiceGeneration: bool
    request_id: str


async def get_widget_activation_writer() -> WidgetActivationWriter:
    return partial(save_widget_activation_window, duration_seconds=settings.billing_widget_activation_window_seconds)


@router.post("/widget-bootstrap", response_model=WidgetBootstrapResponse)
async def widget_bootstrap(
    payload: WidgetBootstrapRequest,
    request: Request,
    response: Response,
    factory: Annotated[SessionFactory, Depends(get_session_factory)],
    activation_writer: Annotated[WidgetActivationWriter, Depends(get_widget_activation_writer)],
    authorization: Annotated[str | None, Header()] = None,
) -> WidgetBootstrapResponse:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    try:
        if not authorization or not authorization.startswith("Bearer "):
            raise BillingRefused("billing_session_required", 401)
        result = await bootstrap_account(
            request.app.state.sources,
            settings,
            factory=factory,
            token=authorization.removeprefix("Bearer ").strip(),
            purchase_id=payload.purchase_intent_id,
            prepare_activation=True,
        )
    except AppError as error:
        if isinstance(error, BillingAccountFailure):
            report_exception(
                error,
                operation=Operation.HTTP_REQUEST,
                failure_category=FailureCategory.INTEGRATION_FAILURE,
                method="POST",
                route="/api/billing/widget-bootstrap",
                error_code=error.code,
            )
        raise HTTPException(
            status_code=error.status if isinstance(error, BillingRefused) else 503,
            detail={"code": error.code, "request_id": request_id_context.get()},
            headers={"Cache-Control": "no-store"},
        ) from None
    request_id = request_id_context.get()
    if result.activation_opening is not None:
        tasks = BackgroundTasks()
        tasks.add_task(
            enqueue_widget_activation, factory, result.activation_opening, activation_writer, request_id=request_id
        )
        request.state.after_response_tasks = tasks
    return WidgetBootstrapResponse(
        presentation="payment" if result.purchase_id is not None else "account",
        payment_target=WidgetPaymentTarget(
            purchase_intent_id=result.purchase_id,
            agreement_reference=result.agreement_reference,
            seller_reference=result.seller_reference,
            first_activation_pending=True if result.first_activation_pending else None,
        )
        if result.purchase_id is not None
        else None,
        disableCreateSubscription=True,
        disableEditSubscription=True,
        disableStopSubscription=True,
        disableAutopayments=True,
        disablePayments=result.purchase_id is None,
        disableInvoiceGeneration=True,
        credential=result.credential.get_secret_value(),
        widget_origin=result.origin,
        sdk_url=result.origin + "/lbxwidget.js",
        serviceBaseUrl=result.origin + "/api/rest/v1/client",
        request_id=request_id,
    )
