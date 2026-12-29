"""Explicit account or verified-purchase Widget open; no implicit GET mutation."""

from __future__ import annotations

from functools import partial
from hashlib import sha256
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.composition.billing import bootstrap_account, decode_activation_event
from app.core.errors import AppError
from app.core.observability import request_id_context
from app.core.settings import settings
from app.domains.billing import activation_webhook
from app.domains.billing.contracts import BillingAccountFailure, BillingRefused
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.widget_activation import WidgetActivationWriter, enqueue_widget_activation
from app.domains.purchases.widget_activation_window import save_widget_activation_window
from app.http.dependencies import get_session_factory
from app.infrastructure.sentry import FailureCategory, Operation, report_exception

router = APIRouter(prefix="/api/billing", tags=["billing"])
WEBHOOK_ROUTE = "/lbx/webhook"
WEBHOOK_PATH = router.prefix + WEBHOOK_ROUTE
WEBHOOK_MAX_BYTES = 64 * 1024
WEBHOOK_HEADERS = {"Cache-Control": "no-store"}
WEBHOOK_UNAVAILABLE = "webhook_unavailable"


class WebhookErrorDetail(BaseModel):
    code: str


class WebhookErrorResponse(BaseModel):
    detail: WebhookErrorDetail


def _webhook_error(status: int, code: str) -> JSONResponse:
    body = WebhookErrorResponse(detail=WebhookErrorDetail(code=code))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"), headers=WEBHOOK_HEADERS)


class LbxWebhookCredentialMiddleware:
    """Consume the query credential at ingress so routing/errors never handle it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].rstrip("/") == WEBHOOK_PATH:
            query = scope["query_string"]
            scope["query_string"] = b""
            secret = settings.lbx_webhook_secret.get_secret_value().encode()
            if scope["path"] != WEBHOOK_PATH or not settings.lbx_webhook_configured:
                await _webhook_error(404, WEBHOOK_UNAVAILABLE)(scope, receive, send)
                return
            tokens = QueryParams(query).getlist("api_key") if len(query) <= 4096 else []
            if len(tokens) != 1 or not compare_digest(tokens[0].encode(), secret):
                await _webhook_error(401, "webhook_authentication_failed")(scope, receive, send)
                return
            scope.setdefault("state", {})["lbx_webhook_authenticated"] = True
        await self.app(scope, receive, send)


@router.post(
    WEBHOOK_ROUTE,
    status_code=204,
    response_class=Response,
    responses={
        400: {"description": "Malformed event", "model": WebhookErrorResponse},
        401: {"description": "Missing or invalid webhook credential", "model": WebhookErrorResponse},
        404: {"description": "Webhook ingress disabled", "model": WebhookErrorResponse},
        413: {"description": "Event body exceeds the size limit", "model": WebhookErrorResponse},
        503: {"description": "Billing ingress temporarily unavailable", "model": WebhookErrorResponse},
    },
)
async def receive_activation_webhook(
    request: Request, factory: Annotated[SessionFactory, Depends(get_session_factory)]
) -> Response:
    if not getattr(request.state, "lbx_webhook_authenticated", False):
        return _webhook_error(404, WEBHOOK_UNAVAILABLE)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > WEBHOOK_MAX_BYTES:
            return _webhook_error(413, "webhook_event_too_large")
        body.extend(chunk)
    try:
        event = decode_activation_event(body)
    except ValidationError:
        return _webhook_error(400, "webhook_event_invalid")
    if event is None:
        return Response(status_code=204, headers=WEBHOOK_HEADERS)
    try:
        await run_in_threadpool(
            activation_webhook.receive,
            factory,
            settings,
            event.pair,
            sha256(body).hexdigest(),
            request_id_context.get(),
            source_event=event.source_event,
        )
    except BillingRefused:
        return _webhook_error(503, "webhook_temporarily_unavailable")
    return Response(status_code=204, headers=WEBHOOK_HEADERS)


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
