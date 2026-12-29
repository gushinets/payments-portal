import asyncio
import gzip
import json
from datetime import datetime
from functools import partial

import httpx

from conftest import ROOT, Script, Stream


def test_b01_b02_portable_http_examples(sdk, connect, run):
    root = ROOT / "docs/contracts"
    data = json.loads((root / "product-backend-api/session-examples.json").read_text())
    fixtures = {
        row["name"]: row["payload"]
        for name in data["fixture_files"]
        for row in json.loads((root / "product-backend-api" / name).read_text())
    }

    def request(step):
        return data["operations"][step["operation"]]

    def body(step):
        return step.get("request_body", fixtures[request(step)["body_fixture"]])

    transport_errors = {"disconnect": httpx.ReadError, "timeout": httpx.ReadTimeout}

    async def response(step, _request):
        if "transport_error" in step:
            raise transport_errors[step["transport_error"]]("synthetic")
        value = step["response"]
        if "delay_seconds" in value:
            await asyncio.sleep(value["delay_seconds"])
        if "raw_hex" in value:
            raw = bytes.fromhex(value["raw_hex"])
        elif "raw" in value:
            raw = value["raw"].encode("utf-8")
        else:
            payload = (fixtures[value["fixture"]] if "fixture" in value else value["body"]) | value.get("override", {})
            for field in value.get("omit", []):
                del payload[field]
            raw = json.dumps(payload).encode("utf-8")
        raw = raw.ljust(value.get("pad_to", 0))
        headers = value["headers"]
        if headers.get("Content-Encoding") == "gzip":
            raw = gzip.compress(raw, mtime=0)
        if "chunk_size" in value or "body_delay_seconds" in value or "body_error" in value:
            size = value.get("chunk_size", len(raw) or 1)
            chunks = [raw[offset : offset + size] for offset in range(0, len(raw), size)]
            if "body_error" in value:
                chunks.append(transport_errors[value["body_error"]]("synthetic"))
            stream = Stream(*chunks, delay=value.get("body_delay_seconds", 0))
            return httpx.Response(value["status"], headers=headers, stream=stream)
        return httpx.Response(value["status"], headers=headers, content=raw)

    errors = {
        "invalid_code": sdk.PortalCodeInvalid,
        "expired": sdk.PortalSessionExpired,
        "revoked": sdk.PortalSessionRevoked,
        "schema": sdk.PortalUnavailable,
        "context": sdk.PortalUnavailable,
        "transport": sdk.PortalUnavailable,
        "dependency": sdk.PortalUnavailable,
    }

    async def exercise(case):
        steps = case["steps"]
        script = Script(*(partial(response, step) for step in steps))
        observed = []
        scope = data["scope"] | case.get("scope", {})
        budget = case.get("budget_seconds")
        timeout = {} if budget is None else {"exchange_timeout": budget, "introspect_timeout": budget}
        headers = data["request_headers"]
        async with connect(
            script, service_key=headers["Authorization"].removeprefix("Bearer "), **scope, **timeout
        ) as portal:
            credential = None
            for action in case["actions"]:
                request_body = body(steps[len(script.calls)])
                try:
                    if action == "exchange":
                        grant = await portal.exchange(**request_body)
                        credential = grant.credential
                        owner = grant.owner
                    else:
                        owner = await portal.introspect(
                            credential or sdk.PortalCredential(request_body["access_token"])
                        )
                except sdk.PortalError as failure:
                    observed.append(failure)
                else:
                    observed.append(owner)
        for result, expected in zip(observed, case["outcomes"], strict=True):
            if isinstance(expected, str):
                assert type(result) is errors[expected], case["id"]
            else:
                assert result.consumer_policy_revision == expected["revision"], case["id"]
                assert result.valid_until == datetime.fromisoformat(expected["deadline"]), case["id"]
                assert result.valid_until > datetime.fromisoformat(data["now"])
        assert [(request(step)["path"], body(step)) for step in steps] == script.recorded(), case["id"]
        assert [r.method for r in script.calls] == [request(step)["method"] for step in steps]
        assert all({name: r.headers[name] for name in headers} == headers for r in script.calls)
        assert not script.steps

    for case in data["cases"]:
        run(exercise(case))
