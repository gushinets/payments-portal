"""Stage 2: shared reconciliation commits source facts and paid state atomically."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.composition.backend_consumers import initialize_backend_consumers
from apps.api.tests.support.backend_consumers import backend_consumer
from app.composition.purchases import advance_purchase, confirm_purchase, review_purchase
from app.composition.reconciliation import reconcile_subscription
from app.composition.sources import SourceResources, source_resources
from app.core.settings import Settings
from app.domains.billing import background_recovery, paid_read, work
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.paid_cycles import CycleKind, classify_cycle
from app.domains.billing.reconciliation_contracts import ReconciliationResult
from app.domains.billing.work_contracts import WorkLane
from app.infrastructure.queries import billing_reconciliation
from app.integrations.lbx.calendar import normalize_calendar
from app.integrations.lbx.errors import LbxUnavailable
from app.models import (
    AccessInvalidationOutbox,
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    ExternalSubscription,
    PaidAccessState,
    PurchasedAllowance,
)
from apps.api.tests.factories.purchase_terms import reviewed_meaning
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.reconciliation_checkpoint import capture_before_apply
from apps.api.tests.test_any709_step3_postgres import TOKEN, setup_purchase

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


@dataclass(frozen=True)
class Scenario:
    factory: sessionmaker[Session]
    config: Settings
    transport: PurchaseTransport
    sources: SourceResources
    subscription_id: UUID


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def paid_source(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Scenario]:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory = postgres_session_factory
    config = step1_settings(purchase_test_terms_enabled=True, paid_access_clock_skew_seconds=10)
    initialize_backend_consumers(config.model_copy(update={"backend_consumers": (backend_consumer(),)}), factory)
    transport = setup_purchase(factory)
    async with source_resources(
        config,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(transport.respond),
    ) as sources:
        link, offer, documents, terms = await review_purchase(
            sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
        )
        purchase = await confirm_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            key="paid-writer",
            meaning=reviewed_meaning("proposal_ai", link.mapping_revision_id, offer.fingerprint, documents, terms),
        )
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        with factory() as db:
            sub = db.scalar(select(ExternalSubscription))
            # Stage 2 consumes an existing primary. Selection belongs to stage 3.
            db.add(
                BillingProductAccessScope(
                    user_id=sub.user_id, product_id=sub.product_id, primary_subscription_id=sub.subscription_id
                )
            )
            subscription_id = sub.subscription_id
            db.commit()
        transport.subscriptions[0].update(
            state=2,
            subscription_start_date="2026-10-01",
            subscription_instance_start_date="2026-10-01",
            last_tariffication_period_start="2026-10-01",
            last_tariffication_period_end="2026-10-31",
        )
        yield Scenario(factory, config, transport, sources, subscription_id)


async def reconcile(scenario: Scenario, *, config: Settings | None = None) -> ReconciliationResult:
    return await reconcile_subscription(
        scenario.sources.require_lbx(),
        scenario.sources.billing,
        config or scenario.config,
        factory=scenario.factory,
        subscription_id=scenario.subscription_id,
    )


def persisted(factory: sessionmaker[Session]) -> tuple:
    """Compare committed semantics, evidence and queue after a failed transaction."""
    with factory() as db:
        sub = db.scalar(select(ExternalSubscription))
        scope = db.scalar(select(BillingProductAccessScope))
        state = db.scalar(select(PaidAccessState))
        outbox = db.scalar(select(AccessInvalidationOutbox))
        return (
            (
                sub.lifecycle_status,
                sub.financial_access_status,
                sub.commercial_access_status,
                sub.last_authoritative_read_at,
                sub.projection_valid_until,
                sub.latest_observation_id,
            ),
            (
                scope.primary_subscription_id,
                scope.effective_access_document,
                scope.effective_access_until,
                scope.access_basis_observation_id,
            ),
            (state.access_revision, state.effective_state_document) if state else None,
            (outbox.pending_revision, outbox.delivered_revision, outbox.attempt_count) if outbox else None,
            tuple(db.scalars(select(PurchasedAllowance.allowance_id).order_by(PurchasedAllowance.allowance_id))),
            db.scalar(select(func.count()).select_from(BillingStateObservation)),
            tuple(
                db.execute(
                    select(
                        BillingWorkItem.work_item_id, BillingWorkItem.next_attempt_at, BillingWorkItem.payload_document
                    ).order_by(BillingWorkItem.work_item_id)
                ).all()
            ),
        )


async def test_paid_writer_first_noop_empty_and_same_cycle_recovery(paid_source: Scenario) -> None:
    scenario = paid_source
    assert persisted(scenario.factory)[2:5] == (None, None, ())
    first = await reconcile(scenario)
    one = persisted(scenario.factory)
    assert one[2][0] == one[3][0] == 1
    assert one[2][1]["grants"] == [{"product_id": "proposal_ai", "valid_until": None}]
    assert one[2][1]["allowances"][0]["quantity"] == 100
    assert one[2][1]["allowances"][0]["period_end"] is None
    with scenario.factory() as db:
        assert db.get(BillingStateObservation, first.observation_id).resulting_access_revision == 1
        outbox = db.scalar(select(AccessInvalidationOutbox))
        outbox.attempt_count = 3
        outbox.last_error_classification = "unavailable"
        db.commit()
    noop = await reconcile(scenario)
    same = persisted(scenario.factory)
    assert same[2] == one[2] and same[4] == one[4]
    assert same[3] == (1, 0, 3)
    assert same[1][2] > one[1][2]  # A new positive read renews support, not semantic identity.
    with scenario.factory() as db:
        assert db.get(BillingStateObservation, noop.observation_id).resulting_access_revision is None
    scenario.transport.subscriptions[0]["current_blocking"] = 1
    negative = await reconcile(scenario)
    empty = persisted(scenario.factory)
    assert empty[2] == (2, {"grants": [], "allowances": []})
    assert empty[3] == (2, 0, 3) and empty[4] == one[4]
    assert empty[0][3:5] == same[0][3:5]
    with scenario.factory() as db:
        assert db.get(BillingStateObservation, negative.observation_id).resulting_access_revision == 2
    scenario.transport.subscriptions[0]["current_blocking"] = 0
    await reconcile(scenario)
    restored = persisted(scenario.factory)
    assert restored[2] == (3, one[2][1]) and restored[4] == one[4]


@pytest.mark.parametrize("close_day", ["11-26", "11-27", "12-25"])
@pytest.mark.parametrize(
    "closure", ["date", "local_time", "offset", "blocked", "timestamp_cycle", "timestamp_date", "timestamp_local_time"]
)
async def test_scheduled_monthly_close_preserves_issued_allowance(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch, closure: str, close_day: str
) -> None:
    scenario = paid_source
    factory = scenario.factory
    year = datetime.now(UTC).year + 1
    close_at = datetime.fromisoformat(f"{year}-{close_day}T18:00:00+03:00")
    now = close_at - timedelta(hours=2)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    monkeypatch.setattr(paid_read, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    timestamp_cycle = closure.startswith("timestamp_")
    zoned_close = closure in {"offset", "timestamp_cycle"}
    cycle_start = f"{year}-11-26T00:00:00+03:00" if timestamp_cycle else f"{year}-11-26"
    cycle_end = f"{year}-12-26T00:00:00+03:00" if timestamp_cycle else f"{year}-12-25"
    instance_start = cycle_start if timestamp_cycle else f"{year}-11-26 00:00:00"
    point.update(
        subscription_start_date=instance_start,
        subscription_instance_start_date=instance_start,
        last_tariffication_period_start=cycle_start,
        last_tariffication_period_end=cycle_end,
    )
    with factory() as db:
        user_id = db.get(ExternalSubscription, scenario.subscription_id).user_id
    consumer = backend_consumer()
    await reconcile(scenario)
    initial = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    (original,) = initial.document.allowances
    assert original.quantity > 0

    if closure in {"date", "timestamp_date"}:
        raw_end = close_at.date().isoformat()
    elif zoned_close:
        raw_end = close_at.isoformat()
    else:
        raw_end = close_at.replace(tzinfo=None).isoformat(" ")
    instance_end = close_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if closure == "timestamp_cycle" else raw_end
    point.update(subscription_end_date=raw_end, subscription_instance_end_date=instance_end)
    result = await reconcile(scenario)
    scheduled = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    assert scheduled.document.allowances == (original,)
    assert result.proof.calendar_complete
    # A date alone on the nominal last day still uses the standard calendar.
    assert result.proof.existing_allowance_only == (closure != "date" or close_day != "12-25")
    assert "existing_allowance_only" not in result.proof.document()
    if timestamp_cycle:
        point.pop("subscription_instance_end_date")
        now += timedelta(minutes=15)
    await reconcile(scenario)
    repeated = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    assert repeated.document == scheduled.document
    assert repeated.revision == scheduled.revision
    assert persisted(factory)[4] == (UUID(original.allowance_id),)

    if zoned_close:
        cutoff = close_at.astimezone(UTC) - timedelta(seconds=10)
        assert scheduled.document.grants[0].valid_until == cutoff.isoformat()
        now = cutoff - timedelta(seconds=20)
        near_close = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
        assert near_close.document.allowances == (original,) and near_close.expires_at <= cutoff
        now = cutoff
        with pytest.raises(BillingRefused, match="paid_access_deadline_pending"):
            paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
        requests_before_expiry = len(scenario.transport.requests)
        for _ in range(5):
            claim = work.claim_work(factory, scenario.config, WorkLane.LOCAL)
            assert claim is not None
            if claim.kind == work.EXPIRY:
                work.expire_trust(factory, claim)
                break
            assert claim.kind == background_recovery.DEADLINE
            background_recovery.apply_deadline(factory, claim)
        else:
            pytest.fail("Scheduled access cutoff was not processed")
        assert len(scenario.transport.requests) == requests_before_expiry
    else:
        assert scheduled.document.grants[0].valid_until is None
        if closure in {"blocked", "timestamp_local_time"}:
            point["current_blocking"] = 1
        else:
            now = close_at + timedelta(seconds=1)
            point["state"] = 3
        await reconcile(scenario)

    ended = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    assert ended.revision > scheduled.revision
    assert not ended.document.grants and not ended.document.allowances
    assert persisted(factory)[4] == (UUID(original.allowance_id),)


@pytest.mark.parametrize(
    ("cycle_start", "cycle_end", "anchor_offset", "close", "read_at"),
    [
        pytest.param("11-26T00:00:00", "12-26T00:00:00", 0, "12-25 22:30:00", "12-25T22:00:00", id="local-last-day"),
        pytest.param("11-26T23:30:00", "12-26T23:30:00", 4, "11-26", "11-26T23:45:00", id="date-first-day"),
    ],
)
async def test_offset_free_timestamp_close_keeps_issued_anchor_offset(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    cycle_start: str,
    cycle_end: str,
    anchor_offset: int,
    close: str,
    read_at: str,
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    start = f"{year}-{cycle_start}+03:00"
    end = f"{year}-{cycle_end}+03:00"
    anchor = datetime.fromisoformat(start)
    reencoded_anchor = anchor.astimezone(timezone(timedelta(hours=anchor_offset))).isoformat()
    now = datetime.fromisoformat(f"{year}-{read_at}+03:00")
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=start,
        subscription_instance_start_date=start,
        last_tariffication_period_start=start,
        last_tariffication_period_end=end,
    )
    first = await reconcile(scenario)
    original = persisted(scenario.factory)
    assert first.proof.cycle is not None and len(original[4]) == 1

    point.update(subscription_end_date=f"{year}-{close}", subscription_instance_end_date=f"{year}-{close}")
    now += timedelta(minutes=1)
    control = await reconcile(scenario)
    before = persisted(scenario.factory)
    assert control.proof.access_end_at is None and control.proof.existing_allowance_only
    assert before[2] == original[2]

    point["subscription_instance_start_date"] = reencoded_anchor
    now += timedelta(minutes=1)
    fresh = await reconcile(scenario)
    period = first.purchase.accepted.offer.period
    same_cycle = classify_cycle(
        normalize_calendar(fresh.proof.calendar, period),
        period,
        first=first.proof.cycle,
        latest=first.proof.cycle,
    )
    assert same_cycle.kind is CycleKind.SAME
    assert fresh.proof.access_end_at is None
    after = persisted(scenario.factory)
    assert after[4] == original[4]
    assert after[2] == before[2]
    assert fresh.proof.calendar_complete and fresh.proof.existing_allowance_only


@pytest.mark.parametrize("date_only", [True, False], ids=["date", "local-time"])
@pytest.mark.parametrize("prior_cycle_issued", [False, True], ids=["first", "next"])
async def test_offset_free_timestamp_close_can_only_reuse_the_current_allowance(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch, date_only: bool, prior_cycle_issued: bool
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    point = scenario.transport.subscriptions[0]
    first_start = f"{year}-11-26T00:00:00+03:00"
    next_start = f"{year}-12-26T00:00:00+03:00"
    now = datetime.fromisoformat(first_start) + timedelta(days=1)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    point.update(
        subscription_start_date=first_start,
        subscription_instance_start_date=first_start,
        last_tariffication_period_start=first_start,
        last_tariffication_period_end=next_start,
    )
    if prior_cycle_issued:
        await reconcile(scenario)
        now = datetime.fromisoformat(next_start) + timedelta(hours=1)
        point.update(
            last_tariffication_period_start=next_start,
            last_tariffication_period_end=f"{year + 1}-01-26T00:00:00+03:00",
        )
    original_ids = persisted(scenario.factory)[4]
    assert len(original_ids) == int(prior_cycle_issued)

    close_day = f"{year}-12-27" if prior_cycle_issued else f"{year}-11-27"
    close = close_day if date_only else f"{close_day} 18:00:00"
    point.update(subscription_end_date=close, subscription_instance_end_date=close)
    result = await reconcile(scenario)
    assert result.proof.calendar_complete and result.proof.existing_allowance_only
    state = persisted(scenario.factory)
    assert state[2][1]["grants"] and not state[2][1]["allowances"]
    assert state[4] == original_ids


async def test_offset_free_close_does_not_issue_next_cycle_after_equivalent_anchor(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    start = f"{year}-11-26T00:30:00+03:00"
    next_start = f"{year}-12-26T00:30:00+03:00"
    anchor = datetime.fromisoformat(start)
    now = anchor + timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=start,
        subscription_instance_start_date=start,
        last_tariffication_period_start=start,
        last_tariffication_period_end=next_start,
    )
    first = await reconcile(scenario)
    original_ids = persisted(scenario.factory)[4]
    assert first.proof.cycle is not None and len(original_ids) == 1

    close_day = f"{year + 1}-01-26"
    now = datetime.fromisoformat(f"{close_day}T00:05:00+03:00")
    point.update(
        last_tariffication_period_start=f"{year}-12-25T21:30:00Z",
        last_tariffication_period_end=f"{year + 1}-01-25T21:30:00Z",
        subscription_end_date=close_day,
        subscription_instance_end_date=close_day,
    )
    control = await reconcile(scenario)
    before = persisted(scenario.factory)
    assert control.proof.calendar_complete and control.proof.existing_allowance_only
    assert before[4] == original_ids and not before[2][1]["allowances"]

    point["subscription_instance_start_date"] = anchor.astimezone(UTC).isoformat()
    now += timedelta(minutes=1)
    reread = await reconcile(scenario)
    period = first.purchase.accepted.offer.period
    classification = classify_cycle(
        normalize_calendar(reread.proof.calendar, period),
        period,
        first=first.proof.cycle,
        latest=first.proof.cycle,
    )
    assert classification.kind is CycleKind.LATER
    assert reread.proof.access_end_at is None
    after = persisted(scenario.factory)
    assert not after[2][1]["allowances"]
    assert after[4] == original_ids
    assert after[2] == before[2]
    assert reread.proof.calendar_complete and reread.proof.existing_allowance_only


@pytest.mark.parametrize(
    ("close_at_local", "zoned", "instance_end_utc"),
    [
        pytest.param("11-27T18:00:00+03:00", False, None, id="missing-instance-end-local-time"),
        pytest.param("11-27T18:00:00+03:00", True, None, id="missing-instance-end-offset"),
        pytest.param("11-26T01:00:00+03:00", True, "11-25T22:00:00Z", id="equivalent-offset-across-midnight"),
    ],
)
async def test_monthly_date_cycle_keeps_allowance_with_optional_or_equivalent_instance_end(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    close_at_local: str,
    zoned: bool,
    instance_end_utc: str | None,
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    close_at = datetime.fromisoformat(f"{year}-{close_at_local}")
    now = close_at - timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    monkeypatch.setattr(paid_read, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=f"{year}-11-26 00:00:00",
        subscription_instance_start_date=f"{year}-11-26 00:00:00",
        last_tariffication_period_start=f"{year}-11-26",
        last_tariffication_period_end=f"{year}-12-25",
    )
    with scenario.factory() as db:
        user_id = db.get(ExternalSubscription, scenario.subscription_id).user_id
    consumer = backend_consumer()
    await reconcile(scenario)
    initial = paid_read.read_access_snapshot(scenario.factory, scenario.config, user_id, consumer)
    (original,) = initial.document.allowances

    point["subscription_end_date"] = close_at.isoformat() if zoned else close_at.replace(tzinfo=None).isoformat(" ")
    if instance_end_utc is None:
        point.pop("subscription_instance_end_date", None)
    else:
        point["subscription_instance_end_date"] = f"{year}-{instance_end_utc}"
    await reconcile(scenario)
    scheduled = paid_read.read_access_snapshot(scenario.factory, scenario.config, user_id, consumer)
    (grant,) = scheduled.document.grants
    assert grant.valid_until == ((close_at.astimezone(UTC) - timedelta(seconds=10)).isoformat() if zoned else None)
    assert scheduled.document.allowances == (original,)
    assert persisted(scenario.factory)[4] == (UUID(original.allowance_id),)


@pytest.mark.parametrize(
    ("issued", "missing_instance_end", "reencode_instance_start", "reencode_subscription_start"),
    [
        pytest.param(True, None, False, False, id="both-present-first-day-preserve"),
        pytest.param(False, None, False, False, id="both-present-last-day-no-issuance"),
        pytest.param(True, "current", False, False, id="current-first-day-preserve"),
        pytest.param(False, "current", False, False, id="current-last-day-no-issuance"),
        pytest.param(True, "previous", False, False, id="previous-first-day-preserve"),
        pytest.param(False, "previous", False, False, id="previous-last-day-no-issuance"),
        pytest.param(True, "current", True, False, id="equivalent-instance-start-space-to-t"),
        pytest.param(True, None, True, True, id="equivalent-subscription-start-first-day-preserve"),
        pytest.param(False, None, False, True, id="equivalent-subscription-start-last-day-no-issuance"),
    ],
)
async def test_reencoded_close_preserves_calendar_allowance_decision(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    issued: bool,
    missing_instance_end: str | None,
    reencode_instance_start: bool,
    reencode_subscription_start: bool,
) -> None:
    scenario = paid_source
    factory = scenario.factory
    year = datetime.now(UTC).year + 1
    close = "11-26T01:00:00+03:00" if issued else "12-25T23:30:00+03:00"
    equivalent_close = "11-25T22:00:00Z" if issued else "12-26T00:30:00+04:00"
    raw_end = f"{year}-{close}"
    reencoded_end = f"{year}-{equivalent_close}"
    close_at = datetime.fromisoformat(raw_end)
    assert close_at == datetime.fromisoformat(reencoded_end)
    now = close_at - timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    monkeypatch.setattr(paid_read, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    instance_start = f"{year}-11-26 00:00:00" if issued else f"{year}-11-26"
    subscription_start = instance_start
    if reencode_subscription_start and not issued:
        # A zoned start before the cycle still passes ordinary calendar validation on the last-day reread.
        subscription_start = f"{year}-11-25 23:00:00+03:00"
    point.update(
        subscription_start_date=subscription_start,
        subscription_instance_start_date=instance_start,
        last_tariffication_period_start=f"{year}-11-26",
        last_tariffication_period_end=f"{year}-12-25",
    )
    with factory() as db:
        user_id = db.get(ExternalSubscription, scenario.subscription_id).user_id
    consumer = backend_consumer()
    if issued:
        await reconcile(scenario)

    point.update(subscription_end_date=raw_end, subscription_instance_end_date=reencoded_end if issued else raw_end)
    first = await reconcile(scenario)
    before = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    allowance_ids = persisted(factory)[4]
    assert first.proof.calendar_complete and first.proof.existing_allowance_only
    assert len(before.document.allowances) == len(allowance_ids) == int(issued)

    if missing_instance_end == "previous":
        point.pop("subscription_instance_end_date")
        now += timedelta(minutes=1)
        previous = await reconcile(scenario)
        unchanged = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
        assert previous.proof.access_end_at == close_at and previous.proof.existing_allowance_only
        assert unchanged.document == before.document and unchanged.revision == before.revision

    point.update(
        subscription_end_date=reencoded_end, subscription_instance_end_date=raw_end if issued else reencoded_end
    )
    if missing_instance_end == "current":
        point.pop("subscription_instance_end_date")
    if reencode_instance_start:
        point["subscription_instance_start_date"] = instance_start.replace(" ", "T")
    if reencode_subscription_start:
        point["subscription_start_date"] = subscription_start.replace(" ", "T")
    for _ in range(2):
        now += timedelta(minutes=1)
        result = await reconcile(scenario)
        after = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
        assert result.proof.access_end_at == first.proof.access_end_at == close_at
        assert result.proof.calendar["subscription_end_date"] == reencoded_end
        assert result.proof.calendar["subscription_start_date"] == point["subscription_start_date"]
        assert result.proof.calendar["subscription_instance_start_date"] == point["subscription_instance_start_date"]
        assert after.document.grants == before.document.grants
        assert after.document.allowances == before.document.allowances
        assert persisted(factory)[4] == allowance_ids
        assert after.revision == before.revision
        assert result.proof.existing_allowance_only

    if not issued:
        new_end = f"{year}-12-26T00:30:00+03:00"
        point.update(subscription_end_date=new_end, subscription_instance_end_date=new_end)
        result = await reconcile(scenario)
        after = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
        assert result.proof.access_end_at == datetime.fromisoformat(new_end)
        (new_allowance,) = after.document.allowances
        assert persisted(factory)[4] == (UUID(new_allowance.allowance_id),)


@pytest.mark.parametrize("issued", [True, False], ids=["issued-first-day", "unissued-last-day"])
async def test_reencoded_close_does_not_reuse_allowance_decision_after_subscription_start_changes(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch, issued: bool
) -> None:
    scenario = paid_source
    factory = scenario.factory
    year = datetime.now(UTC).year + 1
    original_end = f"{year}-11-26T01:00:00+03:00" if issued else f"{year}-12-25T23:30:00+03:00"
    reencoded_end = f"{year}-11-25T22:00:00Z" if issued else f"{year}-12-26T00:30:00+04:00"
    cutoff = datetime.fromisoformat(original_end)
    now = cutoff - timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    monkeypatch.setattr(paid_read, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=f"{year}-11-25T20:00:00Z",
        subscription_instance_start_date=f"{year}-11-26",
        last_tariffication_period_start=f"{year}-11-26",
        last_tariffication_period_end=f"{year}-12-25",
    )
    with factory() as db:
        user_id = db.get(ExternalSubscription, scenario.subscription_id).user_id
    consumer = backend_consumer()
    if issued:
        await reconcile(scenario)

    point.update(subscription_end_date=original_end, subscription_instance_end_date=original_end)
    first = await reconcile(scenario)
    before = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    allowance_ids = persisted(factory)[4]
    assert first.proof.calendar_complete and first.proof.existing_allowance_only
    assert len(before.document.allowances) == len(allowance_ids) == int(issued)

    # Shift the subscription start by a day and re-encode the same cutoff across midnight.
    point.update(
        subscription_start_date=f"{year}-11-24T20:00:00Z",
        subscription_end_date=reencoded_end,
        subscription_instance_end_date=reencoded_end,
    )
    now += timedelta(minutes=1)
    second = await reconcile(scenario)
    after = paid_read.read_access_snapshot(factory, scenario.config, user_id, consumer)
    assert second.proof.access_end_at == first.proof.access_end_at == cutoff
    assert not second.proof.existing_allowance_only
    assert after.document.grants == before.document.grants
    assert after.revision > before.revision
    if issued:
        assert not second.proof.calendar_complete and not after.document.allowances
        assert persisted(factory)[4] == allowance_ids
    else:
        assert second.proof.calendar_complete and second.proof.cycle == first.proof.cycle
        (new_allowance,) = after.document.allowances
        assert persisted(factory)[4] == (UUID(new_allowance.allowance_id),)


@pytest.mark.parametrize(
    ("previous_start", "current_start"),
    [
        pytest.param(None, None, id="both-missing"),
        pytest.param("0000-00-00", "0000-00-00", id="both-sentinel"),
        pytest.param(None, "11-25T20:00:00Z", id="previous-missing"),
        pytest.param("11-25T20:00:00Z", None, id="current-missing"),
    ],
)
@pytest.mark.parametrize("issued", [True, False], ids=["issued-first-day", "unissued-last-day"])
async def test_reencoded_close_requires_confirmed_subscription_start(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    previous_start: str | None,
    current_start: str | None,
    issued: bool,
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    first_end = f"{year}-11-26T01:00:00+03:00" if issued else f"{year}-12-25T23:30:00+03:00"
    second_end = f"{year}-11-25T22:00:00Z" if issued else f"{year}-12-26T00:30:00+04:00"
    cutoff = datetime.fromisoformat(first_end)
    now = cutoff - timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    monkeypatch.setattr(paid_read, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=f"{year}-{previous_start}" if previous_start == "11-25T20:00:00Z" else previous_start,
        subscription_instance_start_date=f"{year}-11-26",
        last_tariffication_period_start=f"{year}-11-26",
        last_tariffication_period_end=f"{year}-12-25",
    )
    if issued:
        await reconcile(scenario)
    point.update(subscription_end_date=first_end, subscription_instance_end_date=first_end)
    first = await reconcile(scenario)
    before = persisted(scenario.factory)
    assert first.proof.calendar_complete and first.proof.existing_allowance_only
    assert len(before[2][1]["allowances"]) == len(before[4]) == int(issued)

    point.update(
        subscription_start_date=f"{year}-{current_start}" if current_start == "11-25T20:00:00Z" else current_start,
        subscription_end_date=second_end,
        subscription_instance_end_date=second_end,
    )
    for _ in range(2):
        now += timedelta(minutes=1)
        reread = await reconcile(scenario)
        after = persisted(scenario.factory)
        assert reread.proof.access_end_at == first.proof.access_end_at == cutoff
        assert reread.proof.preserved_close_day is None
        assert after[2][1]["grants"] == before[2][1]["grants"]
        assert not after[2][1]["allowances"]
        assert after[4] == before[4]
        if issued:
            assert not reread.proof.calendar_complete and reread.proof.cycle is None
        else:
            assert reread.proof.calendar_complete and reread.proof.cycle == first.proof.cycle


async def test_reencoded_close_keeps_issuance_restricted_through_incomplete_calendar(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    original_end = f"{year}-12-25T23:30:00+03:00"
    reencoded_end = f"{year}-12-26T00:30:00+04:00"
    cutoff = datetime.fromisoformat(original_end)
    now = cutoff - timedelta(minutes=30)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date=None,
        subscription_instance_start_date=f"{year}-11-26",
        last_tariffication_period_start=f"{year}-11-26",
        last_tariffication_period_end=f"{year}-12-25",
    )
    assert not persisted(scenario.factory)[4]

    readings = (
        (original_end, original_end, True),
        (reencoded_end, reencoded_end, True),
        # The instance end moves back across midnight in its original offset.
        (reencoded_end, original_end, False),
        (reencoded_end, reencoded_end, True),
    )
    for subscription_end, instance_end, calendar_complete in readings:
        point.update(subscription_end_date=subscription_end, subscription_instance_end_date=instance_end)
        now += timedelta(minutes=1)
        result = await reconcile(scenario)
        assert result.proof.access_end_at == datetime.fromisoformat(instance_end) == cutoff
        assert result.proof.calendar_complete is calendar_complete
        assert (result.proof.cycle is not None) is calendar_complete

        state = persisted(scenario.factory)
        (grant,) = state[2][1]["grants"]
        skew = timedelta(seconds=scenario.config.paid_access_clock_skew_seconds)
        assert datetime.fromisoformat(grant["valid_until"]) == cutoff - skew
        assert not state[2][1]["allowances"]
        assert not state[4]


@pytest.mark.parametrize(
    ("period", "close"),
    [
        ("first", "2026-11-26"),
        ("first", "2026-11-26 18:00:00"),
        ("first", "2026-11-27 23:59:59"),
        ("first", "2026-12-25 18:00:00"),
        ("later", "2026-12-26 18:00:00"),
        ("later", "2026-12-27 23:59:59"),
        ("later", "2027-01-25 18:00:00"),
        ("conflicting_ends", "2026-11-27 23:59:59"),
        ("missing_end", "2026-11-27 23:59:59"),
        ("wrong_period_end", "2026-11-27 23:59:59"),
    ],
)
async def test_scheduled_monthly_close_requires_an_issued_allowance_for_the_proven_period(
    paid_source: Scenario, period: str, close: str
) -> None:
    scenario = paid_source
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date="2026-11-26 00:00:00",
        subscription_instance_start_date="2026-11-26 00:00:00",
        last_tariffication_period_start="2026-11-26",
        last_tariffication_period_end="2026-12-25",
    )
    if period != "first":
        await reconcile(scenario)
    previous_ids = persisted(scenario.factory)[4]
    assert len(previous_ids) == (0 if period == "first" else 1)

    point.update(subscription_end_date=close, subscription_instance_end_date=close)
    if period == "later":
        point.update(
            last_tariffication_period_start="2026-12-26",
            last_tariffication_period_end="2027-01-25",
        )
    elif period == "conflicting_ends":
        point["subscription_instance_end_date"] = "2026-11-28 23:59:59"
    elif period == "missing_end":
        point.pop("last_tariffication_period_end")
    elif period == "wrong_period_end":
        point["last_tariffication_period_end"] = "2026-12-26"

    result = await reconcile(scenario)
    if period in {"first", "later"}:
        assert result.proof.calendar_complete and result.proof.existing_allowance_only
    state = persisted(scenario.factory)
    assert state[2][1]["grants"] and not state[2][1]["allowances"]
    assert state[4] == previous_ids


@pytest.mark.parametrize("period", ["first", "same", "later"])
@pytest.mark.parametrize("instance_end", ["missing", "different"])
async def test_date_only_scheduled_close_with_incomplete_instance_end(
    paid_source: Scenario, period: str, instance_end: str
) -> None:
    scenario = paid_source
    point = scenario.transport.subscriptions[0]
    point.update(
        subscription_start_date="2026-11-26 00:00:00",
        subscription_instance_start_date="2026-11-26 00:00:00",
        last_tariffication_period_start="2026-11-26",
        last_tariffication_period_end="2026-12-25",
    )
    if period != "first":
        await reconcile(scenario)
    original = persisted(scenario.factory)
    assert len(original[4]) == (0 if period == "first" else 1)

    close = date(2026, 11, 27)
    if period == "later":
        point.update(
            last_tariffication_period_start="2026-12-26",
            last_tariffication_period_end="2027-01-25",
        )
        close = date(2026, 12, 27)
    point.update(subscription_end_date=close.isoformat(), subscription_instance_end_date=close.isoformat())
    await reconcile(scenario)
    confirmed = persisted(scenario.factory)
    assert confirmed[2][1]["grants"] and confirmed[2][1]["grants"][0]["valid_until"] is None
    expected_allowances = original[2][1]["allowances"] if period == "same" else []
    assert confirmed[2][1]["allowances"] == expected_allowances
    assert confirmed[4] == original[4]

    if instance_end == "missing":
        point.pop("subscription_instance_end_date")
    else:
        point["subscription_instance_end_date"] = (close + timedelta(days=1)).isoformat()
    await reconcile(scenario)
    degraded = persisted(scenario.factory)
    assert degraded[4] == original[4]
    assert degraded[2] == confirmed[2]


@pytest.mark.parametrize("precision", ["date", "timestamp"])
async def test_nominal_monthly_end_permits_first_allowance(
    paid_source: Scenario, monkeypatch: pytest.MonkeyPatch, precision: str
) -> None:
    scenario = paid_source
    year = datetime.now(UTC).year + 1
    start = datetime.fromisoformat(f"{year}-11-26T00:00:00+03:00")
    next_start = start.replace(month=12)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: start + timedelta(days=1))
    if precision == "timestamp":
        raw_start, raw_end = start.isoformat(), next_start.isoformat()
    else:
        raw_start, raw_end = start.date().isoformat(), (next_start.date() - timedelta(days=1)).isoformat()
    scenario.transport.subscriptions[0].update(
        subscription_start_date=raw_start,
        subscription_instance_start_date=raw_start,
        last_tariffication_period_start=raw_start,
        last_tariffication_period_end=raw_end,
        subscription_end_date=raw_end,
        subscription_instance_end_date=raw_end,
    )
    await reconcile(scenario)
    state = persisted(scenario.factory)
    (issued,) = state[4]
    (published,) = state[2][1]["allowances"]
    assert published["allowance_id"] == str(issued)


@pytest.mark.parametrize("negative", ["block", "ended_3_1", "closed_unavailable", "commercial", "identity"])
async def test_paid_writer_owned_negative_reduces_without_renewing_trust(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    negative: str,
) -> None:
    scenario = paid_source
    await reconcile(scenario)
    before = persisted(scenario.factory)
    if negative == "block":
        scenario.transport.subscriptions[0]["current_blocking"] = 1
    elif negative == "ended_3_1":
        scenario.transport.subscriptions[0].update(state=3, current_blocking=1)
    elif negative == "closed_unavailable":
        scenario.transport.agreements[0]["close_date"] = "2026-11-05"

        async def unavailable(**kwargs: object) -> None:
            raise LbxUnavailable()

        monkeypatch.setattr(scenario.sources.require_lbx(), "get_subscription", unavailable)
        monkeypatch.setattr(scenario.sources.require_lbx(), "get_tariff", unavailable)
    elif negative == "commercial":
        scenario.transport.subscriptions[0]["total_price"] = 999
    else:
        scenario.transport.agreements[0]["user_id"] = 999
    result = await reconcile(scenario)
    after = persisted(scenario.factory)
    assert after[2] == (2, {"grants": [], "allowances": []})
    assert after[3][0] == 2 and after[0][3:5] == before[0][3:5]
    assert after[4] == before[4]
    with scenario.factory() as db:
        assert db.get(BillingStateObservation, result.observation_id).resulting_access_revision == 2
    if negative in {"ended_3_1", "closed_unavailable"}:
        assert after[0][:2] == ("ended", "blocked") and after[1][0] is None


@pytest.mark.parametrize("missing", ["services_price_drift", "policy", "owner"])
async def test_paid_writer_incomplete_proof_preserves_finite_support(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
) -> None:
    scenario = paid_source
    await reconcile(scenario)
    before = persisted(scenario.factory)
    if missing == "services_price_drift":
        scenario.transport.subscriptions[0].pop("services")
        scenario.transport.subscriptions[0]["total_price"] = 999
    elif missing == "owner":
        scenario.transport.agreements[0].pop("user_id")
    else:

        async def unavailable(**kwargs: object) -> None:
            raise LbxUnavailable()

        monkeypatch.setattr(scenario.sources.require_lbx(), "get_tariff", unavailable)
    result = await reconcile(scenario)
    assert not result.proof.complete
    assert persisted(scenario.factory)[:5] == before[:5]
    with scenario.factory() as db:
        assert db.get(BillingStateObservation, result.observation_id).resulting_access_revision is None


@pytest.mark.parametrize("calendar", ["missing", "naive", "mixed", "contradictory"])
async def test_paid_writer_calendar_uncertainty_grants_product_without_allowance(
    paid_source: Scenario,
    calendar: str,
) -> None:
    scenario = paid_source
    point = scenario.transport.subscriptions[0]
    if calendar == "missing":
        point.pop("last_tariffication_period_end")
    elif calendar == "naive":
        point.update(
            subscription_instance_start_date="2026-10-01 12:34:56.123456",
            last_tariffication_period_start="2026-10-01 12:34:56.123456",
            last_tariffication_period_end="2026-11-01 12:34:56.123456",
        )
    elif calendar == "mixed":
        point["last_tariffication_period_end"] = "2026-11-01T12:34:56Z"
    else:
        point["last_tariffication_period_end"] = "2026-09-01"
    result = await reconcile(scenario)
    assert result.proof.complete and result.proof.financial == "allowed"
    state = persisted(scenario.factory)
    assert state[2] == (1, {"grants": [{"product_id": "proposal_ai", "valid_until": None}], "allowances": []})
    assert not state[4]


@pytest.mark.parametrize("end_kind", ["date", "naive", "zoned", "past"])
async def test_paid_writer_finite_end_requires_explicit_zone(paid_source: Scenario, end_kind: str) -> None:
    scenario = paid_source
    end = datetime.now(UTC) + timedelta(hours=-1 if end_kind == "past" else 1)
    text = (
        end.date().isoformat()
        if end_kind == "date"
        else end.replace(tzinfo=None).isoformat()
        if end_kind == "naive"
        else end.isoformat()
    )
    scenario.transport.subscriptions[0]["subscription_end_date"] = text
    result = await reconcile(scenario)
    state = persisted(scenario.factory)
    if end_kind == "past":
        assert state[2] is None and state[3] is None and not state[4]
    else:
        grant = state[2][1]["grants"][0]
        assert grant["valid_until"] == ((end - timedelta(seconds=10)).isoformat() if end_kind == "zoned" else None)
        with scenario.factory() as db:
            deadline = db.scalar(
                select(BillingWorkItem).where(BillingWorkItem.work_kind == "subscription_trust_expiry")
            )
            assert deadline.next_attempt_at == state[1][2]
            assert deadline.payload_document["access_basis_observation_id"] == str(result.observation_id)
    assert (result.proof.access_end_at is not None) == (end_kind in {"zoned", "past"})


@pytest.mark.parametrize("gate", ["clock", "primary", "production_metering"])
async def test_paid_writer_does_not_invent_prerequisites(paid_source: Scenario, gate: str) -> None:
    scenario = paid_source
    config = scenario.config
    if gate == "clock":
        config = config.model_copy(update={"paid_access_clock_skew_seconds": None})
    elif gate == "primary":
        with scenario.factory() as db:
            db.scalar(select(BillingProductAccessScope)).primary_subscription_id = None
            db.commit()
    else:
        config = config.model_copy(update={"app_env": "production"})
    await reconcile(scenario, config=config)
    state = persisted(scenario.factory)
    assert state[4] == ()
    if gate == "production_metering":
        assert state[2] == (1, {"grants": [{"product_id": "proposal_ai", "valid_until": None}], "allowances": []})
    else:
        assert state[2] is None and state[3] is None
    if gate == "primary":
        assert state[1][0] is None


@pytest.mark.parametrize("transition", ["first", "renewal", "negative"])
async def test_paid_writer_rollback_includes_facts_allowances_audit_outbox_and_deadline(
    paid_source: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    transition: str,
) -> None:
    from app.domains.billing import paid_access

    scenario = paid_source
    existing = transition != "first"
    if existing:
        await reconcile(scenario)
        if transition == "renewal":
            scenario.transport.subscriptions[0].update(
                last_tariffication_period_start="2026-11-01", last_tariffication_period_end="2026-11-30"
            )
        else:
            scenario.transport.subscriptions[0]["current_blocking"] = 1
    before = persisted(scenario.factory)

    commit = paid_access.commit_paid_state
    checkpoints = capture_before_apply(monkeypatch, lambda: persisted(scenario.factory))

    def fail_after_flush(db: Session, *args: object, **kwargs: object) -> int:
        commit(db, *args, **kwargs)
        # Source facts, allowance, causal revision, outbox and deadline are flushed.
        state = db.scalar(select(PaidAccessState))
        assert state.access_revision == (2 if existing else 1)
        assert db.scalar(select(func.count()).select_from(PurchasedAllowance)) == (2 if transition == "renewal" else 1)
        raise RuntimeError("injected failure after paid writes")

    monkeypatch.setattr(paid_access, "commit_paid_state", fail_after_flush)
    monkeypatch.setattr("app.domains.billing.reconciliation.commit_paid_state", fail_after_flush)
    with pytest.raises(RuntimeError, match="injected failure"):
        await reconcile(scenario)
    [after_point] = checkpoints
    assert after_point[:5] == before[:5] and after_point[5] == before[5] + 1
    assert persisted(scenario.factory) == after_point


async def test_paid_writer_stale_active_cannot_restore_committed_negative(paid_source: Scenario) -> None:
    from app.domains.billing.contracts import BillingRefused
    from app.domains.billing.reconciliation import apply_reconciliation, claim_reconciliation
    from app.integrations.lbx.reconciliation import read_subscription_proof

    scenario = paid_source
    await reconcile(scenario)
    subject = claim_reconciliation(scenario.factory, scenario.config, scenario.subscription_id, io_timeout_seconds=60)
    async with scenario.sources.billing.operation() as budget:
        active = await read_subscription_proof(scenario.sources.require_lbx(), subject, scenario.config, budget=budget)
    assert active.complete and active.financial == "allowed"
    with scenario.factory() as db:
        db.get(ExternalSubscription, scenario.subscription_id).reconciliation_lease_expires_at = datetime.now(
            UTC
        ) - timedelta(seconds=1)
        db.commit()
    scenario.transport.subscriptions[0]["current_blocking"] = 1
    await reconcile(scenario)
    negative = persisted(scenario.factory)
    with pytest.raises(BillingRefused, match="subscription_reconciliation_stale"):
        apply_reconciliation(scenario.factory, subject, active, clock_skew_seconds=10)
    assert persisted(scenario.factory) == negative
    assert negative[2] == (2, {"grants": [], "allowances": []})
