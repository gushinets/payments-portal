"""Send a claimed financial request and preserve evidence across cancellation."""

from asyncio import CancelledError, ensure_future, shield
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.core.errors import AppError
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial
from app.domains.purchases.contracts import FinancialOperation, Purchase
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.errors import LbxCreateNotSent, LbxError
from app.integrations.lbx.financial import CreateCancellation, NewAgreement, NewSubscription


async def claim_before_financial_send(
    claim: Awaitable[FinancialOperation],
    factory: SessionFactory,
    purchase: Purchase,
    *,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    one_time_claim: WorkClaim | None = None,
) -> FinancialOperation:
    # The DB unit may commit after cancellation. Drain its result before
    # deciding whether the original attempt needs a proven-no-send transition.
    claiming = ensure_future(claim)
    try:
        return await shield(claiming)
    except CancelledError:
        operation = await claiming
        if operation.may_send:
            await delegate(financial.proven_not_sent, factory, purchase, operation, one_time_claim=one_time_claim)
        raise


async def send_claimed(
    client: LbxServerClient,
    factory: SessionFactory,
    purchase: Purchase,
    operation: FinancialOperation,
    command: NewAgreement | NewSubscription,
    budget: PreflightBudget,
    *,
    work_claim: WorkClaim | None = None,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
) -> bool | None:
    """Send once and return the receipt writer's result, or None to stop this attempt."""
    cancellation = CreateCancellation()
    try:
        if isinstance(command, NewAgreement):
            provider_id = await client.create_agreement(command, budget=budget, cancellation=cancellation)
        else:
            provider_id = await client.create_subscription(command, budget=budget, cancellation=cancellation)
        return await delegate(financial.record_receipt, factory, purchase, operation, provider_id)
    except CancelledError:
        if cancellation.proven_not_sent and work_claim is None:
            await delegate(financial.proven_not_sent, factory, purchase, operation)
        raise
    except AppError as error:
        if isinstance(error, LbxCreateNotSent) and work_claim is None:
            await delegate(financial.proven_not_sent, factory, purchase, operation)
            return None
        # A repeat that never left Portal cannot disprove the original send.
        facts = error.response_facts if isinstance(error, LbxError) else None
        await delegate(
            financial.financial_pending,
            factory,
            purchase,
            operation,
            work_claim=work_claim,
            interruption=error.interruption if isinstance(error, LbxError) else None,
            failure_facts={
                "code": error.code,
                "http_status": facts.http_status if facts else None,
                "lbx_code": facts.lbx_code if facts else None,
                "reason": facts.reason if facts else "unknown",
            },
        )
        return None
