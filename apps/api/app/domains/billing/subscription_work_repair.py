"""Apply repair to the subscriptions already selected by a billing sweep."""

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.customers import lock_user
from app.domains.catalog.publication import SessionFactory
from app.infrastructure.queries import billing_reconciliation
from app.models import ExternalSubscription


def repair_selected_subscriptions(
    factory: SessionFactory,
    subscriptions: list[ExternalSubscription],
    schedule: Callable[[Session, ExternalSubscription], None],
) -> int:
    repaired = 0
    for candidate in subscriptions:
        try:
            with factory() as db:
                # Match foreground reconciliation: user first, then purchase and queue.
                # Keep purchase locks for just this subscription.
                lock_user(db, candidate.user_id, nowait=True)
                sub = billing_reconciliation.subscription(db, candidate.subscription_id)
                if sub is None:
                    continue
                schedule(db, sub)
                db.commit()
                repaired += 1
        except BillingRefused as error:
            if error.code != "billing_busy":
                raise
    return repaired
