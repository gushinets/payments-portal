"""Late retired billing objects through the ordinary GET-only entry points."""

from contextlib import nullcontext
from copy import copy, deepcopy
from dataclasses import replace
import json
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from uuid import UUID
from zoneinfo import ZoneInfo

import anyio
import httpx

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.cli import billing_purchases
from app.composition import late_case_closure, purchase_inventory_history, reconciliation
from app.composition.billing_operator import resolve_review
from app.composition.late_case_closure import close_late_case
from app.composition.purchase_inventory import collect_inventory
from app.composition.purchase_late_objects import LateSubscriptionCheck, retain_late_subscription
from app.composition.purchases import advance_purchase, confirm_purchase, review_purchase
from app.composition.sources import SourceResources
from app.core import database
from app.core.settings import Settings
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.discovery import DISCOVERY_SCHEMA, primary_review
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact as Fact
from app.domains.billing.late_inventory_rechecks import LateSubscriptionRecheck, pending_rechecks, register_rechecks
from app.domains.billing.late_object_contracts import LATE_CASE_SCHEMA, LateCaseInspection, LateClosureRequest, LateRead
from app.domains.billing.late_purchase_cases import late_owner, record_late_point, start_late_read
from app.domains.billing.operator_contracts import ResolutionRequest
from app.domains.billing.purchase_resolution_audit import require_available_object
from app.domains.billing.reconciliation import read_source_time
from app.domains.billing.reconciliation_contracts import IdentityProof
from app.domains.billing.work_contracts import WorkLane
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete, PurchaseRefused
from app.infrastructure.queries.billing_operator import maintenance_observation_order
from app.integrations.lbx.errors import (
    LbxAuthenticationFailed,
    LbxError,
    LbxResponseInvalid,
    LbxScopeForbidden,
    LbxScopeMismatch,
    LbxTimeout,
    LbxUnavailable,
)
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.integrations.lbx.financial import Agreement, NewAgreement, Subscription
from app.jobs.billing import BillingWorker
from app.composition.purchase_recovery import recover_financial
from app.composition.purchase_resolution import resolve_purchase
from app.domains.billing.operator_diagnostics import inspect_evidence
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingStateObservationKind,
    BillingWorkItem,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscription,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState as Intent,
)
from apps.api.tests.factories.billing_operator import resolution_request
from apps.api.tests.factories.original_operation import original_proof
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.test_billing_background_recovery_postgres import (
    anyio_backend as anyio_backend,
    background_scenario as background_scenario,
    synthetic_prepare,
)
from apps.api.tests.test_any709_step3_postgres import TOKEN, accept
from apps.api.tests.test_billing_scoped_inventory_postgres import inventory
from apps.api.tests.test_billing_worker_postgres import historical_link
from apps.api.tests.test_paid_access_rebase_postgres import claim_inventory, effective, run_inventory
from apps.api.tests.test_paid_access_reconciliation_postgres import Scenario
from apps.api.tests.test_purchase_resolution_postgres import PRINCIPAL, request_for

from scripts import repo

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


async def test_explicit_recovery_records_open_retired_agreement_without_listing(
    postgres_session_factory: sessionmaker[Session], background_scenario: tuple
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    request = request_for(factory, original, transport, agreement=True, sub=True)
    resolve_purchase(factory, config, request, PRINCIPAL)
    transport.subscriptions[0]["state"] = 3
    transport.hide.add("/subscriptions")
    transport.requests.clear()

    for _ in range(2):
        recovered = await recover_financial(
            sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id
        )
        assert recovered.state == Intent.RESOLVED_EXTERNAL_TERMINAL and not recovered.held

    evidence = inspect_evidence(factory, config, original.user_id, original.id)["late_cases"]
    assert len(evidence) == 1
    case = evidence[0]["evidence"]
    assert case["point"]["provider_object_id"] == "456"
    assert case["scope"]["purchase_id"] == str(original.id)
    assert case["point"]["point_read_at"] <= case["latest_point_at"]
    with factory() as db:
        assert db.get(ManualReviewCase, UUID(evidence[0]["case_id"])).case_state == "open"
    assert {request.method for request in transport.requests} == {"GET"}
    assert all(not request.url.path.endswith("/subscriptions") for request in transport.requests)


async def test_recovery_cli_reports_subscription_timeout_and_keeps_recorded_case(
    postgres_session_factory: sessionmaker[Session],
    background_scenario: tuple,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.agreements[0]["close_date"] = None
    expected_subscription_id = original.operations[1].bound_id
    assert expected_subscription_id is not None

    async def unavailable_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        assert subscription_id == int(expected_subscription_id)
        raise LbxTimeout()

    monkeypatch.setattr(sources.require_lbx(), "get_subscription", unavailable_subscription)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(billing_purchases, "source_resources", lambda _: nullcontext(sources))
    monkeypatch.setattr(billing_purchases, "Settings", lambda: config)
    monkeypatch.setattr(billing_purchases, "resolve_operator_principal", lambda: PRINCIPAL)
    status = await run_in_threadpool(
        billing_purchases.main, ["recover", "--user-id", str(original.user_id), "--purchase-id", str(original.id)]
    )

    output = capsys.readouterr()
    assert status == 1 and not output.out
    assert json.loads(output.err) == {
        "detail": {"code": "purchase_inventory_incomplete", "incomplete_subscription_ids": [expected_subscription_id]}
    }
    (case,) = cases_for(factory, original)
    assert case.evidence.point.kind == Kind.AGREEMENT
    assert case.evidence.point.provider_object_id == original.operations[0].bound_id


def cases_for(factory: sessionmaker[Session], purchase: Purchase) -> list[LateCaseInspection]:
    return [
        LateCaseInspection.model_validate(case)
        for case in inspect_evidence(factory, step1_settings(), purchase.user_id, purchase.id)["late_cases"]
    ]


async def test_inspect_returns_local_evidence_during_billing_connection_conflict(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    arguments = ["inspect", "--user-id", str(purchase.user_id), "--purchase-id", str(purchase.id)]
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(billing_purchases, "Settings", lambda: config)
    monkeypatch.setattr(billing_purchases, "resolve_operator_principal", lambda: PRINCIPAL)
    assert await run_in_threadpool(billing_purchases.main, arguments) == 0
    before = json.loads(capsys.readouterr().out)

    with factory() as db:
        db.add(
            ExternalBillingCustomer(
                external_billing_account_id="conflicting-test-account",
                user_id=purchase.user_id,
                billing_customer_key="conflicting-test-customer",
                provider_origin=config.lbx_provider_origin,
            )
        )
        db.commit()

    status = await run_in_threadpool(billing_purchases.main, arguments)
    output = capsys.readouterr()
    assert status == 0, output.err
    evidence = json.loads(output.out)
    assert evidence["operations"] == before["operations"]
    assert evidence["work"] == before["work"]
    assert evidence["terminal_resolution"] == {"error": "billing_connection_conflict"}
    assert evidence["late_cases"] == []
    assert evidence["late_cases_truncated"] is False


async def test_inspect_returns_actionable_late_cases_at_capacity(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    resolve_terminal_fixture(factory, config, purchase, transport)
    customer = service.customer_for_purchase(factory, config, purchase)
    with factory() as db:
        owner = late_owner(db, db.get(PurchaseIntent, purchase.id))
    agreement_id = purchase.operations[0].bound_id
    assert owner is not None and agreement_id is not None

    for provider_id in map(str, range(2000, 2101)):
        witness = start_late_read(factory, purchase.account_id, Kind.SUBSCRIPTION, provider_id, customer.customer_id)
        record_late_point(
            factory,
            owner,
            customer,
            witness,
            FinancialPoint(
                kind=Kind.SUBSCRIPTION,
                provider_object_id=provider_id,
                fact=Fact.SUBSCRIPTION_NON_ENDED,
                point_read_at=read_source_time(factory),
            ),
            observed_agreement_id=agreement_id,
        )

    evidence = inspect_evidence(factory, config, purchase.user_id, purchase.id)
    assert evidence["late_cases_truncated"] is True
    assert len(evidence["late_cases"]) == 100
    first = LateCaseInspection.model_validate(evidence["late_cases"][0])
    assert first.evidence.point.provider_object_id == "2000"
    close_late_case(factory, config, closure_request(factory, purchase, first), PRINCIPAL)

    remaining = inspect_evidence(factory, config, purchase.user_id, purchase.id)
    assert remaining["late_cases_truncated"] is False
    assert len(remaining["late_cases"]) == 100
    assert {case["evidence"]["point"]["provider_object_id"] for case in remaining["late_cases"]} == {
        str(provider_id) for provider_id in range(2001, 2101)
    }


def closure_request(factory: sessionmaker[Session], original: Purchase, case: LateCaseInspection) -> LateClosureRequest:
    at = read_source_time(factory)
    latest = case.evidence.latest_point_at
    assert latest < at
    drained = latest + (at - latest) / 2
    fact = case.evidence.point
    point = {
        "kind": fact.kind,
        "provider_object_id": fact.provider_object_id,
        "provider_customer_id": "345",
        "point_read_at": at,
        "confirmation": {
            "confirmed_at": at,
            "reference": "simulated terminal confirmation",
            "meaning": "closed_irreversibly" if fact.kind == Kind.AGREEMENT else "cannot_reactivate_or_bill",
        },
    }
    if fact.kind == Kind.AGREEMENT:
        point.update(
            seller_id=original.accepted.seller_id,
            agreement_number=original.operations[0].key,
            is_offer=False,
            create_date=original.operations[0].agreement_create_date,
            close_date=at.date(),
        )
    else:
        point.update(agreement_id=case.evidence.agreement_id, lifecycle="ended")
    return LateClosureRequest(
        user_id=original.user_id,
        purchase_id=original.id,
        case_id=case.case_id,
        expected_case_digest=case.expected_case_digest,
        reason="Local proof after draining producers",
        reference="ANY-821",
        evidence={
            "schema_version": "any821-late-object-evidence:v1",
            "scope": case.evidence.scope,
            "case_id": case.case_id,
            "drained_at": drained,
            "point": point,
        },
    )


@pytest.mark.parametrize("owned", [True, False])
async def test_canonical_relationship_is_retained_before_tariff_and_failed_first_list(
    postgres_session_factory: sessionmaker[Session],
    background_scenario: tuple,
    monkeypatch: pytest.MonkeyPatch,
    owned: bool,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    request = request_for(factory, original, transport, agreement=True, sub=True)
    resolve_purchase(factory, config, request, PRINCIPAL)
    transport.subscriptions[0]["state"] = 3
    transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()

    replacement = await accept(sources, factory, key="canonical-replacement")
    replacement = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert replacement.state == Intent.LINKED
    agreement_op, subscription_op = replacement.operations
    transport.subscriptions[-1]["agreement_id"] = 456
    if not owned:
        transport.agreements[0]["user_id"] = 346

    client = sources.require_lbx()
    get_subscription, source_time = client.get_subscription, reconciliation.read_source_time
    observed_at: list[datetime] = []
    capture = False

    async def capture_point(**kwargs: object) -> object:
        nonlocal capture
        point = await get_subscription(**kwargs)
        capture = str(point.subscription_id) == subscription_op.bound_id
        return point

    def observe_time(*args: object) -> datetime:
        nonlocal capture
        at = source_time(*args)
        if capture:
            observed_at.append(at)
            capture = False
        return at

    async def fail_tariff(**kwargs: object) -> None:
        cases = cases_for(factory, original)
        assert len(cases) == int(owned)
        if owned:
            assert cases[0].evidence.point.point_read_at == observed_at[0]
        raise LbxUnavailable()

    list_reads = 0

    async def fail_list(**kwargs: object) -> None:
        nonlocal list_reads
        list_reads += 1
        assert len(cases_for(factory, original)) == int(owned)
        raise LbxUnavailable()

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_tariff", fail_tariff)
        patch.setattr(client, "get_subscription", capture_point)
        patch.setattr(client, "discover_subscriptions", fail_list)
        patch.setattr(reconciliation, "read_source_time", observe_time)
        result = await inventory(sources, factory, replacement)
    assert list_reads == 1 and observed_at and not result.complete

    retained = cases_for(factory, replacement)
    if owned:
        assert len(retained) == 1
        assert retained[0].evidence.scope.purchase_id == original.id
        assert retained[0].evidence.agreement_id == "456"
        assert retained[0].evidence.point.provider_object_id == subscription_op.bound_id
    else:
        assert retained == []
    with factory() as db:
        linked = db.scalar(
            select(ExternalSubscription).where(ExternalSubscription.purchase_intent_id == replacement.id)
        )
        assert (linked.external_agreement_id, linked.external_subscription_id) == (
            agreement_op.bound_id,
            subscription_op.bound_id,
        )
    saved = service.read_purchase(factory, replacement.user_id, replacement.id)
    assert saved.state == Intent.MANUAL_REVIEW
    assert [op.bound_id for op in saved.operations] == [agreement_op.bound_id, subscription_op.bound_id]

    older_closure = closure_request(factory, original, retained[0]) if owned else None
    transport.subscriptions[-1]["agreement_id"] = int(agreement_op.bound_id)
    transport.hide.add("/subscriptions")
    await inventory(sources, factory, replacement)
    assert cases_for(factory, replacement) == retained
    if older_closure is not None:
        # The canonical owner retained a newer live point for this same ID on
        # its own agreement. Older terminal proof cannot close the late case.
        with pytest.raises(PurchaseRefused, match="purchase_late_case_evidence_stale"):
            close_late_case(factory, config, older_closure, PRINCIPAL)
        assert cases_for(factory, replacement) == retained


@pytest.mark.parametrize("selection", ["inventory", "operator"])
async def test_open_list_case_blocks_primary_only_in_affected_scope(
    postgres_session_factory: sessionmaker[Session],
    background_scenario: tuple,
    monkeypatch: pytest.MonkeyPatch,
    selection: str,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings(paid_access_clock_skew_seconds=10)
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    unrelated = historical_link(factory, original, transport, "brief_decoder", 1)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.subscriptions[0]["state"] = 3
    transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()

    new_offer = deepcopy(transport.offer)
    new_offer.tariff_id = 702
    new_offer.bodies = {
        name: body.replace(b'"tariff_id":701', b'"tariff_id":702') for name, body in new_offer.bodies.items()
    }
    respond = transport.offer.respond

    def both_tariffs(request: httpx.Request) -> httpx.Response:
        return new_offer.respond(request) if "/tariffs/702" in request.url.path else respond(request)

    monkeypatch.setattr(transport.offer, "respond", both_tariffs)
    replacement = await accept(sources, factory, key="late-list-replacement")
    replacement = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert replacement.state == Intent.LINKED
    with factory() as db:
        old_id, replacement_id = [
            db.scalar(
                select(ExternalSubscription.subscription_id).where(ExternalSubscription.purchase_intent_id == item.id)
            )
            for item in (original, replacement)
        ]
        assert db.get(ExternalSubscription, old_id).lifecycle_status != "ended"
    for point in transport.subscriptions[1:]:
        point.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    late = {**transport.subscriptions[0], "subscription_id": 990, "state": 2, "tariff_id": 999}
    transport.subscriptions.append(late)
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    list_reads = 0

    async def fail_repeat(**kwargs: object) -> tuple:
        nonlocal list_reads
        list_reads += 1
        if list_reads == 2:
            assert cases_for(factory, replacement)[0].evidence.point.provider_object_id == "990"
            raise LbxUnavailable()
        return await discover(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(client, "discover_subscriptions", fail_repeat)
        result = await inventory(sources, factory, replacement)
    assert list_reads == 2 and not result.complete
    (case,) = cases_for(factory, replacement)
    assert case.evidence.scope.purchase_id == original.id
    transport.subscriptions.remove(late)
    scenario = Scenario(factory, config, transport, sources, replacement_id)
    await run_inventory(scenario)
    with factory() as db:
        scope = db.scalar(
            select(BillingProductAccessScope).where(
                BillingProductAccessScope.product_id == case.evidence.scope.product_id
            )
        )
        assert scope.primary_subscription_id is None
    assert cases_for(factory, replacement) == [case]
    unaffected_product = unrelated.accepted.selection.product_id
    assert cases_for(factory, unrelated) == []
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {unaffected_product}

    # Ordinary review resolution cannot dismiss a late-object case.
    from app.domains.billing.operator_review import prepare_resolution

    with pytest.raises(PurchaseRefused, match="billing_review_unrelated_cases"):
        prepare_resolution(
            factory,
            config,
            ResolutionRequest(
                user_id=replacement.user_id,
                purchase_id=replacement.id,
                resolution="select-primary",
                case_id=case.case_id,
                expected_case_digest=case.expected_case_digest,
                expected_observation_id=UUID(int=1),
                expected_reconciliation_fence=1,
                reason="test",
                reference="test",
            ),
            PRINCIPAL,
            io_timeout_seconds=1,
        )

    def select_primary_request() -> ResolutionRequest:
        diagnostics = inspect_evidence(factory, config, replacement.user_id, replacement.id)
        return resolution_request(replacement, diagnostics).model_copy(update={"resolution": "select-primary"})

    if selection == "operator":
        with factory() as db:
            primary_review(db, db.get(ExternalSubscription, replacement_id))
            db.commit()
        with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
            await resolve_review(
                sources, config, factory=factory, request=select_primary_request(), principal=PRINCIPAL
            )
        # The refused reconciliation leaves its ordinary bounded claim intact.
        with factory() as db:
            sub = db.get(ExternalSubscription, replacement_id)
            sub.reconciliation_lease_owner = sub.reconciliation_lease_expires_at = None
            db.commit()

    closure = closure_request(factory, original, case)
    foreign = closure.evidence.point.model_copy(update={"agreement_id": "997"})
    with pytest.raises(PurchaseRefused, match="purchase_late_case_proof_unproven"):
        close_late_case(
            factory,
            config,
            closure.model_copy(
                update={
                    "evidence": closure.evidence.model_copy(update={"point": foreign}),
                }
            ),
            PRINCIPAL,
        )
    obsolete = closure.evidence.point.model_copy(update={"point_read_at": case.evidence.latest_point_at})
    with pytest.raises(PurchaseRefused, match="purchase_late_case_evidence_stale"):
        close_late_case(
            factory,
            config,
            closure.model_copy(
                update={
                    "evidence": closure.evidence.model_copy(update={"point": obsolete}),
                }
            ),
            PRINCIPAL,
        )
    active = claim_inventory(scenario)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_busy"):
        close_late_case(factory, config, closure, PRINCIPAL)
    with factory() as db:
        job = db.get(BillingWorkItem, active.id)
        job.work_state = BillingWorkState.COMPLETED
        job.lease_owner = job.lease_expires_at = None
        db.commit()
    assert cases_for(factory, replacement) == [case]

    result = close_late_case(factory, config, closure, PRINCIPAL)
    assert close_late_case(factory, config, closure, PRINCIPAL) == result
    with factory() as db, pytest.raises(PurchaseRefused, match="purchase_financial_object_retired"):
        require_available_object(db, replacement.account_id, Kind.SUBSCRIPTION, "990")
    if selection == "inventory":
        await run_inventory(scenario)
    else:
        selection_result = await resolve_review(
            sources, config, factory=factory, request=select_primary_request(), principal=PRINCIPAL
        )
        assert selection_result["outcome"] == "resolved"
    with factory() as db:
        scope = db.scalar(
            select(BillingProductAccessScope).where(
                BillingProductAccessScope.product_id == case.evidence.scope.product_id
            )
        )
        assert scope.primary_subscription_id == replacement_id
        assert db.get(ExternalSubscription, old_id).lifecycle_status != "ended"
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {
        case.evidence.scope.product_id,
        unaffected_product,
    }

    # A reviewed ID can be rechecked directly after closure, even if LIST omits it.
    transport.subscriptions.append(late)
    transport.hide.add("/subscriptions")
    transport.requests.clear()
    await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)
    (reopened,) = cases_for(factory, replacement)
    assert reopened.case_id != case.case_id and reopened.evidence.point.provider_object_id == "990"
    assert all(not request.url.path.endswith("/subscriptions") for request in transport.requests)


async def test_closure_checks_agreement_close_date_in_one_calendar(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, purchase, uncertain=False)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.subscriptions[0]["state"] = 3
    await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)
    (case,) = cases_for(factory, original)
    request = closure_request(factory, original, case)
    point = request.evidence.point.point_read_at
    today = point.astimezone(ZoneInfo("Europe/Moscow")).date()
    offsets = (point.astimezone(timezone(timedelta(hours=-12))), point.astimezone(timezone(timedelta(hours=14))))

    def with_close_date(at: datetime, value: date) -> LateClosureRequest:
        packet = request.model_dump(mode="json")
        packet["evidence"]["point"].update(point_read_at=at.isoformat(), close_date=value.isoformat())
        return LateClosureRequest.model_validate(packet)

    for at in offsets:
        with pytest.raises(PurchaseRefused, match="purchase_late_case_proof_unproven"):
            close_late_case(factory, config, with_close_date(at, today + timedelta(days=1)), PRINCIPAL)
    assert cases_for(factory, original) == [case]
    result = close_late_case(factory, config, with_close_date(offsets[0], today), PRINCIPAL)
    assert result.case_id == case.case_id and cases_for(factory, original) == []


async def test_closure_command_replay_and_reads_straddling_the_commit(
    postgres_session_factory: sessionmaker[Session],
    background_scenario: tuple,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.subscriptions[0]["state"] = 3

    async def read_original() -> None:
        await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)

    await read_original()
    (case,) = cases_for(factory, original)
    closure = closure_request(factory, original, case)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("The local closure command initialized provider resources")

    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(billing_purchases, "source_resources", forbidden)
    monkeypatch.setattr(billing_purchases, "Settings", lambda: config)
    monkeypatch.setattr(billing_purchases, "resolve_operator_principal", lambda: PRINCIPAL)
    monkeypatch.setattr(repo, "direct_api_environment", lambda: {})

    def launch(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        assert command[1:3] == ["-m", "app.cli.billing_purchases"]
        return subprocess.CompletedProcess(command, billing_purchases.main(command[3:]))

    monkeypatch.setattr(repo.subprocess, "run", launch)
    evidence_file = tmp_path / "late-case.json"
    evidence_file.write_text(closure.evidence.model_dump_json())
    argv = [
        "billing-purchase",
        "close-late-case",
        "--user-id",
        str(original.user_id),
        "--purchase-id",
        str(original.id),
        "--case-id",
        str(case.case_id),
        "--expected-case-digest",
        case.expected_case_digest,
        "--evidence-file",
        str(evidence_file),
        "--reason",
        closure.reason,
        "--reference",
        closure.reference,
    ]

    async def run_close() -> dict:
        arguments = repo.build_parser().parse_args(argv)
        with pytest.raises(SystemExit) as status:
            await run_in_threadpool(arguments.func, arguments)
        output = capsys.readouterr()
        assert status.value.code == 0, output.err
        return json.loads(output.out)

    arrived_at_get, finish_get = anyio.Event(), anyio.Event()
    client = sources.require_lbx()
    get_agreement = client.get_agreement

    async def pause_get(**kwargs: object) -> object:
        arrived_at_get.set()
        await finish_get.wait()
        return await get_agreement(**kwargs)

    uncommitted = []

    def inspect_uncommitted(session: Session, flush_context: object) -> None:
        for row in session.dirty:
            if (
                isinstance(row, ManualReviewCase)
                and row.review_case_id == case.case_id
                and row.case_state == "resolved"
            ):
                witness = start_late_read(factory, original.account_id, Kind.AGREEMENT, "456", original.customer_id)
                uncommitted.append(witness)

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_agreement", pause_get)
        async with anyio.create_task_group() as group:
            group.start_soon(read_original)
            await arrived_at_get.wait()
            event.listen(factory, "after_flush", inspect_uncommitted)
            try:
                closed = await run_close()
            finally:
                event.remove(factory, "after_flush", inspect_uncommitted)
            assert len(uncommitted) == 1 and original.id not in uncommitted[0].committed_closures
            assert closed["case_id"] == str(case.case_id) and closed["operator_principal"] == PRINCIPAL
            finish_get.set()
        assert cases_for(factory, original) == []

    assert (
        start_late_read(
            factory, original.account_id, Kind.AGREEMENT, "456", original.customer_id
        ).committed_closures.get(original.id)
        == case.case_id
    )
    await read_original()
    (reopened,) = cases_for(factory, original)
    assert reopened.case_id != case.case_id
    assert reopened.evidence.point.point_read_at > closure.evidence.point.point_read_at
    assert await run_close() == closed
    with pytest.raises(PurchaseRefused, match="purchase_late_case_replay_mismatch"):
        close_late_case(factory, config, closure, "os-euid:1001")
    assert cases_for(factory, original) == [reopened]
    with factory() as db:
        history = db.scalars(
            select(ManualReviewCase).where(ManualReviewCase.evidence_schema_version == LATE_CASE_SCHEMA)
        )
        assert {row.case_state for row in history} == {"open", "resolved"}


async def test_late_case_blocks_new_claim_and_first_binding_with_retired_id_remaining_reserved(
    postgres_session_factory: sessionmaker[Session],
    background_scenario: tuple,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()
    transport.subscriptions[0]["state"] = 3
    replacement = await accept(sources, factory, key="late-admission-replacement")
    operation = replacement.operations[0]
    fresh = NewAgreement(
        user_id=345,
        organization_id=replacement.accepted.seller_id,
        agreement_number=operation.key,
        create_date=read_source_time(factory).date(),
    ).request_document()

    async def read_original() -> None:
        await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)

    transport.agreements[0]["close_date"] = None
    await read_original()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        financial.claim_financial(factory, replacement, operation, fresh, configuration=config, token=TOKEN)
    current = service.read_purchase(factory, replacement.user_id, replacement.id)
    assert current.operations[0].state == State.PENDING
    (case,) = cases_for(factory, original)
    close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)
    transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()
    claimed = financial.claim_financial(factory, replacement, operation, fresh, configuration=config, token=TOKEN)
    current = service.read_purchase(factory, replacement.user_id, replacement.id)
    assert claimed.may_send and current.operations[0].state == State.POSSIBLE_SEND
    # The first-binding boundary rejects both a retired ID and a new ID in an open scope.
    fresh_id = 901
    transport.agreements.append({**fresh, "agreement_id": fresh_id, "is_offer": False})
    proof = original_proof(factory, current, claimed, transport)
    with pytest.raises(PurchaseRefused, match="purchase_financial_object_retired"):
        financial.bind_financial(factory, current, claimed, 456, proof=proof)
    transport.agreements[0]["close_date"] = None
    await read_original()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        financial.bind_financial(factory, current, claimed, fresh_id, proof=proof)
    (reopened,) = cases_for(factory, original)
    close_late_case(factory, config, closure_request(factory, original, reopened), PRINCIPAL)
    assert financial.bind_financial(factory, current, claimed, fresh_id, proof=proof)


async def test_superseded_inventory_claim_cannot_open_late_case(
    postgres_session_factory: sessionmaker[Session], background_scenario: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()
    transport.subscriptions[0]["state"] = 2
    with factory() as db:
        subscription_id = db.scalar(select(ExternalSubscription.subscription_id))
    claim = claim_inventory(Scenario(factory, config, transport, sources, subscription_id))
    client = sources.require_lbx()
    get_subscription = client.get_subscription

    async def supersede_after_get(**kwargs: object) -> object:
        point = await get_subscription(**kwargs)
        with factory() as db:
            db.get(BillingWorkItem, claim.id).enqueue_generation += 1
            db.commit()
        return point

    monkeypatch.setattr(client, "get_subscription", supersede_after_get)
    result = await inventory(sources, factory, original, claim=claim)
    assert not result.complete
    assert cases_for(factory, original) == []


def resolve_terminal_fixture(
    factory: sessionmaker[Session], config: Settings, purchase: Purchase, transport: PurchaseTransport
) -> None:
    agreement, subscription = purchase.operations
    point_transport = copy(transport)
    point_transport.agreements = [row for row in transport.agreements if str(row["agreement_id"]) == agreement.bound_id]
    point_transport.subscriptions = [
        row for row in transport.subscriptions if str(row["subscription_id"]) == subscription.bound_id
    ]
    resolve_purchase(
        factory, config, request_for(factory, purchase, point_transport, agreement=True, sub=True), PRINCIPAL
    )
    point_transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()
    point_transport.subscriptions[0]["state"] = 3


def serve_replacement_tariff(transport: PurchaseTransport, monkeypatch: pytest.MonkeyPatch) -> None:
    # The independent held purchase still uses its original tariff 701.
    moved_offer = deepcopy(transport.offer)
    moved_offer.tariff_id = 702
    moved_offer.bodies = {
        name: body.replace(b'"tariff_id":701', b'"tariff_id":702') for name, body in moved_offer.bodies.items()
    }
    respond = transport.offer.respond

    def both_tariffs(request: httpx.Request) -> httpx.Response:
        return moved_offer.respond(request) if "/tariffs/702" in request.url.path else respond(request)

    monkeypatch.setattr(transport.offer, "respond", both_tariffs)


@pytest.mark.parametrize("background", [False, True], ids=["explicit-recovery", "automatic-recovery"])
@pytest.mark.parametrize("kind", [Kind.SUBSCRIPTION, Kind.AGREEMENT])
@pytest.mark.parametrize("alternate_id", [False, True], ids=["retired-id", "new-id-with-original-number"])
async def test_held_receipt_recovery_preserves_late_object_after_list_omission(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    background: bool,
    kind: Kind,
    alternate_id: bool,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)

    # The independent held purchase keeps tariff 701. The replacement uses the
    # newly published tariff 702 for the original product.
    sibling = historical_link(
        factory,
        original,
        transport,
        "brief_decoder",
        1,
        uncertain_agreement=kind == Kind.AGREEMENT,
        uncertain_subscription=kind == Kind.SUBSCRIPTION,
    )
    recovery = next(op for op in sibling.operations if op.kind == kind)
    agreement = transport.agreements[0]
    sibling_agreement = transport.agreements[-1]
    if alternate_id:
        agreement = {**agreement, "agreement_id": 1456}
        transport.agreements.append(agreement)
    if kind == Kind.AGREEMENT:
        agreement["close_date"] = None
        provider_id = agreement["agreement_id"]
        omitted = transport.subscriptions[0]["subscription_id"]
    else:
        observed = transport.subscriptions[-1]
        observed.update(agreement_id=agreement["agreement_id"], state=-2)
        sibling_agreement["close_date"] = None
        provider_id = omitted = observed["subscription_id"]
    assert financial.record_receipt(factory, sibling, replace(recovery, may_send=True), provider_id)
    discover = sources.require_lbx().discover_subscriptions

    async def omit_disputed(**kwargs: object) -> tuple[Subscription, ...]:
        return tuple(row for row in await discover(**kwargs) if row.subscription_id != omitted)

    monkeypatch.setattr(sources.require_lbx(), "discover_subscriptions", omit_disputed)
    if background:
        worker = BillingWorker(config, factory, sources.require_lbx())
        try:
            assert await worker.tick(WorkLane.URGENT)
        finally:
            await worker.aclose()
        recovered = service.read_purchase(factory, sibling.user_id, sibling.id)
    else:
        recovered = await recover_financial(
            sources, config, factory=factory, user_id=sibling.user_id, purchase_id=sibling.id
        )
    assert recovered.state == Intent.MANUAL_REVIEW
    assert next(op for op in recovered.operations if op.id == recovery.id).bound_id is None

    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="replacement-after-held-recovery")
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    (case,) = cases_for(factory, original)
    assert case.evidence.scope.purchase_id == original.id
    assert case.evidence.point.kind == kind and case.evidence.point.provider_object_id == str(provider_id)


@pytest.mark.parametrize("conflict", [False, True], ids=["same-fence-unknown", "rotated-fence"])
async def test_late_receipt_point_requires_current_operation_identity(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    conflict: bool,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1, uncertain_subscription=True)
    recovery = sibling.operations[1]
    assert recovery.state == State.POSSIBLE_SEND
    observed = transport.subscriptions[-1]
    provider_id = observed["subscription_id"]
    assert financial.record_receipt(factory, sibling, replace(recovery, may_send=True), provider_id)
    observed.update(agreement_id=456, state=-2)
    transport.agreements[-1]["close_date"] = None
    client = sources.require_lbx()
    get_subscription = client.get_subscription
    first_point = anyio.Event()
    second_finished = anyio.Event()

    async def coordinate_point(**kwargs: object) -> Subscription:
        assert kwargs["subscription_id"] == provider_id
        if first_point.is_set():
            raise LbxScopeMismatch() if conflict else LbxUnavailable()
        point = await get_subscription(**kwargs)
        first_point.set()
        await second_finished.wait()
        return point

    monkeypatch.setattr(client, "get_subscription", coordinate_point)

    async def recover() -> Purchase:
        return await recover_financial(
            sources, config, factory=factory, user_id=sibling.user_id, purchase_id=sibling.id
        )

    async def first_recovery() -> None:
        if conflict:
            with pytest.raises(PurchaseRefused, match="purchase_late_case_stale"):
                await recover()
        else:
            result = await recover()
            assert result.state == Intent.MANUAL_REVIEW and result.operations[1].bound_id is None

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(first_recovery)
            await first_point.wait()
            current = (await recover()).operations[1]
            assert current.candidate_id == str(provider_id)
            assert current.state == (State.MANUAL_REVIEW if conflict else State.UNKNOWN)
            assert (current.fence != recovery.fence) == conflict
            second_finished.set()

    cases = cases_for(factory, original)
    if conflict:
        assert cases == []
    else:
        (case,) = cases
        assert (case.evidence.point.kind, case.evidence.point.provider_object_id) == (
            Kind.SUBSCRIPTION,
            str(provider_id),
        )


@pytest.mark.parametrize("matching_receipt", [True, False], ids=["matching-id", "different-id"])
async def test_late_subscription_point_survives_matching_receipt_during_read(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    matching_receipt: bool,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1, uncertain_subscription=True)
    recovery = sibling.operations[1]
    assert recovery.state == State.POSSIBLE_SEND and recovery.candidate_id is None
    observed = transport.subscriptions[-1]
    provider_id, agreement_id = observed["subscription_id"], observed["agreement_id"]
    transport.agreements[-1]["close_date"] = None
    client = sources.require_lbx()
    get_subscription = client.get_subscription
    first_point, receipt_saved = anyio.Event(), anyio.Event()
    outcomes: list[str] = []

    async def coordinated_read(**kwargs: object) -> Subscription:
        assert kwargs["subscription_id"] == provider_id and observed["agreement_id"] == agreement_id
        # The LIST selected this subscription on the held agreement. The exact
        # GET can report its new relationship to the retired one.
        observed.update(agreement_id=int(original.operations[0].bound_id), state=-2)
        point = await get_subscription(**kwargs)
        assert point.subscription_id == provider_id and point.agreement_id != agreement_id
        first_point.set()
        await receipt_saved.wait()
        return point

    async def recover() -> None:
        try:
            result = await recover_financial(
                sources, config, factory=factory, user_id=sibling.user_id, purchase_id=sibling.id
            )
            outcomes.append(result.state.value)
        except PurchaseRefused as error:
            outcomes.append(error.code)

    with monkeypatch.context() as race:
        race.setattr(client, "get_subscription", coordinated_read)
        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(recover)
                await first_point.wait()
                receipt_id = provider_id if matching_receipt else provider_id + 500
                assert financial.record_receipt(factory, sibling, replace(recovery, may_send=True), receipt_id)
                current = service.read_purchase(factory, sibling.user_id, sibling.id).operations[1]
                assert (current.candidate_id, current.fence, current.state) == (
                    str(receipt_id),
                    recovery.fence,
                    State.POSSIBLE_SEND,
                )
                receipt_saved.set()

    cases = cases_for(factory, original)
    if not matching_receipt:
        assert outcomes == ["purchase_late_case_stale"] and cases == []
        return

    discover = client.discover_subscriptions

    async def omit_disputed(**kwargs: object) -> tuple[Subscription, ...]:
        return tuple(row for row in await discover(**kwargs) if row.subscription_id != provider_id)

    monkeypatch.setattr(client, "discover_subscriptions", omit_disputed)
    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="replacement-after-matching-receipt")
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert outcomes == [Intent.MANUAL_REVIEW.value]
    (case,) = cases
    assert (case.evidence.point.kind, case.evidence.point.provider_object_id) == (Kind.SUBSCRIPTION, str(provider_id))


@pytest.mark.parametrize("retry_agreement_read", [False, True], ids=["first-read", "inventory-fallback"])
async def test_inventory_retains_open_agreement_despite_a_different_terminal_subscription_owner(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    retry_agreement_read: bool,
) -> None:
    transport, sources, first = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    first = synthetic_prepare(factory, transport, first, uncertain=False)
    resolve_terminal_fixture(factory, config, first, transport)
    first_subscription = transport.subscriptions[0]

    second = await accept(sources, factory, key="second-resolved-owner")
    second = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=second.id)
    assert second.state == Intent.LINKED
    resolve_terminal_fixture(factory, config, second, transport)
    second_agreement, second_subscription = transport.agreements[-1], transport.subscriptions[-1]
    second_agreement["close_date"] = None
    first_subscription["agreement_id"] = second_agreement["agreement_id"]
    omitted = {second_subscription["subscription_id"]}
    discover = sources.require_lbx().discover_subscriptions

    async def list_visible(**kwargs: object) -> tuple[Subscription, ...]:
        return tuple(row for row in await discover(**kwargs) if row.subscription_id not in omitted)

    monkeypatch.setattr(sources.require_lbx(), "discover_subscriptions", list_visible)
    replacement = await accept(sources, factory, key="replacement-after-two-resolved-owners")
    if retry_agreement_read:
        client = sources.require_lbx()
        get_agreement = client.get_agreement
        fail_first = True

        async def agreement_with_temporary_failure(**kwargs: object) -> Agreement:
            nonlocal fail_first
            if fail_first and kwargs["agreement_id"] == second_agreement["agreement_id"]:
                fail_first = False
                raise LbxUnavailable()
            return await get_agreement(**kwargs)

        monkeypatch.setattr(client, "get_agreement", agreement_with_temporary_failure)
    await inventory(sources, factory, replacement)
    (case,) = cases_for(factory, second)
    assert case.evidence.scope.purchase_id == second.id
    assert case.evidence.point.kind == Kind.AGREEMENT
    assert case.evidence.point.provider_object_id == str(second_agreement["agreement_id"])

    omitted.add(first_subscription["subscription_id"])
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


async def test_inventory_retains_open_agreement_when_subscription_point_time_is_stale(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    agreement = transport.agreements[0]
    agreement["close_date"] = None
    transport.subscriptions[0]["state"] = -2
    replacement = await accept(sources, factory, key="replacement-after-clock-step")

    def start_before_clock_step(
        factory: sessionmaker[Session],
        account: str,
        kind: Kind,
        provider_id: str,
        customer_id: UUID,
        *,
        order_recheck: bool = False,
    ) -> LateRead:
        read = start_late_read(factory, account, kind, provider_id, customer_id, order_recheck=order_recheck)
        if kind == Kind.SUBSCRIPTION:
            # Only the subscription starts before the backward step. The agreement uses the corrected clock.
            return replace(read, started_at=read.started_at + timedelta(minutes=1))
        return read

    with monkeypatch.context() as patch:
        patch.setattr(purchase_inventory_history, "start_late_read", start_before_clock_step)
        result = await inventory(sources, factory, replacement)

    assert not result.complete
    (case,) = cases_for(factory, original)
    assert case.evidence.point.kind == Kind.AGREEMENT
    assert case.evidence.point.provider_object_id == str(agreement["agreement_id"])

    transport.hide.add("/subscriptions")
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


async def test_scoped_late_point_outage_allows_resolving_two_never_sent_operations(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key="replacement-during-scoped-point-outage")
    provider_id = transport.subscriptions[0]["subscription_id"]
    client = sources.require_lbx()
    get_subscription = client.get_subscription

    async def unavailable(**kwargs: object) -> Subscription:
        if kwargs["subscription_id"] == provider_id:
            raise LbxUnavailable()
        return await get_subscription(**kwargs)

    monkeypatch.setattr(client, "get_subscription", unavailable)
    scan = await inventory(sources, factory, replacement)
    assert scan.complete and scan.late_incomplete_products == {replacement.accepted.selection.product_id}
    transport.requests.clear()
    with pytest.raises(PurchaseInventoryIncomplete):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    saved = service.read_purchase(factory, replacement.user_id, replacement.id)
    assert saved.state == Intent.AWAITING_EXTERNAL_RESULT and saved.held
    assert all(op.state == State.PENDING and op.bound_id is None for op in saved.operations)
    assert cases_for(factory, original) == []
    request = request_for(factory, saved, transport, agreement=False, sub=False)
    result = resolve_purchase(factory, config, request, PRINCIPAL)
    assert result.state == Intent.RESOLVED_NO_EXTERNAL_EFFECT
    assert not service.read_purchase(factory, saved.user_id, saved.id).held


async def test_closure_checks_newer_financial_point_on_unbound_replacement(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key="late-unbound-replacement")
    transport.fail_create = "/subscriptions"
    replacement = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    transport.fail_create = None
    observed = transport.subscriptions[-1]
    provider_id = str(observed["subscription_id"])
    own_agreement = observed["agreement_id"]
    assert replacement.operations[1].bound_id is None and own_agreement != 456

    observed["agreement_id"] = 456
    await inventory(sources, factory, replacement)
    (case,) = cases_for(factory, original)
    assert case.evidence.point.provider_object_id == provider_id
    request = closure_request(factory, original, case)

    observed["agreement_id"] = own_agreement
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await recover_financial(
            sources, config, factory=factory, user_id=replacement.user_id, purchase_id=replacement.id
        )
    operation = service.read_purchase(factory, replacement.user_id, replacement.id).operations[1]
    assert operation.bound_id is None and operation.point_history is not None
    assert operation.point_history.latest.provider_object_id == provider_id
    assert operation.point_history.latest.point_read_at > request.evidence.point.confirmation.confirmed_at

    with pytest.raises(PurchaseRefused, match="purchase_late_case_evidence_stale"):
        close_late_case(factory, config, request, PRINCIPAL)
    assert cases_for(factory, original) == [case]


async def test_later_list_point_applies_canonical_conflict_in_same_scan(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings(paid_access_clock_skew_seconds=10)
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    other = historical_link(factory, original, transport, "brief_decoder", 1)
    resolve_terminal_fixture(factory, config, original, transport)
    observed = transport.subscriptions[-1]
    assert observed["agreement_id"] == 457
    observed.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    with factory() as db:
        subscription_id = db.scalar(
            select(ExternalSubscription.subscription_id).where(ExternalSubscription.purchase_intent_id == other.id)
        )
    scenario = Scenario(factory, config, transport, sources, subscription_id)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}

    client = sources.require_lbx()
    discover = client.discover_subscriptions

    async def move_before_list(**kwargs: object) -> tuple:
        observed["agreement_id"] = 456
        return await discover(**kwargs)

    monkeypatch.setattr(client, "discover_subscriptions", move_before_list)
    await run_inventory(scenario)

    (case,) = cases_for(factory, original)
    assert case.evidence.scope.purchase_id == original.id
    assert case.evidence.point.provider_object_id == str(observed["subscription_id"])
    with factory() as db:
        retained = db.get(ExternalSubscription, subscription_id)
        assert (retained.external_agreement_id, retained.external_subscription_id) == (
            "457",
            str(observed["subscription_id"]),
        )
    assert "brief_decoder" not in {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert service.read_purchase(factory, other.user_id, other.id).state == Intent.MANUAL_REVIEW


async def test_terminal_history_at_capacity_preserves_unrelated_primary_admission(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings(paid_access_clock_skew_seconds=10)
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    for index in range(1, 20):
        purchase = await accept(sources, factory, key=f"late-terminal-history-{index}")
        purchase = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert purchase.held and purchase.operations[1].bound_id is not None
        resolve_terminal_fixture(factory, config, purchase, transport)

    # The fixture copies the first provider row to construct a separate purchase.
    first_agreement, first_subscription = transport.agreements[0], transport.subscriptions[0]
    closed_at, ended_state = first_agreement["close_date"], first_subscription["state"]
    first_agreement["close_date"], first_subscription["state"] = None, -2
    other = historical_link(factory, original, transport, "brief_decoder", 20)
    first_agreement["close_date"], first_subscription["state"] = closed_at, ended_state
    transport.subscriptions[-1].update(
        state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
    )
    assert len(transport.subscriptions) == 21
    with factory() as db:
        subscription_id = db.scalar(
            select(ExternalSubscription.subscription_id).where(ExternalSubscription.purchase_intent_id == other.id)
        )
    await run_inventory(Scenario(factory, config, transport, sources, subscription_id))
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    result = await inventory(sources, factory, other)
    assert result.late_incomplete_products == {original.accepted.selection.product_id}
    result.require_clear(other)
    assert cases_for(factory, original) == []


async def test_read_before_second_closure_cannot_reopen_after_clock_correction(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    transport.agreements[0]["close_date"] = None

    async def recover() -> None:
        await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)

    await recover()
    (first,) = cases_for(factory, original)
    check_drain = late_case_closure.check_maintenance_drain
    with monkeypatch.context() as patch:
        patch.setattr(
            late_case_closure,
            "check_maintenance_drain",
            lambda db, target: check_drain(db, target) + timedelta(minutes=10),
        )
        closed_first = close_late_case(factory, config, closure_request(factory, original, first), PRINCIPAL)

    await recover()
    (second,) = cases_for(factory, original)
    assert second.case_id != first.case_id
    request = closure_request(factory, original, second)
    client = sources.require_lbx()
    get_agreement = client.get_agreement
    entered, finish = anyio.Event(), anyio.Event()

    async def pause_get(**kwargs: object) -> object:
        entered.set()
        await finish.wait()
        return await get_agreement(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_agreement", pause_get)
        async with anyio.create_task_group() as group:
            group.start_soon(recover)
            with anyio.fail_after(5):
                await entered.wait()
            closed_second = close_late_case(factory, config, request, PRINCIPAL)
            assert closed_second.closed_at < closed_first.closed_at
            assert cases_for(factory, original) == []
            finish.set()

    assert cases_for(factory, original) == []
    await recover()
    (third,) = cases_for(factory, original)
    assert third.case_id not in {first.case_id, second.case_id}
    assert close_late_case(factory, config, request, PRINCIPAL) == closed_second


def terminal_with_active_sibling(
    background_scenario: tuple, factory: sessionmaker[Session], *, third_product: bool = False
) -> tuple[Purchase, Purchase, Scenario]:
    transport, sources, original = background_scenario
    config = step1_settings(paid_access_clock_skew_seconds=10)
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1)
    if third_product:
        historical_link(factory, sibling, transport, "acceptance_builder", 2)
    resolve_terminal_fixture(factory, config, original, transport)
    transport.subscriptions[1].update(
        state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
    )
    with factory() as db:
        subscription_id = db.scalar(
            select(ExternalSubscription.subscription_id).where(ExternalSubscription.purchase_intent_id == sibling.id)
        )
    return original, sibling, Scenario(factory, config, transport, sources, subscription_id)


@pytest.mark.parametrize("source_error", [LbxScopeForbidden, LbxAuthenticationFailed], ids=["403", "401"])
async def test_canonical_agreement_conflict_revokes_access_when_late_lookup_is_denied(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    source_error: type[LbxError],
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    product_id = sibling.accepted.selection.product_id
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {product_id}
    agreement, subscription = sibling.operations
    retired_agreement_id = original.operations[0].bound_id
    assert retired_agreement_id is not None
    retired_agreement = int(retired_agreement_id)
    scenario.transport.subscriptions[1]["agreement_id"] = retired_agreement
    client = scenario.sources.require_lbx()
    get_agreement = client.get_agreement
    denied = []

    async def deny_retired_agreement(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
        if agreement_id == retired_agreement:
            denied.append(agreement_id)
            raise source_error()
        return await get_agreement(agreement_id=agreement_id, budget=budget)

    monkeypatch.setattr(client, "get_agreement", deny_retired_agreement)
    result = await reconciliation.reconcile_subscription(
        client, scenario.sources.billing, scenario.config, factory=factory, subscription_id=scenario.subscription_id
    )

    assert denied == [retired_agreement]
    assert result.proof.identity == IdentityProof.CONFLICT
    assert "subscription_identity_conflict" in result.proof.reasons
    assert result.purchase.state == Intent.MANUAL_REVIEW
    assert tuple(op.bound_id for op in result.purchase.operations) == (agreement.bound_id, subscription.bound_id)
    assert effective(factory)[1]["grants"] == []
    assert cases_for(factory, original) == []


async def test_canonical_agreement_conflict_revokes_access_when_historical_point_id_differs(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    agreement, subscription = sibling.operations
    assert original.operations[0].bound_id is not None and subscription.bound_id is not None
    retired_agreement_id = int(original.operations[0].bound_id)
    bound_subscription_id = int(subscription.bound_id)
    client = scenario.sources.require_lbx()
    get_subscription = client.get_subscription

    async def read_conflicting_point(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        assert subscription_id == bound_subscription_id
        return point.model_copy(
            update={"subscription_id": subscription_id + 1000, "agreement_id": retired_agreement_id}
        )

    monkeypatch.setattr(client, "get_subscription", read_conflicting_point)
    result = await reconciliation.reconcile_subscription(
        client, scenario.sources.billing, scenario.config, factory=factory, subscription_id=scenario.subscription_id
    )

    assert result.proof.identity == IdentityProof.CONFLICT
    assert "subscription_identity_conflict" in result.proof.reasons
    assert result.purchase.state == Intent.MANUAL_REVIEW
    assert tuple(op.bound_id for op in result.purchase.operations) == (agreement.bound_id, subscription.bound_id)
    assert effective(factory)[1]["grants"] == []
    assert cases_for(factory, original) == []


@pytest.mark.parametrize("historical_result", ["original-number", "unrelated-number", "cleanup-pending"])
async def test_canonical_conflict_checks_the_number_of_a_new_historical_agreement(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    historical_result: str,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    transport = scenario.transport
    agreement_id = 1456
    observed_agreement = {**transport.agreements[0], "agreement_id": agreement_id, "close_date": None}
    if historical_result == "unrelated-number":
        observed_agreement["agreement_number"] = "unrelated"
    transport.agreements.append(observed_agreement)
    subscription_id = transport.subscriptions[1]["subscription_id"]
    transport.subscriptions[1]["agreement_id"] = agreement_id
    transport.hide.add("/subscriptions")
    transport.requests.clear()

    client = scenario.sources.require_lbx()
    release_cleanup = anyio.Event()
    if historical_result == "cleanup-pending":
        get_agreement = client.get_agreement

        async def stall_cleanup(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
            point = await get_agreement(agreement_id=agreement_id, budget=budget)
            if agreement_id == observed_agreement["agreement_id"]:

                async def finish() -> Agreement:
                    with budget.protect_source_cleanup():
                        await release_cleanup.wait()
                    return point

                return await budget.run(finish)
            return point

        monkeypatch.setattr(client, "get_agreement", stall_cleanup)
    try:
        result = await reconciliation.reconcile_subscription(
            client, scenario.sources.billing, scenario.config, factory=factory, subscription_id=scenario.subscription_id
        )
    finally:
        release_cleanup.set()

    assert result.proof.identity == IdentityProof.CONFLICT
    assert result.purchase.state == Intent.MANUAL_REVIEW
    assert tuple(op.bound_id for op in result.purchase.operations) == tuple(op.bound_id for op in sibling.operations)
    assert effective(factory)[1]["grants"] == []
    cases = cases_for(factory, original)
    if historical_result == "original-number":
        assert {(case.evidence.point.kind, case.evidence.point.provider_object_id) for case in cases} == {
            (Kind.AGREEMENT, str(agreement_id)),
            (Kind.SUBSCRIPTION, str(subscription_id)),
        }
        assert {case.evidence.agreement_id for case in cases} == {str(agreement_id)}
    else:
        assert cases == []
    if historical_result == "cleanup-pending":
        assert "tariff:preflight_saturated" in result.proof.reasons
    assert sum(request.url.path.endswith(f"/agreements/{agreement_id}") for request in transport.requests) == 1
    assert all(not request.url.path.endswith("/subscriptions") for request in transport.requests)


async def test_list_hint_of_held_agreement_does_not_hide_late_bound_point(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory, third_product=True)
    await run_inventory(scenario)
    assert any(grant["product_id"] == "brief_decoder" for grant in effective(factory)[1]["grants"])

    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    point = scenario.transport.subscriptions[1]
    lists, reads = [], []

    async def list_held_agreement(**kwargs: object) -> tuple[Subscription, ...]:
        point["agreement_id"] = 458
        try:
            rows = await discover(**kwargs)
            lists.append(next(row.agreement_id for row in rows if row.subscription_id == 568))
            return rows
        finally:
            point["agreement_id"] = 456

    async def read_agreement(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        value = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == 568:
            reads.append(value.agreement_id)
        return value

    monkeypatch.setattr(client, "discover_subscriptions", list_held_agreement)
    monkeypatch.setattr(client, "get_subscription", read_agreement)
    await run_inventory(scenario)
    assert lists == [458, 458] and reads == [457, 456]

    (case,) = cases_for(factory, original)
    assert case.evidence.point.provider_object_id == "568" and case.evidence.agreement_id == "456"
    saved = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert saved.state == Intent.MANUAL_REVIEW
    assert [operation.bound_id for operation in saved.operations] == ["457", "568"]
    assert all(grant["product_id"] != "brief_decoder" for grant in effective(factory)[1]["grants"])


@pytest.mark.parametrize("repeat_agreement", [None, 999], ids=["omitted", "new-unproven-agreement"])
async def test_repeat_list_scopes_only_the_exact_historical_relationship(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    repeat_agreement: int | None,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport = scenario.transport
    late = {**transport.subscriptions[0], "subscription_id": 990, "state": 2}
    assert late["tariff_id"] == transport.subscriptions[1]["tariff_id"]
    transport.subscriptions.append(late)

    client = scenario.sources.require_lbx()
    discover = client.discover_subscriptions
    lists = []

    async def change_on_repeat(**kwargs: object) -> tuple[Subscription, ...]:
        if len(lists) == 1:
            if repeat_agreement is None:
                transport.subscriptions.remove(late)
            else:
                late["agreement_id"] = repeat_agreement
        rows = await discover(**kwargs)
        lists.append({row.agreement_id for row in rows if row.subscription_id == 990})
        return rows

    monkeypatch.setattr(client, "discover_subscriptions", change_on_repeat)
    await run_inventory(scenario)
    assert lists == [{456}, set() if repeat_agreement is None else {repeat_agreement}]
    (case,) = cases_for(factory, original)
    assert case.evidence.point.provider_object_id == "990"
    assert cases_for(factory, sibling) == []
    grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert grants == ({"brief_decoder"} if repeat_agreement is None else set())


@pytest.mark.parametrize("listed_agreement", [456, 902], ids=["retired", "unknown"])
async def test_current_bound_point_restores_primary_admission_after_stale_list_hint(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    listed_agreement: int,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    lists, reads = [], []

    async def list_stale_agreement(**kwargs: object) -> tuple[Subscription, ...]:
        rows = tuple(
            row.model_copy(update={"agreement_id": listed_agreement}) if row.subscription_id == 568 else row
            for row in await discover(**kwargs)
        )
        lists.append(next(row.agreement_id for row in rows if row.subscription_id == 568))
        return rows

    async def read_current_agreement(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        value = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == 568:
            reads.append(value.agreement_id)
        return value

    monkeypatch.setattr(client, "discover_subscriptions", list_stale_agreement)
    monkeypatch.setattr(client, "get_subscription", read_current_agreement)
    await run_inventory(scenario)
    assert lists == [listed_agreement, listed_agreement] and reads == [457, 457]
    assert cases_for(factory, original) == cases_for(factory, sibling) == []
    assert service.read_purchase(factory, sibling.user_id, sibling.id).state == Intent.LINKED
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}


async def test_stale_historical_list_hint_cannot_hide_a_live_competitor(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory, third_product=True)
    competitor, target = scenario.transport.subscriptions[1:]
    assert (competitor["subscription_id"], target["subscription_id"], target["agreement_id"]) == (568, 569, 458)
    target.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")

    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    lists, reads = [], []

    async def stale_listing(**kwargs: object) -> tuple[Subscription, ...]:
        competitor["agreement_id"] = 456
        try:
            rows = await discover(**kwargs)
            lists.append(next(row.agreement_id for row in rows if row.subscription_id == 568))
            return rows
        finally:
            competitor["agreement_id"] = 458

    async def read_competitor(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        value = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == 568:
            reads.append(value.agreement_id)
        return value

    monkeypatch.setattr(client, "discover_subscriptions", stale_listing)
    monkeypatch.setattr(client, "get_subscription", read_competitor)
    await run_inventory(scenario)
    assert lists == [456, 456] and reads == [457, 458]
    assert cases_for(factory, original) == []
    assert service.read_purchase(factory, sibling.user_id, sibling.id).state == Intent.MANUAL_REVIEW
    assert effective(factory)[1]["grants"] == []
    with factory() as db:
        discovery = db.scalar(
            select(BillingStateObservation).where(
                BillingStateObservation.product_id == "acceptance_builder",
                BillingStateObservation.evidence_schema_version == DISCOVERY_SCHEMA,
            )
        )
        assert discovery.observation_kind == BillingStateObservationKind.TARGET_PRODUCT_DISCOVERY
        assert discovery.completeness_classification == "incomplete"
        assert {
            (candidate["identity"], candidate["agreement_id"])
            for candidate in discovery.evidence_document["candidates"]
        } == {("568", "458"), ("569", "458")}


@pytest.mark.parametrize(
    ("provider_id", "listed_agreement"), [(567, 902), (999, 456)], ids=["retired-id", "retired-agreement"]
)
async def test_unproven_historical_relationship_counts_against_ordinary_inventory_limit(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    provider_id: int,
    listed_agreement: int,
) -> None:
    factory = postgres_session_factory
    original, _, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport = scenario.transport
    old_agreement, old_subscription = transport.agreements[0], transport.subscriptions[0]
    transport.agreements.extend(
        [
            {**old_agreement, "agreement_id": 901, "agreement_number": "other-closed-agreement"},
            {**old_agreement, "agreement_id": 902, "agreement_number": "other-open-agreement", "close_date": None},
        ]
    )
    transport.subscriptions[0] = {
        **old_subscription,
        "subscription_id": provider_id,
        "agreement_id": 902,
        "state": 2,
        "outer_id": None,
    }
    transport.subscriptions.extend(
        {**old_subscription, "subscription_id": 600 + index, "agreement_id": 901, "outer_id": None}
        for index in range(19)
    )
    assert len(transport.subscriptions) == 21
    assert all(row["tariff_id"] == 701 for row in transport.subscriptions)

    client = scenario.sources.require_lbx()
    discover = client.discover_subscriptions
    lists: list[list[tuple[int, int]]] = []

    async def observe_list(**kwargs: object) -> tuple[Subscription, ...]:
        rows = tuple(
            row.model_copy(update={"agreement_id": listed_agreement}) if row.subscription_id == provider_id else row
            for row in await discover(**kwargs)
        )
        lists.append([(row.subscription_id, row.agreement_id) for row in rows])
        return rows

    monkeypatch.setattr(client, "discover_subscriptions", observe_list)
    await run_inventory(scenario)
    assert len(lists[0]) == 21 and (provider_id, listed_agreement) in lists[0]
    assert cases_for(factory, original) == []
    assert effective(factory)[1]["grants"] == []


@pytest.mark.parametrize("ended", [False, True], ids=["current-point", "ended-on-repeat"])
async def test_operator_selection_uses_latest_proof_under_its_lease(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    ended: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    client = scenario.sources.require_lbx()
    receipt = await reconciliation.reconcile_subscription(
        client, scenario.sources.billing, scenario.config, factory=factory, subscription_id=scenario.subscription_id
    )
    assert receipt.proof.complete
    with factory() as db:
        primary_review(db, db.get(ExternalSubscription, scenario.subscription_id))
        db.commit()
    request = resolution_request(
        sibling, inspect_evidence(factory, scenario.config, sibling.user_id, sibling.id)
    ).model_copy(update={"resolution": "select-primary"})
    assert effective(factory)[1]["grants"] == []

    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    lists, reads = [], []

    async def stale_listing(**kwargs: object) -> tuple[Subscription, ...]:
        rows = tuple(
            row.model_copy(update={"agreement_id": 456}) if row.subscription_id == 568 else row
            for row in await discover(**kwargs)
        )
        lists.append(next(row.agreement_id for row in rows if row.subscription_id == 568))
        if ended:
            scenario.transport.subscriptions[1]["state"] = 3
        return rows

    async def read_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        value = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == 568:
            reads.append((value.agreement_id, value.state))
        return value

    monkeypatch.setattr(client, "discover_subscriptions", stale_listing)
    monkeypatch.setattr(client, "get_subscription", read_subscription)
    if ended:
        with pytest.raises(BillingRefused, match="billing_review_primary_unavailable"):
            await resolve_review(
                scenario.sources, scenario.config, factory=factory, request=request, principal=PRINCIPAL
            )
    else:
        result = await resolve_review(
            scenario.sources, scenario.config, factory=factory, request=request, principal=PRINCIPAL
        )
        assert result["outcome"] == "resolved"
    with factory() as db:
        sub = db.get(ExternalSubscription, scenario.subscription_id)
        assert sub.reconciliation_fencing_token == request.expected_reconciliation_fence + 1
        assert db.get(ManualReviewCase, request.case_id).case_state == ("open" if ended else "resolved")
    assert lists == [456, 456] and reads == [(457, 2), (457, 3 if ended else 2)]
    assert cases_for(factory, original) == []
    grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert grants == (set() if ended else {"brief_decoder"})


async def stalled_historical_get(budget: PreflightBudget) -> Subscription:
    async def stall() -> Subscription:
        await anyio.sleep_forever()
        raise AssertionError("The deadline must cancel the stalled source read")

    budget.limit_deadline(monotonic() + 0.05, max_cleanup_seconds=0.01)
    return await budget.run(stall)


@pytest.mark.parametrize(
    ("retired_list_index", "missing_blocking"),
    [(0, False), (1, False), (0, True), (1, True)],
    ids=["ended-first-only", "ended-repeat-only", "unknown-first-only", "unknown-repeat-only"],
)
@pytest.mark.parametrize("historical_tariff", [701, 999], ids=["shared-tariff", "distinct-tariff"])
@pytest.mark.parametrize("matches_agreement", [True, False], ids=["exact-pair", "different-agreement"])
async def test_retired_subscription_is_scoped_in_either_customer_list(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    retired_list_index: int,
    missing_blocking: bool,
    historical_tariff: int,
    matches_agreement: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    retired = scenario.transport.subscriptions[0]
    retired["tariff_id"] = historical_tariff
    retired_id = retired["subscription_id"]
    listed_agreement = retired["agreement_id"] if matches_agreement else 999
    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    listed_agreements: list[int | None] = []
    timed_out_reads = 0

    async def list_subscriptions(**kwargs: object) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        include_retired = len(listed_agreements) % 2 == retired_list_index
        listed_agreements.append(listed_agreement if include_retired else None)
        return tuple(
            row.model_copy(
                update={
                    "agreement_id": listed_agreement,
                    "current_blocking": None if missing_blocking else row.current_blocking,
                }
            )
            if row.subscription_id == retired_id
            else row
            for row in rows
            if include_retired or row.subscription_id != retired_id
        )

    async def read_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal timed_out_reads
        if missing_blocking and subscription_id == retired_id:
            timed_out_reads += 1
            raise LbxTimeout()
        return await get_subscription(subscription_id=subscription_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", list_subscriptions)
    monkeypatch.setattr(client, "get_subscription", read_subscription)
    expected_lists = [listed_agreement, None] if retired_list_index == 0 else [None, listed_agreement]
    customer = service.customer_for_purchase(factory, scenario.config, sibling)
    async with scenario.sources.billing.operation(bound_scope=False) as budget:
        result = await collect_inventory(
            client,
            scenario.sources.billing,
            scenario.config,
            factory=factory,
            customer=customer,
            expected=sibling,
            budget=budget,
        )
    assert listed_agreements == expected_lists
    if matches_agreement:
        result.require_clear(sibling)
    else:
        with pytest.raises(PurchaseInventoryIncomplete):
            result.require_clear(sibling)

    assert effective(factory)[1]["grants"] == []
    await run_inventory(scenario)
    assert listed_agreements == expected_lists * 2
    if missing_blocking and matches_agreement:
        assert timed_out_reads > 0
    assert cases_for(factory, original) == []
    sibling_tariff = sibling.accepted.selection.tariff_id
    expected_grants = (
        {sibling.accepted.selection.product_id} if matches_agreement or historical_tariff != sibling_tariff else set()
    )
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == expected_grants


async def test_new_late_subscription_in_repeat_list_blocks_only_its_products_first_grant(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings(paid_access_clock_skew_seconds=10)
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1)
    resolve_purchase(factory, config, request_for(factory, original, transport, agreement=True, sub=True), PRINCIPAL)
    original_agreement, retired_subscription = transport.agreements[0], transport.subscriptions[0]
    original_agreement["close_date"] = "2026-10-28"
    retired_subscription["state"] = 3

    new_offer = deepcopy(transport.offer)
    new_offer.tariff_id = 702
    new_offer.bodies = {
        name: body.replace(b'"tariff_id":701', b'"tariff_id":702') for name, body in new_offer.bodies.items()
    }
    respond = transport.offer.respond

    def both_tariffs(request: httpx.Request) -> httpx.Response:
        return new_offer.respond(request) if "/tariffs/702" in request.url.path else respond(request)

    monkeypatch.setattr(transport.offer, "respond", both_tariffs)
    replacement = await accept(sources, factory, key="repeat-list-late-replacement")
    replacement = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert replacement.state == Intent.LINKED
    assert replacement.accepted.selection.tariff_id != original.accepted.selection.tariff_id
    assert sibling.accepted.selection.tariff_id == original.accepted.selection.tariff_id
    for subscription in transport.subscriptions[1:]:
        subscription.update(
            state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
        )
    with factory() as db:
        replacement_id = db.scalar(
            select(ExternalSubscription.subscription_id).where(
                ExternalSubscription.purchase_intent_id == replacement.id
            )
        )

    # The LBX 043 trace showed a new waiting subscription after the agreement reopened.
    late = {**retired_subscription, "subscription_id": 990, "state": -2, "current_blocking": 0}
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    late_in_list: list[bool] = []

    async def list_subscriptions(**kwargs: object) -> tuple[Subscription, ...]:
        if len(late_in_list) == 1:
            original_agreement["close_date"] = None
            transport.subscriptions.append(late)
        rows = await discover(**kwargs)
        late_in_list.append(any(row.subscription_id == 990 for row in rows))
        return tuple(row for row in rows if row.subscription_id != retired_subscription["subscription_id"])

    monkeypatch.setattr(client, "discover_subscriptions", list_subscriptions)
    transport.requests.clear()
    assert effective(factory)[1]["grants"] == []
    await run_inventory(Scenario(factory, config, transport, sources, replacement_id))

    assert late_in_list == [False, True]
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    assert sum(req.url.path.endswith("/subscriptions/990") for req in transport.requests) == 1
    (case,) = [case for case in cases_for(factory, original) if case.evidence.point.kind == Kind.SUBSCRIPTION]
    assert case.evidence.scope.purchase_id == original.id
    assert case.evidence.point.provider_object_id == "990"
    assert cases_for(factory, sibling) == []


@pytest.mark.parametrize("point_matches_tariff", [True, False], ids=["relevant-point", "unrelated-point"])
async def test_first_grant_checks_unproven_subscription_tariff_seen_only_by_exact_get(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    point_matches_tariff: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    subscriptions = scenario.transport.subscriptions
    sibling_tariff = sibling.accepted.selection.tariff_id
    point_tariff = sibling_tariff if point_matches_tariff else 998
    subscriptions[0] = {**subscriptions[0], "subscription_id": 990, "tariff_id": point_tariff, "state": 2}
    retired_agreement_id = subscriptions[0]["agreement_id"]
    client = scenario.sources.require_lbx()
    discover, get_subscription, get_agreement = (
        client.discover_subscriptions,
        client.get_subscription,
        client.get_agreement,
    )
    listed_tariffs, point_tariffs, timed_out_agreements = [], [], []

    async def list_subscriptions(**kwargs: object) -> tuple[Subscription, ...]:
        rows = tuple(
            row.model_copy(update={"tariff_id": 999}) if row.subscription_id == 990 else row
            for row in await discover(**kwargs)
        )
        listed_tariffs.append(next(row.tariff_id for row in rows if row.subscription_id == 990))
        return rows

    async def read_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == 990:
            assert point.agreement_id == retired_agreement_id
            point_tariffs.append(point.tariff_id)
        return point

    async def read_agreement(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
        if agreement_id == retired_agreement_id:
            timed_out_agreements.append(agreement_id)
            raise LbxTimeout()
        return await get_agreement(agreement_id=agreement_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", list_subscriptions)
    monkeypatch.setattr(client, "get_subscription", read_subscription)
    monkeypatch.setattr(client, "get_agreement", read_agreement)

    assert effective(factory)[1]["grants"] == []
    await run_inventory(scenario)

    assert listed_tariffs == [999, 999]
    assert point_tariffs == [point_tariff]
    assert timed_out_agreements == [retired_agreement_id]
    assert cases_for(factory, original) == []
    expected_grants = set() if point_matches_tariff else {sibling.accepted.selection.product_id}
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == expected_grants


@pytest.mark.parametrize("listed_state", [3, 2, -2], ids=["ended", "active", "awaiting-payment"])
@pytest.mark.parametrize("historical_tariff", [701, 999], ids=["shared-tariff", "distinct-tariff"])
async def test_slow_retired_subscription_does_not_block_another_products_first_grant(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    historical_tariff: int,
    listed_state: int,
) -> None:
    factory = postgres_session_factory
    original, _, scenario = terminal_with_active_sibling(background_scenario, factory)
    old_subscription = scenario.transport.subscriptions[0]
    old_subscription.update(tariff_id=historical_tariff, state=listed_state)
    client = scenario.sources.require_lbx()
    get_subscription = client.get_subscription
    historical_reads = 0

    async def read_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal historical_reads
        if subscription_id != old_subscription["subscription_id"]:
            return await get_subscription(subscription_id=subscription_id, budget=budget)
        historical_reads += 1
        return await stalled_historical_get(budget)

    monkeypatch.setattr(client, "get_subscription", read_subscription)
    scenario.transport.requests.clear()
    assert effective(factory)[1]["grants"] == []

    await run_inventory(scenario)

    assert historical_reads == 1
    assert sum(request.url.path.endswith("/subscriptions") for request in scenario.transport.requests) == 2
    assert cases_for(factory, original) == []
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}


@pytest.mark.parametrize("listed_state", [2, -2], ids=["active", "awaiting-payment"])
async def test_slow_retired_subscription_does_not_block_another_products_preparation(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    listed_state: int,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1)
    resolve_terminal_fixture(factory, config, original, transport)
    resolve_terminal_fixture(factory, config, sibling, transport)
    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="preparation-with-slow-retired-subscription")
    retired = transport.subscriptions[1]
    retired["state"] = listed_state
    client = sources.require_lbx()
    get_subscription = client.get_subscription
    historical_reads = 0

    async def read_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal historical_reads
        if subscription_id != retired["subscription_id"]:
            return await get_subscription(subscription_id=subscription_id, budget=budget)
        historical_reads += 1
        return await stalled_historical_get(budget)

    monkeypatch.setattr(client, "get_subscription", read_subscription)
    transport.requests.clear()

    ready = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    assert historical_reads > 0
    assert ready.state == Intent.LINKED
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)
    assert cases_for(factory, sibling) == []


@pytest.mark.parametrize("failure_at", ["repeat-list", "ordinary-candidate"])
async def test_late_history_survives_incomplete_inventory_and_blocks_replacement_after_omission(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    failure_at: str,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key=f"late-after-{failure_at}")
    old_subscription = transport.subscriptions[0]
    old_id = old_subscription["subscription_id"]
    old_subscription["state"] = 2
    transport.agreements[0]["close_date"] = None
    if failure_at == "ordinary-candidate":
        sibling = historical_link(factory, replacement, transport, "brief_decoder", 1)
        assert sibling.accepted.selection.tariff_id == replacement.accepted.selection.tariff_id
        transport.agreements.append(
            {**transport.agreements[0], "agreement_id": 901, "agreement_number": "ordinary-candidate"}
        )
        transport.subscriptions.append({**old_subscription, "subscription_id": 990, "agreement_id": 901, "state": 1})

    client = sources.require_lbx()
    discover = client.discover_subscriptions
    list_reads = 0

    async def list_during_failure_and_retry(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal list_reads
        list_reads += 1
        if failure_at == "repeat-list" and list_reads == 2:
            raise LbxUnavailable()
        rows = await discover(**kwargs)
        if list_reads == 1:
            return tuple(row.model_copy(update={"state": 3}) if row.subscription_id == old_id else row for row in rows)
        return tuple(row for row in rows if row.subscription_id not in {old_id, 990})

    monkeypatch.setattr(client, "discover_subscriptions", list_during_failure_and_retry)
    result = await inventory(sources, factory, replacement)
    failed_scan_list_reads = 2 if failure_at == "repeat-list" else 1
    assert list_reads == failed_scan_list_reads and not result.complete
    assert any(
        case.evidence.point.kind == Kind.SUBSCRIPTION and case.evidence.point.provider_object_id == str(old_id)
        for case in cases_for(factory, original)
    )

    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert list_reads > failed_scan_list_reads
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


@pytest.mark.parametrize("background", [False, True], ids=["explicit", "worker"])
async def test_recovery_checks_reassigned_number_on_its_bound_agreement(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    background: bool,
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    sibling = historical_link(factory, original, transport, "brief_decoder", 1, uncertain_subscription=True)
    original_agreement, bound = transport.agreements
    bound.update(
        agreement_number=original_agreement["agreement_number"],
        create_date=original_agreement["create_date"],
        close_date=None,
    )
    original_agreement["agreement_number"] = "renumbered-closed-agreement"
    transport.hide.add("/subscriptions")
    transport.requests.clear()

    if background:
        worker = BillingWorker(config, factory, sources.require_lbx())
        try:
            assert await worker.tick(WorkLane.URGENT)
        finally:
            await worker.aclose()
        recovered = service.read_purchase(factory, sibling.user_id, sibling.id)
    else:
        recovered = await recover_financial(
            sources, config, factory=factory, user_id=sibling.user_id, purchase_id=sibling.id
        )

    assert recovered.state == Intent.MANUAL_REVIEW
    assert recovered.operations[0].bound_id == sibling.operations[0].bound_id
    (case,) = cases_for(factory, original)
    assert case.evidence.point.kind == Kind.AGREEMENT
    assert case.evidence.point.provider_object_id == sibling.operations[0].bound_id
    assert case.evidence.agreement_number_match_only
    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="replacement-after-bound-recovery-conflict")
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


@pytest.mark.parametrize("listing_shape", ["repeat-list", "first-list", "stale-list-tariff"])
async def test_number_match_keeps_a_live_competitor_on_the_current_tariff(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    listing_shape: str,
) -> None:
    factory, config = postgres_session_factory, step1_settings()
    transport, sources, first = background_scenario
    first = synthetic_prepare(factory, transport, first, uncertain=False)
    retired = historical_link(factory, first, transport, "brief_decoder", 1)
    resolve_terminal_fixture(factory, config, first, transport)
    resolve_terminal_fixture(factory, config, retired, transport)
    retired_agreement = transport.agreements[-1]
    transport.agreements.append({**retired_agreement, "agreement_id": 1456, "close_date": None})
    retired_agreement["agreement_number"] = "renumbered-closed-agreement"
    retired_ids = {row["subscription_id"] for row in transport.subscriptions}
    transport.subscriptions.append(
        {**transport.subscriptions[-1], "subscription_id": 1567, "agreement_id": 1456, "tariff_id": 702, "state": 2}
    )
    serve_replacement_tariff(transport, monkeypatch)
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    customer_lists: list[tuple[int, ...]] = []

    async def listing(**kwargs: object) -> tuple[Subscription, ...]:
        rows = tuple(row for row in await discover(**kwargs) if row.subscription_id not in retired_ids)
        if kwargs.get("agreement_id") is None:
            if listing_shape == "repeat-list" and not customer_lists:
                rows = tuple(row for row in rows if row.subscription_id != 1567)
            elif listing_shape == "stale-list-tariff":
                rows = tuple(
                    row.model_copy(update={"tariff_id": 701}) if row.subscription_id == 1567 else row for row in rows
                )
            customer_lists.append(tuple(row.subscription_id for row in rows))
        return rows

    monkeypatch.setattr(client, "discover_subscriptions", listing)
    target = await accept(sources, factory, key="replacement-with-live-competitor")
    assert target.accepted.selection.tariff_id == 702
    assert target.accepted.selection.product_id != retired.accepted.selection.product_id
    transport.requests.clear()
    with pytest.raises(PurchaseRefused):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=target.id)
    assert customer_lists[:2] == [() if listing_shape == "repeat-list" else (1567,), (1567,)]
    assert {case.evidence.point.provider_object_id for case in cases_for(factory, retired)} == {"1456", "1567"}
    # Once inventory has a retained review, the next scan must still see the ordinary competitor.
    with pytest.raises(PurchaseRefused):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=target.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


async def disproof_from_exact_gets(
    factory: sessionmaker[Session], sources: SourceResources, original: Purchase, case: LateCaseInspection
) -> dict[str, object]:
    def agreement_evidence(point: Agreement, at: datetime) -> dict[str, object]:
        return {
            "provider_object_id": str(point.agreement_id),
            "provider_customer_id": str(point.user_id),
            "seller_id": point.organization_id,
            "agreement_number": point.agreement_number,
            "is_offer": point.is_offer,
            "create_date": point.create_date,
            "point_read_at": at,
        }

    client = sources.require_lbx()
    drained = read_source_time(factory)
    subscription = None
    observed_id = int(case.evidence.agreement_id)
    async with sources.billing.operation(bound_scope=False) as budget:
        original_point = await client.get_agreement(agreement_id=int(original.operations[0].bound_id), budget=budget)
        original_at = read_source_time(factory)
        if case.evidence.point.kind == Kind.SUBSCRIPTION:
            point = await client.get_subscription(
                subscription_id=int(case.evidence.point.provider_object_id), budget=budget
            )
            observed_id = point.agreement_id
            subscription = {
                "provider_object_id": str(point.subscription_id),
                "agreement_id": str(observed_id),
                "point_read_at": read_source_time(factory),
            }
        observed_point = await client.get_agreement(agreement_id=observed_id, budget=budget)
        observed_at = read_source_time(factory)
    return {
        "schema_version": "any821-late-object-disproof-evidence:v1",
        "scope": case.evidence.scope,
        "case_id": case.case_id,
        "drained_at": drained,
        "original_agreement": {
            **agreement_evidence(original_point, original_at),
            "close_date": original_point.close_date,
        },
        "observed_agreement": agreement_evidence(observed_point, observed_at),
        "subscription": subscription,
    }


async def test_canonical_reconciliation_checks_reassigned_number_without_a_relationship_change(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    transport = scenario.transport
    old, bound = transport.agreements
    original_bound = bound.copy()
    bound.update(agreement_number=old["agreement_number"], create_date=old["create_date"])
    old["agreement_number"] = "renumbered-closed-agreement"
    transport.requests.clear()

    await run_inventory(scenario)

    reviewed = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert reviewed.state == Intent.MANUAL_REVIEW
    assert tuple(op.bound_id for op in reviewed.operations) == tuple(op.bound_id for op in sibling.operations)
    (case,) = cases_for(factory, original)
    assert case.evidence.point.kind == Kind.AGREEMENT
    assert case.evidence.point.provider_object_id == sibling.operations[0].bound_id
    assert case.evidence.agreement_number_match_only
    with factory() as db:
        require_available_object(db, original.account_id, Kind.AGREEMENT, case.evidence.agreement_id)
    assert effective(factory)[1]["grants"] == []

    bound.update(original_bound)
    transport.hide.add("/subscriptions")
    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(scenario.sources, factory, key="replacement-after-canonical-agreement-conflict")
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(
            scenario.sources, scenario.config, factory=factory, token=TOKEN, purchase_id=replacement.id
        )
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)

    # The operator captures fresh exact GETs after draining the producers.
    (case,) = cases_for(factory, original)
    customer = service.customer_for_purchase(factory, scenario.config, sibling)
    with factory() as db:
        order = maintenance_observation_order(db)
        db.commit()
    hint = LateSubscriptionRecheck(
        scope=case.evidence.scope,
        audit_id=case.evidence.purchase_audit_id,
        agreement_id=case.evidence.agreement_id,
        subscription_id="1568",
        listed_order=order,
        relationship_proven=False,
    )
    assert register_rechecks(factory, customer, pending=(hint,)) == {hint.pair}
    packet = await disproof_from_exact_gets(factory, scenario.sources, original, case)

    def disproof(**overrides: object) -> LateClosureRequest:
        base = closure_request(factory, original, case).model_dump(mode="python")
        base["evidence"] = {
            **packet,
            "observed_agreement": {**packet["observed_agreement"], **overrides},
        }
        return LateClosureRequest.model_validate(base)

    with pytest.raises(PurchaseRefused, match="purchase_late_case_scope_mismatch"):
        close_late_case(factory, scenario.config, disproof(provider_object_id=str(old["agreement_id"])), PRINCIPAL)
    with pytest.raises(PurchaseRefused, match="purchase_late_case_proof_unproven"):
        close_late_case(
            factory,
            scenario.config,
            disproof(
                agreement_number=original.operations[0].key,
                create_date=original.operations[0].agreement_create_date,
            ),
            PRINCIPAL,
        )
    request = disproof()
    path = tmp_path / "disproof.json"
    path.write_text(request.evidence.model_dump_json(), encoding="utf-8")
    arguments = billing_purchases.parser().parse_args(
        [
            "close-late-case",
            "--user-id",
            str(request.user_id),
            "--purchase-id",
            str(request.purchase_id),
            "--case-id",
            str(request.case_id),
            "--expected-case-digest",
            request.expected_case_digest,
            "--evidence-file",
            str(path),
            "--reason",
            request.reason,
            "--reference",
            request.reference,
        ]
    )
    assert billing_purchases.late_closure_request(arguments) == request
    result = close_late_case(factory, scenario.config, request, PRINCIPAL)
    assert result.case_id == case.case_id
    assert close_late_case(factory, scenario.config, request, PRINCIPAL) == result
    assert cases_for(factory, original) == []
    assert pending_rechecks(factory, customer) == ()
    with factory() as db:
        saved = db.get(ManualReviewCase, case.case_id)
        assert saved.resolved_by_principal == PRINCIPAL
        assert (
            saved.resolution_document["request"]["evidence"]["observed_agreement"]["agreement_number"]
            == (original_bound["agreement_number"])
        )
        require_available_object(db, original.account_id, Kind.AGREEMENT, case.evidence.agreement_id)

    ready = await advance_purchase(
        scenario.sources, scenario.config, factory=factory, token=TOKEN, purchase_id=replacement.id
    )
    assert ready.state == Intent.LINKED
    assert service.read_purchase(factory, sibling.user_id, sibling.id).operations[0].bound_id == (
        sibling.operations[0].bound_id
    )


async def test_subscription_number_match_can_be_dismissed_with_exact_relationship(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, original = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    old_agreement, old_subscription = transport.agreements[0], transport.subscriptions[0]
    observed = {**old_agreement, "agreement_id": 1456, "close_date": None}
    transport.agreements.append(observed)
    old_agreement["agreement_number"] = "renumbered-closed-agreement"
    transport.subscriptions.append(
        {**old_subscription, "subscription_id": 1567, "agreement_id": 1456, "tariff_id": 702, "state": 2}
    )
    scenario = Scenario(factory, config, transport, sources, original.id)
    await run_inventory(scenario)
    cases = {case.evidence.point.kind: case for case in cases_for(factory, original)}
    assert set(cases) == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    observed["agreement_number"] = "own-agreement-number"
    requests = {}
    for kind, case in cases.items():
        packet = await disproof_from_exact_gets(factory, sources, original, case)
        saved = closure_request(factory, original, case).model_dump(mode="python")
        requests[kind] = LateClosureRequest.model_validate({**saved, "evidence": packet})
    close_late_case(factory, config, requests[Kind.AGREEMENT], PRINCIPAL)
    assert [item.case_id for item in cases_for(factory, original)] == [cases[Kind.SUBSCRIPTION].case_id]
    request = requests[Kind.SUBSCRIPTION]
    stale = request.model_copy(
        update={
            "evidence": request.evidence.model_copy(
                update={
                    "original_agreement": request.evidence.original_agreement.model_copy(
                        update={"point_read_at": cases[Kind.SUBSCRIPTION].evidence.latest_point_at}
                    )
                }
            )
        }
    )
    with pytest.raises(PurchaseRefused, match="purchase_late_case_evidence_stale"):
        close_late_case(factory, config, stale, PRINCIPAL)
    result = close_late_case(factory, config, request, PRINCIPAL)
    assert result.case_id == cases[Kind.SUBSCRIPTION].case_id
    assert cases_for(factory, original) == []
    with factory() as db:
        require_available_object(db, original.account_id, Kind.AGREEMENT, "1456")
        require_available_object(db, original.account_id, Kind.SUBSCRIPTION, "1567")
        with pytest.raises(PurchaseRefused, match="purchase_financial_object_retired"):
            require_available_object(db, original.account_id, Kind.AGREEMENT, str(old_agreement["agreement_id"]))

    # A later GET can identify a new ambiguity without rewriting the dismissal.
    observed["agreement_number"] = original.operations[0].key
    await run_inventory(scenario)
    reopened = cases_for(factory, original)
    assert {item.evidence.point.kind for item in reopened} == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    assert {item.case_id for item in reopened}.isdisjoint(case.case_id for case in cases.values())
    assert close_late_case(factory, config, request, PRINCIPAL) == result


@pytest.mark.parametrize("scan", ["repeat-with-same-tariff", "customer-without-holds", "another-product"])
async def test_inventory_retains_reassigned_number_after_the_pair_disappears(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    scan: str,
) -> None:
    transport, sources, first = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    first = synthetic_prepare(factory, transport, first, uncertain=False)
    original = historical_link(factory, first, transport, "brief_decoder", 1) if scan == "another-product" else first
    resolve_terminal_fixture(factory, config, first, transport)
    if original is not first:
        resolve_terminal_fixture(factory, config, original, transport)
    old_agreement, old_subscription = transport.agreements[-1], transport.subscriptions[-1]
    transport.agreements.append({**old_agreement, "agreement_id": 1456, "close_date": None})
    old_agreement["agreement_number"] = "renumbered-closed-agreement"
    transport.subscriptions.append(
        {
            **old_subscription,
            "subscription_id": 1567,
            "agreement_id": 1456,
            "state": 2,
            "tariff_id": old_subscription["tariff_id"],
        }
    )
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    customer_lists = 0
    omit_pair = False

    async def list_subscriptions(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal customer_lists
        rows = tuple(
            row for row in await discover(**kwargs) if row.subscription_id != old_subscription["subscription_id"]
        )
        if kwargs.get("agreement_id") is None:
            customer_lists += 1
        if omit_pair or (scan == "repeat-with-same-tariff" and customer_lists == 1):
            return tuple(row for row in rows if row.subscription_id != 1567)
        return rows

    monkeypatch.setattr(client, "discover_subscriptions", list_subscriptions)
    transport.requests.clear()
    replacement = None
    if scan == "customer-without-holds":
        await run_inventory(Scenario(factory, config, transport, sources, first.id))
        assert customer_lists == 2
    elif scan == "repeat-with-same-tariff":
        replacement = await accept(sources, factory, key="repeat-list-reassigned-number")
        with pytest.raises(PurchaseRefused):
            await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
        assert customer_lists == 2
    else:
        serve_replacement_tariff(transport, monkeypatch)
        other = await accept(sources, factory, key="other-product-reassigned-number")
        other = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)
        assert other.state == Intent.LINKED

    cases = cases_for(factory, original)
    assert {case.evidence.point.provider_object_id for case in cases} == {"1456", "1567"}
    assert all(
        case.evidence.scope.purchase_id == original.id and case.evidence.agreement_number_match_only for case in cases
    )
    omit_pair = True
    if replacement is None:
        if scan == "another-product":
            link, offer, _, _ = await review_purchase(
                sources, config, factory=factory, token=TOKEN, product_id="brief_decoder"
            )
            replacement = await confirm_purchase(
                sources,
                config,
                factory=factory,
                token=TOKEN,
                key="other-product-blocked-after-omission",
                meaning=original.accepted.meaning.model_copy(
                    update={"revision_id": link.mapping_revision_id, "expected_fingerprint": offer.fingerprint}
                ),
            )
        else:
            replacement = await accept(sources, factory, key="replacement-after-inventory-without-holds")
    transport.requests.clear()
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)


async def test_new_agreement_id_with_exact_original_number_blocks_replacement_after_omission(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key="late-agreement-number")
    agreement_id, subscription_id = 1456, 1567
    transport.agreements.append({**transport.agreements[0], "agreement_id": agreement_id, "close_date": None})
    transport.subscriptions.append(
        {**transport.subscriptions[0], "subscription_id": subscription_id, "agreement_id": agreement_id, "state": 2}
    )
    transport.requests.clear()

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    with pytest.raises(PurchaseRefused):
        await advance()
    transport.hide.add("/subscriptions")
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance()
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)

    cases = cases_for(factory, original)
    assert {case.evidence.agreement_id for case in cases} == {str(agreement_id)}
    assert {(case.evidence.point.kind, case.evidence.point.provider_object_id) for case in cases} == {
        (Kind.AGREEMENT, str(agreement_id)),
        (Kind.SUBSCRIPTION, str(subscription_id)),
    }
    for case in cases:
        request = closure_request(factory, original, case)
        result = close_late_case(factory, config, request, PRINCIPAL)
        assert result.point == case.evidence.point
        assert close_late_case(factory, config, request, PRINCIPAL) == result
        with factory() as db, pytest.raises(PurchaseRefused, match="purchase_financial_object_retired"):
            require_available_object(db, original.account_id, result.point.kind, result.point.provider_object_id)
    assert cases_for(factory, original) == []
    original_after = service.read_purchase(factory, original.user_id, original.id)
    assert original_after.operations[0].bound_id == original.operations[0].bound_id

    # A new exact read can reopen the same historical relationship without relying on LIST.
    await recover_financial(sources, config, factory=factory, user_id=original.user_id, purchase_id=original.id)
    reopened = cases_for(factory, original)
    assert {case.evidence.point.provider_object_id for case in reopened} == {str(agreement_id), str(subscription_id)}
    assert {case.case_id for case in reopened}.isdisjoint(case.case_id for case in cases)


@pytest.mark.parametrize("visible_only_on_repeat", [False, True], ids=["first-list", "repeat-list"])
@pytest.mark.parametrize(
    ("new_subscription", "agreement_case"),
    [
        pytest.param(False, True, id="reviewed-pair"),
        pytest.param(True, True, id="new-subscription"),
        pytest.param(True, False, id="subscription-only-history"),
    ],
)
async def test_closed_number_matched_pair_requires_an_exact_recheck_after_a_live_list_hint(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    visible_only_on_repeat: bool,
    new_subscription: bool,
    agreement_case: bool,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key="closed-number-matched-pair")
    agreement_id, subscription_id = 1456, 1567
    agreement = {**transport.agreements[0], "agreement_id": agreement_id}
    if agreement_case:
        agreement["close_date"] = None
    subscription = {
        **transport.subscriptions[0],
        "subscription_id": subscription_id,
        "agreement_id": agreement_id,
        "state": 2,
    }
    transport.agreements.append(agreement)
    transport.subscriptions.append(subscription)

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance()
    cases = cases_for(factory, original)
    assert {case.evidence.point.kind for case in cases} == (
        {Kind.AGREEMENT, Kind.SUBSCRIPTION} if agreement_case else {Kind.SUBSCRIPTION}
    )
    agreement["close_date"] = read_source_time(factory).date().isoformat()
    subscription["state"] = 3
    for case in cases:
        close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)

    if new_subscription:
        subscription_id += 1
        subscription = {**subscription, "subscription_id": subscription_id}
        transport.subscriptions.append(subscription)

    client = sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    list_reads = 0
    exact_reads = 0

    async def stale_list(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal list_reads
        list_reads += 1
        rows = await discover(**kwargs)
        if visible_only_on_repeat and list_reads == 1:
            return tuple(row for row in rows if row.subscription_id != subscription_id)
        return tuple(
            row.model_copy(update={"state": 2}) if row.subscription_id == subscription_id else row for row in rows
        )

    async def unavailable(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal exact_reads
        if subscription_id == subscription["subscription_id"]:
            exact_reads += 1
            raise LbxUnavailable()
        return await get_subscription(subscription_id=subscription_id, budget=budget)

    transport.requests.clear()
    with monkeypatch.context() as patch:
        patch.setattr(client, "discover_subscriptions", stale_list)
        patch.setattr(client, "get_subscription", unavailable)
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance()
        transport.hide.add("/subscriptions")
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance()

    assert list_reads >= 2
    assert exact_reads >= 1
    customer = service.customer_for_purchase(factory, config, replacement)
    assert [hint.pair for hint in pending_rechecks(factory, customer)] == [(subscription_id, agreement_id)]
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert cases_for(factory, original) == []

    if new_subscription:
        subscription["state"] = 2
        for _ in range(2):
            with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
                await advance()
        (case,) = cases_for(factory, original)
        assert case.evidence.point.provider_object_id == str(subscription_id)
        assert pending_rechecks(factory, customer) == ()
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
        return

    ready = await advance()
    assert ready.state == Intent.LINKED
    assert pending_rechecks(factory, customer) == ()


@pytest.mark.parametrize("agreement_read_available", [True, False], ids=["verified", "unavailable-until-retry"])
async def test_stale_list_hint_clears_after_proving_a_different_agreement(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    agreement_read_available: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport, sources, config = scenario.transport, scenario.sources, scenario.config
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}

    serve_replacement_tariff(transport, monkeypatch)
    replacement = await accept(sources, factory, key="replace-after-stale-list-hint")
    historical_id = 1456
    agreement = {**transport.agreements[0], "agreement_id": historical_id, "close_date": None}
    archived = {**transport.subscriptions[0], "subscription_id": 1567, "agreement_id": historical_id, "state": 2}
    transport.agreements.append(agreement)
    transport.subscriptions.append(archived)

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance()
    cases = cases_for(factory, original)
    assert {case.evidence.point.kind for case in cases} == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    agreement["close_date"] = read_source_time(factory).date().isoformat()
    archived["state"] = 3
    for case in cases:
        close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)

    canonical = transport.subscriptions[1]
    subscription_id = canonical["subscription_id"]
    canonical_agreement_id = canonical["agreement_id"]
    client = sources.require_lbx()
    discover, get_agreement = client.discover_subscriptions, client.get_agreement
    customer_lists: list[int] = []

    async def one_stale_list(**kwargs: object) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        rows = tuple(row for row in rows if row.subscription_id != archived["subscription_id"])
        if len(customer_lists) == 1:
            rows = tuple(
                row.model_copy(update={"agreement_id": historical_id})
                if row.subscription_id == subscription_id
                else row
                for row in rows
            )
        customer_lists.append(next(row.agreement_id for row in rows if row.subscription_id == subscription_id))
        return rows

    async def read_agreement(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
        if not agreement_read_available and len(customer_lists) == 2 and agreement_id == canonical_agreement_id:
            raise LbxUnavailable()
        return await get_agreement(agreement_id=agreement_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", one_stale_list)
    monkeypatch.setattr(client, "get_agreement", read_agreement)
    transport.requests.clear()
    with pytest.raises(PurchaseInventoryIncomplete):
        await advance()
    assert customer_lists == [canonical_agreement_id, historical_id]
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    customer = service.customer_for_purchase(factory, config, replacement)
    assert [hint.pair for hint in pending_rechecks(factory, customer)] == (
        [] if agreement_read_available else [(subscription_id, historical_id)]
    )

    agreement_read_available = True
    ready = await advance()
    assert ready.state == Intent.LINKED
    assert set(customer_lists[2:]) == {canonical_agreement_id}
    assert cases_for(factory, original) == []
    assert pending_rechecks(factory, customer) == ()
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)
    assert service.read_purchase(factory, sibling.user_id, sibling.id).state == Intent.LINKED
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}


@pytest.mark.parametrize("state", [None, 2, 3], ids=["unknown-until-retry", "active", "ended"])
async def test_stale_list_hint_keeps_unresolved_late_subscription_on_another_agreement(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    state: int | None,
) -> None:
    factory = postgres_session_factory
    transport, sources, original = background_scenario
    config = step1_settings()
    original = synthetic_prepare(factory, transport, original, uncertain=False)
    resolve_terminal_fixture(factory, config, original, transport)
    replacement = await accept(sources, factory, key="replace-after-shifted-late-subscription")
    listed_agreement_id, actual_agreement_id = 1456, 2456
    listed_agreement = {**transport.agreements[0], "agreement_id": listed_agreement_id, "close_date": None}
    actual_agreement = {**transport.agreements[0], "agreement_id": actual_agreement_id}
    previous = {**transport.subscriptions[0], "subscription_id": 1567, "agreement_id": listed_agreement_id, "state": 2}
    transport.agreements.extend((listed_agreement, actual_agreement))
    transport.subscriptions.append(previous)

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance()
    cases = cases_for(factory, original)
    assert {case.evidence.point.kind for case in cases} == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    listed_agreement["close_date"] = read_source_time(factory).date().isoformat()
    previous["state"] = 3
    for case in cases:
        close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)

    subscription_id = 1568
    actual = {**previous, "subscription_id": subscription_id, "agreement_id": actual_agreement_id, "state": state}
    transport.subscriptions.append(actual)
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    customer_lists = 0

    async def one_stale_list(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal customer_lists
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        customer_lists += 1
        return tuple(
            row.model_copy(update={"agreement_id": listed_agreement_id, "state": 2})
            if row.subscription_id == subscription_id
            else row
            for row in rows
            if row.subscription_id != previous["subscription_id"]
            and (row.subscription_id != subscription_id or customer_lists == 2)
        )

    monkeypatch.setattr(client, "discover_subscriptions", one_stale_list)
    transport.requests.clear()
    with pytest.raises(PurchaseRefused):
        await advance()
    assert customer_lists == 2
    assert any(request.url.path.endswith(f"/subscriptions/{subscription_id}") for request in transport.requests)
    assert any(request.url.path.endswith(f"/agreements/{actual_agreement_id}") for request in transport.requests)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    customer = service.customer_for_purchase(factory, config, replacement)

    if state is None:
        assert [hint.pair for hint in pending_rechecks(factory, customer)] == [(subscription_id, listed_agreement_id)]
        assert cases_for(factory, original) == []
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance()
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
        actual["state"] = 2
        with pytest.raises(PurchaseRefused):
            await advance()
        assert pending_rechecks(factory, customer) == ()

    if state == 3:
        assert (await advance()).state == Intent.LINKED
        assert cases_for(factory, original) == []
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)
    else:
        assert {
            (case.evidence.point.provider_object_id, case.evidence.agreement_id)
            for case in cases_for(factory, original)
        } == {(str(subscription_id), str(actual_agreement_id))}
        with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
            await advance()
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert pending_rechecks(factory, customer) == ()


@pytest.mark.parametrize("alternate_agreement", [False, True], ids=["original-id", "new-id-from-number"])
@pytest.mark.parametrize("visible_on_repeat", [False, True], ids=["first-list", "repeat-list"])
async def test_closed_late_pair_with_bound_subscription_requires_exact_recheck(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    alternate_agreement: bool,
    visible_on_repeat: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport, sources, config = scenario.transport, scenario.sources, scenario.config
    serve_replacement_tariff(transport, monkeypatch)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    replacement = await accept(sources, factory, key="closed-late-pair-with-bound-subscription")
    agreement = transport.agreements[0]
    if alternate_agreement:
        agreement = {**agreement, "agreement_id": 1456}
        transport.agreements.append(agreement)
    agreement["close_date"] = None
    historical_agreement_id = agreement["agreement_id"]
    subscription = transport.subscriptions[1]
    bound_subscription_id = subscription["subscription_id"]
    canonical_agreement_id = subscription["agreement_id"]
    subscription["agreement_id"] = historical_agreement_id
    await run_inventory(scenario)
    cases = cases_for(factory, original)
    assert {(case.evidence.point.kind, case.evidence.point.provider_object_id) for case in cases} == {
        (Kind.AGREEMENT, str(historical_agreement_id)),
        (Kind.SUBSCRIPTION, str(bound_subscription_id)),
    }
    assert effective(factory)[1]["grants"] == []
    agreement["close_date"] = read_source_time(factory).date().isoformat()
    subscription["state"] = 3
    for case in cases:
        close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)
    assert cases_for(factory, original) == []

    client = sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    list_reads = 0

    async def stale_list(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal list_reads
        list_reads += 1
        rows = await discover(**kwargs)
        if list_reads != (2 if visible_on_repeat else 1):
            return tuple(row for row in rows if row.subscription_id != bound_subscription_id)
        return tuple(
            row.model_copy(update={"state": 2, "agreement_id": historical_agreement_id})
            if row.subscription_id == bound_subscription_id
            else row
            for row in rows
        )

    async def unavailable(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        if subscription_id == bound_subscription_id:
            raise LbxUnavailable()
        return await get_subscription(subscription_id=subscription_id, budget=budget)

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)

    transport.requests.clear()
    with monkeypatch.context() as patch:
        patch.setattr(client, "discover_subscriptions", stale_list)
        patch.setattr(client, "get_subscription", unavailable)
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance()
    assert list_reads == 2
    transport.hide.add("/subscriptions")
    subscription["agreement_id"] = canonical_agreement_id
    # ENDED on the canonical agreement cannot cover the LIST hint for the historical agreement.
    with pytest.raises(PurchaseInventoryIncomplete):
        await advance()
    customer = service.customer_for_purchase(factory, config, replacement)
    assert [hint.pair for hint in pending_rechecks(factory, customer)] == [
        (bound_subscription_id, historical_agreement_id)
    ]
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)

    subscription["agreement_id"] = historical_agreement_id
    await run_inventory(scenario, claim_inventory(scenario))
    assert pending_rechecks(factory, customer) == ()
    assert cases_for(factory, original) == []
    saved_sibling = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert tuple(op.bound_id for op in saved_sibling.operations) == tuple(op.bound_id for op in sibling.operations)
    assert effective(factory)[1]["grants"] == []

    subscription["agreement_id"] = canonical_agreement_id
    transport.hide.remove("/subscriptions")

    async def archived_list(**kwargs: object) -> tuple[Subscription, ...]:
        return tuple(
            row.model_copy(update={"agreement_id": historical_agreement_id})
            if row.subscription_id == bound_subscription_id
            else row
            for row in await discover(**kwargs)
        )

    monkeypatch.setattr(client, "discover_subscriptions", archived_list)
    assert (await advance()).state == Intent.LINKED
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)


@pytest.mark.parametrize(
    ("alternate_agreement", "entry_point"),
    [
        pytest.param(False, "worker", id="original-id"),
        pytest.param(True, "worker", id="new-id-from-number"),
        pytest.param(True, "operator", id="operator-lease"),
        pytest.param(False, "superseded", id="superseded-canonical-read"),
    ],
)
@pytest.mark.parametrize("different_body_id", [False, True], ids=["matching-body-id", "different-body-id"])
async def test_deferred_bound_point_reconciles_conflict_and_reopens_late_cases(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    alternate_agreement: bool,
    entry_point: str,
    different_body_id: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}
    transport, sources, config = scenario.transport, scenario.sources, scenario.config
    agreement = transport.agreements[0]
    if alternate_agreement:
        agreement = {**agreement, "agreement_id": 1456}
        transport.agreements.append(agreement)
    historical_id = agreement["agreement_id"]
    agreement["close_date"] = None
    subscription = transport.subscriptions[1]
    bound_id, canonical_id = subscription["subscription_id"], subscription["agreement_id"]
    client = sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    customer = service.customer_for_purchase(factory, config, sibling)
    witness = start_late_read(factory, original.account_id, Kind.SUBSCRIPTION, str(bound_id), customer.customer_id)
    # Establish reviewed history through the independent historical writer.
    subscription["agreement_id"] = historical_id
    async with sources.billing.operation(bound_scope=False) as budget:
        point = await get_subscription(subscription_id=bound_id, budget=budget)
        assert await retain_late_subscription(
            client,
            factory,
            customer,
            point,
            witness,
            read_source_time(factory),
            budget=budget,
            delegate=run_in_threadpool,
            lookup_account_id=original.account_id,
        ) is (LateSubscriptionCheck.NUMBER_MATCH if alternate_agreement else LateSubscriptionCheck.PROVEN)
    subscription["agreement_id"] = canonical_id
    cases = cases_for(factory, original)
    assert {case.evidence.point.kind for case in cases} == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    for case in cases:
        close_late_case(factory, config, closure_request(factory, original, case), PRINCIPAL)
    assert cases_for(factory, original) == []
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}

    list_reads = 0
    observed_points = []
    newer_observation_id = None

    async def stable_listing(**kwargs: object) -> tuple[Subscription, ...]:
        nonlocal list_reads
        rows = await discover(**kwargs)
        list_reads += 1
        return tuple(
            row.model_copy(update={"agreement_id": historical_id}) if row.subscription_id == bound_id else row
            for row in rows
        )

    async def read_point(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal newer_observation_id
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == bound_id:
            # Only the deferred GET sees the conflict. A subsequent GET would see the original binding.
            deferred = list_reads == 2 and len(observed_points) == 2
            if deferred:
                point = point.model_copy(
                    update={"agreement_id": historical_id, "subscription_id": 1568 if different_body_id else bound_id}
                )
            observed_points.append((list_reads, point.agreement_id))
            if deferred and entry_point == "superseded":
                newer = await reconciliation.reconcile_subscription(
                    client, sources.billing, config, factory=factory, subscription_id=scenario.subscription_id
                )
                assert newer.proof.identity == IdentityProof.MATCH
                newer_observation_id = newer.observation_id
        return point

    monkeypatch.setattr(client, "discover_subscriptions", stable_listing)
    monkeypatch.setattr(client, "get_subscription", read_point)
    if entry_point == "operator":
        with factory() as db:
            primary_review(db, db.get(ExternalSubscription, scenario.subscription_id))
            db.commit()
        request = resolution_request(
            sibling, inspect_evidence(factory, config, sibling.user_id, sibling.id)
        ).model_copy(update={"resolution": "select-primary"})
        with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
            await resolve_review(sources, config, factory=factory, request=request, principal=PRINCIPAL)
        with factory() as db:
            assert db.get(ManualReviewCase, request.case_id).case_state == "open"
    else:
        await run_inventory(scenario)

    expected_points = [(0, canonical_id), (1, canonical_id), (2, historical_id)]
    if entry_point == "superseded":
        expected_points.append((2, canonical_id))
    assert observed_points == expected_points
    case_kinds = {case.evidence.point.kind for case in cases_for(factory, original)}
    if different_body_id:
        assert Kind.SUBSCRIPTION not in case_kinds
    else:
        assert case_kinds == {Kind.AGREEMENT, Kind.SUBSCRIPTION}
    saved = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert tuple(op.bound_id for op in saved.operations) == tuple(op.bound_id for op in sibling.operations)
    grants = effective(factory)[1]["grants"]
    with factory() as db:
        canonical = db.get(ExternalSubscription, scenario.subscription_id)
        assert canonical is not None
        assert (canonical.external_subscription_id, canonical.external_agreement_id) == (
            str(bound_id),
            str(canonical_id),
        )
        latest = db.get(BillingStateObservation, canonical.latest_observation_id)
        assert latest is not None
        if entry_point == "superseded":
            assert latest.observation_id == newer_observation_id
            assert saved.state == Intent.LINKED
            assert {grant["product_id"] for grant in grants} == {"brief_decoder"}
        else:
            assert latest.result_classification == "subscription_identity_conflict"
            assert saved.state == Intent.MANUAL_REVIEW
            assert grants == []


@pytest.mark.parametrize(
    ("first_list_state", "interruption"),
    [
        pytest.param(3, None, id="ended"),
        pytest.param(2, None, id="active"),
        pytest.param(-2, None, id="awaiting-payment"),
        pytest.param(2, "ended-repeat", id="active-then-stale-ended"),
        pytest.param(2, "invalid-list", id="invalid-repeat"),
        pytest.param(2, "missing-blocking-timeout", id="missing-blocking-timeout"),
        pytest.param(-2, "missing-blocking-timeout", id="awaiting-payment-missing-blocking-timeout"),
        pytest.param(-1, "missing-blocking-timeout", id="scheduled-missing-blocking-timeout"),
        pytest.param(0, "missing-blocking-timeout", id="processing-missing-blocking-timeout"),
        pytest.param(2, "occupied-slot", id="occupied-slot"),
        pytest.param(2, "occupied-slot-ended", id="occupied-slot-ended"),
        pytest.param(-2, "occupied-slot-worker", id="occupied-slot-worker"),
    ],
)
async def test_live_history_blocks_replacement_after_omission(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    first_list_state: int,
    interruption: str | None,
) -> None:
    factory = postgres_session_factory
    transport, sources, original_other = background_scenario
    config = step1_settings()
    original_other = synthetic_prepare(factory, transport, original_other, uncertain=False)
    original = historical_link(factory, original_other, transport, "brief_decoder", 1)
    resolve_terminal_fixture(factory, config, original_other, transport)
    resolve_terminal_fixture(factory, config, original, transport)
    serve_replacement_tariff(transport, monkeypatch)
    other = await accept(sources, factory, key="other-product-with-late-history")
    link, offer, documents, terms = await review_purchase(
        sources, config, factory=factory, token=TOKEN, product_id="brief_decoder"
    )
    meaning = original.accepted.meaning.model_copy(
        update={"revision_id": link.mapping_revision_id, "expected_fingerprint": offer.fingerprint}
    )
    replacement = await confirm_purchase(
        sources, config, factory=factory, token=TOKEN, key="replacement-after-reactivation", meaning=meaning
    )
    assert terms is None and documents == original.accepted.documents
    old_subscription = transport.subscriptions[1]
    old_id = old_subscription["subscription_id"]
    point_state = first_list_state if interruption == "missing-blocking-timeout" else 2
    old_subscription["state"] = point_state
    transport.agreements[1]["close_date"] = None
    client = sources.require_lbx()
    discover = client.discover_subscriptions
    observed_states: list[int] = []
    repeat_state = 3 if interruption == "ended-repeat" else point_state

    async def stale_then_live_then_omitted(**kwargs: object) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if kwargs.get("agreement_id") is not None:
            return rows
        if len(observed_states) == 2:
            return tuple(row for row in rows if row.subscription_id != old_id)
        (old_row,) = (row for row in rows if row.subscription_id == old_id)
        assert old_row.state == point_state
        state = first_list_state if not observed_states else repeat_state
        observed_states.append(state)
        if interruption == "invalid-list" and len(observed_states) == 2:
            raise LbxResponseInvalid()
        return tuple(row.model_copy(update={"state": state}) if row.subscription_id == old_id else row for row in rows)

    monkeypatch.setattr(client, "discover_subscriptions", stale_then_live_then_omitted)
    transport.requests.clear()

    async def advance_other() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=other.id)

    def has_subscription_case() -> bool:
        return any(case.evidence.point.provider_object_id == str(old_id) for case in cases_for(factory, original))

    if interruption == "invalid-list":
        with pytest.raises(PurchaseInventoryIncomplete):
            await advance_other()
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
        assert has_subscription_case()
    if interruption in {"occupied-slot", "occupied-slot-ended", "occupied-slot-worker"}:
        async with sources.billing.operation(bound_scope=False):
            completed_other = await advance_other()
        assert cases_for(factory, original) == []
    elif interruption == "missing-blocking-timeout":
        blocking = old_subscription.pop("current_blocking")
        get_subscription = client.get_subscription
        timed_out = False

        async def time_out_old_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
            nonlocal timed_out
            if subscription_id == old_id:
                timed_out = True
                raise LbxTimeout()
            return await get_subscription(subscription_id=subscription_id, budget=budget)

        with monkeypatch.context() as patch:
            patch.setattr(client, "get_subscription", time_out_old_subscription)
            completed_other = await advance_other()
        old_subscription["current_blocking"] = blocking
        assert timed_out
        assert cases_for(factory, original) == []
    else:
        completed_other = await advance_other()
    assert completed_other.state == Intent.LINKED
    assert observed_states == [first_list_state, repeat_state]
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (1, 1)
    cases = cases_for(factory, original)
    if interruption == "occupied-slot-worker":
        with factory() as db:
            linked_id = db.scalar(
                select(ExternalSubscription.subscription_id).where(ExternalSubscription.purchase_intent_id == other.id)
            )
        transport.subscriptions[2].update(
            state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
        )
        paid_config = config.model_copy(update={"paid_access_clock_skew_seconds": 10})
        await run_inventory(Scenario(factory, paid_config, transport, sources, linked_id))
        assert has_subscription_case()
        assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"proposal_ai"}
    exact_read = any(request.url.path.endswith(f"/subscriptions/{old_id}") for request in transport.requests)

    transport.requests.clear()
    if interruption == "occupied-slot-ended":
        old_subscription["state"] = 3
        transport.agreements[1]["close_date"] = read_source_time(factory).date().isoformat()
        ready = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
        assert ready.state == Intent.LINKED
        assert any(request.url.path.endswith(f"/subscriptions/{old_id}") for request in transport.requests)
        assert cases_for(factory, original) == []
        return
    with pytest.raises(PurchaseRefused, match="purchase_late_object_review_required"):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == (0, 0)
    assert exact_read or any(request.url.path.endswith(f"/subscriptions/{old_id}") for request in transport.requests)
    retained = cases_for(factory, original)
    if cases:
        assert retained == cases
    assert any(
        case.evidence.point.kind == Kind.SUBSCRIPTION and case.evidence.point.provider_object_id == str(old_id)
        for case in retained
    )


@pytest.mark.parametrize("listed_agreement", [456, 458, 902], ids=["retired", "held-sibling", "unknown"])
async def test_bound_late_point_commits_before_optional_history_exhausts_budget(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    listed_agreement: int,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(
        background_scenario, factory, third_product=listed_agreement == 458
    )
    await run_inventory(scenario)
    initial_grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert "brief_decoder" in initial_grants
    transport = scenario.transport
    bound = transport.subscriptions[1]
    transport.subscriptions.append(
        {**transport.subscriptions[0], "subscription_id": 990, "tariff_id": 999, "state": 2, "outer_id": None}
    )
    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    lists, reads, cases_at_deadline = [], [], []

    async def move_on_listing(**kwargs: object) -> tuple[Subscription, ...]:
        bound["agreement_id"] = listed_agreement
        try:
            rows = await discover(**kwargs)
            lists.append(next(row.agreement_id for row in rows if row.subscription_id == 568))
            return rows
        finally:
            bound["agreement_id"] = 456

    async def read_until_deadline(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        reads.append((subscription_id, bound["agreement_id"] if subscription_id == 568 else None))
        if subscription_id == 990:
            cases_at_deadline.extend(cases_for(factory, original))
            raise PreflightDeadlineExceeded()
        return await get_subscription(subscription_id=subscription_id, budget=budget)

    monkeypatch.setattr(client, "discover_subscriptions", move_on_listing)
    monkeypatch.setattr(client, "get_subscription", read_until_deadline)
    await run_inventory(scenario)
    assert lists == [listed_agreement]
    assert [agreement_id for subscription_id, agreement_id in reads if subscription_id == 568] == [457, 456]
    assert reads.index((568, 456)) < reads.index((990, None))
    (case,) = cases_for(factory, original)
    assert cases_at_deadline == [case]
    assert (case.evidence.point.provider_object_id, case.evidence.agreement_id) == ("568", "456")
    updated = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert updated.state == Intent.MANUAL_REVIEW
    assert [operation.bound_id for operation in updated.operations] == ["457", "568"]
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == initial_grants - {"brief_decoder"}


@pytest.mark.parametrize("closures", [0, 1, 2], ids=["open", "closed", "closed-twice"])
@pytest.mark.parametrize("listing", ["same", "omitted-on-repeat", "changed-agreement"])
async def test_durable_exact_late_case_preserves_other_product_admission_at_capacity(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    listing: str,
    closures: int,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport = scenario.transport
    old_agreement, old_subscription = transport.agreements[0], transport.subscriptions[0]
    historical = {**old_subscription, "subscription_id": 990, "state": 2, "outer_id": None}
    transport.subscriptions.append(historical)
    await inventory(scenario.sources, factory, sibling)
    (recorded,) = cases_for(factory, original)
    assert (recorded.evidence.point.provider_object_id, recorded.evidence.agreement_id) == ("990", "456")
    closed = []
    for cycle in range(closures):
        historical["state"] = 3
        request = closure_request(factory, original, recorded)
        saved = close_late_case(factory, scenario.config, request, PRINCIPAL)
        assert saved.case_id == recorded.case_id
        assert cases_for(factory, original) == []
        closed.append((request, saved))
        if cycle + 1 < closures:
            historical["state"] = 2
            await inventory(scenario.sources, factory, sibling)
            (recorded,) = cases_for(factory, original)
            assert recorded.case_id != saved.case_id
    assert effective(factory)[1]["grants"] == []

    transport.agreements.append({**old_agreement, "agreement_id": 901, "agreement_number": "other-closed-agreement"})
    transport.subscriptions.extend(
        {**old_subscription, "subscription_id": 600 + index, "agreement_id": 901, "outer_id": None}
        for index in range(19)
    )
    if listing == "changed-agreement":
        historical["agreement_id"] = 902
    assert len(transport.subscriptions) == 22
    assert all(row["tariff_id"] == 701 for row in transport.subscriptions)

    client = scenario.sources.require_lbx()
    discover = client.discover_subscriptions
    counts = []

    async def repeat_listing(**kwargs: object) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if counts and listing == "omitted-on-repeat":
            rows = tuple(row for row in rows if row.subscription_id != 990)
        counts.append(len(rows))
        return rows

    monkeypatch.setattr(client, "discover_subscriptions", repeat_listing)
    await run_inventory(scenario)
    assert counts[0] == 22
    assert cases_for(factory, original) == ([] if closures else [recorded])
    for request, saved in closed:
        assert close_late_case(factory, scenario.config, request, PRINCIPAL) == saved
    assert cases_for(factory, sibling) == []
    grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    if listing == "changed-agreement":
        assert grants == set()
    else:
        assert grants == {"brief_decoder"}
        assert counts == [22, 21 if listing == "omitted-on-repeat" else 22]


@pytest.mark.parametrize("reopen", [False, True], ids=["closed", "reopened"])
@pytest.mark.parametrize("repeat_agreement", [None, 902], ids=["omitted", "changed-agreement"])
@pytest.mark.parametrize("fault", ["subscription-unavailable", "agreement-unavailable", "agreement-mismatch"])
async def test_historical_inventory_scope_survives_an_unavailable_point(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    reopen: bool,
    repeat_agreement: int | None,
    fault: str,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport = scenario.transport
    old_agreement, old_subscription = transport.agreements[0], transport.subscriptions[0]
    historical = {**old_subscription, "subscription_id": 990, "state": 2, "outer_id": None}
    # The known pair uses the one remaining historical slot.
    transport.subscriptions.insert(0, historical)
    await inventory(scenario.sources, factory, sibling)
    (recorded,) = cases_for(factory, original)
    assert (recorded.evidence.point.provider_object_id, recorded.evidence.agreement_id) == ("990", "456")
    historical["state"] = 3
    request = closure_request(factory, original, recorded)
    saved = close_late_case(factory, scenario.config, request, PRINCIPAL)
    assert cases_for(factory, original) == []
    expected_cases = []
    if reopen:
        historical["state"] = 2
        await inventory(scenario.sources, factory, sibling)
        (reopened,) = cases_for(factory, original)
        assert reopened.case_id != saved.case_id
        expected_cases.append(reopened)

    transport.agreements.append({**old_agreement, "agreement_id": 901, "agreement_number": "other-closed-agreement"})
    transport.subscriptions.extend(
        {**old_subscription, "subscription_id": 600 + index, "agreement_id": 901, "outer_id": None}
        for index in range(18)
    )
    assert len(transport.subscriptions) == 21
    assert all(row["tariff_id"] == 701 for row in transport.subscriptions)
    assert effective(factory)[1]["grants"] == []

    client = scenario.sources.require_lbx()
    discover, get_subscription = client.discover_subscriptions, client.get_subscription
    get_agreement = client.get_agreement
    listed_agreements = []
    unavailable_reads = 0

    async def repeat_listing(**kwargs: object) -> tuple[Subscription, ...]:
        rows = await discover(**kwargs)
        if listed_agreements:
            rows = tuple(
                row if row.subscription_id != 990 else row.model_copy(update={"agreement_id": repeat_agreement})
                for row in rows
                if row.subscription_id != 990 or repeat_agreement is not None
            )
        listed_agreements.append(next((row.agreement_id for row in rows if row.subscription_id == 990), None))
        return rows

    async def unavailable_history(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal unavailable_reads
        if subscription_id == 990:
            unavailable_reads += 1
            raise LbxUnavailable()
        return await get_subscription(subscription_id=subscription_id, budget=budget)

    async def read_historical_agreement(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
        nonlocal unavailable_reads
        if agreement_id == 456 and fault == "agreement-unavailable":
            unavailable_reads += 1
            raise LbxUnavailable()
        agreement = await get_agreement(agreement_id=agreement_id, budget=budget)
        return agreement.model_copy(update={"agreement_id": 902}) if agreement_id == 456 else agreement

    monkeypatch.setattr(client, "discover_subscriptions", repeat_listing)
    if fault == "subscription-unavailable":
        monkeypatch.setattr(client, "get_subscription", unavailable_history)
    else:
        monkeypatch.setattr(client, "get_agreement", read_historical_agreement)
    await run_inventory(scenario)
    assert listed_agreements == [456, repeat_agreement]
    assert cases_for(factory, original) == expected_cases
    assert close_late_case(factory, scenario.config, request, PRINCIPAL) == saved
    assert cases_for(factory, sibling) == []
    grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert grants == ({"brief_decoder"} if repeat_agreement is None and fault != "agreement-mismatch" else set())
    if fault != "agreement-mismatch":
        assert unavailable_reads == 1


@pytest.mark.parametrize("explicit", [True, False], ids=["explicit-recovery", "customer-inventory"])
@pytest.mark.parametrize("agreement_id", [456, 902], ids=["exact-id", "wrong-id"])
@pytest.mark.parametrize("closed", [False, True], ids=["open-agreement", "closed-agreement"])
async def test_late_case_requires_the_exact_agreement_response_id(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    explicit: bool,
    agreement_id: int,
    closed: bool,
) -> None:
    factory = postgres_session_factory
    original, _, scenario = terminal_with_active_sibling(background_scenario, factory)
    transport = scenario.transport
    assert transport.agreements[0]["close_date"]
    if not closed:
        transport.agreements[0]["close_date"] = None
    transport.requests.clear()
    response = transport.response
    returned_ids = []

    def return_agreement(value: object, *, status: int = 200) -> httpx.Response:
        if isinstance(value, dict) and value.get("agreement_id") == 456 and "agreement_number" in value:
            value = {**value, "agreement_id": agreement_id}
            returned_ids.append(agreement_id)
        return response(value, status=status)

    monkeypatch.setattr(transport, "response", return_agreement)
    expected = set() if closed else {(Kind.AGREEMENT, "456")}
    if explicit:
        if agreement_id != 456:
            with pytest.raises(LbxScopeMismatch):
                await recover_financial(
                    scenario.sources,
                    scenario.config,
                    factory=factory,
                    user_id=original.user_id,
                    purchase_id=original.id,
                )
        else:
            recovered = await recover_financial(
                scenario.sources, scenario.config, factory=factory, user_id=original.user_id, purchase_id=original.id
            )
            assert recovered.state == Intent.RESOLVED_EXTERNAL_TERMINAL and not recovered.held
    else:
        transport.subscriptions.append(
            {**transport.subscriptions[0], "subscription_id": 990, "state": 2, "outer_id": None}
        )
        await run_inventory(scenario)
        expected.add((Kind.SUBSCRIPTION, "990"))
    assert returned_ids and set(returned_ids) == {agreement_id}
    assert any(request.url.path.endswith("/agreements/456") for request in transport.requests)
    assert {
        (case.evidence.point.kind, case.evidence.point.provider_object_id) for case in cases_for(factory, original)
    } == (expected if agreement_id == 456 else set())
    if not explicit:
        grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
        assert grants == ({"brief_decoder"} if agreement_id == 456 else set())


@pytest.mark.parametrize("response_agreement_id", [457, 902], ids=["matching-body-id", "different-body-id"])
@pytest.mark.parametrize("closed", [False, True], ids=["open-agreement", "closed-agreement"])
async def test_inventory_reconciles_bound_agreement_by_the_point_url(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    response_agreement_id: int,
    closed: bool,
) -> None:
    factory = postgres_session_factory
    original, sibling, scenario = terminal_with_active_sibling(background_scenario, factory)
    await run_inventory(scenario)
    product = sibling.accepted.selection.product_id
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {product}
    scope_query = select(BillingProductAccessScope).where(BillingProductAccessScope.product_id == product)
    with factory() as db:
        scope = db.scalar(scope_query)
        assert scope.primary_subscription_id == scenario.subscription_id
        assert scope.primary_retired_at is None
    history_before = service.read_purchase(factory, sibling.user_id, sibling.id).operations[0].point_history
    assert history_before is not None

    transport = scenario.transport
    response = transport.response
    returned_ids = []
    cutoff = read_source_time(factory)
    assert transport.agreements[1]["agreement_id"] == 457
    assert not transport.agreements[1].get("close_date")
    assert transport.subscriptions[1]["agreement_id"] == 457 and transport.subscriptions[1]["state"] == 2
    transport.requests.clear()

    def return_agreement(value: object, *, status: int = 200) -> httpx.Response:
        if isinstance(value, dict) and value.get("agreement_id") == 457 and "agreement_number" in value:
            value = {**value, "agreement_id": response_agreement_id}
            if closed:
                value["close_date"] = cutoff.date().isoformat()
            returned_ids.append(response_agreement_id)
        return response(value, status=status)

    monkeypatch.setattr(transport, "response", return_agreement)
    await run_inventory(scenario)
    assert returned_ids and set(returned_ids) == {response_agreement_id}
    assert any(request.url.path.endswith("/agreements/457") for request in transport.requests)
    assert cases_for(factory, original) == []
    updated = service.read_purchase(factory, sibling.user_id, sibling.id)
    assert updated.state == Intent.LINKED
    history = updated.operations[0].point_history
    if closed:
        assert history == history_before
    else:
        assert history is not None and history.conflict is None
        assert history.latest.provider_object_id == "457"
        assert history.latest.point_read_at >= cutoff

    with factory() as db:
        sub = db.get(ExternalSubscription, scenario.subscription_id)
        scope = db.scalar(scope_query)
        assert (sub.external_agreement_id, sub.external_subscription_id) == ("457", "568")
        assert (sub.lifecycle_status, scope.primary_subscription_id, scope.primary_retired_at is not None) == (
            ("ended", None, True) if closed else ("active", scenario.subscription_id, False)
        )
    grants = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert grants == (set() if closed else {product})
