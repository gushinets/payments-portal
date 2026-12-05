"""Effective deadlines reuse the existing subscription expiry queue."""

from datetime import datetime

from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.paid_contracts import EffectiveState
from app.domains.identity.services.auth import as_utc
from app.infrastructure.persistence.billing_work import coalesce
from app.infrastructure.queries import billing_work, purchases
from app.infrastructure.queries.paid_access import latest_paid_allowance_start
from app.models import BillingProductAccessScope, ExternalSubscription


def effective_deadline(scope: BillingProductAccessScope) -> datetime | None:
    if scope.effective_access_document is None or scope.effective_access_until is None:
        return None
    state = EffectiveState.model_validate(scope.effective_access_document)
    return min(
        [
            as_utc(scope.effective_access_until),
            *(datetime.fromisoformat(item.period_end) for item in state.allowances if item.period_end),
            *(datetime.fromisoformat(item.valid_until) for item in state.grants if item.valid_until),
        ]
    )


def trust_expiry_payload(db: Session, sub: ExternalSubscription) -> dict[str, str]:
    # Later negative evidence does not establish or renew the source-trust window.
    basis = billing_work.trust_observation(db, sub.subscription_id, sub.last_authoritative_read_at)
    if basis is None:
        raise BillingRefused("subscription_provenance_unproven", 409)
    return {
        "supporting_observation_id": str(basis.observation_id),
        "deadline": as_utc(sub.projection_valid_until).isoformat(),
    }


def schedule_deadline(
    db: Session,
    sub: ExternalSubscription,
    scope: BillingProductAccessScope | None = None,
    *,
    evaluated_at: datetime | None = None,
) -> None:
    """Caller finishes business/state locks before touching queue rows."""
    if purchases.purchase_is_resolved(db, sub.purchase_intent_id, lock=True):
        return
    if scope and scope.primary_subscription_id == sub.subscription_id:
        start = latest_paid_allowance_start(db, sub.subscription_id)
        if start is not None:
            from app.infrastructure.queries.billing_reconciliation import database_now

            # Keep the paid evaluation's cutoff: a start excluded then still
            # needs authoritative work if it passes before this queue write.
            cutoff = as_utc(evaluated_at if evaluated_at is not None else database_now(db))
            if as_utc(start) > cutoff:
                # A claimed read leaves its next polling time dirty in the ORM.
                # Flush it before the SQL upsert so a later semantic no-op or
                # commit cannot overwrite the earlier start-boundary hint.
                db.flush()
                # This is authoritative reconciliation work, never a local
                # positive time-boundary transition. Preserve earlier work.
                coalesce(
                    db,
                    kind="subscription_reconciliation",
                    key=f"{sub.external_billing_account_id}:{sub.subscription_id}",
                    scope_kind="subscription",
                    reference=str(sub.subscription_id),
                    due=as_utc(start),
                    priority=1,
                    payload={},
                    hint=True,
                )
    deadlines = []
    if (
        sub.latest_observation_id is not None
        and sub.reconciliation_fencing_token
        and as_utc(sub.projection_valid_until) > as_utc(sub.last_authoritative_read_at)
    ):
        deadlines.append(as_utc(sub.projection_valid_until))
    paid = effective_deadline(scope) if scope and scope.primary_subscription_id == sub.subscription_id else None
    if paid is not None:
        deadlines.append(paid)
    if not deadlines:
        return
    deadline = min(deadlines)
    coalesce(
        db,
        kind="subscription_trust_expiry",
        key=f"{sub.external_billing_account_id}:{sub.subscription_id}",
        scope_kind="subscription",
        reference=str(sub.subscription_id),
        due=deadline,
        priority=1,
        payload={
            **trust_expiry_payload(db, sub),
            "access_basis_observation_id": str(scope.access_basis_observation_id) if paid else None,
            "deadline": deadline.isoformat(),
        },
        replace_deadline=True,
        revive_completed=paid is not None,
    )
