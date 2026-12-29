"""Offline example of the application responsibilities around the Portal SDK."""

import asyncio
import json
import re
import secrets
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from importlib.metadata import version
from urllib.parse import parse_qs, urlsplit

import httpx

from payments_portal_sdk import (
    AuthorizationAttempt,
    DelegatedGrant,
    PortalClient,
    PortalCodeInvalid,
    PortalSessionExpired,
    PortalSessionRevoked,
    PortalUnavailable,
    VerifiedOwner,
)

OwnerKey = tuple[str, str, str, str]
_REFUSALS = (PortalCodeInvalid, PortalSessionExpired, PortalSessionRevoked)
_STATE = re.compile(r"[A-Za-z0-9_-]{43}")


class LoginRequired(Exception):
    """Map to 401 and require a fresh authorization."""


@dataclass(frozen=True)
class Pending:
    authorization: AuthorizationAttempt = field(repr=False)
    expires: datetime
    target: str


@dataclass(frozen=True)
class Session:
    local_id: str = field(repr=False)
    grant: DelegatedGrant
    expires: datetime


def owner_key(owner: VerifiedOwner) -> OwnerKey:
    return owner.consumer_id, owner.tenant_id, owner.region, str(owner.user_id)


def local_target(target: str) -> str:
    if not re.fullmatch(r"/(?!/)[^\\#\x00-\x20\x7f]*", target) or len(target) > 512:
        return "/"
    if any(
        key.lower() in {"code", "state", "token", "password", "code_verifier"}
        for key in parse_qs(urlsplit(target).query, keep_blank_values=True)
    ):
        return "/"
    return target


class Application:
    """Single-process example. Use a transaction and durable owner floors in production."""

    def __init__(
        self,
        portal: PortalClient,
        clock: Callable[[], datetime],
        *,
        session_ttl: timedelta = timedelta(minutes=30),
    ) -> None:
        self.portal = portal
        self.clock = clock
        self.session_ttl = session_ttl
        self.attempts: dict[str, Pending] = {}
        self.sessions: dict[str, Session] = {}
        self.revisions: dict[OwnerKey, int] = {}
        self.generations: dict[str, str] = {}

    def begin(self, browser: str, target: str) -> str:
        authorization = self.portal.begin()
        self.generations[browser] = authorization.state
        self.attempts[browser] = Pending(authorization, self.clock() + timedelta(minutes=5), local_target(target))
        return authorization.authorize_url

    def logout(self, browser: str) -> None:
        self.generations.pop(browser, None)
        self.attempts.pop(browser, None)
        self.sessions.pop(browser, None)

    async def complete(self, browser: str, fragment: str, clear_fragment: Callable[[], None]) -> str:
        clear_fragment()
        pending = self.attempts.get(browser)
        try:
            parts = parse_qs(fragment.removeprefix("#"), keep_blank_values=True, max_num_fields=2, strict_parsing=True)
        except ValueError:
            parts = {}
        if (
            pending is None
            or self.clock() >= pending.expires
            or set(parts) != {"state", "code"}
            or len(parts["state"]) != 1
            or len(parts["code"]) != 1
            or not _STATE.fullmatch(parts["state"][0])
            or not secrets.compare_digest(pending.authorization.state, parts["state"][0])
        ):
            raise LoginRequired("portal_login_required")
        # Consume atomically with the browser/state check before sending the single-use code.
        del self.attempts[browser]
        grant = None
        try:
            grant = await self.portal.exchange(parts["code"][0], pending.authorization.code_verifier)
        except _REFUSALS:
            pass
        if self.generations.get(browser) != pending.authorization.state or grant is None:
            raise LoginRequired("portal_login_required")
        self.observe(grant.owner)
        now = self.clock()
        if now >= grant.owner.valid_until:
            raise LoginRequired("portal_login_required")
        self.sessions[browser] = Session(secrets.token_urlsafe(32), grant, now + self.session_ttl)
        return pending.target

    async def read[T](self, browser: str, local_id: str | None, handler: Callable[[VerifiedOwner], T]) -> T:
        session = self.sessions.get(browser)
        if (
            session is None
            or not local_id
            or not local_id.isascii()
            or not secrets.compare_digest(session.local_id, local_id)
        ):
            raise LoginRequired("portal_login_required")
        generation = self.generations.get(browser)
        owner = None
        try:
            owner = await self.portal.introspect(session.grant.credential)
        except _REFUSALS:
            pass
        if self.sessions.get(browser) is not session or self.generations.get(browser) != generation:
            raise LoginRequired("portal_login_required")
        if owner is None:
            self.logout(browser)
            raise LoginRequired("portal_login_required")
        if owner_key(owner) != owner_key(session.grant.owner):
            raise PortalUnavailable("portal_identity_unavailable")
        self.observe(owner)
        if self.clock() >= min(session.expires, session.grant.owner.valid_until, owner.valid_until):
            self.logout(browser)
            raise LoginRequired("portal_login_required")
        return handler(owner)

    def observe(self, owner: VerifiedOwner) -> None:
        try:
            self.commit_revision(owner_key(owner), owner.consumer_policy_revision)
            return
        except OSError:
            pass
        raise PortalUnavailable("portal_identity_unavailable")

    def commit_revision(self, key: OwnerKey, revision: int) -> None:
        # In a database, compare and commit under the same scoped owner lock.
        if revision < self.revisions.get(key, 0):
            raise PortalUnavailable("portal_identity_unavailable")
        self.revisions[key] = revision


async def demonstration() -> None:
    scope = {"consumer_id": "platform-kernel", "tenant_id": "anytoolai", "region": "ru"}
    api_origin = "https://api.example.test"
    prefix = "/internal/v1/backend-sessions/"
    token = "synthetic-never-a-credential-" + "D" * 43
    code = "B" * 43
    base = {
        "schema_version": 2,
        **scope,
        "user_id": "11111111-1111-4111-8111-111111111111",
        "consumer_policy_revision": 1,
    }
    calls = []

    def synthetic_http(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == api_origin + request.url.path
        assert request.method == "POST"
        calls.append(request.url.path)
        if request.url.path == prefix + "exchange":
            assert json.loads(request.content) == {"code": code, "code_verifier": saved_verifier}
            return httpx.Response(
                200,
                json={
                    **base,
                    "token_type": "Bearer",
                    "access_token": token,
                    "expires_at": "2026-11-09T04:30:00Z",
                },
            )
        assert request.url.path == prefix + "introspect"
        assert json.loads(request.content) == {"access_token": token}
        if not available:
            return httpx.Response(503, json={"detail": {"code": "backend_session_unavailable"}})
        return httpx.Response(200, json={**base, "valid_until": "2026-11-09T04:29:55Z"})

    async with PortalClient(
        api_url=api_origin,
        authorize_url="https://portal.example/ru/backend/authorize",
        service_key="synthetic-service-key",
        **scope,
        transport=httpx.MockTransport(synthetic_http),
    ) as portal:
        app = Application(portal, lambda: datetime.fromisoformat("2026-11-09T04:00:00Z"))
        browser = secrets.token_urlsafe(32)
        state = parse_qs(urlsplit(app.begin(browser, "/history")).query)["state"][0]
        saved_verifier = app.attempts[browser].authorization.code_verifier
        fragment = f"#code={code}&state={state}"

        def clear_fragment() -> None:
            nonlocal fragment
            fragment = ""

        available = True
        assert await app.complete(browser, fragment, clear_fragment) == "/history"
        assert not fragment
        session = app.sessions[browser]
        cookie = session.local_id
        available = False
        try:
            await app.read(browser, cookie, lambda _: None)
        except PortalUnavailable:
            assert app.sessions[browser] is session
        else:
            raise AssertionError("an unavailable dependency must block protected work")
        available = True
        assert await app.read(browser, cookie, owner_key) == (*scope.values(), base["user_id"])
        assert calls == [prefix + "exchange"] + [prefix + "introspect"] * 3
        app.logout(browser)
    print("Verified sign-in, fresh introspection, outage recovery and logout")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] != version("payments-portal-sdk"):
        raise SystemExit("Installed payments-portal-sdk version does not match the expected version")
    asyncio.run(demonstration())
