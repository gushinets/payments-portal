"""Transaction-scoped serialization keys shared by maintenance and first binding."""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.infrastructure.queries.billing_customers import BillingRowLockBusy
from app.models import ExternalCreateOperationKind


def _lock(db: Session, *parts: str) -> None:
    # Namespaces and an unambiguous separator prevent customer/object key reuse.
    key = int.from_bytes(sha256("\x00".join(parts).encode()).digest()[:8], "big", signed=True)
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise BillingRowLockBusy from None
        raise


def lock_maintenance_customer(db: Session, account: str, customer_id: UUID) -> None:
    _lock(db, "payments-portal/maintenance-customer/v1", account, str(customer_id))


def lock_financial_object(db: Session, account: str, kind: ExternalCreateOperationKind, provider_id: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        _lock(db, "payments-portal/financial-object/v1", account, kind.value, provider_id)
