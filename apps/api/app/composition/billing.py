"""One account-customer ensure operation; HTTP never holds a SQL transaction."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from random import uniform
from uuid import UUID
from collections.abc import Awaitable, Callable
from typing import Any

from app.domains.billing.work_contracts import WorkClaim

from pydantic import SecretStr
from starlette.concurrency import run_in_threadpool

from app.composition.sources import SourceResources
from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.contracts import BillingAccountFailure, BillingRefused, CustomerOpen
from app.domains.billing.customers import (
    apply_customer_read,
    authenticate,
    claim_customer_send,
    finish_customer_attempt,
    recheck_widget_session,
    record_customer_create_failure,
    record_customer_receipt,
    release_unsent_claim,
    reserve_customer,
)
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial
from app.domains.purchases.contracts import Purchase, PurchaseRefused
from app.domains.purchases.widget_activation import WidgetActivationOpening
from app.infrastructure.preflight import PreflightBudget, PreflightCleanupPending, PreflightDeadlineExceeded
from app.integrations.lbx._transport import customer_diagnostics
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.current_offer import current_billing_date
from app.integrations.lbx.customer import NewCustomer, sign_widget_jwt
from app.integrations.lbx.errors import (
    LbxAuthenticationFailed,
    LbxAttemptsExhausted,
    LbxCreateNotSent,
    LbxError,
    LbxProviderRejected,
    LbxRateLimited,
    LbxResponseInvalid,
    LbxScopeForbidden,
    LbxScopeMismatch,
    LbxTimeout,
    LbxUnavailable,
)
from app.models import ExternalCreateOperationKind as Kind

logger = logging.getLogger("payment_portal.billing")
CUSTOMER_RETRY_BASE_SECONDS = 0.25
CUSTOMER_RETRY_MAX_SECONDS = 2.0


@dataclass(frozen=True)
class AccountWidget:
    credential: SecretStr = field(repr=False)
    origin: str
    purchase_id: UUID | None = None
    agreement_reference: str | None = None
    seller_reference: str | None = None
    activation_opening: WidgetActivationOpening | None = None


async def _find_customer(
    client: LbxServerClient,
    factory: SessionFactory,
    current: CustomerOpen,
    *,
    budget: PreflightBudget,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> CustomerOpen | None:
    """Search candidates, then require original paired identity before binding."""
    saved_id = current.provider_id or current.receipt_id
    if saved_id is not None:
        candidates = (int(saved_id),)
    else:
        candidates = await client.discover_users(outer_id=current.outer_key, budget=budget)
        if not candidates and current.email:
            email_ids: set[int] = set()
            for email in dict.fromkeys((current.email, current.email.casefold())):
                email_ids.update(await client.discover_users_by_email(email=email, budget=budget))
            candidates = tuple(sorted(email_ids))
    if len(candidates) > 1:
        await delegate(apply_customer_read, factory, current, ambiguous=True, work_claim=work_claim)
    if not candidates:
        return None
    point = await client.get_user(user_id=candidates[0], budget=budget)
    budget.check()
    return await delegate(
        apply_customer_read,
        factory,
        current,
        provider_id=str(point.user_id),
        outer_key=point.outer_id,
        work_claim=work_claim,
    )


async def recover_customer(
    client: LbxServerClient,
    factory: SessionFactory,
    current: CustomerOpen,
    *,
    budget: PreflightBudget,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> CustomerOpen:
    """GET-only recovery entrypoint; never creates or issues Widget credentials."""
    found = await _find_customer(client, factory, current, budget=budget, work_claim=work_claim, delegate=delegate)
    if found is None:
        raise BillingAccountFailure("billing_source_unavailable")
    return found


def _temporary_customer_failure(error: LbxError) -> bool:
    if error.response_facts is not None and error.response_facts.failure_kind == "authorization":
        return False
    if isinstance(error, (LbxCreateNotSent, LbxTimeout, LbxUnavailable, LbxRateLimited, LbxAttemptsExhausted)):
        return True
    # This hint classifies a temporary response only. Permission to repeat a
    # customer CREATE comes from the owner-approved customer policy and claim.
    return error.response_facts is not None and error.response_facts.retryable_get


async def _customer_retry_wait(budget: PreflightBudget, retries: int) -> None:
    delay = min(CUSTOMER_RETRY_MAX_SECONDS, CUSTOMER_RETRY_BASE_SECONDS * 2 ** min(retries, 3))
    if delay >= budget.remaining_seconds():
        raise PreflightDeadlineExceeded()

    async def pause() -> None:
        await asyncio.sleep(uniform(delay / 2, delay))

    await budget.run(pause)


async def _create_customer_attempt(
    client: LbxServerClient,
    *,
    factory: SessionFactory,
    current: CustomerOpen,
    command: NewCustomer,
    budget: PreflightBudget,
) -> CustomerOpen:
    """One fenced send; resource cleanup finishes before any later attempt."""
    keep_lease = False
    try:
        try:
            budget.check()
        except AppError:
            raise LbxCreateNotSent() from None
        try:
            provider_id = await client.create_user(command, budget=budget)
        except LbxCreateNotSent:
            raise
        except LbxError as error:
            facts = error.response_facts
            if facts is not None and facts.http_status is not None:
                await run_in_threadpool(
                    record_customer_create_failure,
                    factory,
                    current,
                    http_status=facts.http_status,
                    lbx_code=facts.lbx_code,
                    reason=facts.reason,
                )
            raise
        return await run_in_threadpool(record_customer_receipt, factory, current, provider_id)
    except LbxCreateNotSent:
        await run_in_threadpool(release_unsent_claim, factory, current)
        raise
    except (PreflightDeadlineExceeded, PreflightCleanupPending, asyncio.CancelledError):
        keep_lease = True
        # A timed-out source task can still own cleanup: retain its finite lease.
        raise
    finally:
        # Pending source work keeps its lease until expiry. A completed attempt
        # must be followed by a fresh snapshot and discovery before another send.
        if not keep_lease:
            await run_in_threadpool(finish_customer_attempt, factory, current)


async def ensure_customer(
    client: LbxServerClient,
    configuration: Settings,
    *,
    factory: SessionFactory,
    token: str,
    current: CustomerOpen,
    budget: PreflightBudget,
) -> CustomerOpen:
    """Bounded customer recovery; failed reads never authorize a CREATE."""
    command = NewCustomer(
        outer_id=current.outer_key,
        email=current.email,
        user_name=current.first_name,
        user_surname=current.surname,
        user_patronymic=current.patronymic,
        days_for_paying_orders=configuration.lbx_customer_payment_delay_days,
    )
    operation_id = current.operation_id
    retries = 0
    failure: LbxError | None = None
    email_taken = False
    try:
        while True:
            budget.check()
            if current.operation_id != operation_id or current.outer_key != command.outer_id:
                raise BillingRefused("billing_identity_conflict", 409)
            current = replace(current, email=command.email)
            try:
                found = await _find_customer(client, factory, current, budget=budget)
                if found is None and not email_taken and failure is None:
                    await client.prepare_customer_create(budget=budget)
            except LbxError as error:
                if not _temporary_customer_failure(error):
                    raise
            else:
                if found is not None:
                    return found
                # An email rejection proves this opening must search, not send
                # again. A permanent failure still gets one recovery read first.
                if failure is not None and not email_taken and not _temporary_customer_failure(failure):
                    raise failure
                if not email_taken and failure is None:
                    current = await run_in_threadpool(claim_customer_send, factory, configuration, token, current)
                    if current.may_create:
                        try:
                            current = await _create_customer_attempt(
                                client, factory=factory, current=current, command=command, budget=budget
                            )
                        except LbxError as error:
                            failure = error
                            facts = error.response_facts
                            email_taken = facts is not None and facts.reason == "email_not_unique"
                        current = await run_in_threadpool(reserve_customer, factory, configuration, token)
                        # Immediately verify the saved receipt or recover the
                        # failed send. Another CREATE always waits and rereads.
                        continue
            await _customer_retry_wait(budget, retries)
            retries += 1
            if failure is not None and _temporary_customer_failure(failure):
                failure = None
            current = await run_in_threadpool(reserve_customer, factory, configuration, token)
    except PreflightDeadlineExceeded:
        raise BillingAccountFailure("billing_customer_pending", 409) from None


async def _verify_one_time_widget(
    sources: SourceResources,
    configuration: Settings,
    purchase: Purchase,
    customer: CustomerOpen,
    budget: PreflightBudget,
    *,
    factory: SessionFactory,
) -> None:
    from app.composition.one_time_agreement import dedicated_agreement, read_ledger
    from app.composition.purchase_offer import TERMS_CHANGED, verify_one_time_offer
    from app.composition.purchase_recovery import read_purchase_customer
    from app.domains.purchases.widget_admission import review_one_time_widget_payments

    amount = purchase.accepted.offer.one_time_amount
    if amount is None:
        raise PurchaseRefused("purchase_not_prepared", 409)
    client = sources.require_lbx()
    await read_purchase_customer(client, customer, budget, factory=factory)
    try:
        await verify_one_time_offer(sources, configuration, purchase, budget)
        agreement, since = await dedicated_agreement(client, purchase, customer, budget)
        rows = await client.discover_subscriptions(
            user_id=agreement.user_id, agreement_id=agreement.agreement_id, budget=budget
        )
        ledger = await read_ledger(client, agreement, since, current_billing_date(), budget)
        if payments := ledger.conflicting_payments(agreement, amount):
            await run_in_threadpool(review_one_time_widget_payments, factory, purchase, payments)
            raise PurchaseRefused("purchase_pending", 409)
        if rows or not ledger.awaiting_widget(agreement, amount):
            raise PurchaseRefused("purchase_pending", 409)
        # A payment from an earlier Widget can post during the sequential ledger reads.
        checked_agreement, _ = await dedicated_agreement(client, purchase, customer, budget)
        if checked_agreement != agreement:
            raise PurchaseRefused("purchase_pending", 409)
    except PurchaseRefused as error:
        if error.code == TERMS_CHANGED:
            await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        raise
    except LbxScopeMismatch:
        operation = next(op for op in purchase.operations if op.kind == Kind.SUBSCRIPTION)
        await run_in_threadpool(financial.financial_pending, factory, purchase, operation, conflict=True)
        raise PurchaseRefused("purchase_review_required", 409) from None


async def bootstrap_account(
    sources: SourceResources,
    configuration: Settings,
    *,
    factory: SessionFactory,
    token: str,
    purchase_id: UUID | None = None,
    prepare_activation: bool = False,
) -> AccountWidget:
    def check_auth() -> UUID:
        with factory() as db:
            return authenticate(db, configuration, token).id

    owner_id = await run_in_threadpool(check_auth)
    owned_purchase = None
    if purchase_id is not None:
        from app.domains.purchases.service import read_purchase
        from app.models import PurchaseIntentState

        owned_purchase = await run_in_threadpool(read_purchase, factory, owner_id, purchase_id)
        if (
            not owned_purchase.one_time_payment_ready
            if owned_purchase.accepted.offer.one_time_amount is not None
            else not owned_purchase.held or owned_purchase.state != PurchaseIntentState.LINKED
        ):
            raise BillingRefused("purchase_not_prepared", 409)
    if configuration.lbx_widget_configuration_error is not None:
        raise BillingAccountFailure(configuration.lbx_widget_configuration_error)
    client = sources.require_lbx()
    if sources.billing is None:
        raise BillingAccountFailure("billing_not_configured")
    customer_ready = False
    try:
        # Bound provider I/O and retry waits without cancelling an in-progress DB unit.
        async with sources.billing.operation(bound_scope=False) as budget:
            try:
                current = await run_in_threadpool(reserve_customer, factory, configuration, token)
            except BillingRefused as error:
                if purchase_id is not None and error.code == "billing_busy":
                    raise BillingRefused("purchase_pending", 409) from None
                if error.status in {401, 403} or error.code == "billing_busy":
                    raise
                raise BillingAccountFailure(error.code, error.status) from None
            logger.info(
                "billing_account_open",
                extra={"structured": {"stage": "account_bootstrap", "create_operation_id": str(current.operation_id)}},
            )
            with customer_diagnostics(str(current.operation_id)):
                try:
                    payment_purchase = None
                    verification = None
                    if owned_purchase is not None:
                        customer_ready = True
                        if owned_purchase.one_time_payment_ready:
                            payment_purchase = owned_purchase
                        else:
                            from app.composition.purchases import verify_payment_purchase

                            verification = await verify_payment_purchase(
                                sources,
                                configuration,
                                factory=factory,
                                purchase=owned_purchase,
                                customer=current,
                                budget=budget,
                            )
                            payment_purchase = verification.subject.purchase
                            current = verification.subject.customer
                    else:
                        current = await ensure_customer(
                            client, configuration, factory=factory, token=token, current=current, budget=budget
                        )
                        customer_ready = True
                    budget.check()
                    credential = sign_widget_jwt(
                        customer_id=current.provider_id, secret=configuration.lbx_widget_signing_secret
                    )
                    try:
                        ready = await client.client_user(token=credential, budget=budget)
                    except AppError as error:
                        if purchase_id is None and isinstance(error, PreflightDeadlineExceeded):
                            raise
                        raise BillingAccountFailure("billing_client_not_ready") from None
                    if str(ready.user_id) != current.provider_id or ready.outer_id not in {None, current.outer_key}:
                        await run_in_threadpool(apply_customer_read, factory, current, ambiguous=True)
                        raise BillingAccountFailure("billing_identity_conflict", 409)
                    budget.check()
                    activation_opening = None
                    if payment_purchase is not None and payment_purchase.one_time_payment_ready:
                        from app.domains.purchases.widget_admission import recheck_one_time_widget

                        # A payment from an earlier Widget can post during Client API readiness.
                        await _verify_one_time_widget(
                            sources, configuration, payment_purchase, current, budget, factory=factory
                        )
                        await run_in_threadpool(
                            recheck_one_time_widget, factory, configuration, token, payment_purchase, current
                        )
                    elif verification is not None:
                        from app.domains.purchases.widget_admission import recheck_payment_purchase

                        activation_opening = await run_in_threadpool(
                            recheck_payment_purchase,
                            factory,
                            configuration,
                            token,
                            verification,
                            current,
                            prepare_activation=prepare_activation,
                        )
                    else:
                        await run_in_threadpool(recheck_widget_session, factory, configuration, token, current)
                    budget.check()
                    logger.info(
                        "billing_account_ready",
                        extra={
                            "structured": {"stage": "client_ready", "create_operation_id": str(current.operation_id)}
                        },
                    )
                    if payment_purchase is not None:
                        from app.models import ExternalCreateOperationKind

                        agreement = next(
                            op for op in payment_purchase.operations if op.kind == ExternalCreateOperationKind.AGREEMENT
                        )
                        return AccountWidget(
                            credential,
                            configuration.lbx_provider_origin,
                            payment_purchase.id,
                            agreement.key,
                            str(payment_purchase.accepted.seller_id),
                            activation_opening=activation_opening,
                        )
                    return AccountWidget(credential, configuration.lbx_provider_origin)
                except AppError as error:
                    if purchase_id is None and isinstance(error, PreflightDeadlineExceeded):
                        raise
                    logger.warning(
                        "billing_account_failed",
                        extra={
                            "structured": {
                                "stage": "account_bootstrap",
                                "create_operation_id": str(current.operation_id),
                                "reason": error.code,
                            }
                        },
                    )
                    if isinstance(error, BillingRefused):
                        if error.status in {401, 403} or error.code in {"billing_customer_pending", "billing_busy"}:
                            raise
                        raise BillingAccountFailure(error.code, error.status) from None
                    if isinstance(error, LbxScopeMismatch):
                        try:
                            await run_in_threadpool(apply_customer_read, factory, current, ambiguous=True)
                        except BillingRefused as conflict:
                            raise BillingAccountFailure(conflict.code, conflict.status) from None
                    raise BillingAccountFailure(
                        "billing_server_auth_failed"
                        if isinstance(error, (LbxAuthenticationFailed, LbxScopeForbidden))
                        else "billing_identity_conflict"
                        if isinstance(error, LbxScopeMismatch)
                        else "billing_source_invalid_response"
                        if isinstance(error, LbxResponseInvalid)
                        else "billing_source_rejected"
                        if isinstance(error, LbxProviderRejected)
                        else "billing_source_unavailable"
                    ) from None
    except PreflightDeadlineExceeded:
        # The admission context distinguishes its own expiry from caller cancellation.
        # Preserve the phase-specific errors after customer proof completes.
        if customer_ready:
            raise
        raise BillingAccountFailure("billing_customer_pending", 409) from None
