"""One bounded point-read set; only this boundary interprets LBX lifecycle codes."""

from dataclasses import replace
from collections.abc import Awaitable, Callable
from datetime import timedelta

from app.core.settings import Settings
from app.core.time import utc_now
from app.domains.billing.reconciliation_contracts import (
    CommercialProof,
    IdentityProof,
    ReconciliationSubject,
    SubscriptionCandidateSubject,
    SubscriptionLifecycleReason,
    SubscriptionProof,
)
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.calendar import CalendarUse, calendar_use, normalize_access_end, normalize_calendar
from app.integrations.lbx.customer import LbxUser
from app.integrations.lbx.current_offer import ONE_TIME_TEST_ORIGIN, ONE_TIME_TEST_SELLER, current_billing_date
from app.integrations.lbx.dto import LbxRead, LbxTariff
from app.integrations.lbx.errors import LbxError, LbxResponseInvalid, LbxScopeMismatch
from app.integrations.lbx.financial import (
    ADMINISTRATIVE_BLOCKING,
    EMPTY_CALENDAR,
    Agreement,
    Subscription,
    agreement_is_closed,
    prove_effective_terms,
    subscription_lifecycle,
)
from app.integrations.lbx.selected_offer import PERIOD_ANCHORS
from app.integrations.lbx.one_time import provider_payment_day
from app.models import (
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)

MAX_RELEVANT_SUBSCRIPTIONS = 20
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
    identity = IdentityProof.INCOMPLETE
    closed = False
    agreement_calendar_complete = True
    if agreement is not None:
        try:
            closed = agreement_is_closed(agreement)
        except LbxResponseInvalid:
            agreement_calendar_complete = False
            reasons.append("agreement_calendar_incomplete")
    # Authenticated point URLs select canonical resources. Retain original-key,
    # owner, seller and relationship proof; do not compare returned self-IDs.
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
    original_key_conflict = (
        subscription is not None
        and isinstance(subject, SubscriptionCandidateSubject)
        and subject.subscription_key is not None
        and subscription.outer_id not in {None, subject.subscription_key}
    )
    pairs = customer_pairs + relationship_pairs
    if original_key_conflict or any(value is not None and value != wanted for value, wanted in pairs):
        identity = IdentityProof.CONFLICT
        if any(value is not None and value != wanted for value, wanted in customer_pairs):
            reasons.extend(("customer_identity_conflict", "customer_original_key_mismatch"))
        if original_key_conflict or any(value is not None and value != wanted for value, wanted in relationship_pairs):
            reasons.append("subscription_identity_conflict")
    elif all(value is not None for value, _ in pairs) and (
        len(pairs) == 5
        or (len(pairs) == 4 and subscription is None and isinstance(subject, ReconciliationSubject) and closed)
    ):
        # A retained canonical binding plus complete customer/agreement owner
        # proof suffices only for an agreement-based negative, never first bind.
        identity = IdentityProof.MATCH
    if identity == IdentityProof.INCOMPLETE:
        reasons.append("ownership_incomplete")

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
                if lifecycle == Lifecycle.ENDED and subscription.current_blocking == ADMINISTRATIVE_BLOCKING:
                    reasons.append(SubscriptionLifecycleReason.ADMINISTRATIVE_BLOCK)
        if closed:
            lifecycle, financial = Lifecycle.ENDED, Financial.BLOCKED
            calendar["agreement_close_date"] = agreement.close_date
            reasons.append(SubscriptionLifecycleReason.AGREEMENT_CLOSED)
        elif not agreement_calendar_complete and financial != Financial.BLOCKED:
            lifecycle, financial = None, None
    source_lifecycle = lifecycle
    if accepted.offer.one_time_amount is not None:
        # Inventory uses the observed lifecycle. Paid access after an ordinary end needs the ledger.
        if not closed and subscription and subscription.current_blocking in {0, 1} and lifecycle == Lifecycle.ENDED:
            lifecycle, financial = None, None
        elif financial == Financial.ALLOWED:
            financial = None
        cycle, use, calendar_complete = None, None, False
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
        access_end_at=normalize_access_end(calendar.get("subscription_end_date"))
        if accepted.offer.one_time_amount is None
        else None,
        existing_allowance_only=use is CalendarUse.EXISTING_ALLOWANCE_ONLY,
        source_lifecycle=source_lifecycle if lifecycle != source_lifecycle else None,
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
    try:
        agreement = await timely_point(
            lambda: client.get_agreement(agreement_id=int(subject.agreement_id), budget=budget), budget
        )
        reads.append("agreement")
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("agreement:" + error.code)
    try:
        subscription = await timely_point(
            lambda: client.get_subscription(subscription_id=int(subject.provider_subscription_id), budget=budget),
            budget,
        )
        reads.append("subscription")
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("subscription:" + error.code)
    try:
        tariff = await timely_point(
            lambda: client.get_tariff(tariff_id=subject.purchase.accepted.selection.tariff_id, budget=budget), budget
        )
        reads.append("tariff_policy")
    except (LbxError, PreflightDeadlineExceeded) as error:
        failures.append("tariff:" + error.code)
    proof = normalize_subscription(
        subject, configuration, user=user, agreement=agreement, tariff=tariff, subscription=subscription
    )
    before_ledger = proof
    if subject.purchase.accepted.offer.one_time_amount is not None:
        try:
            proof = await prove_one_time_settlement(
                client, subject, configuration, proof, agreement, subscription, budget
            )
        except (LbxError, PreflightDeadlineExceeded) as error:
            failures.append("one_time_ledger:" + error.code)
        if proof.one_time_settlement is not None:
            reads.append("one_time_ledger")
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
    if proof.one_time_settlement is not None and (failures or proof.identity != IdentityProof.MATCH):
        if proof.identity == IdentityProof.MATCH and proof.one_time_settlement.reversed:
            proof = replace(proof, complete=False)
        else:
            # A plain end discovered alongside positive ledger proof cannot
            # become a denial just because that proof missed the read budget.
            proof = replace(
                proof,
                one_time_settlement=None,
                financial=before_ledger.financial if proof.identity == IdentityProof.MATCH else None,
                lifecycle=before_ledger.lifecycle if proof.identity == IdentityProof.MATCH else proof.lifecycle,
                complete=False,
            )
    return replace(
        proof,
        read_started_at=started,
        read_finished_at=utc_now(),
        reads=tuple(reads),
        complete=proof.complete and not failures,
        reasons=proof.reasons + tuple(failures),
    )


async def prove_one_time_settlement(
    client: LbxServerClient,
    subject: ReconciliationSubject | SubscriptionCandidateSubject,
    configuration: Settings,
    proof: SubscriptionProof,
    agreement: Agreement | None,
    point: Subscription | None,
    budget: PreflightBudget,
) -> SubscriptionProof:
    accepted = subject.purchase.accepted
    amount = accepted.offer.one_time_amount
    currency = configuration.lbx_currency_mapping
    if (
        amount is None
        or currency is None
        or point is None
        or agreement is None
        or proof.identity != IdentityProof.MATCH
        or proof.commercial != CommercialProof.MATCH
        or configuration.lbx_provider_origin != ONE_TIME_TEST_ORIGIN
        or accepted.seller_id != ONE_TIME_TEST_SELLER
    ):
        return proof
    since = provider_payment_day(agreement.create_date) if agreement.create_date else None
    today = current_billing_date()
    if since is None or since > today:
        raise LbxResponseInvalid()
    if point.subscription_instance_id is None:
        instances = await client.subscription_instances(point.subscription_id, budget=budget)
        if len(instances) != 1:
            raise LbxResponseInvalid()
        point = point.model_copy(update={"subscription_instance_id": instances[0].subscription_instance_id})
    assignments = await client.one_time_assignments(agreement.agreement_id, budget=budget)
    if len(assignments) != 1 or len(point.services or ()) != 1:
        raise LbxResponseInvalid()
    assignment = assignments[0]
    service = point.services[0]
    assigned_on = provider_payment_day(assignment.time_from)
    if (
        (assignment.subscription_id, assignment.subscription_instance_id, assignment.service_id)
        != (point.subscription_id, point.subscription_instance_id, service.service_id)
        or (assignment.tariff_service_id, assignment.periodic_service, assignment.price, assignment.multiplicator)
        != (accepted.selection.tariff_service_id, 0, amount, accepted.selection.quantity)
        or assigned_on is None
        or not since <= assigned_on <= today
    ):
        raise LbxResponseInvalid()
    ledger = await client.one_time_ledger(
        agreement_id=agreement.agreement_id,
        user_id=agreement.user_id,
        since=since,
        through=today + timedelta(days=1),
        budget=budget,
    )
    again = await client.get_agreement(agreement_id=agreement.agreement_id, budget=budget)
    budget.check()
    if again != agreement:
        raise LbxResponseInvalid()
    settlement = ledger.settlement(agreement, point, amount, since, today, currency.provider_currency_id)
    if settlement is None or settlement.paid_on > assigned_on.isoformat():
        return replace(proof, reasons=proof.reasons + ("one_time_settlement_unproven",))
    if settlement.reversed:
        lifecycle = proof.lifecycle or (Lifecycle.ENDED if point.state == 3 else None)
        return replace(
            proof,
            complete=lifecycle is not None,
            lifecycle=lifecycle,
            financial=Financial.BLOCKED,
            one_time_settlement=settlement,
            reasons=proof.reasons + ("one_time_refunded",),
        )
    if proof.financial == Financial.BLOCKED:
        # A proven charge can bind the original history while source restrictions still deny access.
        return replace(proof, one_time_settlement=settlement)
    ended_on = provider_payment_day(point.subscription_end_date) if point.subscription_end_date else None
    valid_end_date = (
        ended_on is not None and ended_on.isoformat() not in EMPTY_CALENDAR and assigned_on <= ended_on <= today
    )
    if (
        point.current_blocking == 0
        and (proof.lifecycle == Lifecycle.ACTIVE or (point.state == 3 and valid_end_date))
        and not agreement_is_closed(again)
    ):
        return replace(
            proof,
            complete=True,
            lifecycle=Lifecycle.ENDED if point.state == 3 else Lifecycle.ACTIVE,
            financial=Financial.ALLOWED,
            one_time_settlement=settlement,
        )
    return proof
