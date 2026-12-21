"""Decode saved purchase evidence without consulting mutable source configuration."""

import json
from datetime import date, datetime

from app.domains.purchases.contracts import AcceptedPurchase, PurchaseRefused
from app.models import ExternalCreateOperation, ExternalCreateOperationKind as Kind, PurchaseIntent


FINANCIAL_HINT_SCHEMA = "financial-create:v1"


def financial_dates(operation: ExternalCreateOperation) -> tuple[date | None, date | None]:
    """Keep the original agreement and blank subscription dates across recovery."""
    if operation.recovery_hint_schema_version != FINANCIAL_HINT_SCHEMA:
        return None, None
    try:
        request = operation.recovery_hint_document["request"]
        if not isinstance(request, dict):
            raise PurchaseRefused("purchase_history_unproven", 409)
        if operation.operation_kind == Kind.AGREEMENT:
            return date.fromisoformat(request["create_date"]), None
        if operation.operation_kind == Kind.SUBSCRIPTION and "subscription_start_date" in request:
            return None, datetime.fromisoformat(request["subscription_start_date"]).date()
    except (KeyError, TypeError, ValueError):
        raise PurchaseRefused("purchase_history_unproven", 409) from None
    return None, None


def accepted(row: PurchaseIntent) -> AcceptedPurchase:
    try:
        result = AcceptedPurchase.model_validate_json(json.dumps(row.accepted_snapshot))
    except (ValueError, TypeError):
        raise PurchaseRefused("purchase_history_unproven", 409) from None
    if (
        row.accepted_snapshot_schema_version != result.schema_version
        or row.product_id != result.meaning.product_id
        or row.mapping_revision_id != result.meaning.revision_id
        or row.accepted_commercial_fingerprint != result.offer.fingerprint
        or result.meaning.expected_fingerprint != result.offer.fingerprint
        or row.billing_offer_id != result.selection.billing_offer_id
        or result.selection.product_id != row.product_id
        or (result.technical_terms is not None and result.technical_terms.account_id != row.external_billing_account_id)
    ):
        raise PurchaseRefused("purchase_history_unproven", 409)
    return result
