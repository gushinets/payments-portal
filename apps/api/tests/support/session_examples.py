"""Verify the shared HTTP sequences without importing the SDK."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.domains.identity.backend_router import BackendExchangeResponse, BackendIntrospectionResponse

from .paid_contracts import validate_contract


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate key")
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("invalid JSON constant")


def _step(
    step: dict[str, Any],
    fixtures: dict[str, Any],
    scope: dict[str, str],
    budget: float | None,
) -> BackendExchangeResponse | BackendIntrospectionResponse | str:
    if "transport_error" in step:
        assert step["transport_error"] in {"disconnect", "timeout"}
        return "transport"
    response = step["response"]
    assert response["headers"].get("Cache-Control") == "no-store"
    operation = step["operation"]
    if budget is None:
        budget = 5 if operation == "exchange" else 2
    header_delay = response.get("delay_seconds", 0)
    if header_delay > budget:
        return "transport"
    if response["status"] not in {200, 401}:
        return "dependency"
    media = response["headers"].get("Content-Type", "").partition(";")[0].strip().lower()
    if media != "application/json":
        return "schema"
    if "body_error" in response:
        assert response["body_error"] in {"disconnect", "timeout"}
        return "transport"
    if header_delay + response.get("body_delay_seconds", 0) > budget:
        return "transport"
    if "raw_hex" in response:
        raw = bytes.fromhex(response["raw_hex"])
    elif "raw" in response:
        raw = response["raw"].encode("utf-8")
    else:
        base = fixtures[response["fixture"]] if "fixture" in response else response["body"]
        body = base | response.get("override", {})
        for field in response.get("omit", []):
            del body[field]
        raw = json.dumps(body).encode("utf-8")
    # Fixtures describe the decoded body, including for gzip and chunked responses.
    raw = raw.ljust(response.get("pad_to", 0))
    if len(raw) > 16_384:
        return "transport"
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject_constant)
    except ValueError:
        return "schema"
    if not isinstance(parsed, dict):
        return "schema"
    if response["status"] == 401:
        if parsed == {"detail": {"code": "backend_delegation_expired"}}:
            return "expired"
        if parsed == {"detail": {"code": "backend_parent_authority_invalid"}}:
            return "revoked"
        if operation == "exchange" and parsed == {"detail": {"code": "backend_session_code_invalid"}}:
            return "invalid_code"
        return "dependency"
    model = BackendExchangeResponse if operation == "exchange" else BackendIntrospectionResponse
    try:
        owner = model.model_validate_json(raw)
    except ValidationError:
        return "schema"
    if any(getattr(owner, name) != required for name, required in scope.items()):
        return "context"
    return owner


def validate_session_examples(path: Path) -> None:
    data = json.loads(path.read_text())
    fixture_files = [json.loads((path.parent / name).read_text()) for name in data["fixture_files"]]
    fixtures = {row["name"]: row["payload"] for rows in fixture_files for row in rows}
    historical = {
        row["name"]
        for rows in fixture_files[:2]
        for row in rows
        if row["contract"] in {"exchange-response-v2", "introspection-response-v2"}
    }
    b01 = [case for case in data["cases"] if case["id"].startswith("B01")]
    covered = {step["response"]["fixture"] for case in b01 for step in case["steps"]}
    assert covered == historical and len(covered) == 30
    assert len(b01) == 28 and sum(case["outcomes"] == ["schema"] for case in b01) == 26

    operations = data["operations"]
    contracts = {"exchange": "exchange-request-v1", "introspect": "introspection-request-v1"}
    for action, contract in contracts.items():
        operation = operations[action]
        assert operation["method"] == "POST"
        assert operation["path"] == f"/internal/v1/backend-sessions/{action}"
        validate_contract(contract, json.dumps(fixtures[operation["body_fixture"]]))

    for case in data["cases"]:
        for step in case["steps"]:
            if "request_body" in step:
                validate_contract(contracts[step["operation"]], json.dumps(step["request_body"]))
        steps = iter(case["steps"])
        scope = data["scope"] | case.get("scope", {})
        budget = case.get("budget_seconds")
        for action, expected in zip(case["actions"], case["outcomes"], strict=True):
            step = next(steps)
            assert step["operation"] == action, case["id"]
            primary = _step(step, fixtures, scope, budget)
            if isinstance(primary, str):
                assert primary == expected, case["id"]
                continue
            owner = primary
            if isinstance(primary, BackendExchangeResponse):
                step = next(steps)
                assert step["operation"] == "introspect", case["id"]
                body = step.get("request_body", fixtures[operations["introspect"]["body_fixture"]])
                assert body == {"access_token": primary.access_token}, case["id"]
                owner = _step(step, fixtures, scope, budget)
                if isinstance(owner, str):
                    assert owner == expected, case["id"]
                    continue
                assert isinstance(owner, BackendIntrospectionResponse)
                if (
                    owner.user_id != primary.user_id
                    or owner.consumer_policy_revision < primary.consumer_policy_revision
                ):
                    assert expected == "context", case["id"]
                    continue
            assert isinstance(owner, BackendIntrospectionResponse)
            deadline = (
                min(primary.expires_at, owner.valid_until)
                if isinstance(primary, BackendExchangeResponse)
                else owner.valid_until
            )
            assert owner.consumer_policy_revision == expected["revision"], case["id"]
            assert deadline == datetime.fromisoformat(expected["deadline"]), case["id"]
            assert deadline > datetime.fromisoformat(data["now"])
        assert next(steps, None) is None, case["id"]
