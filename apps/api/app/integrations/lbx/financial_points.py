"""Prove an exact financial point before reading tariff policy or inventory."""

from collections.abc import Awaitable, Callable
from datetime import date

from app.domains.billing.financial_point import FinancialPointFact as Fact
from app.domains.billing.reconciliation_contracts import (
    IdentityProof,
    ReconciliationSubject,
    SubscriptionCandidateSubject,
)
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.errors import LbxError, LbxResponseInvalid
from app.integrations.lbx.financial import (
    ACTIVE_SUBSCRIPTION_STATE,
    PROCESSING_SUBSCRIPTION_STATE,
    SCHEDULED_SUBSCRIPTION_STATE,
    WAITING_SUBSCRIPTION_STATE,
    Agreement,
    Subscription,
    agreement_has_no_close_date,
    prove_agreement,
    prove_effective_terms,
    subscription_lifecycle,
)
from app.models import ExternalCreateOperationKind as Kind, ExternalSubscriptionLifecycleStatus as Lifecycle

type RetainPoint = Callable[[str, Fact], Awaitable[None]]


def subscription_identity(
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    user: LbxUser | None,
    agreement: Agreement | None,
    subscription: Subscription | None,
    *,
    closed: bool = False,
) -> tuple[IdentityProof, tuple[str, ...]]:
    # Authenticated point URLs select canonical resources. Check the owner,
    # original key, seller and relationship independently of commercial terms.
    customer_pairs = [(user.outer_id, subject.customer.outer_key)] if user is not None else []
    relationship_pairs: list[tuple[object, object]] = []
    if agreement is not None:
        relationship_pairs.extend(
            (
                (agreement.user_id, int(subject.customer.provider_id)),
                (agreement.agreement_number, subject.agreement_key),
                (agreement.organization_id, subject.purchase.accepted.seller_id),
            )
        )
    if subscription is not None:
        relationship_pairs.append((subscription.agreement_id, int(subject.agreement_id)))
    reasons = []
    if any(value is not None and value != wanted for value, wanted in customer_pairs):
        reasons.extend(("customer_identity_conflict", "customer_original_key_mismatch"))
    if any(value is not None and value != wanted for value, wanted in relationship_pairs):
        reasons.append("subscription_identity_conflict")
    if reasons:
        return IdentityProof.CONFLICT, tuple(reasons)
    pairs = customer_pairs + relationship_pairs
    if all(value is not None for value, _ in pairs) and (
        len(pairs) == 5
        or (len(pairs) == 4 and subscription is None and isinstance(subject, ReconciliationSubject) and closed)
    ):
        return IdentityProof.MATCH, ()
    return IdentityProof.INCOMPLETE, ("ownership_incomplete",)


def is_original_agreement(
    agreement: Agreement,
    *,
    user_id: int,
    seller_id: int,
    number: str,
    original_date: date | None,
) -> bool:
    if original_date is None or agreement.create_date != original_date.isoformat():
        return False
    try:
        prove_agreement(agreement, user_id=user_id, seller_id=seller_id, number=number)
    except LbxError:
        return False
    return True


def is_open_original_agreement(
    agreement: Agreement,
    *,
    user_id: int,
    seller_id: int,
    number: str,
    original_date: date | None,
) -> bool:
    return agreement_has_no_close_date(agreement) and is_original_agreement(
        agreement, user_id=user_id, seller_id=seller_id, number=number, original_date=original_date
    )


def original_subscription_point_fact(
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    user: LbxUser | None,
    agreement: Agreement | None,
    subscription: Subscription,
) -> Fact | None:
    identity, _ = subscription_identity(subject, user, agreement, subscription)
    if identity != IdentityProof.MATCH:
        return None
    try:
        if isinstance(subject, SubscriptionCandidateSubject):
            accepted = subject.purchase.accepted
            original = next(op for op in subject.purchase.operations if op.kind == Kind.AGREEMENT)
            if (
                agreement is None
                or agreement.is_offer is not False
                or original.agreement_create_date is None
                or agreement.create_date != original.agreement_create_date.isoformat()
            ):
                return None
            prove_effective_terms(
                subscription, agreement_id=int(subject.agreement_id), selection=accepted.selection, offer=accepted.offer
            )
        lifecycle, _, _ = subscription_lifecycle(subscription)
    except LbxError:
        return None
    return Fact.SUBSCRIPTION_ENDED if lifecycle == Lifecycle.ENDED else Fact.SUBSCRIPTION_NON_ENDED


def is_non_ended_subscription(subscription: Subscription) -> bool:
    try:
        return subscription_lifecycle(subscription)[0] != Lifecycle.ENDED
    except LbxResponseInvalid:
        return False


def subscription_list_signals_non_ended(subscription: Subscription) -> bool:
    """Known non-ended LIST states can schedule a point GET without blocking data."""
    if subscription.current_blocking is None:
        return subscription.state in (
            WAITING_SUBSCRIPTION_STATE,
            SCHEDULED_SUBSCRIPTION_STATE,
            PROCESSING_SUBSCRIPTION_STATE,
            ACTIVE_SUBSCRIPTION_STATE,
        )
    return is_non_ended_subscription(subscription)
