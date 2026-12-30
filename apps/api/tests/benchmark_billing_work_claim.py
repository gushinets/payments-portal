"""Opt-in PostgreSQL regression for DEV-1076. The original plan diagnostics are in f38511ff."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from enum import StrEnum
from math import ceil
from statistics import median
from threading import Barrier
from time import perf_counter
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.composition.billing_worker import billing_worker_resources
from app.core.settings import Settings
from app.domains.billing import work
from app.domains.billing.work_contracts import WorkClaim, WorkLane
from app.infrastructure.queries.billing_reconciliation import database_now
from app.jobs.billing import BillingWorker
from app.models import BillingWorkItem as Job, BillingWorkState
from apps.api.tests.factories.billing_claim import allowance, identity, seed_subscriptions
from apps.api.tests.factories.billing_worker import work_factory
from apps.api.tests.support.any709_step1 import step1_settings

LANES = (WorkLane.URGENT, WorkLane.URGENT, WorkLane.NORMAL)
WAVES = 20


class Case(StrEnum):
    SPARSE = "sparse"
    EMPTY = "empty"
    MANY = "many"
    BUSY_FIRST = "busy-first"
    ALL_BUSY = "all-busy"


def seed(
    db: Session, config: Settings, size: int, case: Case, now: datetime
) -> tuple[dict[WorkLane, list[UUID]], list[UUID]]:
    seed_subscriptions(db, config, now, count=size)
    ready: dict[WorkLane, list[UUID]] = {WorkLane.URGENT: [], WorkLane.NORMAL: []}
    locked: list[UUID] = []
    due_count = {Case.EMPTY: 0, Case.MANY: size, Case.BUSY_FIRST: 30}.get(case, 15)
    for i in range(1, size + 1):
        ref = str(identity("subscription", i))
        key = f"{config.lbx_external_billing_account_id}:{ref}"
        if i % 5:
            db.add(allowance(i, now, now + timedelta(days=2)))
            expiry = work_factory(kind=work.EXPIRY, key=key, reference=ref, due=now + timedelta(minutes=350))
            expiry.work_item_id = identity("expiry", i)
            db.add(expiry)
        lane = WorkLane.NORMAL if i % 5 else WorkLane.URGENT
        due = now + timedelta(minutes=-5 if i <= due_count else 90, milliseconds=i)
        job = work_factory(
            kind=work.RECONCILIATION, key=key, reference=ref, due=due, priority=int(lane == WorkLane.URGENT)
        )
        job.work_item_id = identity("job", i)
        job.updated_at = now
        db.add(job)
        if i > due_count:
            continue
        if case in (Case.BUSY_FIRST, Case.ALL_BUSY) and i in (1, 5):
            locked.append(job.work_item_id)
        elif case == Case.ALL_BUSY or (case == Case.BUSY_FIRST and i in (2, 10)):
            job.work_state = BillingWorkState.RUNNING
            job.lease_owner, job.lease_expires_at = "busy", now + timedelta(minutes=90)
        elif case == Case.BUSY_FIRST and i in (3, 15):
            job.work_state = BillingWorkState.COMPLETED
        elif len(ready[lane]) < LANES.count(lane):
            ready[lane].append(job.work_item_id)
    return ready, locked


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("size", [100, 1000, 5000])
@pytest.mark.parametrize("case", list(Case))
async def test_claim_series(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    size: int,
    case: Case,
) -> None:
    config = step1_settings(
        database_url=migrated_database.url.render_as_string(hide_password=False),
        billing_worker_enabled=True,
        backend_consumers=(),
        billing_worker_urgent_concurrency=2,
        billing_worker_normal_concurrency=1,
    )
    factory = postgres_session_factory
    with factory.begin() as db:
        now = database_now(db)
        expected, locked = seed(db, config, size, case, now)
    with factory.begin() as db:
        db.execute(text("ANALYZE"))

    def forbidden(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Unexpected HTTP during queue measurement")

    # Use the real worker pool and its timeouts without starting background tasks.
    monkeypatch.setattr(BillingWorker, "start", AsyncMock())
    transport = httpx.MockTransport(forbidden)
    empty = case in (Case.EMPTY, Case.ALL_BUSY)
    durations: dict[WorkLane, list[float]] = {lane: [] for lane in expected}
    barrier = Barrier(len(LANES))
    async with billing_worker_resources(config, transport=transport, kernel_transport=transport) as worker:
        assert worker is not None
        with worker.factory() as db:
            assert db.scalar(text("SHOW statement_timeout")) == "10s"
            assert db.scalar(text("SHOW lock_timeout")) == "2s"
            assert db.scalar(text("SHOW jit")) == "on"

        def claim(lane: WorkLane) -> tuple[WorkClaim | None, float]:
            barrier.wait(timeout=15)
            start = perf_counter()
            result = work.claim_work(worker.factory, config, lane)
            return result, perf_counter() - start

        with factory() as holder, ThreadPoolExecutor(max_workers=len(LANES)) as pool:
            if locked:
                held = holder.scalars(select(Job.work_item_id).where(Job.work_item_id.in_(locked)).with_for_update())
                assert set(held) == set(locked)
            for wave in range(WAVES + 1):
                results = list(pool.map(claim, LANES))
                claims = [result for result, _ in results if result]
                assert len(claims) == len({c.owner for c in claims}) == (0 if empty else len(LANES))
                for lane, (result, duration) in zip(LANES, results, strict=True):
                    if result:
                        assert result.id in expected[lane]
                    if wave:
                        durations[lane].append(duration)
                assert {c.id for c in claims} == {key for ids in expected.values() for key in ids}
                # Check committed ownership from a different connection and restore the queue.
                with factory.begin() as db:
                    for c in claims:
                        row = db.get_one(Job, c.id)
                        assert row.work_state == BillingWorkState.RUNNING and row.lease_owner == c.owner
                        assert row.lease_expires_at == c.expires_at and row.last_attempt_started_at == c.started_at
                        assert row.attempt_count == 1 and row.enqueue_generation == c.generation == 0
                        row.work_state = BillingWorkState.PENDING
                        row.lease_owner = row.lease_expires_at = row.last_attempt_started_at = None
                        row.attempt_count = 0
                        row.updated_at = now

    for lane, times in durations.items():
        p95 = sorted(times)[ceil(len(times) * 0.95) - 1]
        print(f"{size} {case} {lane} median={median(times):.3f}s p95={p95:.3f}s")
        if empty:
            assert p95 < 1
