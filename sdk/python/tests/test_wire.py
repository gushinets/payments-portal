import json

import httpx
import pytest

from conftest import CODE, TOKEN, V, VERIFIER, X, Script, exchanged, verified


@pytest.fixture
def check(sdk, connect, run):
    def observe(operation, payload, expected=None):
        async def exercise():
            script = (
                Script(payload, verified(consumer_policy_revision=expected if expected is not None else 7))
                if operation == X
                else Script(payload)
            )
            async with connect(script) as portal:
                try:
                    result = await (
                        portal.exchange(CODE, VERIFIER)
                        if operation == X
                        else portal.introspect(sdk.PortalCredential(TOKEN))
                    )
                except sdk.PortalUnavailable:
                    assert expected is None
                else:
                    assert expected is not None
                    owner = result.owner if operation == X else result
                    assert owner.consumer_policy_revision == expected
            assert [path for path, _ in script.recorded()] == (
                [X, V] if operation == X and expected is not None else [operation]
            )

        run(exercise())

    return observe


@pytest.mark.parametrize("operation,base", [(X, exchanged()), (V, verified())])
def test_d01_exact_fields_and_integer_types(check, operation, base):
    for key in base:
        check(operation, {field: value for field, value in base.items() if field != key})
    for key, values in {
        "unexpected": ["value"],
        "schema_version": [1, 3, 2.0, True, "2"],
        "consumer_policy_revision": [-1, 0, True, 1.0, "1", 2**53],
        **({"token_type": ["bearer"]} if operation == X else {"access_token": [TOKEN], "token_type": ["Bearer"]}),
    }.items():
        for value in values:
            check(operation, base | {key: value})
    for revision in (1, 2**53 - 1):
        check(operation, base | {"consumer_policy_revision": revision}, revision)


@pytest.mark.parametrize("status", [200, 401])
def test_d02_strict_json(check, status):
    payload = json.dumps(verified()) if status == 200 else '{"detail":{"code":"backend_delegation_expired"}}'
    duplicate = (
        payload.replace('"schema_version": 2', '"schema_version": 2, "schema_version": 2')
        if status == 200
        else payload.replace('"code":', '"code":"backend_delegation_expired","code":')
    )
    for data in (b"{", b'{"a":"\xff"}', b"[]", b'{"a":NaN}', duplicate.encode()):
        check(V, httpx.Response(status, content=data, headers={"Content-Type": "application/json"}))
    for media in ("", "text/html"):
        check(V, httpx.Response(status, content=payload, headers={"Content-Type": media}))
    if status == 200:
        check(V, httpx.Response(200, content=payload, headers={"Content-Type": "application/json; charset=utf-8"}), 7)


@pytest.mark.parametrize("operation,base,deadline", [(X, exchanged(), "expires_at"), (V, verified(), "valid_until")])
def test_d03_canonical_identity_and_utc(check, operation, base, deadline):
    for uuid in (base["user_id"].upper(), base["user_id"].replace("-", ""), None):
        check(operation, base | {"user_id": uuid})
    for instant in ("2026-11-09T04:30:00+03:00", "2026-11-09T04:30:00", "2026-02-30T00:00:00Z", 123):
        check(operation, base | {deadline: instant})
    for instant in ("2026-11-09T04:30:00Z", "2026-11-09T04:30:00.123Z", "2026-11-09T04:30:00+00:00"):
        check(operation, base | {deadline: instant}, 7)


@pytest.mark.parametrize("length", [42, 43, 512, 513])
def test_d04_opaque_bearer_keeps_padding(sdk, connect, run, length):
    token = "+/.~_-" + "x" * (length - 8) + "=="

    async def exercise():
        script = Script(exchanged(access_token=token), verified())
        async with connect(script) as portal:
            if length in (43, 512):
                assert (await portal.exchange(CODE, VERIFIER)).credential.value == token
                assert script.recorded()[1] == (V, {"access_token": token})
            else:
                with pytest.raises(sdk.PortalUnavailable):
                    await portal.exchange(CODE, VERIFIER)
                assert len(script.calls) == 1

    run(exercise())


@pytest.mark.parametrize("token", ["=" * 43, "t" * 22 + "=" + "t" * 22, "t" * 43 + " ", "t" * 43 + "\n"])
def test_d04_invalid_bearer_stops_before_introspection(check, token):
    check(X, exchanged(access_token=token))
