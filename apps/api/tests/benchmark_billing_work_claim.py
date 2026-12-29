"""Opt in with test:api:postgres -- --workers 1 --pytest-args apps/api/tests/benchmark_billing_work_claim.py -s.

Time complete, unmodified claims only. All measurements and SQL stay in the ignored harness.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
import subprocess
from threading import Barrier
from time import perf_counter
from uuid import UUID

import httpx
import pytest
from sqlalchemy import Engine, event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.composition.billing_worker import billing_worker_resources
from app.core.settings import Settings
from app.domains.billing import work
from app.domains.billing.work_contracts import WorkClaim, WorkLane
from app.infrastructure.queries.billing_reconciliation import database_now
from app.jobs.billing import BillingWorker
from app.models import BillingWorkItem as Job, BillingWorkState, ExternalSubscription, PurchasedAllowance
from apps.api.tests.factories import billing_claim
from apps.api.tests.factories.billing_claim import SEED, allowance, identity, seed_subscriptions
from apps.api.tests.factories.billing_worker import work_factory
from apps.api.tests.support.any709_step1 import step1_settings

ROOT = Path(__file__).resolve().parents[3]
LANES = (WorkLane.URGENT, WorkLane.URGENT, WorkLane.NORMAL)
WAVES = 20


class Case(StrEnum):
    SPARSE = "sparse"
    EMPTY = "empty"
    MANY = "many"
    BUSY_FIRST = "busy-first"
    ALL_BUSY = "all-busy"


def save(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, default=str, indent=2) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def evidence() -> Path:
    start = datetime.now(UTC)
    directory = ROOT / ".harness" / "dev1076" / start.strftime("%Y%m%dT%H%M%S.%fZ")
    directory.mkdir(parents=True)
    print(f"Billing claim evidence: {directory}", flush=True)
    paths = [Path(__file__), Path(billing_claim.__file__)]
    save(
        directory / "run.json",
        {
            "started": start,
            "seed": SEED,
            "waves": WAVES,
            "lanes": LANES,
            "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "tracked_diff_sha256": sha256(subprocess.check_output(["git", "diff", "HEAD", "--"], cwd=ROOT)).hexdigest(),
            "harness_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in paths},
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpus": os.cpu_count(),
            "load": os.getloadavg() if hasattr(os, "getloadavg") else None,
            "cache": "Fresh migrated clone per case. ANALYZE, pool prefill, one warm-up, same pool for all waves.",
        },
    )
    return directory


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass(frozen=True)
class Queue:
    anchor: datetime
    locked: list[UUID]
    ready: dict[WorkLane, list[UUID]]
    counts: dict[str, int]


def seed(factory: sessionmaker[Session], config: Settings, size: int, case: Case) -> Queue:
    with factory.begin() as db:
        anchor = database_now(db)
        seed_subscriptions(db, config, anchor, count=size)
        ready: dict[WorkLane, list[UUID]] = {WorkLane.URGENT: [], WorkLane.NORMAL: []}
        locked: list[UUID] = []
        due_count = {Case.EMPTY: 0, Case.MANY: size, Case.BUSY_FIRST: 30}.get(case, 15)
        for i in range(1, size + 1):
            sub = str(identity("subscription", i))
            key = f"{config.lbx_external_billing_account_id}:{sub}"
            if i % 5:
                db.add(allowance(i, anchor, anchor + timedelta(days=2)))
                expiry = work_factory(
                    kind=work.EXPIRY, key=key, reference=sub, due=anchor + timedelta(hours=5, minutes=50), priority=1
                )
                expiry.work_item_id = identity("expiry", i)
                db.add(expiry)
            lane = WorkLane.NORMAL if i % 5 else WorkLane.URGENT
            due = anchor + timedelta(minutes=-5 if i <= due_count else 90, milliseconds=i)
            job = work_factory(
                kind=work.RECONCILIATION, key=key, reference=sub, due=due, priority=int(lane == WorkLane.URGENT)
            )
            job.work_item_id = identity("job", i)
            job.updated_at = anchor
            if i <= due_count:
                if case in (Case.BUSY_FIRST, Case.ALL_BUSY) and i in (1, 5):
                    locked.append(job.work_item_id)
                elif case == Case.ALL_BUSY or (case == Case.BUSY_FIRST and i in (2, 10)):
                    job.work_state = BillingWorkState.RUNNING
                    job.lease_owner = "busy"
                    job.lease_expires_at = anchor + timedelta(minutes=90)
                elif case == Case.BUSY_FIRST and i in (3, 15):
                    job.work_state = BillingWorkState.COMPLETED
                else:
                    ready[lane].append(job.work_item_id)
            db.add(job)
    with factory.begin() as db:
        db.execute(text("ANALYZE"))
        counts = {
            "subscriptions": db.scalar(select(func.count()).select_from(ExternalSubscription)),
            "source_leases": db.scalar(select(func.count(ExternalSubscription.reconciliation_lease_owner))),
            "allowances": db.scalar(select(func.count()).select_from(PurchasedAllowance)),
            "jobs": db.scalar(select(func.count()).select_from(Job)),
            "due_including_busy_and_filtered": db.scalar(select(func.count()).where(Job.next_attempt_at <= anchor)),
            "queue_leases": db.scalar(select(func.count(Job.lease_owner))),
            "filtered": db.scalar(select(func.count()).where(Job.work_state == BillingWorkState.COMPLETED)),
        }
        assert counts["subscriptions"] == size and counts["source_leases"] == size // 50
        assert counts["allowances"] == size * 4 // 5 and counts["jobs"] == size + counts["allowances"]
        assert counts["due_including_busy_and_filtered"] == due_count
    if case not in (Case.EMPTY, Case.ALL_BUSY):
        assert len(ready[WorkLane.URGENT]) >= 2 and ready[WorkLane.NORMAL]
    return Queue(anchor, locked, ready, counts)


def check_ready(db: Session, queue: Queue) -> None:
    # Independent oracle for this seed: no near deadlines, hints or early promotions.
    now = database_now(db)
    assert now < queue.anchor + timedelta(minutes=90)
    rows = db.execute(
        select(Job.work_item_id, Job.priority)
        .where(
            Job.work_kind == work.RECONCILIATION,
            Job.work_state == BillingWorkState.PENDING,
            Job.lease_owner.is_(None),
            Job.next_attempt_at <= now,
            Job.work_item_id.not_in(queue.locked),
        )
        .order_by(Job.next_attempt_at, Job.work_item_id)
    ).all()
    for lane, expected in queue.ready.items():
        assert [key for key, priority in rows if bool(priority) == (lane == WorkLane.URGENT)] == expected


def verify_pool(engine: Engine) -> dict[str, str]:
    pool = engine.pool
    assert isinstance(pool, QueuePool) and pool.size() == 4 and pool.timeout() == 2 and pool._max_overflow == 0
    with ExitStack() as stack:
        for _ in range(4):
            connection = stack.enter_context(engine.connect())
            settings = dict(
                connection.execute(
                    text("""
                SELECT name, current_setting(name) FROM pg_settings WHERE name IN
                ('server_version_num','jit','statement_timeout','lock_timeout','shared_buffers','work_mem',
                 'jit_above_cost','jit_inline_above_cost','jit_optimize_above_cost','plan_cache_mode','random_page_cost')
            """)
                )
                .tuples()
                .all()
            )
            assert settings["server_version_num"] == "180004" and settings["jit"] == "on"
            assert settings["statement_timeout"] == "10s" and settings["lock_timeout"] == "2s"
            assert connection.scalar(text("SELECT pg_jit_available()"))
        settings["migration"] = connection.scalar(text("SELECT version_num FROM alembic_version"))
        return settings


@dataclass(frozen=True)
class Sample:
    lane: WorkLane
    start: float
    end: float
    result: str
    claim: WorkClaim | None = None
    error: str | None = None

    @property
    def ms(self) -> float:
        return (self.end - self.start) * 1000


def timed_claim(worker: BillingWorker, lane: WorkLane, barrier: Barrier) -> Sample:
    barrier.wait(timeout=15)
    start = perf_counter()
    try:
        claim = work.claim_work(worker.factory, worker.configuration, lane)
    except Exception as exc:
        end = perf_counter()
        # Never write the exception text (potential DSN, SQL parameters) to evidence.
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == "57014":
            selector = "FOR UPDATE SKIP LOCKED" in (exc.statement or "")
            return Sample(lane, start, end, "timeout", error="selector" if selector else "other")
        return Sample(lane, start, end, "error", error=type(exc).__name__)
    return Sample(lane, start, perf_counter(), "claim" if claim else "empty", claim)


def restore(factory: sessionmaker[Session], queue: Queue, samples: list[Sample]) -> list[str]:
    failures = []
    claims = [s.claim for s in samples if s.claim]
    ids = {c.id for c in claims}
    if len(ids) != len(claims) or len({c.owner for c in claims}) != len(claims):
        failures.append("duplicate claim")
    for lane, ready in queue.ready.items():
        given = {s.claim.id for s in samples if s.lane == lane and s.claim}
        if not given.issubset(ready[: LANES.count(lane)]) or any(
            s.result == "empty" and ready for s in samples if s.lane == lane
        ):
            failures.append(f"{lane}: wrong winner or false empty")
    with factory.begin() as db:
        rows = {row.work_item_id: row for row in db.scalars(select(Job).where(Job.lease_owner != "busy"))}
        if set(rows) != ids:
            failures.append("committed claim mismatch")
        for c in claims:
            row = rows.get(c.id)
            if not row or (
                row.lease_owner,
                row.lease_expires_at,
                row.work_state,
                row.attempt_count,
                row.enqueue_generation,
                row.last_attempt_started_at,
            ) != (c.owner, c.expires_at, BillingWorkState.RUNNING, 1, c.generation, c.started_at):
                failures.append("invalid persisted owner or attempt")
        if rows:
            db.execute(
                update(Job)
                .where(Job.work_item_id.in_(rows.keys()))
                .values(
                    work_state=BillingWorkState.PENDING,
                    lease_owner=None,
                    lease_expires_at=None,
                    attempt_count=0,
                    last_attempt_started_at=None,
                    enqueue_generation=0,
                    payload_document={},
                    updated_at=queue.anchor,
                )
            )
    return failures


class Captured(Exception):
    """Stop the diagnostic claim before its locking statement executes."""


def plans(worker: BillingWorker, engine: Engine, directory: Path, lane: WorkLane, compare_jit: bool) -> None:
    sql = ""
    bindings: dict[str, object] = {}

    def capture(
        conn: object, cursor: object, statement: str, parameters: dict[str, object], context: object, executemany: bool
    ) -> None:
        nonlocal sql, bindings
        if "FOR UPDATE SKIP LOCKED" in statement:
            sql, bindings = statement, parameters
            raise Captured

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with pytest.raises(Captured):
            work.claim_work(worker.factory, worker.configuration, lane)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    save(directory / f"{lane}-query.json", {"sql": sql, "parameters": bindings})

    for jit in ["on", "off"] if compare_jit else ["on"]:
        name = f"{lane}-jit-{jit}"
        # Different statement texts for the diagnostic plans, even on a reused psycopg connection.
        for limit in (10, 120):
            label = name if limit == 10 else name + "-diagnostic-120s"
            with engine.connect() as connection:
                if jit == "off":
                    connection.exec_driver_sql("SET LOCAL jit = off")
                if limit == 120:
                    connection.exec_driver_sql("SET LOCAL statement_timeout = '120s'")
                prefix = f"/* {label} */ EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) "
                try:
                    result = connection.exec_driver_sql(prefix + sql, bindings).scalar_one()
                except DBAPIError as exc:
                    connection.rollback()
                    if getattr(exc.orig, "sqlstate", None) != "57014" or limit == 120:
                        raise
                    if jit == "off":
                        connection.exec_driver_sql("SET LOCAL jit = off")
                    estimated = connection.exec_driver_sql("EXPLAIN (SETTINGS, FORMAT JSON) " + sql, bindings)
                    save(directory / f"{label}-timeout-estimate.json", estimated.scalar_one())
                else:
                    save(directory / f"{label}.json", result)
                    break
                finally:
                    connection.rollback()


def summarize(samples: list[Sample], elapsed: float, empty: bool) -> dict[str, object]:
    times = sorted(s.ms for s in samples if s.result in ("empty", "claim"))
    counts = Counter(s.result for s in samples)

    def percentile(p: float) -> float | None:
        return times[ceil(len(times) * p) - 1] if times else None

    p95 = percentile(0.95)
    return {
        "n": len(samples),
        "claims": counts["claim"],
        "empty": counts["empty"],
        "timeouts": counts["timeout"],
        "errors": counts["error"],
        "p25_ms": percentile(0.25),
        "median_ms": percentile(0.5),
        "p95_ms": p95,
        "claims_per_second": counts["claim"] / elapsed,
        "empty_pass": (counts["empty"] == len(samples) and p95 is not None and p95 < 1000) if empty else None,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("size", [100, 1000, 5000])
@pytest.mark.parametrize("case", list(Case))
async def test_claim_series(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    evidence: Path,
    size: int,
    case: Case,
) -> None:
    started = perf_counter()
    directory = evidence / f"{size}-{case}"
    directory.mkdir()
    factory = postgres_session_factory
    config = step1_settings(
        database_url=migrated_database.url.render_as_string(hide_password=False),
        billing_worker_enabled=True,
        backend_consumers=(),
        billing_worker_urgent_concurrency=2,
        billing_worker_normal_concurrency=1,
    )

    async def no_start(self: BillingWorker) -> None:
        pass

    def forbidden(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Unexpected HTTP during queue measurement")

    monkeypatch.setattr(BillingWorker, "start", no_start)
    transport = httpx.MockTransport(forbidden)
    queue = seed(factory, config, size, case)
    save(directory / "seed.json", asdict(queue))
    failures: list[str] = []
    measured: list[Sample] = []
    elapsed = 0.0
    async with billing_worker_resources(
        config, transport=transport, kernel_transport=transport, invalidation_transport=transport
    ) as worker:
        assert worker is not None and worker.client is not None and not worker.delivery_clients
        with worker.factory() as db:
            engine = db.get_bind()
            assert isinstance(engine, Engine) and engine.url == migrated_database.url
        settings = verify_pool(engine)
        save(directory / "settings.json", settings)
        with factory() as locks, ThreadPoolExecutor(max_workers=3) as pool:
            if queue.locked:
                held = locks.scalars(
                    select(Job.work_item_id).where(Job.work_item_id.in_(queue.locked)).with_for_update()
                )
                assert set(held) == set(queue.locked)
            setup = perf_counter() - started
            for wave in range(WAVES + 1):
                with factory() as db:
                    check_ready(db, queue)
                barrier = Barrier(3)
                futures = [pool.submit(timed_claim, worker, lane, barrier) for lane in LANES]
                samples = [future.result() for future in futures]
                wall = max(s.end for s in samples) - min(s.start for s in samples)
                with (directory / "waves.jsonl").open("a", encoding="utf-8") as out:
                    print(
                        json.dumps(
                            {
                                "wave": wave,
                                "warmup": wave == 0,
                                "wall_s": wall,
                                "load": os.getloadavg() if hasattr(os, "getloadavg") else None,
                                "samples": [{**asdict(s), "ms": s.ms} for s in samples],
                            },
                            default=str,
                        ),
                        file=out,
                    )
                failures.extend(restore(factory, queue, samples))
                failures.extend(f"{s.lane}: {s.result} ({s.error})" for s in samples if s.error)
                if wave:
                    measured.extend(samples)
                    elapsed += wall
            empty = case in (Case.EMPTY, Case.ALL_BUSY)
            groups = {}
            for lane in queue.ready:
                group = [s for s in measured if s.lane == lane]
                assert len(group) == WAVES * LANES.count(lane)
                groups[lane] = summarize(group, elapsed, empty)
                if groups[lane]["empty_pass"] is False:
                    failures.append(f"{lane}: empty check failed")
            save(
                directory / "summary.json",
                {
                    "setup_s": setup,
                    "measured_wall_s": elapsed,
                    "lanes": groups,
                    "claims_per_second": sum(s.claim is not None for s in measured) / elapsed,
                    "failures": Counter(failures),
                },
            )
            print(size, case, groups, flush=True)
            for lane in queue.ready:
                plans(worker, engine, directory, lane, size >= 1000 and case in (Case.SPARSE, Case.EMPTY))
    save(directory / "duration.json", {"total_test_s": perf_counter() - started})
    assert not failures, (directory, Counter(failures))
