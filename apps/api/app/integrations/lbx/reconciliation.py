"""One bounded point-read set; only this boundary interprets LBX lifecycle codes."""

from dataclasses import replace
from collections.abc import Awaitable, Callable

from app.core.settings import Settings
from app.core.time import utc_now
from app.domains.billing.financial_point import FinancialPointFact as Fact
from app.domains.billing.reconciliation_contracts import (
    CommercialProof,
    IdentityProof,
    ReconciliationSubject,
    SubscriptionCandidateSubject,
    SubscriptionProof,
)
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded, PreflightSaturated
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.calendar import (
    CalendarUse,
    calendar_use,
    normalize_access_end,
    normalize_calendar,
)
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.dto import LbxRead, LbxTariff
from app.integrations.lbx.errors import LbxError, LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import (
    Agreement,
    Subscription,
    agreement_is_closed,
    prove_effective_terms,
    subscription_lifecycle,
)
from app.integrations.lbx.financial_points import (
    RetainPoint,
    is_open_original_agreement,
    original_subscription_point_fact,
    subscription_identity,
)
from app.integrations.lbx.selected_offer import PERIOD_ANCHORS
from app.models import (
    ExternalCreateOperationKind as Kind,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)

MAX_RELEVANT_SUBSCRIPTIONS = 20

type AgreementPointRead = Callable[[LbxUser | None], Awaitable[Agreement]]
type SubscriptionPointRead = Callable[[LbxUser | None], Awaitable[Subscription]]


CALENDAR_FIELDS = (
    "subscription_start_date",
    "subscription_end_date",
    "subscription_instance_start_date",
    "subscription_instance_end_date",
    "last_tariffication_period_start",
    "last_tariffication_period_end",
)


def normalize_subscription(
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    configuration: Settings,
    *,
    user: LbxUser | None,
    agreement: Agreement | None,
    tariff: LbxRead[LbxTariff] | None,
    subscription: Subscription | None,
) -> SubscriptionProof:
    """Independent identity, commercial, lifecycle and calendar conclusions."""
    now = utc_now()
    reasons: list[str] = []
    closed = False
    agreement_calendar_complete = True
    if agreement is not None:
        try:
            closed = agreement_is_closed(agreement)
        except LbxResponseInvalid:
            agreement_calendar_complete = False
            reasons.append("agreement_calendar_incomplete")
    identity, identity_reasons = subscription_identity(subject, user, agreement, subscription, closed=closed)
    reasons.extend(identity_reasons)

    commercial = CommercialProof.INCOMPLETE
    accepted = subject.purchase.accepted
    if subscription is not None and identity != IdentityProof.CONFLICT:
        try:
            prove_effective_terms(
                subscription, agreement_id=int(subject.agreement_id), selection=accepted.selection, offer=accepted.offer
            )
        except LbxResponseInvalid:
            reasons.append("effective_terms_incomplete")
        except LbxScopeMismatch:
            commercial = CommercialProof.MISMATCH
            reasons.append("effective_terms_mismatch")
        else:
            commercial = CommercialProof.MATCH
    terms_incomplete = commercial == CommercialProof.INCOMPLETE
    # Applicable policy, not current sale visibility, catalog prices or membership.
    policy_incomplete = False
    if tariff is None:
        policy_incomplete = True
        reasons.append("tariff_policy_incomplete")
    elif (
        # LbxRead carries the configured HTTP origin identity, whereas the
        # purchase may retain a separately proven historical storage scope.
        tariff.external_billing_account_id != configuration.lbx_external_billing_account_id
        or accepted.provider_origin != configuration.lbx_provider_origin
        or tariff.tariff_id != accepted.selection.tariff_id
        or tariff.observed_at.utcoffset() is None
    ):
        policy_incomplete = True
        # Contradictory source scope cannot establish this canonical subject,
        # including for a negative conclusion. An unavailable policy read is
        # different: the other owned point reads can still prove a block/end.
        if identity != IdentityProof.CONFLICT:
            identity = IdentityProof.INCOMPLETE
        reasons.append("tariff_provenance_conflict")
    else:
        policy = tariff.value
        flags = {
            "payment_type": 0,
            "balance_blocks": 1,
            "dynamic_rent": 0,
            "dynamic_rent_unblock_type": 0,
            "demo_period_length": 0,
            "proportional_rent": 0,
        }
        mapping = configuration.lbx_currency_mapping
        if (
            any(getattr(policy, field) is None for field in (*flags, "currency_id", "float_period"))
            or any(
                getattr(policy, field) not in {0, 1}
                for field in ("payment_type", "balance_blocks", "dynamic_rent_unblock_type", "proportional_rent")
            )
            or policy.dynamic_rent not in {0, 1, 2}
            or policy.float_period not in PERIOD_ANCHORS
        ):
            policy_incomplete = True
            reasons.append("tariff_policy_incomplete")
        elif mapping is None:
            policy_incomplete = True
            reasons.append("currency_interpretation_incomplete")
        elif (
            any(getattr(policy, field) != value for field, value in flags.items())
            or policy.currency_id != mapping.provider_currency_id
            or mapping.iso_currency != accepted.offer.money.currency
            or mapping.scale != accepted.offer.money.decimal_places
            or PERIOD_ANCHORS.get(policy.float_period) != accepted.offer.period.anchor
        ):
            commercial = CommercialProof.MISMATCH
            reasons.append("unsupported_prepaid_policy")
    if agreement is None or agreement.is_offer is None:
        policy_incomplete = True
        reasons.append("agreement_policy_incomplete")
    elif agreement.is_offer:
        commercial = CommercialProof.MISMATCH
        reasons.append("agreement_policy_mismatch")
    if policy_incomplete or terms_incomplete:
        commercial = CommercialProof.INCOMPLETE

    lifecycle, financial = None, None
    calendar = {field: getattr(subscription, field) for field in CALENDAR_FIELDS} if subscription else {}
    cycle = normalize_calendar(calendar, accepted.offer.period)
    use = calendar_use(calendar, period=accepted.offer.period, cycle=cycle)
    calendar_complete = use is not None
    if identity == IdentityProof.MATCH:
        if subscription is not None:
            try:
                lifecycle, financial, reason = subscription_lifecycle(subscription)
            except LbxResponseInvalid:
                reasons.append("lifecycle_unknown")
            else:
                reasons.append(reason)
        if closed:
            lifecycle, financial = Lifecycle.ENDED, Financial.BLOCKED
            calendar["agreement_close_date"] = agreement.close_date
            reasons.append("agreement_closed")
        elif not agreement_calendar_complete and financial != Financial.BLOCKED:
            lifecycle, financial = None, None
    positive = financial == Financial.ALLOWED
    if positive and not calendar_complete:
        reasons.append("current_calendar_incomplete")
    if positive and commercial == CommercialProof.INCOMPLETE:
        financial = None
    complete = (
        identity == IdentityProof.MATCH
        and commercial != CommercialProof.INCOMPLETE
        and lifecycle is not None
        and financial is not None
        and agreement_calendar_complete
    )
    return SubscriptionProof(
        now,
        now,
        identity,
        commercial,
        lifecycle,
        financial,
        calendar,
        calendar_complete,
        complete,
        tuple(reasons),
        (),
        cycle=cycle if calendar_complete else None,
        access_end_at=normalize_access_end(calendar.get("subscription_end_date")),
        existing_allowance_only=use is CalendarUse.EXISTING_ALLOWANCE_ONLY,
    )


async def timely_point[T](read: Callable[[], Awaitable[T]], budget: PreflightBudget) -> T:
    """Reject both values and scope errors returned after the read deadline."""
    budget.check()
    try:
        value = await read()
    except LbxError:
        budget.check()
        raise
    budget.check()
    return value


async def _agreement_has_competitor(
    client: LbxServerClient, subject: ReconciliationSubject | SubscriptionCandidateSubject, budget: PreflightBudget
) -> bool:
    """Prove payment isolation using the same lifecycle rules as inventory."""
    agreement_id = int(subject.agreement_id)

    async def discover() -> tuple[Subscription, ...]:
        return await client.discover_subscriptions(
            user_id=int(subject.customer.provider_id), agreement_id=agreement_id, budget=budget
        )

    rows = await timely_point(discover, budget)
    if len(rows) > MAX_RELEVANT_SUBSCRIPTIONS:
        raise LbxResponseInvalid()
    for candidate in rows:
        if str(candidate.subscription_id) == subject.provider_subscription_id:
            continue
        point = await timely_point(
            lambda: client.get_subscription(subscription_id=candidate.subscription_id, budget=budget), budget
        )
        if (point.agreement_id, point.tariff_id) != (agreement_id, candidate.tariff_id):
            raise LbxResponseInvalid()
        if subscription_lifecycle(point)[0] != Lifecycle.ENDED:
            return True
    again = await timely_point(discover, budget)
    if sorted((row.subscription_id, row.tariff_id) for row in rows) != sorted(
        (row.subscription_id, row.tariff_id) for row in again
    ):
        raise LbxResponseInvalid()
    return False


async def read_subscription_proof(
    client: LbxServerClient,
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    configuration: Settings,
    *,
    budget: PreflightBudget,
    check_agreement_inventory: bool = False,
    retain_point: RetainPoint | None = None,
    read_agreement: AgreementPointRead | None = None,
    read_point: SubscriptionPointRead | None = None,
) -> SubscriptionProof:
    started = utc_now()
    user, agreement, tariff, subscription = None, None, None, None
    reads: list[str] = []
    failures: list[str] = []
    # Read owner and lifecycle before potentially slow policy. Timely negatives
    # survive an unavailable policy, while every late point result is rejected.
    try:
        user = await timely_point(
            lambda: client.get_user(user_id=int(subject.customer.provider_id), budget=budget), budget
        )
        reads.append("customer")
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("customer:" + error.code)
    # The authenticated point URL selects the agreement (ADR 0005).
    try:
        agreement = (
            await read_agreement(user)
            if read_agreement is not None
            else await timely_point(
                lambda: client.get_agreement(agreement_id=int(subject.agreement_id), budget=budget), budget
            )
        )
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("agreement:" + error.code)
    else:
        reads.append("agreement")
        if retain_point is not None and user is not None and user.outer_id == subject.customer.outer_key:
            original = next(op for op in subject.purchase.operations if op.kind == Kind.AGREEMENT)
            if is_open_original_agreement(
                agreement,
                user_id=int(subject.customer.provider_id),
                seller_id=subject.purchase.accepted.seller_id,
                number=subject.agreement_key,
                original_date=original.agreement_create_date,
            ):
                await retain_point(subject.agreement_id, Fact.AGREEMENT_OPEN)
    try:
        subscription = (
            await read_point(user)
            if read_point is not None
            else await timely_point(
                lambda: client.get_subscription(subscription_id=int(subject.provider_subscription_id), budget=budget),
                budget,
            )
        )
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("subscription:" + error.code)
    else:
        reads.append("subscription")
        if (
            retain_point is not None
            and original_subscription_point_fact(subject, user, agreement, subscription) == Fact.SUBSCRIPTION_NON_ENDED
        ):
            await retain_point(subject.provider_subscription_id, Fact.SUBSCRIPTION_NON_ENDED)
    try:
        tariff = await timely_point(
            lambda: client.get_tariff(tariff_id=subject.purchase.accepted.selection.tariff_id, budget=budget), budget
        )
        reads.append("tariff_policy")
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("tariff:" + error.code)
    except PreflightSaturated as error:
        # The optional historical read may still own the slot while cleaning up.
        if (
            not isinstance(subject, ReconciliationSubject)
            or subscription is None
            or str(subscription.agreement_id) == subject.agreement_id
        ):
            raise
        failures.append("tariff:" + error.code)
    proof = normalize_subscription(
        subject, configuration, user=user, agreement=agreement, tariff=tariff, subscription=subscription
    )
    if any(
        failure.endswith(":" + LbxScopeMismatch().code)
        for failure in failures
        if failure.split(":", 1)[0] in {"customer", "agreement", "subscription"}
    ):
        conflicts = tuple(
            "customer_identity_conflict" if failure.startswith("customer:") else "subscription_identity_conflict"
            for failure in failures
            if failure.endswith(":" + LbxScopeMismatch().code) and not failure.startswith("tariff:")
        )
        proof = replace(
            proof, identity=IdentityProof.CONFLICT, lifecycle=None, financial=None, reasons=proof.reasons + conflicts
        )
    if (
        check_agreement_inventory
        and proof.identity == IdentityProof.MATCH
        and proof.commercial == CommercialProof.MATCH
        and proof.lifecycle in {Lifecycle.ACTIVE, Lifecycle.INACTIVE}
    ):
        try:
            competing = await _agreement_has_competitor(client, subject, budget)
        except (LbxError, PreflightDeadlineExceeded) as error:
            failures.extend(("agreement_inventory_incomplete", "agreement_inventory:" + error.code))
        else:
            reads.append("agreement_inventory")
            if competing:
                proof = replace(
                    proof,
                    identity=IdentityProof.CONFLICT,
                    complete=False,
                    reasons=proof.reasons + ("subscription_identity_conflict", "dedicated_agreement_conflict"),
                )
    try:
        budget.check()
    except PreflightDeadlineExceeded:
        failures.append("read_budget_exhausted")
    return replace(
        proof,
        read_started_at=started,
        read_finished_at=utc_now(),
        reads=tuple(reads),
        complete=proof.complete and not failures,
        reasons=proof.reasons + tuple(failures),
    )
