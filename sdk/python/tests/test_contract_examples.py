import asyncio
import json
from datetime import datetime

import httpx

from conftest import ROOT, Script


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

    def response(step):
        value = step.get("response", {})
        if "transport_error" in step:
            return {"disconnect": httpx.ReadError, "timeout": httpx.ReadTimeout}[step["transport_error"]]("synthetic")
        raw = value.get("raw")
        if raw is None:
            payload = (fixtures[value["fixture"]] if "fixture" in value else value["body"]) | value.get("override", {})
            raw = json.dumps(payload)
        if "pad_to" in value:
            raw = raw.ljust(value["pad_to"])
        if "delay_seconds" in value:

            async def delay(_):
                await asyncio.sleep(value["delay_seconds"])
                return httpx.Response(value["status"], content=raw, headers=value["headers"])

            return delay
        return httpx.Response(value["status"], content=raw, headers=value["headers"])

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
        script = Script(*(response(step) for step in steps))
        observed = []
        scope = data["scope"] | case.get("scope", {})
        timeout = {"exchange_timeout": case["budget_seconds"]} if "budget_seconds" in case else {}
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
