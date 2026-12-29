import asyncio
import re
import secrets
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import (
    AUTHORIZE,
    CODE,
    EARLY,
    END,
    EXCHANGE,
    SCOPE,
    TOKEN,
    USER,
    V,
    VERIFIER,
    X,
    Script,
    Stream,
    exchanged,
    refused,
    verified,
)


def test_c01_begin(monkeypatch, connect, run):
    samples = iter(("s" * 43, VERIFIER, "n" * 43, "_" * 64))
    with monkeypatch.context() as patch:
        patch.setattr(secrets, "token_urlsafe", lambda count: next(samples))

        async def attempts():
            script = Script()
            async with connect(script) as portal:
                first, second = portal.begin(), portal.begin()
            assert script.calls == []
            return first, second

        first, second = run(attempts())
    assert first.state != second.state
    assert first.code_verifier != second.code_verifier
    assert first.code_challenge == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    for attempt in (first, second):
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", attempt.state)
        assert re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", attempt.code_verifier)
        url = urlsplit(attempt.authorize_url)
        assert url._replace(query="").geturl() == AUTHORIZE
        assert parse_qs(url.query) == {
            "consumer_id": [SCOPE["consumer_id"]],
            "state": [attempt.state],
            "code_challenge": [attempt.code_challenge],
            "code_challenge_method": ["S256"],
        }
        assert attempt.code_verifier not in attempt.authorize_url

    one, two = run(attempts())
    assert one.state != two.state and one.code_verifier != two.code_verifier


@pytest.mark.parametrize("fail", [False, True])
def test_c03_no_grant_before_introspection(sdk, connect, run, fail):
    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait(_):
            entered.set()
            await release.wait()
            return refused("backend_parent_authority_invalid") if fail else httpx.Response(200, json=verified())

        script = Script(exchanged(), wait)
        async with connect(script) as portal:
            task = asyncio.create_task(portal.exchange(CODE, VERIFIER))
            await asyncio.wait_for(entered.wait(), 1)
            assert not task.done()
            release.set()
            if fail:
                with pytest.raises(sdk.PortalSessionRevoked):
                    await task
            else:
                grant = await task
                assert grant.credential.value == TOKEN and TOKEN not in repr(grant)
                assert str(grant.owner.user_id) == USER
                assert grant.owner.consumer_policy_revision == 7
                assert grant.owner.valid_until == datetime.fromisoformat(EARLY)
                assert {key: getattr(grant.owner, key) for key in SCOPE} == SCOPE
        assert script.recorded() == [(X, EXCHANGE), (V, {"access_token": TOKEN})]

    run(exercise())


@pytest.mark.parametrize("revision", [6, 7, 8])
@pytest.mark.parametrize("deadlines", [(END, EARLY), (EARLY, END), (END, END)])
def test_c04_policy_and_earliest_deadline(sdk, connect, run, revision, deadlines):
    async def exercise():
        first, second = deadlines
        script = Script(exchanged(expires_at=first), verified(consumer_policy_revision=revision, valid_until=second))
        async with connect(script) as portal:
            if revision < 7:
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.exchange(CODE, VERIFIER)
            else:
                grant = await portal.exchange(CODE, VERIFIER)
                assert grant.owner.consumer_policy_revision == revision
                assert grant.owner.valid_until == datetime.fromisoformat(min(deadlines))
        assert [path for path, _ in script.recorded()] == [X, V]

    run(exercise())


@pytest.mark.parametrize(
    "first,second",
    [({key: "foreign"}, {}) for key in SCOPE]
    + [({}, {key: "foreign"}) for key in SCOPE]
    + [({key: "foreign"}, {key: "foreign"}) for key in SCOPE]
    + [({}, {"user_id": "22222222-2222-4222-8222-222222222222"})],
)
def test_c05_scope_and_owner_mismatch(sdk, connect, run, first, second):
    async def exercise():
        script = Script(exchanged(**first), verified(**second))
        async with connect(script) as portal:
            with pytest.raises(sdk.PortalUnavailable):
                await portal.exchange(CODE, VERIFIER)
        assert [path for path, _ in script.recorded()] == ([X] if first else [X, V])

    run(exercise())


@pytest.mark.parametrize("failure", ["disconnect", "stream", "timeout"])
def test_c06_lost_exchange_is_never_retried(sdk, connect, run, failure):
    async def exercise():
        stream = Stream(b"{", httpx.ReadError("lost body"))
        result = {
            "disconnect": httpx.RemoteProtocolError("lost headers"),
            "stream": httpx.Response(200, headers={"Content-Type": "application/json"}, stream=stream),
            "timeout": httpx.ReadTimeout("lost reply"),
        }[failure]
        script = Script(result)
        async with connect(script) as portal:
            attempt = portal.begin()
            with pytest.raises(sdk.PortalUnavailable):
                await portal.exchange(CODE, attempt.code_verifier)
            next_attempt = portal.begin()
        assert script.recorded() == [(X, {"code": CODE, "code_verifier": attempt.code_verifier})]
        assert next_attempt.state != attempt.state and next_attempt.code_verifier != attempt.code_verifier
        if failure == "stream":
            assert stream.closed

    run(exercise())


def test_c02_local_validation_and_verifier_bounds(sdk, connect, run):
    async def exercise():
        script = Script(exchanged(), verified(), exchanged(), verified())
        async with connect(script) as portal:
            for code, verifier in [
                *((code, VERIFIER) for code in ("c" * 42, "c" * 44, "c" * 42 + " ", None)),
                *((CODE, verifier) for verifier in ("v" * 42, "v" * 129, "v" * 42 + "!", 1)),
            ]:
                with pytest.raises(sdk.PortalCodeInvalid):
                    await portal.exchange(code, verifier)
            for credential in (sdk.PortalCredential("x"), TOKEN, None):
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.introspect(credential)
            assert script.calls == []
            for verifier in ("v" * 43, "v" * 128):
                await portal.exchange(CODE, verifier)
        assert [body for path, body in script.recorded() if path == X] == [
            {"code": CODE, "code_verifier": "v" * 43},
            {"code": CODE, "code_verifier": "v" * 128},
        ]

    run(exercise())
