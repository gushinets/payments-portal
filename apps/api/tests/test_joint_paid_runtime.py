from __future__ import annotations

import importlib
import json
from functools import partial
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock
from urllib.parse import quote

import httpx
import pytest

from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from apps.api.tests.support.backend_consumers import backend_consumer, second_consumer
from tools.joint_paid_runtime import runtime


def test_disposable_databases_use_independent_consistent_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "free_port", lambda: 54321)
    pair = runtime.JointRuntime()
    pair.run = tmp_path
    pair.project = "joint-test"
    pair.env = {}
    command = MagicMock()
    monkeypatch.setattr(pair, "command", command)
    connect = MagicMock()
    monkeypatch.setattr(runtime.psycopg, "connect", connect)

    passwords = []
    for owner, prefix in (("portal", "POSTGRES"), ("kernel", "ANYTOOLAI_POSTGRES")):
        url = make_url(pair.database(owner))
        assert not (tmp_path / f"{owner}.env").exists()
        values = command.call_args.kwargs["env"]
        password = values[f"{prefix}_PASSWORD"]
        assert password
        assert url.password == password == connect.call_args.kwargs["password"]
        assert url.database == values[f"{prefix}_DB"] == connect.call_args.kwargs["dbname"]
        assert len([name for name in values if name.endswith("_PASSWORD")]) == 1
        pair.compose(owner, "up", "-d", "--force-recreate", "postgres")
        assert command.call_args.kwargs["env"] == values
        assert password not in str(command.call_args.args)
        passwords.append(password)

    assert passwords[0] != passwords[1]
    pair.stack.close()
    assert len(command.call_args_list) == 6
    for call, prefix, password in zip(
        command.call_args_list[-2:], ("ANYTOOLAI_POSTGRES", "POSTGRES"), reversed(passwords), strict=True
    ):
        assert "down" in call.args[0]
        assert call.kwargs["env"][f"{prefix}_PASSWORD"] == password
    assert not list(tmp_path.glob("*.env"))
    assert not pair._database_env


def test_failed_database_start_keeps_its_credential_only_until_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair = runtime.JointRuntime()
    pair.run = tmp_path
    pair.env = {}
    pair.project = "joint-test"
    command = MagicMock(side_effect=[RuntimeError("simulated startup failure"), None])
    monkeypatch.setattr(pair, "command", command)
    with pytest.raises(RuntimeError, match="simulated startup failure"), pair.stack:
        pair.database("portal")
    startup, teardown = command.call_args_list
    assert "down" in teardown.args[0]
    assert startup.kwargs["env"] == teardown.kwargs["env"]
    assert not pair._database_env
    assert not list(tmp_path.glob("*.env"))


def test_joint_teardown_releases_partial_setup_state() -> None:
    pair = runtime.JointRuntime()
    pair.portal_url = "synthetic-connection"
    pair.portal_env = {"DATABASE_URL": pair.portal_url}
    pair.stack.close()
    assert not pair.portal_env
    assert not pair.portal_url


@pytest.fixture
def summary_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    consumers = []
    for configured in (backend_consumer(), second_consumer()):
        consumer = configured.model_dump(mode="json")
        for name in (
            "portal_to_backend_current_secret",
            "backend_to_portal_current_secret",
            "backend_to_portal_previous_secret",
        ):
            secret = getattr(configured, name)
            consumer[name] = secret.get_secret_value() if secret is not None else None
        consumers.append(consumer)
    consumer = consumers[1]
    monkeypatch.setenv("ANY766_RUN_DIR", str(tmp_path))
    monkeypatch.setenv("BACKEND_CONSUMERS", json.dumps(consumers))
    monkeypatch.setenv("ANY766_PORTAL_ORIGIN", "http://127.0.0.1:54321")
    module = importlib.import_module("tools.joint_paid_runtime.summary")
    monkeypatch.setattr(module, "RUN", tmp_path)
    monkeypatch.setattr(module, "CONSUMER", consumer)
    return module


@pytest.mark.parametrize("user_id", ["not-a-uuid", "user?override=1", "user#fragment"])
def test_summary_rejects_invalid_user_ids_before_outbound_io(
    summary_backend: ModuleType, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_client(**kwargs: object) -> None:
        raise AssertionError("invalid identity must not reach the Portal client")

    monkeypatch.setattr(summary_backend.httpx, "AsyncClient", unexpected_client)
    with TestClient(summary_backend.app) as client:
        response = client.get(
            "/internal/v1/usage/" + quote(user_id, safe=""),
            headers={"Authorization": "Bearer " + summary_backend.CONSUMER["portal_to_backend_current_secret"]},
        )
    assert response.status_code == 422


def test_summary_preserves_uuid_and_snapshot_path(summary_backend: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = "11111111-1111-4111-8111-111111111111"
    requests: list[httpx.Request] = []

    def snapshot(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"allowances": []})

    monkeypatch.setattr(
        summary_backend.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(snapshot)),
    )
    with TestClient(summary_backend.app) as client:
        response = client.get(
            f"/internal/v1/usage/{user_id}",
            headers={"Authorization": "Bearer " + summary_backend.CONSUMER["portal_to_backend_current_secret"]},
        )
    assert response.status_code == 200
    assert response.json()["user_id"] == user_id
    assert len(requests) == 1
    assert requests[0].url.path == f"/internal/v1/access-snapshots/{user_id}"
    assert dict(requests[0].url.params) == {"tenant_id": "anytoolai", "region": "ru"}
