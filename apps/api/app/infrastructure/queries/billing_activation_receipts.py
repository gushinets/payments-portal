"""Look up and serialize receipts in the new account-scoped ingress format."""

from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ExternalBillingWebhookDelivery, ExternalSubscription


def receipt(db: Session, *, account_id: str, payload_hash: str, schema: str) -> ExternalBillingWebhookDelivery | None:
    # PostgreSQL serializes identical deliveries even when no purchase exists.
    # The lock vanishes on rollback and is independent of the business row locks.
    if db.get_bind().dialect.name == "postgresql":
        digest = sha256(f"{schema}:{account_id}:{payload_hash}".encode()).digest()
        db.execute(select(func.pg_advisory_xact_lock(int.from_bytes(digest[:8], "big", signed=True))))
    row = ExternalBillingWebhookDelivery
    return db.scalar(
        select(row).where(
            row.external_billing_account_id == account_id,
            row.payload_hash == payload_hash,
            row.evidence_schema_version == schema,
        )
    )


def subscription_for_pair(
    db: Session, *, account_id: str, agreement_id: str, subscription_id: str
) -> ExternalSubscription | None:
    return db.scalar(
        select(ExternalSubscription).where(
            ExternalSubscription.external_billing_account_id == account_id,
            ExternalSubscription.external_agreement_id == agreement_id,
            ExternalSubscription.external_subscription_id == subscription_id,
        )
    )
