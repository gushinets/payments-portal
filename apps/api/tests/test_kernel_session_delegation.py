"""Delegation HTTP/security tests with local SQLite; PostgreSQL races are separate."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import httpx
from collections.abc import AsyncIterator, Iterator
from typing import Any
from pydantic import SecretStr, ValidationError
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from app.core.database import SessionLocal
from app.composition.backend_consumers import initialize_backend_consumers
from app.composition.backend_introspection import BackendIntrospectionResources, backend_introspection_resources
from apps.api.tests.support.backend_consumers import backend_consumer, scg_consumer, second_consumer
from app.core.observability import JsonFormatter
from app.core.settings import Settings, settings
from app.domains.identity.backend_router import BackendExchangeResponse, BackendIntrospectionResponse
from app.domains.identity.services import backend_delegation as delegation
from app.domains.identity.services import delegation_cleanup as cleanup
from app.domains.identity.services.auth import validate_session
from app.http.backend_session_policy import BackendErrorResponse
from app.http.dependencies import get_backend_introspection_resources
from app.models import AuthSession, BackendSessionDelegation, User, UserStatus
from apps.api.tests.support.api import app, client, register_test_user, reset_api_database
from apps.api.tests.support.settings import override_settings
from apps.api.tests.support.paid_contracts import validate_contract

VERIFIER = "synthetic-pkce-verifier-" + "v" * 32
SERVICE_TOKEN = "synthetic-kernel-service-" + "s" * 32
PREVIOUS_TOKEN = "synthetic-old-service-" + "p" * 32
INTERNAL = "/internal/v1/backend-sessions/"


@pytest.fixture(autouse=True)
def isolated_delegation_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    reset_api_database()

    async def local_introspection() -> AsyncIterator[BackendIntrospectionResources]:
        async with backend_introspection_resources(settings, factory=SessionLocal) as reads:
            yield reads

    monkeypatch.setitem(app.dependency_overrides, get_backend_introspection_resources, local_introspection)
    with override_settings(
        settings,
        backend_consumers=(backend_consumer(), second_consumer()),
        paid_access_clock_skew_seconds=5,
    ):
        initialize_backend_consumers(settings, SessionLocal)
        yield


def issue(consumer_id: str = "platform-kernel") -> tuple[dict[str, Any], str]:
    token = register_test_user(email=consumer_id + "@example.com")
    with SessionLocal() as db:
        db.query(User).filter(
            User.email_normalized == consumer_id + "@example.com"
        ).one().email_verified_at = datetime.now(UTC)
        db.commit()
    auth = {
        "token": token,
        "user": client.get("/api/auth/session", headers={"Authorization": "Bearer " + token}).json()["user"],
    }
    response = client.post(
        "/api/backend-session-codes",
        json={
            "consumer_id": consumer_id,
            "code_challenge": delegation.pkce_challenge(VERIFIER),
            "code_challenge_method": "S256",
        },
        headers={"Authorization": "Bearer " + auth["token"]},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    validate_contract("code-response-v1", response.text)
    return auth, response.json()["code"]


def exchange(code: str, verifier: str = VERIFIER, *, service_token: str = SERVICE_TOKEN) -> httpx.Response:
    return client.post(
        INTERNAL + "exchange",
        json={"code": code, "code_verifier": verifier},
        headers={"Authorization": "Bearer " + service_token},
    )


def introspect(token: str, *, service_token: str = SERVICE_TOKEN) -> httpx.Response:
    return client.post(
        INTERNAL + "introspect", json={"access_token": token}, headers={"Authorization": "Bearer " + service_token}
    )


@pytest.mark.parametrize(
    "method,path,headers,status",
    [
        ("POST", "/api/backend-session-codes", {}, 401),
        ("POST", INTERNAL + "exchange", {"Authorization": "Bearer " + SERVICE_TOKEN}, 422),
        ("POST", INTERNAL + "introspect", {"Authorization": "Bearer " + SERVICE_TOKEN}, 422),
        (
            "GET",
            "/internal/v1/access-snapshots/00000000-0000-4000-8000-000000000001",
            {"Origin": "https://browser.example.test"},
            403,
        ),
    ],
)
def test_kernel_refusals_match_their_documented_error_response(
    method: str, path: str, headers: dict[str, str], status: int
) -> None:
    response = client.request(method, path, json={}, headers=headers)
    assert response.status_code == status
    assert BackendErrorResponse.model_validate(response.json()).model_dump() == response.json()
    schema_path = "/internal/v1/access-snapshots/{user_id}" if method == "GET" else path
    operation = client.app.openapi()["paths"][schema_path][method.lower()]
    assert operation["responses"][str(status)]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/BackendErrorResponse"
    }


def test_hashes_ttls_pkce_single_use_and_read_only_identity() -> None:
    auth, code = issue()
    assert len(code) == 43
    with SessionLocal() as db:
        row = db.query(BackendSessionDelegation).one()
        assert row.code_hash == delegation.credential_hash(code)
        assert row.code_hash != code
        assert 0 < (delegation.as_utc(row.code_expires_at) - datetime.now(UTC)).total_seconds() <= 60
    assert exchange(code, "w" * 43).status_code == 401
    response = exchange(code)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    validate_contract("exchange-response-v2", response.text)
    payload = response.json()
    assert set(payload) == {
        "schema_version",
        "consumer_id",
        "consumer_policy_revision",
        "token_type",
        "access_token",
        "user_id",
        "tenant_id",
        "region",
        "expires_at",
    }
    assert payload["user_id"] == auth["user"]["user_id"]
    assert exchange(code).status_code == 401
    commits = Mock()
    event.listen(SessionLocal, "after_commit", commits)
    try:
        read = introspect(payload["access_token"])
        assert read.status_code == 200
        assert read.headers["cache-control"] == "no-store"
        validate_contract("introspection-response-v2", read.text)
        assert set(read.json()) == {
            "schema_version",
            "consumer_id",
            "consumer_policy_revision",
            "user_id",
            "tenant_id",
            "region",
            "valid_until",
        }
        assert datetime.fromisoformat(read.json()["valid_until"]) == datetime.fromisoformat(
            payload["expires_at"]
        ) - timedelta(seconds=5)
        assert 0 < (datetime.fromisoformat(payload["expires_at"]) - datetime.now(UTC)).total_seconds() <= 1800
        with SessionLocal() as db:
            user, parent = validate_session(db, token=auth["token"], tenant_id="anytoolai", region="ru")
            row = db.query(BackendSessionDelegation).one()
            assert row.token_hash == delegation.credential_hash(payload["access_token"])
            assert parent.id == row.auth_session_id
            assert user.id == parent.user_id
        commits.assert_not_called()
    finally:
        event.remove(SessionLocal, "after_commit", commits)


def test_code_issuance_budget_survives_abandoned_code_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    start = datetime.now(UTC)
    monkeypatch.setattr(delegation, "utc_now", lambda: start)
    auth, _ = issue()
    request = {
        "consumer_id": "platform-kernel",
        "code_challenge": delegation.pkce_challenge(VERIFIER),
        "code_challenge_method": "S256",
    }
    headers = {"Authorization": "Bearer " + auth["token"]}
    # Background cleanup removes abandoned codes without refunding successful issuances.
    monkeypatch.setattr(delegation, "utc_now", lambda: start + timedelta(seconds=61.2))
    monkeypatch.setattr(cleanup, "utc_now", lambda: start + timedelta(seconds=61.2))
    cleanup.cleanup_batch(SessionLocal, tenant_id="anytoolai", region="ru")
    with SessionLocal() as db:
        assert db.query(BackendSessionDelegation).count() == 0
    for _ in range(59):
        response = client.post("/api/backend-session-codes", json=request, headers=headers)
        assert response.status_code == 200
    valid_code = response.json()["code"]
    for _ in range(2):
        refused = client.post("/api/backend-session-codes", json=request, headers=headers)
        assert refused.status_code == 429
        assert refused.json() == {"detail": {"code": "backend_session_rate_limited"}}
        assert refused.headers["Retry-After"] == "3539"
        assert refused.headers["Cache-Control"] == "no-store"
    # Existing credentials and parent session remain usable during the limit.
    assert exchange(valid_code).status_code == 200
    assert client.get("/api/auth/session", headers=headers).json()["authenticated"]
    monkeypatch.setattr(delegation, "utc_now", lambda: start + timedelta(seconds=3600))
    assert client.post("/api/backend-session-codes", json=request, headers=headers).status_code == 200


@pytest.mark.parametrize(
    "change", ["logout", "reset", "deactivated", "revoked", "parent_expired", "token_expired", "audience"]
)
def test_parent_authority_and_distinct_expiry(change: str) -> None:
    auth, code = issue()
    token = exchange(code).json()["access_token"]
    if change == "logout":
        assert client.post("/api/auth/logout", headers={"Authorization": "Bearer " + auth["token"]}).status_code == 200
    elif change == "reset":
        # The existing reset writer revokes every parent session.
        from app.domains.identity.services.password_reset import confirm_password_reset
        from app.models import MagicLinkPurpose, MagicLinkToken

        with SessionLocal() as db:
            user = db.query(User).one()
            db.add(
                MagicLinkToken(
                    user_id=user.id,
                    email_normalized=user.email_normalized,
                    tenant_id=user.tenant_id,
                    region=user.region,
                    token_hash=delegation.credential_hash("synthetic-reset-token"),
                    purpose=MagicLinkPurpose.PASSWORD_RESET,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
            db.commit()
            confirm_password_reset(
                db,
                token="synthetic-reset-token",
                password="Changed-password-123!",
                tenant_id=user.tenant_id,
                region=user.region,
            )
    else:
        with SessionLocal() as db:
            row = db.query(BackendSessionDelegation).one()
            parent = db.query(AuthSession).one()
            if change == "deactivated":
                db.query(User).one().status = UserStatus.INACTIVE
            elif change == "revoked":
                parent.revoked_at = datetime.now(UTC)
            elif change == "parent_expired":
                parent.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            elif change == "token_expired":
                row.token_expires_at = datetime.now(UTC)
            else:
                row.consumer_id = "foreign-audience"
            db.commit()
    response = introspect(token)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == (
        "backend_delegation_expired" if change == "token_expired" else "backend_parent_authority_invalid"
    )


@pytest.mark.parametrize("change", ["expired", "audience", "scope", "parent_revoked"])
def test_exchange_rechecks_code_and_parent(change: str) -> None:
    _, code = issue()
    with SessionLocal() as db:
        row = db.query(BackendSessionDelegation).one()
        if change == "expired":
            row.code_expires_at = datetime.now(UTC)
        elif change == "audience":
            row.consumer_id = "foreign-audience"
        elif change == "scope":
            db.query(User).one().status = UserStatus.INACTIVE
        else:
            db.query(AuthSession).one().revoked_at = datetime.now(UTC)
        db.commit()
    assert exchange(code).status_code == 401


def test_parent_deadline_caps_token_and_expiry_is_checked_after_locks() -> None:
    _, code = issue()
    deadline = datetime.now(UTC) + timedelta(minutes=2)
    with SessionLocal() as db:
        db.query(AuthSession).one().expires_at = deadline
        db.commit()
    assert datetime.fromisoformat(exchange(code).json()["expires_at"]) == deadline


@pytest.mark.parametrize("operation", ["exchange", "introspect"])
def test_service_rotation_scope_permission_and_browser_refusal(operation: str) -> None:
    path = INTERNAL + operation
    payload = {"code": "c" * 43, "code_verifier": VERIFIER} if operation == "exchange" else {"access_token": "t" * 43}
    for token in (SERVICE_TOKEN, PREVIOUS_TOKEN):
        assert client.post(path, json=payload, headers={"Authorization": "Bearer " + token}).status_code == 401
    for headers in (
        {},
        {"Authorization": "Bearer wrong"},
        [("Authorization", "Bearer " + SERVICE_TOKEN), ("Authorization", "Bearer " + SERVICE_TOKEN)],
    ):
        result = client.post(path, json=payload, headers=headers)
        assert result.status_code == 401
        assert result.json()["detail"]["code"] == "service_unauthorized"
    for method in ("POST", "OPTIONS"):
        response = client.request(
            method,
            path,
            json=payload,
            headers={
                "Origin": "http://localhost:3000",
                "Authorization": "Bearer " + SERVICE_TOKEN,
                "Access-Control-Request-Method": "POST",
            },
        )
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers
        assert response.headers["cache-control"] == "no-store"
    for query in ("?region=eu", "?tenant_id=foreign", "?region=ru&region=ru"):
        assert (
            client.post(path + query, json=payload, headers={"Authorization": "Bearer " + SERVICE_TOKEN}).status_code
            == 403
        )
    with override_settings(settings, backend_consumers=(backend_consumer(permissions=[]),)):
        assert client.post(path, json=payload, headers={"Authorization": "Bearer " + SERVICE_TOKEN}).status_code == 403
    with override_settings(settings, backend_consumers=(backend_consumer(backend_to_portal_previous_secret=None),)):
        assert (
            client.post(path, json=payload, headers={"Authorization": "Bearer " + PREVIOUS_TOKEN}).json()["detail"][
                "code"
            ]
            == "service_unauthorized"
        )


def test_dependency_errors_and_secret_canaries(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    auth, code = issue()
    secret = exchange(code).json()["access_token"]
    with override_settings(settings, paid_access_clock_skew_seconds=None):
        assert introspect(secret).status_code == 503
    with override_settings(settings, backend_consumers=()):
        assert introspect(secret).status_code == 503
    monkeypatch.setattr(
        "app.domains.identity.services.backend_delegation.read_delegation",
        Mock(side_effect=OperationalError("SELECT " + secret, {}, Exception(secret))),
    )
    assert introspect(secret).status_code == 503
    for path, body in (
        (INTERNAL + "exchange", {"code": code, "code_verifier": secret + "!"}),
        (INTERNAL + "introspect", {"access_token": secret, "extra": secret}),
        ("/api/backend-session-codes", {"code_challenge": secret, "code_challenge_method": "plain"}),
    ):
        response = client.post(path, json=body, headers={"Authorization": "Bearer " + SERVICE_TOKEN})
        assert response.status_code == 422
        assert secret not in response.text and code not in response.text
    assert all(value not in caplog.text for value in (auth["token"], code, secret, SERVICE_TOKEN))


@pytest.mark.parametrize(
    "overrides",
    [
        {"backend_to_portal_current_secret": "short"},
        {"backend_to_portal_previous_secret": SERVICE_TOKEN},
        {"portal_to_backend_current_secret": SERVICE_TOKEN},
        {"permissions": ["unknown:permission"]},
        {"consumer_policy_revision": True},
        {"consumer_policy_revision": 0},
        {"callback_url": "https://evil.invalid/callback"},
    ],
)
def test_invalid_receiver_configuration(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        backend_consumer(**overrides)


@pytest.mark.parametrize("consumer_factory", [backend_consumer, second_consumer])
def test_independent_consumer_and_rotation_cannot_redeem_or_introspect_foreign_authority(consumer_factory) -> None:
    consumer = consumer_factory()
    foreign = second_consumer() if consumer.consumer_id == "platform-kernel" else backend_consumer()
    auth, code = issue(consumer.consumer_id)
    body = {"code": code, "code_verifier": VERIFIER}
    for secret in (foreign.backend_to_portal_current_secret, foreign.backend_to_portal_previous_secret):
        response = client.post(
            INTERNAL + "exchange", json=body, headers={"Authorization": "Bearer " + secret.get_secret_value()}
        )
        assert response.status_code == 401
    response = client.post(
        INTERNAL + "exchange",
        json=body,
        headers={
            "Authorization": "Bearer " + consumer.backend_to_portal_previous_secret.get_secret_value(),
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["consumer_id"] == consumer.consumer_id
    assert result["consumer_policy_revision"] == 1
    assert result["user_id"] == auth["user"]["user_id"]
    for other in (consumer, foreign):
        for secret in (other.backend_to_portal_current_secret, other.backend_to_portal_previous_secret):
            read = client.post(
                INTERNAL + "introspect",
                json={"access_token": result["access_token"]},
                headers={
                    "Authorization": "Bearer " + secret.get_secret_value(),
                },
            )
            assert read.status_code == (200 if other == consumer else 401)
            assert read.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "policy_change",
    [
        {"allowed_products": ["proposal_ai"]},
        {"permissions": ["backend-session:exchange", "backend-session:introspect"]},
        {"technical_source_id": "replacement-source"},
    ],
)
def test_policy_guard_rejects_reused_digest_and_rollback_and_stale_process(policy_change: dict) -> None:
    from app.infrastructure.queries.backend_policies import BackendPolicyConflict
    from app.models import BackendConsumerPolicy

    _, code = issue()
    token = exchange(code).json()["access_token"]
    original = settings.backend_consumers
    changed = backend_consumer(**policy_change)
    for invalid in (changed, backend_consumer(consumer_policy_revision=1, allowed_products=["brief_decoder"])):
        with override_settings(settings, backend_consumers=(invalid, second_consumer())):
            with pytest.raises(BackendPolicyConflict):
                initialize_backend_consumers(settings, SessionLocal)
            assert introspect(token).status_code == 503
            with SessionLocal() as db:
                rows = db.query(BackendConsumerPolicy).all()
                assert all(row.snapshot_delivery_enabled for row in rows)
    newer = backend_consumer(consumer_policy_revision=2, **policy_change)
    with override_settings(settings, backend_consumers=(newer, second_consumer())):
        initialize_backend_consumers(settings, SessionLocal)
        assert introspect(token).json()["consumer_policy_revision"] == 2
    # The old process still holds P1 settings, but cannot serve authority after P2 committed.
    assert settings.backend_consumers == original
    assert introspect(token).status_code == 503
    with pytest.raises(BackendPolicyConflict):
        initialize_backend_consumers(settings, SessionLocal)
    with SessionLocal() as db:
        row = db.get(BackendConsumerPolicy, ("platform-kernel", "anytoolai", "ru"))
        assert (row.consumer_policy_revision, row.policy_digest) == (2, newer.policy_digest)


def test_rotation_and_callback_changes_preserve_policy_digest_and_paid_revision() -> None:
    original = backend_consumer()
    rotated = backend_consumer(
        backend_to_portal_current_secret="rotated-synthetic-" + "r" * 32,
        callback_url="https://kernel.example.test/new-callback",
    )
    assert original.policy_digest == rotated.policy_digest
    with override_settings(settings, backend_consumers=(rotated, second_consumer())):
        initialize_backend_consumers(settings, SessionLocal)
    from app.models import PaidAccessState

    with SessionLocal() as db:
        assert db.query(PaidAccessState).count() == 0


@pytest.mark.parametrize("change", ["duplicate_id", "duplicate_product", "shared_secret", "foreign_scope"])
def test_consumer_registry_rejects_ambiguous_authority(change: str) -> None:
    first, second = backend_consumer(), second_consumer()
    if change == "duplicate_id":
        second = second.model_copy(update={"consumer_id": first.consumer_id})
    elif change == "duplicate_product":
        second = second.model_copy(update={"allowed_products": first.allowed_products})
    elif change == "shared_secret":
        second = second.model_copy(update={"backend_to_portal_previous_secret": first.backend_to_portal_current_secret})
    else:
        second = second.model_copy(update={"region": "eu"})
    with pytest.raises(ValidationError):
        Settings.model_validate({**settings.model_dump(), "backend_consumers": (first, second)})


@pytest.mark.parametrize("direction", ["portal_to_backend", "backend_to_portal"])
def test_scg_registry_rejects_cross_direction_rotation_keys(
    direction: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """B01: validate the deployment JSON and redact both directions."""
    scg, neighbor = (
        scg_consumer(),
        second_consumer(portal_to_backend_previous_secret="synthetic-summary-previous-outgoing-" + "p" * 32),
    )
    registry = []
    secrets = []
    for consumer in (scg, neighbor):
        record = consumer.model_dump(mode="json")
        for field, value in consumer.model_dump().items():
            if isinstance(value, SecretStr):
                record[field] = value.get_secret_value()
                secrets.append(record[field])
        registry.append(record)
    marker = "synthetic-registry-canary"
    registry[0]["callback_url"] += "/" + marker
    monkeypatch.setenv("BACKEND_CONSUMERS", json.dumps(registry))
    assert tuple(item.consumer_id for item in Settings().backend_consumers) == (scg.consumer_id, neighbor.consumer_id)

    opposite = {"portal_to_backend": "backend_to_portal", "backend_to_portal": "portal_to_backend"}
    registry[0][direction + "_current_secret"] = registry[1][opposite[direction] + "_previous_secret"]
    raw = json.dumps(registry)
    monkeypatch.setenv("BACKEND_CONSUMERS", raw)
    with pytest.raises(ValidationError, match="Backend consumer credentials must not overlap") as error:
        Settings()
    formatter = JsonFormatter()
    evidence = str(error.value) + caplog.text + "".join(formatter.format(record) for record in caplog.records)
    assert all(value not in evidence for value in (marker, raw, *secrets))


def test_scg_can_delegate_before_manifest_publication() -> None:
    """B08: direction and audience refusals leave the code usable by SCG."""
    scg, neighbor = scg_consumer(), second_consumer()
    incoming = scg.backend_to_portal_current_secret.get_secret_value()
    outgoing = scg.portal_to_backend_current_secret.get_secret_value()
    foreign = neighbor.backend_to_portal_current_secret.get_secret_value()
    with override_settings(settings, backend_consumers=(scg, neighbor)):
        initialize_backend_consumers(settings, SessionLocal)
        auth, code = issue(scg.consumer_id)
        for secret, error in ((outgoing, "service_unauthorized"), (foreign, "backend_session_code_invalid")):
            response = exchange(code, service_token=secret)
            assert response.status_code == 401
            assert response.json() == {"detail": {"code": error}}

        response = exchange(code, service_token=incoming)
        assert response.status_code == 200
        result = response.json()
        assert result["schema_version"] == 2
        assert result["consumer_id"] == scg.consumer_id
        assert result["user_id"] == auth["user"]["user_id"]
        assert introspect(result["access_token"], service_token=incoming).status_code == 200
        refused = introspect(result["access_token"], service_token=foreign)
        assert refused.status_code == 401
        assert refused.json() == {"detail": {"code": "backend_parent_authority_invalid"}}


@pytest.mark.parametrize(
    "field,suffix",
    [
        ("backend_base_url", "https://scg.example.test/api"),
        ("callback_url", "https://scg.example.test:8443/portal-session/callback"),
        ("callback_url", "https://synthetic-user@scg.example.test/portal-session/callback"),
        ("callback_url", "https://scg.example.test/portal-session/callback?next=x"),
        ("callback_url", "https://scg.example.test/portal-session/callback#x"),
        ("callback_url", "http://scg.example.test/portal-session/callback"),
    ],
)
def test_scg_consumer_url_boundaries(field: str, suffix: str) -> None:
    """B02: use a canonical pair and hide each invalid URL."""
    assert scg_consumer().callback_url == "https://scg.example.test/portal-session/callback"
    with pytest.raises(ValidationError) as error:
        scg_consumer(**{field: suffix})
    assert suffix not in str(error.value)


def test_scg_registration_respects_registry_capacity() -> None:
    """B03: accept the last slot and reject overflow."""
    existing = tuple(
        second_consumer(
            consumer_id=f"existing-{index}",
            technical_source_id=f"existing-{index}",
            allowed_products=[f"existing_{index}"],
            backend_to_portal_current_secret=f"synthetic-incoming-{index}-" + "i" * 32,
            backend_to_portal_previous_secret=None,
            portal_to_backend_current_secret=f"synthetic-outgoing-{index}-" + "o" * 32,
        )
        for index in range(16)
    )
    scg = scg_consumer()
    full = Settings(backend_consumers=(*existing[:15], scg))
    assert full.backend_consumers == (*existing[:15], scg)
    with pytest.raises(ValidationError, match="at most 16 items"):
        Settings(backend_consumers=(*existing, scg))


@pytest.mark.parametrize("end", ["logout", "revoked", "deadline"])
def test_scg_delegation_keeps_deadline_across_policy_change(end: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """B10: read the new policy through the same delegation until authority ends."""
    now = datetime.now(UTC)
    monkeypatch.setattr(delegation, "utc_now", lambda: now)
    scg = scg_consumer()
    incoming = scg.backend_to_portal_current_secret.get_secret_value()
    with override_settings(settings, backend_consumers=(scg,)):
        initialize_backend_consumers(settings, SessionLocal)
        auth, code = issue(scg.consumer_id)
        exchanged = exchange(code, service_token=incoming)
        assert exchanged.status_code == 200
        token = exchanged.json()["access_token"]
        initial = introspect(token, service_token=incoming)
        assert initial.status_code == 200
        original = initial.json()
        assert original["consumer_policy_revision"] == 1

    now += timedelta(minutes=1)
    updated = scg_consumer(consumer_policy_revision=2, allowed_products=["scope_creep_guard"])
    with override_settings(settings, backend_consumers=(updated,)):
        initialize_backend_consumers(settings, SessionLocal)
        current = introspect(token, service_token=incoming)
        assert current.status_code == 200
        assert current.json() == {**original, "consumer_policy_revision": 2}
        assert current.json()["user_id"] == auth["user"]["user_id"]
        assert current.json()["consumer_id"] == scg.consumer_id

        if end == "logout":
            logout = client.post("/api/auth/logout", headers={"Authorization": "Bearer " + auth["token"]})
            assert logout.status_code == 200
        elif end == "revoked":
            with SessionLocal.begin() as db:
                db.query(AuthSession).one().revoked_at = now
        else:
            now = datetime.fromisoformat(original["valid_until"])
            with SessionLocal() as db:
                assert db.query(AuthSession).one().expires_at.replace(tzinfo=UTC) > now

        refused = introspect(token, service_token=incoming)
        assert refused.status_code == 401
        error = "backend_delegation_expired" if end == "deadline" else "backend_parent_authority_invalid"
        assert refused.json() == {"detail": {"code": error}}


def test_callback_body_tampering_and_unknown_consumer_are_refused() -> None:
    auth, _ = issue()
    payload = {
        "consumer_id": "platform-kernel",
        "code_challenge": delegation.pkce_challenge(VERIFIER),
        "code_challenge_method": "S256",
    }
    for extra in ("callback", "callback_url", "redirect_uri"):
        response = client.post(
            "/api/backend-session-codes",
            json={**payload, extra: "https://evil.invalid"},
            headers={"Authorization": "Bearer " + auth["token"]},
        )
        assert response.status_code == 422
    response = client.post(
        "/api/backend-session-codes",
        json={**payload, "consumer_id": "unknown"},
        headers={"Authorization": "Bearer " + auth["token"]},
    )
    assert response.status_code == 403
    assert client.post("/api/kernel-session-codes", json=payload).status_code == 404


def test_openapi_documents_distinct_bearers_secret_body_and_real_identity_routes() -> None:
    schema = client.app.openapi()
    schemes = schema["components"]["securitySchemes"]
    assert {"PortalUserBearer", "BackendServiceBearer"} <= schemes.keys()
    for path, scheme in (
        ("/api/backend-session-codes", "PortalUserBearer"),
        (INTERNAL + "exchange", "BackendServiceBearer"),
        (INTERNAL + "introspect", "BackendServiceBearer"),
    ):
        operation = schema["paths"][path]["post"]
        assert operation["security"] == [{scheme: []}]
        assert "no-store" in operation["description"]
        assert operation["summary"]
        request_schema = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]
        response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[
            1
        ]
        assert schema["components"]["schemas"][request_schema]["examples"]
        assert schema["components"]["schemas"][response_schema]["examples"]
    operation = schema["paths"][INTERNAL + "introspect"]["post"]
    assert "access_token body" in operation["description"]
    assert schema["components"]["schemas"]["BackendIntrospectionRequest"]["required"] == ["access_token"]
    assert "/internal/v1/kernel-sessions/exchange" not in schema["paths"]


@pytest.mark.parametrize(
    "operation,contract,model,deadline",
    [
        ("exchange", "exchange", BackendExchangeResponse, "expires_at"),
        ("introspect", "introspection", BackendIntrospectionResponse, "valid_until"),
    ],
)
def test_v2_delegation_response_contract(
    operation: str,
    contract: str,
    model: type[BackendExchangeResponse] | type[BackendIntrospectionResponse],
    deadline: str,
) -> None:
    """A01–A02: required literals and strict, closed V2 responses."""
    root = Path(__file__).resolve().parents[3] / "docs"
    historical = json.loads(
        (root / f"contracts/portal-kernel-paid/schemas/{contract}-response-v2.schema.json").read_text()
    )
    export = json.loads((root / "generated/openapi.json").read_text())
    for spec in (app.openapi(), export):
        response = spec["paths"][INTERNAL + operation]["post"]["responses"]["200"]
        name = response["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        schema = spec["components"]["schemas"][name]
        assert set(schema["required"]) == set(historical["required"])
        assert schema["additionalProperties"] is False
        for field, keywords in historical["properties"].items():
            assert keywords.items() <= schema["properties"][field].items()
        assert schema["properties"]["consumer_policy_revision"]["maximum"] == 2**53 - 1

    sample = app.openapi()["components"]["schemas"][model.__name__]["examples"][0]
    model.model_validate_json(json.dumps(sample))
    for literal in {"schema_version", "token_type"} & sample.keys():
        with pytest.raises(ValidationError):
            model.model_validate_json(json.dumps({key: value for key, value in sample.items() if key != literal}))
    invalid = {
        "unexpected": [1],
        "schema_version": [True, 2.0, "2", 3],
        "consumer_id": [""],
        "tenant_id": [""],
        "region": [""],
        "user_id": ["not-a-uuid", "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"],
        deadline: ["2026-11-09T04:30:00+03:00", "2026-02-30T00:00:00Z"],
        "consumer_policy_revision": [0, 2**53, True, 1.0, "1"],
    }
    if operation == "exchange":
        invalid.update(access_token=["x" * 42, "x" * 513], token_type=["bearer"])
    for field, values in invalid.items():
        for value in values:
            with pytest.raises(ValidationError):
                model.model_validate_json(json.dumps({**sample, field: value}))


@pytest.mark.parametrize(
    "operation,contract,body",
    [
        ("exchange", "exchange", {"code": "c" * 43, "code_verifier": VERIFIER}),
        ("introspect", "introspection", {"access_token": "t" * 43}),
    ],
)
def test_v1_delegation_request_contract(operation: str, contract: str, body: dict[str, str]) -> None:
    """A03: V1 bodies and existing response/auth policy."""
    root = Path(__file__).resolve().parents[3] / "docs"
    historical = json.loads(
        (root / f"contracts/portal-kernel-paid/schemas/{contract}-request-v1.schema.json").read_text()
    )
    for spec in (app.openapi(), json.loads((root / "generated/openapi.json").read_text())):
        route = spec["paths"][INTERNAL + operation]["post"]
        name = route["requestBody"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        schema = spec["components"]["schemas"][name]
        assert set(schema["required"]) == set(historical["required"]) == set(body)
        assert schema["additionalProperties"] is False
        for field, keywords in historical["properties"].items():
            assert keywords.items() <= schema["properties"][field].items()
        assert route["security"] == [{"BackendServiceBearer": []}]
        assert set(route["responses"]) == {"200", "401", "403", "422", "503"}
    for addition in ({"schema_version": 1}, {"consumer_id": "platform-kernel"}):
        response = client.post(
            INTERNAL + operation, headers={"Authorization": "Bearer " + SERVICE_TOKEN}, json=body | addition
        )
        assert response.status_code == 422
        assert response.json() == {"detail": {"code": "backend_session_request_invalid"}}
        assert response.headers["cache-control"] == "no-store"
    response = client.post(INTERNAL + operation, json=body)
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["www-authenticate"] == "Bearer"


def test_second_consumer_cannot_read_snapshot_without_explicit_permission() -> None:
    consumer = second_consumer(permissions=["backend-session:exchange", "backend-session:introspect"])
    with override_settings(settings, backend_consumers=(backend_consumer(), consumer)):
        response = client.get(
            "/internal/v1/access-snapshots/00000000-0000-4000-8000-000000000001?tenant_id=anytoolai&region=ru",
            headers={"Authorization": "Bearer " + consumer.backend_to_portal_current_secret.get_secret_value()},
        )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "access_snapshot_forbidden"


@pytest.mark.parametrize("stage", ["issue", "exchange", "introspect"])
def test_unverified_parent_cannot_delegate_identity(stage: str) -> None:
    if stage == "issue":
        token = register_test_user(email="unverified@example.com")
        response = client.post(
            "/api/backend-session-codes",
            json={
                "consumer_id": "platform-kernel",
                "code_challenge": delegation.pkce_challenge(VERIFIER),
                "code_challenge_method": "S256",
            },
            headers={"Authorization": "Bearer " + token},
        )
    else:
        _, code = issue()
        access_token = exchange(code).json()["access_token"] if stage == "introspect" else None
        with SessionLocal() as db:
            db.query(User).one().email_verified_at = None
            db.commit()
        response = exchange(code) if stage == "exchange" else introspect(access_token)
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "backend_parent_authority_invalid"
