from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session
from sqlalchemy.types import Enum as SqlAlchemyEnum
from sqlalchemy.types import Text

import app.models as models
import app.models.enums as model_enums
from app.core.database import Base
from app.models import (
    AcceptanceKind,
    BillingStateObservationKind,
    BillingWorkKind,
    BillingWorkScope,
    BillingWorkState,
    ExternalBillingCustomerBindingState,
    ExternalCreateOperationKind,
    ExternalCreateOperationState,
    ExternalSubscriptionCommercialAccessStatus,
    ExternalSubscriptionFinancialAccessStatus,
    ExternalSubscriptionLifecycleStatus,
    LegalEntityStatus,
    LegalEntityType,
    MagicLinkPurpose,
    PurchaseIntentState,
    Region,
    RegionStatus,
    UserStatus,
    WebhookDeliveryState,
)
from app.models._shared import PersistedEnumType


def _values(enum_cls: type) -> set[str]:
    return {member.value for member in enum_cls}


def test_canonical_enum_layer_contains_approved_vocabularies() -> None:
    assert _values(RegionStatus) == {"active"}
    assert _values(UserStatus) == {"active", "inactive"}
    assert _values(MagicLinkPurpose) == {"password_reset", "email_verification"}
    assert _values(LegalEntityStatus) == {"active"}
    assert _values(LegalEntityType) == {
        "individual_entrepreneur",
        "merchant_of_record",
        "company",
    }
    assert _values(AcceptanceKind) == {
        "privacy_consent",
        "terms_acceptance",
        "recurring_consent",
        "cookies",
    }
    assert _values(ExternalBillingCustomerBindingState) == {
        "unbound",
        "bound",
        "identity_conflict",
    }
    assert _values(PurchaseIntentState) == {
        "created",
        "preparing",
        "awaiting_external_result",
        "linked",
        "resolved_no_external_effect",
        "resolved_external_terminal",
        "failed_before_external_effect",
        "manual_review",
    }
    assert _values(ExternalCreateOperationKind) == {
        "customer",
        "agreement",
        "subscription",
    }
    assert _values(ExternalCreateOperationState) == {
        "pending",
        "proven_not_sent",
        "possible_send",
        "unknown",
        "bound",
        "manual_review",
    }
    assert _values(ExternalSubscriptionLifecycleStatus) == {
        "active",
        "inactive",
        "ended",
    }
    assert _values(ExternalSubscriptionFinancialAccessStatus) == {
        "unverified",
        "allowed",
        "blocked",
    }
    assert _values(ExternalSubscriptionCommercialAccessStatus) == {
        "eligible",
        "ineligible",
    }
    assert _values(BillingStateObservationKind) == {
        "authoritative_subscription_read",
        "target_product_discovery",
        "primary_selection",
        "deterministic_access_boundary",
        "allowance_activation",
    }
    assert _values(WebhookDeliveryState) == {"pending", "processed", "ignored"}
    assert _values(BillingWorkKind) == {
        "subscription_reconciliation",
        "subscription_trust_expiry",
        "billing_enrollment_sweep",
        "customer_inventory",
        "external_create_deadline",
        "external_create_recovery",
        "one_time_purchase",
        "access_invalidation",
        "allowance_exhaustion",
        "widget_activation_check",
    }
    assert _values(BillingWorkState) == {"pending", "running", "completed", "invalid", "done", "paused"}
    assert _values(BillingWorkScope) == {
        "allowance",
        "billing_account",
        "subscription",
        "customer",
        "create_operation",
        "user",
    }
    assert set(model_enums.__all__) == {
        "AcceptanceKind",
        "BillingStateObservationKind",
        "BillingWorkKind",
        "BillingWorkScope",
        "BillingWorkState",
        "ExternalBillingCustomerBindingState",
        "ExternalCreateOperationKind",
        "ExternalCreateOperationState",
        "ExternalSubscriptionCommercialAccessStatus",
        "ExternalSubscriptionFinancialAccessStatus",
        "ExternalSubscriptionLifecycleStatus",
        "LegalEntityStatus",
        "LegalEntityType",
        "MagicLinkPurpose",
        "PurchaseIntentState",
        "RegionStatus",
        "UserStatus",
        "WebhookDeliveryState",
    }


def test_legacy_commercial_models_and_enums_are_not_public() -> None:
    removed_symbols = {
        "Product",
        "Plan",
        "Order",
        "Payment",
        "Subscription",
        "Entitlement",
        "EntrypointSession",
        "PaymentProviderAccount",
        "PaymentStatus",
        "SubscriptionStatus",
    }

    assert removed_symbols.isdisjoint(models.__all__)
    assert removed_symbols.isdisjoint(model_enums.__all__)


def test_user_status_vocabulary_requires_explicit_auth_semantics() -> None:
    assert _values(UserStatus) == {"active", "inactive"}


def test_persisted_enum_type_validates_and_serializes_values() -> None:
    enum_type = PersistedEnumType(RegionStatus)

    assert enum_type.process_bind_param(RegionStatus.ACTIVE, None) == "active"
    assert enum_type.process_bind_param(None, None) is None
    assert enum_type.process_result_value("active", None) is RegionStatus.ACTIVE
    assert enum_type.process_result_value(None, None) is None

    with pytest.raises(TypeError):
        enum_type.process_bind_param("unknown", None)
    with pytest.raises(ValueError):
        enum_type.process_result_value("unknown", None)


def test_enum_backed_columns_use_text_storage() -> None:
    enum_columns = [
        column
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, PersistedEnumType)
    ]

    assert enum_columns
    assert all(isinstance(column.type.impl, Text) for column in enum_columns)
    assert all(not isinstance(column.type, SqlAlchemyEnum) for column in enum_columns)


def test_persisted_enum_type_rejects_plain_strings() -> None:
    enum_type = PersistedEnumType(RegionStatus)

    with pytest.raises(TypeError, match="expected RegionStatus or None, got str"):
        enum_type.process_bind_param("active", None)


def test_enum_backed_orm_round_trip_and_rejects_plain_string_binding() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        region = Region(
            code="ru",
            name="Russia",
            residency_zone="ru",
            default_currency="RUB",
            default_locale="ru-RU",
            status=RegionStatus.ACTIVE,
        )
        session.add(region)
        session.commit()
        session.expire_all()

        assert session.get(Region, "ru").status is RegionStatus.ACTIVE

        invalid_region = Region(
            code="invalid",
            name="Invalid",
            residency_zone="invalid",
            default_currency="INV",
            default_locale="invalid",
            status="not-a-status",
        )
        session.add(invalid_region)
        with pytest.raises(StatementError, match="expected RegionStatus or None, got str"):
            session.commit()
