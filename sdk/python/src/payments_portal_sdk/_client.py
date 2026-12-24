from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import math
import re
import secrets
import zlib
from contextvars import ContextVar
from dataclasses import replace
from http.cookiejar import DefaultCookiePolicy
from types import TracebackType
from urllib.parse import urlencode, urlsplit

import httpx

from . import _wire
from ._wire import (
    AuthorizationAttempt,
    DelegatedGrant,
    PortalCodeInvalid,
    PortalCredential,
    PortalSessionExpired,
    PortalSessionRevoked,
    PortalUnavailable,
    VerifiedOwner,
)

_EXCHANGE = "/internal/v1/backend-sessions/exchange"
_INTROSPECT = "/internal/v1/backend-sessions/introspect"
_MAX_RESPONSE_BYTES = 16_384
_SERVICE_KEY = re.compile(r"[A-Za-z0-9._~+/-]+=*")
_PRIVATE_IO = ContextVar("portal_private_io", default=False)


def _allow_diagnostic(record: logging.LogRecord) -> bool:
    return not _PRIVATE_IO.get()


def _url(value: str, *, origin_only: bool, loopback: bool) -> str:
    try:
        parts = urlsplit(value)
        _ = parts.port
        local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (
            (parts.scheme == "https" or (parts.scheme == "http" and local and loopback))
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not any(char in value for char in "?#\\")
            and not any(ord(char) < 33 or ord(char) == 127 for char in value)
            and (parts.path in {"", "/"} if origin_only else parts.path.endswith("/backend/authorize"))
        )
        if valid:
            normalized = httpx.URL(value)
            if normalized.raw_host == parts.hostname.encode("idna"):
                return str(normalized).rstrip("/") if origin_only else str(normalized)
    except (ValueError, TypeError, AttributeError, UnicodeError, httpx.InvalidURL):
        pass
    raise ValueError("invalid Portal URL")


class _RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie: object, request: object) -> bool:
        return False


async def _bounded_body(response: httpx.Response) -> bytearray:
    if response.is_stream_consumed:
        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        return bytearray(response.content)
    encoding = response.headers.get("content-encoding", "identity").lower().strip()
    if encoding not in {"identity", "gzip"}:
        raise ValueError("unsupported content encoding")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    raw = bytearray()
    async for chunk in response.aiter_raw():
        if decoder is not None:
            chunk = decoder.decompress(chunk, _MAX_RESPONSE_BYTES + 1 - len(raw))
            if decoder.unused_data:
                raise ValueError("unexpected data after gzip member")
        if len(raw) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        raw.extend(chunk)
    if decoder is not None and not decoder.eof:
        raise ValueError("incomplete gzip response")
    return raw


class PortalClient:
    """Provide one server-side client per configured Portal consumer."""

    def __init__(
        self,
        *,
        api_url: str,
        authorize_url: str,
        service_key: str,
        consumer_id: str,
        tenant_id: str,
        region: str,
        exchange_timeout: float = 5.0,
        introspect_timeout: float = 2.0,
        allow_loopback_http: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._scope = {"consumer_id": consumer_id, "tenant_id": tenant_id, "region": region}
        if any(not isinstance(value, str) or not value.strip() for value in self._scope.values()):
            raise ValueError("invalid Portal scope")
        if not _wire.matches(_SERVICE_KEY, service_key):
            raise ValueError("invalid Portal service key")
        if any(
            type(value) not in (int, float) or not math.isfinite(value) or value <= 0
            for value in (exchange_timeout, introspect_timeout)
        ):
            raise ValueError("invalid Portal timeout")
        self._authorize_url = _url(authorize_url, origin_only=False, loopback=allow_loopback_http)
        self._exchange_timeout = exchange_timeout
        self._introspect_timeout = introspect_timeout
        self._client = httpx.AsyncClient(
            base_url=_url(api_url, origin_only=True, loopback=allow_loopback_http),
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            verify=True,
            headers={
                "Authorization": f"Bearer {service_key}",
                "Accept": "application/json",
                "Accept-Encoding": "gzip, identity",
            },
        )
        self._client.cookies.jar.set_policy(_RejectCookies())
        # HTTPX logs reason phrases and httpcore logs response headers and transport errors.
        for name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2"):
            logging.getLogger(name).addFilter(_allow_diagnostic)

    def begin(self) -> AuthorizationAttempt:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        query = urlencode(
            {
                "consumer_id": self._scope["consumer_id"],
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return AuthorizationAttempt(state, verifier, challenge, f"{self._authorize_url}?{query}")

    async def exchange(self, code: str, code_verifier: str) -> DelegatedGrant:
        if not _wire.matches(_wire.CODE, code) or not _wire.matches(_wire.VERIFIER, code_verifier):
            raise PortalCodeInvalid("backend_session_code_invalid")
        owner, credential = await self._request(_EXCHANGE, {"code": code, "code_verifier": code_verifier})
        assert credential is not None
        verified = await self.introspect(credential)
        if verified.user_id != owner.user_id or verified.consumer_policy_revision < owner.consumer_policy_revision:
            raise PortalUnavailable("portal_identity_unavailable")
        return DelegatedGrant(credential, replace(verified, valid_until=min(owner.valid_until, verified.valid_until)))

    async def introspect(self, credential: PortalCredential) -> VerifiedOwner:
        if not isinstance(credential, PortalCredential) or not _wire.matches(_wire.TOKEN, credential.value):
            raise PortalUnavailable("portal_identity_unavailable")
        owner, _ = await self._request(_INTROSPECT, {"access_token": credential.value})
        return owner

    async def _request(
        self,
        path: str,
        body: dict[str, str],
    ) -> tuple[VerifiedOwner, PortalCredential | None]:
        exchange = path == _EXCHANGE
        timeout = self._exchange_timeout if exchange else self._introspect_timeout
        private_io = _PRIVATE_IO.set(True)
        try:
            async with (
                asyncio.timeout(timeout),
                self._client.stream("POST", path, json=body, timeout=timeout) as response,
            ):
                status = response.status_code
                media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if status not in (200, 401) or media != "application/json":
                    raise ValueError("unexpected response envelope")
                payload = _wire.parse_object(await _bounded_body(response))
                if status == 200:
                    owner = _wire.parse_owner(payload, self._scope, exchange=exchange)
                    if not exchange:
                        return owner, None
                    token = payload["access_token"]
                    if (
                        not isinstance(token, str)
                        or not _wire.matches(_wire.TOKEN, token)
                        or payload["token_type"] != "Bearer"
                    ):
                        raise ValueError("invalid delegated bearer")
                    return owner, PortalCredential(token)
                if payload == {"detail": {"code": "backend_delegation_expired"}}:
                    raise PortalSessionExpired("backend_delegation_expired")
                if payload == {"detail": {"code": "backend_parent_authority_invalid"}}:
                    raise PortalSessionRevoked("backend_parent_authority_invalid")
                if exchange and payload == {"detail": {"code": "backend_session_code_invalid"}}:
                    raise PortalCodeInvalid("backend_session_code_invalid")
        except (httpx.RequestError, OSError, ValueError, RecursionError, zlib.error):
            # Raise outside the handler so the raw failure is absent from the exception chain.
            pass
        finally:
            _PRIVATE_IO.reset(private_io)
        raise PortalUnavailable("portal_identity_unavailable")

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> PortalClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
