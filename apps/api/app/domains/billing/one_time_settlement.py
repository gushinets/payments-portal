"""Retain the original settlement and a confirmed return under the source fence."""

from dataclasses import asdict, replace
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.reconciliation_contracts import CommercialProof, OneTimeSettlement, SubscriptionProof
from app.domains.purchases.contracts import Purchase
from app.domains.identity.services.auth import as_utc
from app.infrastructure.queries.billing_reconciliation import (
    database_now,
    original_refund,
    retained_one_time_settlement,
    scope,
)
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingStateObservationKind,
    ExternalSubscription,
    User,
)
from app.models import ExternalSubscriptionFinancialAccessStatus as Financial

_SETTLEMENT = TypeAdapter(OneTimeSettlement)
ORIGINAL_REFUND_SCHEMA = "original-one-time-refund:v1"
ONE_TIME_REFUND_RETAINED = "one_time_refund_retained"


def _decode_settlement(document: object) -> OneTimeSettlement:
    try:
        return _SETTLEMENT.validate_python(document)
    except ValidationError:
        raise BillingRefused("one_time_settlement_history_unproven", 409) from None


def confirmed_refund(proof: SubscriptionProof | None) -> OneTimeSettlement | None:
    if (
        proof is not None
        and proof.financial == Financial.BLOCKED
        and proof.one_time_settlement is not None
        and proof.one_time_settlement.reversed
    ):
        return proof.one_time_settlement
    return None


def retain_original_refund(
    db: Session, purchase_id: UUID, provider_subscription_id: str, proof: SubscriptionProof
) -> SubscriptionProof:
    saved = original_refund(db, purchase_id, schema=ORIGINAL_REFUND_SCHEMA)
    if saved is None:
        return proof
    subscription_id, document = saved
    refund = _decode_settlement(document)
    if subscription_id != provider_subscription_id or not refund.reversed:
        raise BillingRefused("one_time_settlement_history_unproven", 409)
    return replace(proof, financial=Financial.BLOCKED, one_time_settlement=refund)


def record_original_refund(
    db: Session,
    purchase: Purchase,
    provider_subscription_id: str,
    refund: OneTimeSettlement,
    proof: SubscriptionProof,
    *,
    subscription: ExternalSubscription | None,
) -> None:
    """Caller already checked the original operation and holds the user lock."""
    if subscription is None:
        saved = original_refund(db, purchase.id, schema=ORIGINAL_REFUND_SCHEMA)
        if saved is not None:
            if saved[0] != provider_subscription_id or _decode_settlement(saved[1]) != refund:
                raise BillingRefused("one_time_settlement_history_unproven", 409)
            return
    product_id = purchase.accepted.selection.product_id
    owner_scope = scope(db, purchase.user_id, product_id)
    if owner_scope is None:
        owner_scope = BillingProductAccessScope(user_id=purchase.user_id, product_id=product_id)
        db.add(owner_scope)
        db.flush()
    observation = BillingStateObservation(
        observation_kind=(
            BillingStateObservationKind.TARGET_PRODUCT_DISCOVERY
            if subscription is None
            else BillingStateObservationKind.AUTHORITATIVE_SUBSCRIPTION_READ
        ),
        external_billing_account_id=purchase.account_id,
        user_id=purchase.user_id,
        product_id=product_id,
        access_scope_id=owner_scope.access_scope_id,
        purchase_intent_id=purchase.id if subscription is None else None,
        subscription_id=subscription.subscription_id if subscription is not None else None,
        observed_at=proof.read_finished_at,
        evidence_schema_version=ORIGINAL_REFUND_SCHEMA,
        evidence_document={
            "provider_subscription_id": provider_subscription_id,
            "one_time_settlement": asdict(refund),
        },
        completeness_classification="preparation_only",
        result_classification="source_negative",
    )
    db.add(observation)
    if subscription is not None:
        from app.domains.billing.paid_access import apply_paid_source, commit_paid_state

        subscription.financial_access_status = Financial.BLOCKED
        db.flush()
        now = as_utc(database_now(db))
        apply_paid_source(
            db, owner_scope, subscription, purchase, proof, observation, now, skew_seconds=None, access_end_at=None
        )
        commit_paid_state(db, db.get(User, purchase.user_id), observation, now)


def retain_one_time_settlement(
    db: Session, current: ExternalSubscription, proof: SubscriptionProof
) -> SubscriptionProof:
    prior = retained_one_time_settlement(db, current.subscription_id)
    incoming = proof.one_time_settlement
    if prior is not None:
        original = _decode_settlement(prior)
        if original.reversed:
            reasons = proof.reasons
            if confirmed_refund(proof) != original:
                reasons += (ONE_TIME_REFUND_RETAINED,)
            return replace(
                proof,
                lifecycle=proof.lifecycle or current.lifecycle_status,
                financial=Financial.BLOCKED,
                one_time_settlement=original,
                reasons=reasons,
            )
        if incoming is not None and replace(incoming, reversed=False) != original:
            return replace(
                proof,
                commercial=CommercialProof.MISMATCH,
                financial=Financial.BLOCKED,
                one_time_settlement=None,
                reasons=proof.reasons + ("one_time_settlement_identity_changed",),
            )
    if incoming is None and proof.financial == Financial.ALLOWED:
        return replace(proof, financial=None, complete=False)
    if incoming is not None and incoming.reversed and proof.lifecycle is None:
        return replace(proof, lifecycle=current.lifecycle_status)
    return proof
