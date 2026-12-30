"""Linked synthetic records for PostgreSQL queue selection. No payment or provider I/O."""

from datetime import datetime, timedelta
from uuid import UUID, NAMESPACE_URL, uuid5

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.models import (
    BillingProductAccessScope,
    CommercialMappingRevision,
    CommercialProductHead,
    ExternalBillingCustomer,
    ExternalBillingCustomerBindingState,
    ExternalCreateOperation,
    ExternalCreateOperationKind,
    ExternalCreateOperationState,
    ExternalSubscription,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    LegalAcceptanceEvent,
    PurchasedAllowance,
    PurchaseIntent,
    PurchaseIntentState,
    User,
)

PRODUCT = "proposal_ai"
SEED = "dev-1076/v1"


def identity(kind: str, index: int = 1) -> UUID:
    return uuid5(NAMESPACE_URL, f"{SEED}/{kind}/{index}")


def seed_subscriptions(
    db: Session, config: Settings, now: datetime, *, count: int = 1, account: str | None = None
) -> None:
    """One customer per purchase. Every fifth subscription awaits activation."""
    account = account or config.lbx_external_billing_account_id
    indices = range(1, count + 1)
    revision = identity("revision")
    scope = dict(tenant_id=config.instance_tenant_id, region=config.instance_region)
    offer = dict(external_billing_account_id=account, billing_offer_id="test-offer")
    accepted = dict(**offer, accepted_commercial_fingerprint="test-terms")
    db.execute(
        insert(CommercialMappingRevision).values(
            **offer,
            mapping_revision_id=revision,
            revision_number=1,
            manifest_version="test",
            catalog_digest="test",
            mapping_schema_version="test",
            mapping_document={},
            published_at=now,
            published_by_principal="test",
        )
    )
    db.execute(
        insert(CommercialProductHead).values(
            external_billing_account_id=account,
            provider_origin=config.lbx_provider_origin,
            product_id=PRODUCT,
            mapping_revision_id=revision,
            revision_number=1,
        )
    )
    db.execute(
        insert(User),
        [
            dict(
                **scope,
                id=identity("user", i),
                email=f"claim{i}@example.test",
                email_normalized=f"claim{i}@example.test",
            )
            for i in indices
        ],
    )
    db.execute(
        insert(ExternalBillingCustomer),
        [
            dict(
                customer_id=identity("customer", i),
                user_id=identity("user", i),
                external_billing_account_id=account,
                provider_origin=config.lbx_provider_origin,
                billing_customer_key=f"customer-{i}",
                provider_customer_id=str(i),
                binding_state=ExternalBillingCustomerBindingState.BOUND,
            )
            for i in indices
        ],
    )
    db.execute(
        insert(LegalAcceptanceEvent),
        [dict(**scope, **accepted, id=identity("acceptance", i), user_id=identity("user", i)) for i in indices],
    )
    db.execute(
        insert(PurchaseIntent),
        [
            dict(
                **accepted,
                purchase_intent_id=identity("purchase", i),
                user_id=identity("user", i),
                customer_id=identity("customer", i),
                product_id=PRODUCT,
                mapping_revision_id=revision,
                client_idempotency_key=f"purchase-{i}",
                state=PurchaseIntentState.LINKED,
                accepted_snapshot_schema_version="test",
                accepted_snapshot={},
                legal_acceptance_event_id=identity("acceptance", i),
            )
            for i in indices
        ],
    )
    db.execute(
        insert(ExternalCreateOperation),
        [
            dict(
                create_operation_id=identity("operation", i),
                operation_kind=ExternalCreateOperationKind.SUBSCRIPTION,
                purchase_intent_id=identity("purchase", i),
                customer_id=identity("customer", i),
                external_billing_account_id=account,
                operation_state=ExternalCreateOperationState.BOUND,
                request_correlation_key=f"subscription-{i}",
                bound_external_object_id=str(i),
                resolved_at=now,
            )
            for i in indices
        ],
    )
    read_at = now - timedelta(minutes=10)
    db.execute(
        insert(ExternalSubscription),
        [
            dict(
                subscription_id=identity("subscription", i),
                user_id=identity("user", i),
                customer_id=identity("customer", i),
                purchase_intent_id=identity("purchase", i),
                external_billing_account_id=account,
                product_id=PRODUCT,
                mapping_revision_id=revision,
                external_subscription_id=str(i),
                external_agreement_id=str(i),
                lifecycle_status=Lifecycle.ACTIVE if i % 5 else Lifecycle.INACTIVE,
                financial_access_status=Financial.ALLOWED if i % 5 else Financial.UNVERIFIED,
                commercial_access_status=Commercial.ELIGIBLE if i % 5 else Commercial.INELIGIBLE,
                last_authoritative_read_at=read_at,
                projection_valid_until=read_at + timedelta(hours=6),
                reconciliation_lease_owner="reading" if i % 50 == 0 else None,
                reconciliation_lease_expires_at=now + timedelta(minutes=90) if i % 50 == 0 else None,
                reconciliation_fencing_token=1,
            )
            for i in indices
        ],
        execution_options={"render_nulls": True},
    )
    db.execute(
        insert(BillingProductAccessScope),
        [
            dict(
                access_scope_id=identity("scope", i),
                user_id=identity("user", i),
                product_id=PRODUCT,
                primary_subscription_id=identity("subscription", i) if i % 5 else None,
            )
            for i in indices
        ],
        execution_options={"render_nulls": True},
    )


def allowance(index: int, issued: datetime, end: datetime | None, *, cycle: int = 1) -> PurchasedAllowance:
    start = issued - timedelta(days=1)
    return PurchasedAllowance(
        allowance_id=identity(f"allowance-{cycle}", index),
        subscription_id=identity("subscription", index),
        product_id=PRODUCT,
        source_component_id="component",
        metric_key="runs",
        unit="run",
        quantity=100,
        provider_cycle_key=f"cycle-{cycle}",
        created_at=issued,
        cycle_schema_version="timestamp:v1" if end else "calendar:v1",
        period_start=start if end else None,
        period_end=end,
        provider_cycle_start=start if end else None,
        provider_cycle_end=end,
        cycle_date_start=None if end else start.date(),
        cycle_date_end=None if end else issued.date(),
        calendar_document={},
        terms_document={},
    )
