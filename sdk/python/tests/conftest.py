import asyncio
import importlib
import json
import sys
from pathlib import Path

import httpx
import pytest

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
SCOPE = {"consumer_id": "platform-kernel", "tenant_id": "anytoolai", "region": "ru"}
API = "https://api.example.test"
AUTHORIZE = "https://portal.example/ru/backend/authorize"
KEY = "synthetic-service-secret"
CODE = "c" * 43
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
TOKEN = "synthetic-delegation-secret-" + "t" * 24
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
END = "2026-11-09T04:30:00Z"
EARLY = "2026-11-09T04:29:55Z"
PREFIX = "/internal/v1/backend-sessions/"
X, V = PREFIX + "exchange", PREFIX + "introspect"
EXCHANGE = {"code": CODE, "code_verifier": VERIFIER}


def owner(**updates):
    return {"schema_version": 2, **SCOPE, "user_id": USER, "consumer_policy_revision": 7, **updates}


def exchanged(**updates):
    return owner(expires_at=END, access_token=TOKEN, token_type="Bearer") | updates


def verified(**updates):
    return owner(valid_until=EARLY) | updates


def refused(code, status=401):
    return httpx.Response(status, json={"detail": {"code": code}})


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    async def __call__(self, request):
        self.calls.append(request)
        assert self.steps, "unexpected request"
        result = self.steps.pop(0)
        if callable(result):
            return await result(request)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)

    def recorded(self):
        return [(r.url.path, json.loads(r.content)) for r in self.calls]


class Stream(httpx.AsyncByteStream):
    def __init__(self, *chunks, delay=0):
        self.chunks = chunks
        self.delay = delay
        self.closed = False

    async def __aiter__(self):
        if self.delay:
            await asyncio.sleep(self.delay)
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.fixture
def sdk():
    return importlib.import_module("payments_portal_sdk")


@pytest.fixture
def example(monkeypatch, sdk):
    monkeypatch.syspath_prepend(str(PROJECT / "examples"))
    sys.modules.pop("sign_in", None)
    return importlib.import_module("sign_in")


@pytest.fixture
def connect(sdk):
    def client(script=None, **options):
        settings = dict(api_url=API, authorize_url=AUTHORIZE, service_key=KEY, **SCOPE) | options
        transport = httpx.MockTransport(script) if script is not None else settings.pop("transport", None)
        return sdk.PortalClient(**settings, transport=transport)

    return client


@pytest.fixture
def run():
    return asyncio.run
