"""Retain the original settlement and a confirmed return under the source fence."""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domains.billing.reconciliation_contracts import CommercialProof, OneTimeSettlement, SubscriptionProof
from app.models import BillingStateObservation, ExternalSubscription
from app.models import ExternalSubscriptionFinancialAccessStatus as Financial


def retain_one_time_settlement(
    db: Session, current: ExternalSubscription, proof: SubscriptionProof
) -> SubscriptionProof:
    stored = BillingStateObservation.evidence_document["one_time_settlement"]
    prior = db.scalar(
        select(stored)
        .where(
            BillingStateObservation.subscription_id == current.subscription_id,
            stored["payment_id"].as_string().is_not(None),
        )
        .order_by(stored["reversed"].as_boolean().desc(), BillingStateObservation.observed_at)
        .limit(1)
    )
    incoming = proof.one_time_settlement
    if prior is not None:
        original = OneTimeSettlement(**prior)
        if original.reversed:
            return replace(
                proof,
                lifecycle=proof.lifecycle or current.lifecycle_status,
                financial=Financial.BLOCKED,
                one_time_settlement=original,
                reasons=proof.reasons + ("one_time_refund_retained",),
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
    return proof
