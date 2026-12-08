"""Source ordering for deferred exact subscription rechecks."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from threading import Event
from time import monotonic
from typing import Any
from uuid import uuid4

import anyio
import pytest
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.composition import purchase_inventory_listing
from app.composition.billing_background import inventory_customer
from app.composition.purchase_recovery import recover_financial
from app.composition.purchases import advance_purchase, confirm_purchase, review_purchase
from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.billing import work
from app.domains.billing.background_recovery import hint_inventory
from app.domains.billing.customers import lock_user
from app.domains.billing.discovery import apply_inventory
from app.domains.billing.late_inventory_rechecks import LateSubscriptionRecheck, pending_rechecks, register_rechecks
from app.domains.billing.late_purchase_cases import observed_late_owners, record_late_point
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.work_contracts import WorkClaim
from app.domains.purchases import service
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete, PurchaseRefused
from app.infrastructure.preflight import PreflightAdmission, PreflightBudget, PreflightPolicy
from app.integrations.lbx.errors import LbxUnavailable
from app.integrations.lbx.financial import Subscription
from app.models import (
    BillingWorkItem,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalCreateOperationKind as Kind,
    PurchaseIntentState as Intent,
)
from apps.api.tests.test_paid_access_rebase_postgres import claim_inventory, run_inventory
from apps.api.tests.test_purchase_late_objects_postgres import (
    TOKEN,
    Scenario,
    accept,
    anyio_backend as anyio_backend,
    background_scenario as background_scenario,
    cases_for,
    effective,
    historical_link,
    resolve_terminal_fixture,
    serve_replacement_tariff,
    stalled_historical_get,
    step1_settings,
    synthetic_prepare,
    terminal_with_active_sibling,
)

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


async def run_claim(
    factory: sessionmaker[Session],
    sources: SourceResources,
    config: Settings,
    claim: WorkClaim,
    delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
    *,
    timeout: float = 10,
) -> None:
    admission = PreflightAdmission(PreflightPolicy(timeout, 0.25, 1, 0))
    try:
        async with admission.operation(bound_scope=False) as budget:
            await inventory_customer(
                sources.require_lbx(), admission, config, factory=factory, claim=claim, budget=budget, delegate=delegate
            )
    finally:
        await admission.aclose()


@pytest.mark.parametrize("point_available", [False, True], ids=["unavailable-get", "live-point"])
async def test_inventory_generation_change_retains_first_late_subscription_signal(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    point_available: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    sources, config, transport = scenario.sources, scenario.config, scenario.transport
    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="replacement-after-inventory-generation")
    old_id = int(original.operations[1].bound_id)
    transport.subscriptions[0]["state"] = 2
    customer = service.customer_for_purchase(factory, config, replacement)
    client = sources.require_lbx()
    discover, get = client.discover_subscriptions, client.get_subscription
    listed, unavailable = True, not point_available
    reached_save, finish_save = anyio.Event(), anyio.Event()

    async def transient_list(**kwargs: Any) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if listed or kwargs.get("agreement_id") is not None:
            return rows
        return tuple(row for row in rows if row.subscription_id != old_id)

    async def historical_get(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        if subscription_id == old_id and unavailable:
            raise LbxUnavailable()
        return await get(subscription_id=subscription_id, budget=budget)

    async def delay_save(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        point = args[4] if func is record_late_point else None
        if (
            not point_available
            and func is purchase_inventory_listing.accept_listing
            or point is not None
            and point.kind == Kind.SUBSCRIPTION
            and point.provider_object_id == str(old_id)
        ):
            reached_save.set()
            await finish_save.wait()
        return await run_in_threadpool(func, *args, **kwargs)

    monkeypatch.setattr(client, "discover_subscriptions", transient_list)
    monkeypatch.setattr(client, "get_subscription", historical_get)
    claim = claim_inventory(scenario)
    with anyio.fail_after(15):
        async with anyio.create_task_group() as group:
            group.start_soon(run_claim, factory, sources, config, claim, delay_save)
            await reached_save.wait()
            listed = False
            continued = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=sibling.id)
            assert continued.state == Intent.LINKED
            with factory() as db:
                assert db.get(BillingWorkItem, claim.id).enqueue_generation > claim.generation
            finish_save.set()

    (recheck,) = pending_rechecks(factory, customer)
    assert recheck.subscription_id == str(old_id)
    assert cases_for(factory, original) == []
    unavailable = False
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert any(request.url.path.endswith(f"/subscriptions/{old_id}") for request in transport.requests)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


async def test_new_inventory_hint_keeps_canonical_conflict_without_writing_a_stale_late_case(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {sibling.accepted.selection.product_id}
    agreement, subscription = sibling.operations
    retired_agreement_id = original.operations[0].bound_id
    assert retired_agreement_id is not None and subscription.bound_id is not None
    scenario.transport.subscriptions[1]["agreement_id"] = int(retired_agreement_id)
    scenario.transport.hide.add("/subscriptions")  # Only the canonical GET sees the changed relationship.

    claim = claim_inventory(scenario)
    client = scenario.sources.require_lbx()
    get_subscription = client.get_subscription
    hinted = False

    def enqueue_hint() -> None:
        with factory.begin() as db:
            lock_user(db, sibling.user_id)
            customer = db.get(ExternalBillingCustomer, sibling.customer_id)
            assert customer is not None
            hint_inventory(db, customer)
            assert db.get(BillingWorkItem, claim.id).enqueue_generation == claim.generation + 1

    async def read_with_new_hint(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal hinted
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        if str(subscription_id) == subscription.bound_id and not hinted:
            await run_in_threadpool(enqueue_hint)
            hinted = True
        return point

    monkeypatch.setattr(client, "get_subscription", read_with_new_hint)
    await run_inventory(scenario, claim)

    assert hinted
    saved = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert saved.state == Intent.MANUAL_REVIEW
    assert tuple(op.bound_id for op in saved.operations) == (agreement.bound_id, subscription.bound_id)
    assert effective(factory)[1]["grants"] == []
    assert cases_for(factory, original) == []
    with factory() as db:
        job = db.get(BillingWorkItem, claim.id)
        assert job.enqueue_generation == claim.generation + 1 and job.work_state == BillingWorkState.PENDING


async def replacement_purchases(
    background_scenario: tuple, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> tuple[Purchase, Purchase, Purchase]:
    transport, sources, original_b = background_scenario
    config = step1_settings()
    original_b = synthetic_prepare(factory, transport, original_b, uncertain=False)
    original_a = historical_link(factory, original_b, transport, "brief_decoder", 1)
    resolve_terminal_fixture(factory, config, original_a, transport)
    resolve_terminal_fixture(factory, config, original_b, transport)
    serve_replacement_tariff(transport, monkeypatch)
    other = await accept(sources, factory, key="b-with-delayed-list")
    link, offer, _, _ = await review_purchase(sources, config, factory=factory, token=TOKEN, product_id="brief_decoder")
    meaning = original_a.accepted.meaning.model_copy(
        update={"revision_id": link.mapping_revision_id, "expected_fingerprint": offer.fingerprint}
    )
    replacement = await confirm_purchase(
        sources, config, factory=factory, token=TOKEN, key="a-after-terminal-recheck", meaning=meaning
    )
    return original_a, replacement, other


@pytest.mark.parametrize(
    ("fresh_list", "legacy_clock"),
    [(False, False), (True, False), (True, True)],
    ids=["older-list", "newer-list", "legacy-clock-ahead"],
)
async def test_foreground_list_orders_recheck_against_terminal_point(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    fresh_list: bool,
    legacy_clock: bool,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    config = step1_settings()
    original_a, replacement, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    customer = service.customer_for_purchase(factory, config, replacement)
    agreement_id, subscription_id = (op.bound_id for op in original_a.operations)
    owners, order = observed_late_owners(factory, customer.customer_id, {(Kind.AGREEMENT, agreement_id)}, ordered=True)
    owner = owners[Kind.AGREEMENT, agreement_id]
    hint = LateSubscriptionRecheck(
        scope=owner.scope,
        audit_id=owner.audit_id,
        agreement_id=agreement_id,
        subscription_id=subscription_id,
        listed_order=order,
    )
    register_rechecks(factory, customer, pending=(hint,))
    if legacy_clock:
        # A previous process stored only wall times before the database clock moved back.
        with factory() as db:
            row = (
                db.query(BillingWorkItem)
                .filter_by(work_kind="customer_inventory", scope_reference=str(customer.customer_id))
                .one()
            )
            time_before_correction = read_source_time(factory) + timedelta(minutes=1)
            legacy = hint.model_copy(update={"listed_order": None, "listed_at": time_before_correction})
            row.payload_document = {
                **row.payload_document,
                "late_subscription_rechecks": [legacy.model_dump(mode="json", exclude_none=True)],
            }
            db.commit()
    client = sources.require_lbx()
    discover, get = client.discover_subscriptions, client.get_subscription
    listed, unavailable = True, False
    reached_save, finish_save = Event(), Event()
    repeated_started, finish_repeat = anyio.Event(), anyio.Event()
    foreground_lists = 0
    old_id = int(subscription_id)

    async def transient_list(**kwargs: Any) -> tuple[Subscription, ...]:
        nonlocal foreground_lists
        customer_list = kwargs.get("agreement_id") is None
        show_live = customer_list and listed
        if show_live and fresh_list:
            foreground_lists += 1
            if foreground_lists == 2:
                repeated_started.set()
                await finish_repeat.wait()
        rows = await discover(**kwargs)
        if show_live:
            return tuple(row.model_copy(update={"state": 2}) if row.subscription_id == old_id else row for row in rows)
        return tuple(row for row in rows if row.subscription_id != old_id) if customer_list else rows

    async def historical_get(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        if subscription_id == old_id and unavailable:
            raise LbxUnavailable()
        return await get(subscription_id=subscription_id, budget=budget)

    def delay_foreground_save(*args: Any, **kwargs: Any) -> set[tuple[int, int]]:
        if not fresh_list and kwargs.get("pending"):
            reached_save.set()
            assert finish_save.wait(timeout=10)
        return register_rechecks(*args, **kwargs)

    async def advance_other() -> None:
        async with sources.billing.operation(bound_scope=False):
            continued = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
        assert continued.state == Intent.LINKED

    monkeypatch.setattr(client, "discover_subscriptions", transient_list)
    monkeypatch.setattr(client, "get_subscription", historical_get)
    monkeypatch.setattr(purchase_inventory_listing, "register_rechecks", delay_foreground_save)
    with anyio.fail_after(15):
        async with anyio.create_task_group() as group:
            group.start_soon(advance_other)
            if fresh_list:
                await repeated_started.wait()
            else:
                assert await anyio.to_thread.run_sync(reached_save.wait, 6)
            try:
                listed = False
                claim = claim_inventory(Scenario(factory, config, transport, sources, uuid4()))
                await run_claim(factory, sources, config, claim)
                assert not pending_rechecks(factory, customer)
                assert cases_for(factory, original_a) == []
            finally:
                finish_save.set()
                finish_repeat.set()

    if fresh_list:
        (recheck,) = pending_rechecks(factory, customer)
        assert recheck.subscription_id == subscription_id
        transport.subscriptions[1]["state"] = 2
        with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
            await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
        return
    unavailable = True
    assert not pending_rechecks(factory, customer)
    result = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert result.state == Intent.LINKED


@pytest.mark.parametrize("interruption", ["ordinary-timeout", "first-seen-on-repeat"])
async def test_purchase_remembers_live_list_before_other_io(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    config = step1_settings()
    original, replacement, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    customer = service.customer_for_purchase(factory, config, replacement)
    old = int(original.operations[1].bound_id)
    transport.subscriptions[1]["state"] = -2
    transport.agreements[1]["close_date"] = None
    if interruption == "ordinary-timeout":
        transport.agreements.append({**transport.agreements[0], "agreement_id": 901, "agreement_number": "other"})
        transport.subscriptions.append(
            {
                **transport.subscriptions[0],
                "agreement_id": 901,
                "subscription_id": 990,
                "outer_id": None,
                "tariff_id": other.accepted.selection.tariff_id,
            }
        )
    client = sources.require_lbx()
    discover, get = client.discover_subscriptions, client.get_subscription
    lists = 0
    omitted = False

    async def list_subscriptions(**kwargs: Any) -> tuple[Subscription, ...]:
        nonlocal lists
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        lists += 1
        if omitted or interruption == "first-seen-on-repeat" and lists == 1:
            return tuple(row for row in rows if row.subscription_id not in (old, 990))
        return rows

    async def point(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        if subscription_id == 990:
            return await stalled_historical_get(budget)
        return await get(subscription_id=subscription_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", list_subscriptions)
    monkeypatch.setattr(client, "get_subscription", point)
    async with sources.billing.operation(bound_scope=False):
        if interruption == "ordinary-timeout":
            with pytest.raises(PurchaseInventoryIncomplete):
                await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
            assert lists == 1
        else:
            result = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
            assert result.state == Intent.LINKED
        assert [item.subscription_id for item in pending_rechecks(factory, customer)] == [str(old)]
        omitted = True
        if interruption == "ordinary-timeout":
            assert (
                await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
            ).state == Intent.LINKED
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert any(case.evidence.point.provider_object_id == str(old) for case in cases_for(factory, original))


@pytest.mark.parametrize(
    ("ordinary", "entry", "omit"),
    [
        (19, "purchase", False),
        (19, "purchase", True),
        (20, "purchase", False),
        (20, "purchase", True),
        (20, "worker", False),
        (20, "worker", True),
        (20, "explicit", True),
        (21, "purchase", True),
    ],
)
async def test_exact_recheck_at_ordinary_inventory_limit(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    ordinary: int,
    entry: str,
    omit: bool,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    config = step1_settings()
    original, replacement, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    customer = service.customer_for_purchase(factory, config, replacement)
    old = int(original.operations[1].bound_id)
    transport.subscriptions[1]["state"] = -2
    async with sources.billing.operation(bound_scope=False):
        linked = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
    assert linked.state == Intent.LINKED
    assert [r.subscription_id for r in pending_rechecks(factory, customer)] == [str(old)]
    transport.subscriptions[1]["state"] = 3
    old_other = transport.subscriptions[0]["subscription_id"]
    for index in range(ordinary - 1):
        transport.agreements.append(
            {**transport.agreements[0], "agreement_id": 1500 + index, "agreement_number": f"other-{index}"}
        )
        transport.subscriptions.append(
            {
                **transport.subscriptions[0],
                "agreement_id": 1500 + index,
                "subscription_id": 1600 + index,
                "outer_id": None,
                "tariff_id": other.accepted.selection.tariff_id,
            }
        )
    client = sources.require_lbx()
    discover = client.discover_subscriptions

    async def listing(**kwargs: Any) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        return tuple(
            row for row in rows if row.subscription_id != old_other and not (omit and row.subscription_id == old)
        )

    monkeypatch.setattr(client, "discover_subscriptions", listing)
    transport.requests.clear()
    if entry == "worker":
        claim = claim_inventory(Scenario(factory, config, transport, sources, uuid4()))
        await run_claim(factory, sources, config, claim)
    elif entry == "explicit":
        await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)
    elif ordinary > 20:
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
        assert [item.subscription_id for item in pending_rechecks(factory, customer)] == [str(old)]
        return
    else:
        ready = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
        assert ready.state == Intent.LINKED
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)
    assert any(request.url.path.endswith(f"/subscriptions/{old}") for request in transport.requests)
    assert not pending_rechecks(factory, customer)
    assert not cases_for(factory, original)


@pytest.mark.parametrize(
    ("slow_first", "protected_cleanup"),
    [(True, False), (False, False), (True, True)],
    ids=["timeout-first", "timeout-last", "cleanup-outlives-first-product"],
)
async def test_one_worker_slot_preserves_another_products_historical_read_and_first_grant(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    slow_first: bool,
    protected_cleanup: bool,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    config = step1_settings(paid_access_clock_skew_seconds=10)
    original, _, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    linked = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
    assert linked.state == Intent.LINKED
    transport.subscriptions[-1].update(
        state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
    )
    client = sources.require_lbx()
    old = int(original.operations[1].bound_id)
    discover, get = client.discover_subscriptions, client.get_subscription
    old_other = transport.subscriptions[0]["subscription_id"]
    reads = []
    customer_lists = 0

    async def listing(**kwargs: Any) -> tuple[Subscription, ...]:
        nonlocal customer_lists
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is None:
            customer_lists += 1
        return tuple(sorted(rows, key=lambda row: (row.subscription_id == old) != slow_first))

    async def point(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        reads.append(subscription_id)
        if subscription_id == old:

            async def slow_close() -> None:
                with budget.protect_source_cleanup():
                    # Keep the slot into the next product's slice, then release it within the parent budget.
                    await anyio.sleep(max(0.0, budget.deadline - monotonic()) + 0.15)

            await budget.run(slow_close if protected_cleanup else anyio.sleep_forever)
            raise AssertionError("The historical GET must time out")
        return await get(subscription_id=subscription_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", listing)
    monkeypatch.setattr(client, "get_subscription", point)
    claim = claim_inventory(Scenario(factory, config, transport, sources, uuid4()))
    transport.requests.clear()
    await run_claim(factory, sources, config, claim, timeout=3)
    assert customer_lists == 2 and old in reads
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert {g["product_id"] for g in effective(factory)[1]["grants"]} == {"proposal_ai"}
    assert old_other in reads


async def test_ended_get_in_flight_does_not_cover_a_newer_list(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    original, replacement, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    config = step1_settings()
    customer = service.customer_for_purchase(factory, config, replacement)
    old = int(original.operations[1].bound_id)
    client = sources.require_lbx()
    get = client.get_subscription
    received, publish = anyio.Event(), anyio.Event()

    async def delayed_get(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        point = await get(subscription_id=subscription_id, budget=budget)
        if subscription_id == old:
            received.set()
            await publish.wait()
        return point

    async def recover() -> None:
        await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_subscription", delayed_get)
        with anyio.fail_after(12):
            async with anyio.create_task_group() as group:
                group.start_soon(recover)
                await received.wait()
                transport.subscriptions[1]["state"] = -2
                try:
                    linked = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
                    assert linked.state == Intent.LINKED
                    assert [item.subscription_id for item in pending_rechecks(factory, customer)] == [str(old)]
                finally:
                    publish.set()
    assert [item.subscription_id for item in pending_rechecks(factory, customer)] == [str(old)]
    transport.subscriptions[1]["state"] = 3
    transport.hide.add("/subscriptions")
    await recover()
    assert not pending_rechecks(factory, customer)
    assert not cases_for(factory, original)


async def test_signal_during_worker_completion_keeps_the_same_claim_and_an_urgent_retry(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = postgres_session_factory
    transport, sources, _ = background_scenario
    config = step1_settings()
    original, replacement, other = await replacement_purchases(background_scenario, factory, monkeypatch)
    customer = service.customer_for_purchase(factory, config, replacement)
    old = int(original.operations[1].bound_id)
    ready_to_finish, finish_worker = anyio.Event(), anyio.Event()
    registered, continue_purchase = Event(), Event()
    claim = claim_inventory(Scenario(factory, config, transport, sources, uuid4()))

    async def finish_after_signal(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if func is apply_inventory:
            assert args[3] is None
            ready_to_finish.set()
            await finish_worker.wait()
        return await run_in_threadpool(func, *args, **kwargs)

    def pause_first_list(*args: Any, **kwargs: Any) -> set[tuple[int, int]]:
        pairs = register_rechecks(*args, **kwargs)
        registered.set()
        assert continue_purchase.wait(timeout=15)
        return pairs

    async def purchase() -> None:
        async with sources.billing.operation(bound_scope=False):
            assert (
                await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
            ).state == Intent.LINKED

    async def worker() -> None:
        await run_claim(factory, sources, config, claim, finish_after_signal)
        try:
            with factory() as db:
                job = db.get(BillingWorkItem, claim.id)
                assert (job.enqueue_generation, job.work_state, job.priority) == (claim.generation, "pending", 1)
                assert job.next_attempt_at <= claim.started_at + timedelta(seconds=work.URGENT_SECONDS)
            assert [item.subscription_id for item in pending_rechecks(factory, customer)] == [str(old)]
        finally:
            continue_purchase.set()

    monkeypatch.setattr(purchase_inventory_listing, "register_rechecks", pause_first_list)
    with anyio.fail_after(20):
        async with anyio.create_task_group() as group:
            group.start_soon(worker)
            await ready_to_finish.wait()
            transport.subscriptions[1]["state"] = 2
            group.start_soon(purchase)
            try:
                assert await anyio.to_thread.run_sync(registered.wait, 10)
            finally:
                finish_worker.set()
