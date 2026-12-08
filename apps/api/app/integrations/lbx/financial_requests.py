"""Financial CREATE and one-time endpoints on the scoped LBX Server transport."""

from datetime import date
from typing import TYPE_CHECKING, Any

from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.dto import LbxCatalogService, LbxEnvelope
from app.integrations.lbx.errors import LbxResponseInvalid
from app.integrations.lbx.financial import (
    MAX_FINANCIAL_INVENTORY_ROWS,
    AgreementCreated,
    CreateCancellation,
    NewAgreement,
    NewSubscription,
    SubscriptionCreated,
    require_provider_identity,
)
from app.integrations.lbx.one_time import (
    AssignedService,
    AssignmentCreated,
    Charge,
    Movement,
    NewAssignment,
    OneTimeLedger,
    PaymentMethod,
    Prepayment,
    SubscriptionInstance,
    WidgetPayment,
)


class FinancialLbxRequests:
    if TYPE_CHECKING:

        async def _read[T](
            self, path: str, model: type[LbxEnvelope[T]], *, budget: PreflightBudget, body: dict[str, Any] | None = None
        ) -> T: ...

        async def _create(
            self,
            path: str,
            model: type,
            body: dict[str, Any],
            *,
            budget: PreflightBudget,
            cancellation: CreateCancellation | None = None,
        ) -> Any: ...

    async def create_agreement(
        self, command: NewAgreement, *, budget: PreflightBudget, cancellation: CreateCancellation | None = None
    ) -> int:
        result = await self._create(
            "/agreements", AgreementCreated, command.request_document(), budget=budget, cancellation=cancellation
        )
        return result.agreement_id

    async def create_subscription(
        self, command: NewSubscription, *, budget: PreflightBudget, cancellation: CreateCancellation | None = None
    ) -> int:
        result = await self._create(
            "/subscriptions", SubscriptionCreated, command.request_document(), budget=budget, cancellation=cancellation
        )
        return result.subscription_id

    async def list_catalog_services(self, catalog_id: int, *, budget: PreflightBudget) -> list[LbxCatalogService]:
        require_provider_identity(catalog_id)
        rows = await self._read(
            f"/tariffs/catalogs/{catalog_id}/services", LbxEnvelope[list[LbxCatalogService]], budget=budget
        )
        if (
            len(rows) >= MAX_FINANCIAL_INVENTORY_ROWS
            or len({row.catalog_service_id for row in rows}) != len(rows)
            or any(row.catalog_id != catalog_id for row in rows)
        ):
            raise LbxResponseInvalid()
        return rows

    async def create_one_time_assignment(
        self,
        instance_id: int,
        command: NewAssignment,
        *,
        budget: PreflightBudget,
        cancellation: CreateCancellation | None = None,
    ) -> int:
        require_provider_identity(instance_id)
        receipt = await self._create(
            f"/one_time_services/{instance_id}",
            AssignmentCreated,
            command.model_dump(mode="json"),
            budget=budget,
            cancellation=cancellation,
        )
        return receipt.service_id

    async def one_time_assignments(self, agreement_id: int, *, budget: PreflightBudget) -> list[AssignedService]:
        require_provider_identity(agreement_id)
        rows = await self._read(
            "/one_time_services/",
            LbxEnvelope[list[AssignedService]],
            budget=budget,
            body={"agreement_id": agreement_id},
        )
        if len(rows) >= MAX_FINANCIAL_INVENTORY_ROWS or any(row.agreement_id != agreement_id for row in rows):
            raise LbxResponseInvalid()
        return rows

    async def one_time_ledger(
        self, *, agreement_id: int, user_id: int, since: date, through: date, budget: PreflightBudget
    ) -> OneTimeLedger:
        require_provider_identity(agreement_id)
        require_provider_identity(user_id)
        scope = {"agreement_id": agreement_id, "user_id": user_id}
        lo, hi = since.isoformat(), through.isoformat()
        payments = await self._read(
            "/payments",
            LbxEnvelope[list[WidgetPayment]],
            budget=budget,
            body=scope
            | {
                "pay_date_from": lo,
                "pay_date_to": hi,
            },
        )
        prepayments = await self._read(
            "/prepayments", LbxEnvelope[list[Prepayment]], budget=budget, body={"agreement_id": agreement_id}
        )
        charges = await self._read(
            "/charges",
            LbxEnvelope[list[Charge]],
            budget=budget,
            body={
                "agreement_id": agreement_id,
                "period_from": lo + " 00:00:00",
                "period_to": hi + " 23:59:59",
                "charges_type": 0,
                "show_zero_charges": True,
            },
        )
        movements = await self._read(
            "/balance_changes",
            LbxEnvelope[list[Movement]],
            budget=budget,
            body=scope
            | {
                "start_date": lo,
                "end_date": hi,
            },
        )
        methods = await self._read("/payment_methods", LbxEnvelope[list[PaymentMethod]], budget=budget, body=scope)
        if any(
            len(rows) >= MAX_FINANCIAL_INVENTORY_ROWS for rows in (payments, prepayments, charges, movements, methods)
        ):
            raise LbxResponseInvalid()
        return OneTimeLedger(payments, prepayments, charges, movements, methods)

    async def subscription_instances(
        self, subscription_id: int, *, budget: PreflightBudget
    ) -> list[SubscriptionInstance]:
        require_provider_identity(subscription_id)
        rows = await self._read(
            f"/subscriptions/{subscription_id}/history", LbxEnvelope[list[SubscriptionInstance]], budget=budget
        )
        if len(rows) >= MAX_FINANCIAL_INVENTORY_ROWS:
            raise LbxResponseInvalid()
        return rows
