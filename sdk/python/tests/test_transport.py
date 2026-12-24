import asyncio
import gzip
import json
import logging
import ssl
import traceback

import httpx
import pytest

from conftest import API, CODE, KEY, TOKEN, V, VERIFIER, X, Script, Stream, exchanged, refused, verified


@pytest.mark.parametrize("operation", [X, V])
@pytest.mark.parametrize(
    "code,error",
    [
        ("backend_delegation_expired", "PortalSessionExpired"),
        ("backend_parent_authority_invalid", "PortalSessionRevoked"),
        ("backend_session_code_invalid", "PortalCodeInvalid"),
    ],
)
def test_d05_exact_refusals(sdk, connect, run, operation, code, error):
    async def exercise():
        script = Script(refused(code))
        async with connect(script) as portal:
            if operation == V and error == "PortalCodeInvalid":
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.introspect(sdk.PortalCredential(TOKEN))
            else:
                with pytest.raises(getattr(sdk, error)):
                    if operation == X:
                        await portal.exchange(CODE, VERIFIER)
                    else:
                        await portal.introspect(sdk.PortalCredential(TOKEN))
        assert [path for path, _ in script.recorded()] == [operation]

    run(exercise())


def dependency_cases():
    return [
        refused("service_unauthorized"),
        refused("unknown"),
        httpx.Response(401, json={"detail": {"code": "backend_parent_authority_invalid", "extra": 0}}),
        httpx.Response(401, json={"detail": {"code": "backend_parent_authority_invalid"}, "extra": 0}),
        refused("backend_session_forbidden", 403),
        refused("backend_session_request_invalid", 422),
        refused("rate_limit", 429),
        refused("unknown", 500),
        refused("backend_session_unavailable", 503),
        refused("backend_parent_authority_invalid", 503),
        httpx.ConnectError("unavailable"),
        httpx.ReadTimeout("timeout"),
    ]


@pytest.mark.parametrize("variant", range(len(dependency_cases())))
def test_d06_dependency_failures(sdk, connect, run, variant):
    async def exercise():
        script = Script(dependency_cases()[variant], dependency_cases()[variant], verified())
        async with connect(script) as portal:
            with pytest.raises(sdk.PortalUnavailable):
                await portal.exchange(CODE, VERIFIER)
            credential = sdk.PortalCredential(TOKEN)
            with pytest.raises(sdk.PortalUnavailable):
                await portal.introspect(credential)
            assert (await portal.introspect(credential)).consumer_id == "platform-kernel"
        assert [path for path, _ in script.recorded()] == [X, V, V]

    run(exercise())


@pytest.mark.parametrize("status", [200, 302, 307, "tls"])
def test_d08_api_origin_without_cookies_redirect_or_ambient_proxy(sdk, connect, run, monkeypatch, status):
    def capture_transport(*args, **kwargs):
        options.update(kwargs)
        return real_transport(*args, **kwargs)

    options = {}
    real_transport = httpx._client.AsyncHTTPTransport
    monkeypatch.setattr(httpx._client, "AsyncHTTPTransport", capture_transport)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.test:9999")

    async def exercise():
        async with connect() as portal:
            assert not portal._client._mounts
            verify = options["verify"]
            assert verify is True or (verify.verify_mode == ssl.CERT_REQUIRED and verify.check_hostname)
        response = (
            httpx.Response(200, json=exchanged(), headers={"Set-Cookie": "session=injected; Secure; Path=/"})
            if status == 200
            else httpx.Response(status, headers={"Location": "https://foreign.example.test/"})
            if status != "tls"
            else httpx.ConnectError("certificate verify failed")
        )
        script = Script(response, verified())
        async with connect(script) as portal:
            assert portal.begin().authorize_url.startswith("https://portal.example/")
            if status == 200:
                await portal.exchange(CODE, VERIFIER)
            else:
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.exchange(CODE, VERIFIER)
        assert len(script.calls) == (2 if status == 200 else 1)
        for request in script.calls:
            assert str(request.url) == API + request.url.path
            assert request.headers.get_list("Authorization") == ["Bearer " + KEY]
            assert "Cookie" not in request.headers and "Origin" not in request.headers

    run(exercise())


def test_d10_secrets_absent_from_repr_logs_and_errors(sdk, connect, run, caplog):
    secrets = (KEY, TOKEN, CODE, VERIFIER)
    reflected = " ".join(secrets)
    caplog.set_level(logging.DEBUG)

    async def exercise():
        script = Script(
            exchanged(),
            verified(),
            httpx.Response(401, json={"detail": {"code": reflected}}, extensions={"reason_phrase": reflected.encode()}),
            exchanged(expires_at=reflected),
            httpx.ReadError(reflected),
            httpx.ReadTimeout(reflected),
            ConnectionResetError(reflected),
        )
        async with connect(script) as portal:
            grant = await portal.exchange(CODE, VERIFIER)
            evidence = [repr(portal), repr(portal.begin()), repr(grant), repr(grant.credential)]
            for _ in range(5):
                with pytest.raises(sdk.PortalUnavailable) as failure:
                    await portal.exchange(CODE, VERIFIER)
                evidence += [repr(failure.value), "".join(traceback.format_exception(failure.value))]
            with pytest.raises(sdk.PortalCodeInvalid) as failure:
                await portal.exchange(reflected, reflected)
            evidence.append(str(failure.value))
        assert all(secret not in "\n".join(evidence) + caplog.text for secret in secrets)

    run(exercise())


@pytest.mark.parametrize("size", [16_384, 16_385])
@pytest.mark.parametrize("status", [200, 401])
@pytest.mark.parametrize("encoding", ["fixed", "streamed", "gzip"])
def test_d07_decoded_response_limit(sdk, connect, run, size, status, encoding):
    async def exercise():
        body = verified() if status == 200 else {"detail": {"code": "backend_delegation_expired"}}
        content = json.dumps(body).encode().ljust(size)
        headers = {"Content-Type": "application/json"}
        if encoding == "gzip":
            content = gzip.compress(content)
            headers["Content-Encoding"] = "gzip"
        if encoding != "streamed":
            headers["Content-Length"] = str(len(content))
        stream = Stream(content[:128], content[128:])
        script = Script(httpx.Response(status, headers=headers, stream=stream))
        async with connect(script) as portal:
            if size > 16_384:
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.introspect(sdk.PortalCredential(TOKEN))
            elif status == 401:
                with pytest.raises(sdk.PortalSessionExpired):
                    await portal.introspect(sdk.PortalCredential(TOKEN))
            else:
                assert (await portal.introspect(sdk.PortalCredential(TOKEN))).consumer_policy_revision == 7
        assert stream.closed and portal._client.is_closed
        assert len(script.calls) == 1

    run(exercise())


def test_d07_whole_request_budget_and_external_cancellation(sdk, connect, run):
    async def exercise():
        entered = asyncio.Event()

        class SlowStream(Stream):
            async def __aiter__(self):
                entered.set()
                await asyncio.sleep(0.06)
                yield json.dumps(verified()).encode()

        stream = SlowStream()

        async def headers(_):
            await asyncio.sleep(0.06)
            return httpx.Response(200, headers={"Content-Type": "application/json"}, stream=stream)

        script = Script(headers)
        async with connect(script, introspect_timeout=0.1) as portal:
            with pytest.raises(sdk.PortalUnavailable):
                await portal.introspect(sdk.PortalCredential(TOKEN))
        assert entered.is_set() and stream.closed and len(script.calls) == 1

        entered.clear()
        stream = SlowStream()
        script = Script(headers)
        async with connect(script) as portal:
            pending = asyncio.create_task(portal.introspect(sdk.PortalCredential(TOKEN)))
            await asyncio.wait_for(entered.wait(), 1)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
        assert stream.closed and portal._client.is_closed

    run(exercise())


@pytest.mark.parametrize(
    "options",
    [
        *(
            {"api_url": value}
            for value in (
                API + "/path",
                API + "?",
                API + "#",
                "https://key@api.example.test",
                "http://api.example.test",
                "http://localhost:8000",
            )
        ),
        {"authorize_url": "https://portal.example/ru/backend/authorize?state=ready"},
        *({key: ""} for key in ("consumer_id", "tenant_id", "region", "service_key")),
        {"exchange_timeout": 0},
        {"introspect_timeout": -1},
    ],
)
def test_d09_invalid_configuration(connect, options):
    script = Script()
    with pytest.raises(ValueError) as failure:
        connect(script, **options)
    assert KEY not in str(failure.value)
    assert not script.calls


def test_d09_explicit_loopback(connect, run):
    async def exercise():
        async with connect(
            api_url="http://127.0.0.1:8000",
            authorize_url="http://localhost:3000/ru/backend/authorize",
            allow_loopback_http=True,
        ) as portal:
            assert portal.begin().authorize_url.startswith("http://localhost:3000/")

    run(exercise())
