"""Compatibility at the retained authoritative observation boundary."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact, FinancialPointHistory
from app.domains.billing.reconciliation_evidence import SUBSCRIPTION_POINT_SCHEMA, retained_subscription_point
from app.models import BillingStateObservation, ExternalCreateOperationKind

OBSERVED = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)


def test_ended_subscription_point_preserves_live_evidence_for_the_same_id() -> None:
    live = FinancialPoint(
        kind=ExternalCreateOperationKind.SUBSCRIPTION,
        provider_object_id="567",
        fact=FinancialPointFact.SUBSCRIPTION_NON_ENDED,
        point_read_at=OBSERVED,
    )
    ended = FinancialPoint(
        kind=live.kind,
        provider_object_id=live.provider_object_id,
        fact=FinancialPointFact.SUBSCRIPTION_ENDED,
        point_read_at=OBSERVED + timedelta(seconds=1),
    )
    assert FinancialPointHistory(latest=live).retain(ended).latest == live
    assert FinancialPointHistory(latest=ended).retain(live).latest == live


@pytest.mark.parametrize("schema", ["subscription-reconciliation:v1", "subscription-reconciliation:v2"])
@pytest.mark.parametrize("lifecycle", [None, "ended", "active", "inactive"])
@pytest.mark.parametrize("provider_id", [None, "567"])
def test_legacy_observation_requires_exact_identity_and_non_ended_fact(
    schema: str, lifecycle: str | None, provider_id: str | None
) -> None:
    observation = BillingStateObservation(
        evidence_schema_version=schema,
        observed_at=OBSERVED,
        evidence_document={
            "identity": "match",
            "lifecycle": lifecycle,
            "provenance": {"provider_subscription_id": provider_id},
        },
    )
    point = retained_subscription_point(observation, "567")
    if provider_id == "567" and lifecycle in {"active", "inactive"}:
        assert point.provider_object_id == "567"
        assert point.fact == "subscription_non_ended"
        assert point.point_read_at == OBSERVED
    else:
        assert point is None


def test_legacy_preparation_retains_only_owned_normalized_lifecycle() -> None:
    observation = BillingStateObservation(
        evidence_schema_version="prepared-subscription:v1",
        observed_at=OBSERVED,
        evidence_document={
            "subscription_id": "567",
            "original_proof": {"subscription": {"identity": "conflict", "lifecycle": "active"}},
        },
    )
    assert retained_subscription_point(observation, "567") is None
    observation.evidence_document["original_proof"]["subscription"]["identity"] = "match"
    assert retained_subscription_point(observation, "567").point_read_at == OBSERVED


@pytest.mark.parametrize("bad_value", [None, "2026-11-30T04:00:00", "2026-11-30T05:00:00+00:00", 1796000000])
def test_point_read_does_not_fall_back_for_invalid_new_evidence(bad_value: object) -> None:
    observation = BillingStateObservation(
        evidence_schema_version=SUBSCRIPTION_POINT_SCHEMA,
        observed_at=OBSERVED,
        evidence_document={
            "point_fact": {
                "kind": "subscription",
                "provider_object_id": "567",
                "fact": "subscription_non_ended",
                "point_read_at": bad_value,
            },
        },
    )
    with pytest.raises(ValueError, match="retained subscription point"):
        retained_subscription_point(observation, "567")
    timestamp = OBSERVED - timedelta(seconds=20)
    observation.evidence_document["point_fact"]["point_read_at"] = timestamp.isoformat()
    assert retained_subscription_point(observation, "567").point_read_at == timestamp
    with pytest.raises(ValueError, match="another object"):
        retained_subscription_point(observation, "568")
