import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import CODE, EARLY, SCOPE, TOKEN, USER, V, X, Script, exchanged, refused, verified

NOW = datetime.fromisoformat("2026-11-09T04:00:00Z")
B = "22222222-2222-4222-8222-222222222222"
OWNER = (*SCOPE.values(), USER)


class Clock:
    now = NOW

    def __call__(self):
        return self.now


def begin(app, browser="browser", target="/history"):
    url = app.begin(browser, target)
    state = parse_qs(urlsplit(url).query)["state"][0]
    return f"#code={CODE}&state={state}"


async def login(app, browser="browser"):
    return await app.complete(browser, begin(app, browser), lambda: None)


def test_e01_consume_callback_once_and_bind_browser(example, connect, run):
    async def exercise():
        clock = Clock()
        actions = []

        async def hold(_):
            assert actions[-1] == "cleared"
            sent.set()
            await release.wait()
            return httpx.Response(200, json=exchanged())

        sent, release = asyncio.Event(), asyncio.Event()
        script = Script(hold, verified(), exchanged(), verified())
        async with connect(script) as portal:
            app = example.Application(portal, clock)
            fragment = begin(app)
            for browser, payload in (("foreign", fragment), ("browser", fragment + "x")):
                with pytest.raises(example.LoginRequired):
                    await app.complete(browser, payload, lambda: actions.append("cleared"))
            clock.now += timedelta(minutes=10)
            with pytest.raises(example.LoginRequired):
                await app.complete("browser", fragment, lambda: actions.append("cleared"))
            obsolete = begin(app)
            valid = begin(app)
            with pytest.raises(example.LoginRequired):
                await app.complete("browser", obsolete, lambda: actions.append("cleared"))
            assert not script.calls
            attempt = app.attempts["browser"].authorization
            task = asyncio.create_task(app.complete("browser", valid, lambda: actions.append("cleared")))
            await asyncio.wait_for(sent.wait(), 1)
            with pytest.raises(example.LoginRequired):
                await app.complete("browser", valid, lambda: actions.append("cleared"))
            assert script.recorded() == [(X, {"code": CODE, "code_verifier": attempt.code_verifier})]
            release.set()
            assert await task == "/history"
            external = begin(app, target="//external.example/")
            assert await app.complete("browser", external, lambda: actions.append("cleared")) == "/"
        assert actions == ["cleared"] * 7

    run(exercise())


def test_c07_and_d06_each_read_is_fresh_and_only_exact_revocation_ends_session(example, sdk, connect, run):
    async def exercise():
        script = Script(
            exchanged(),
            verified(),
            verified(),
            refused("backend_parent_authority_invalid"),
            exchanged(),
            verified(),
            refused("service_unauthorized"),
            verified(),
        )
        handlers = []
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            handler = handlers.append
            await login(app)
            cookie = app.sessions["browser"].local_id
            await app.read("browser", cookie, handler)
            with pytest.raises(example.LoginRequired):
                await app.read("browser", cookie, handler)
            assert "browser" not in app.sessions
            assert len(handlers) == 1
            await login(app)
            before = app.sessions["browser"]
            with pytest.raises(sdk.PortalUnavailable):
                await app.read("browser", before.local_id, handler)
            assert app.sessions["browser"] is before
            assert len(handlers) == 1
            await app.read("browser", before.local_id, handler)
            assert len(handlers) == 2
        assert [path for path, _ in script.recorded()] == [X, V, V, V, X, V, V, V]
        assert all(body == {"access_token": TOKEN} for path, body in script.recorded() if path == V)

    run(exercise())


def test_c06_lost_exchange_requires_a_new_attempt(example, sdk, connect, run):
    async def exercise():
        script = Script(httpx.ReadError("synthetic lost reply"), exchanged(), verified())
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            fragment = begin(app)
            first = app.attempts["browser"].authorization
            with pytest.raises(sdk.PortalUnavailable):
                await app.complete("browser", fragment, lambda: None)
            assert "browser" not in app.sessions
            with pytest.raises(example.LoginRequired):
                await app.complete("browser", fragment, lambda: None)
            assert [path for path, _ in script.recorded()] == [X]
            fresh = begin(app)
            second = app.attempts["browser"].authorization
            assert first.state != second.state and first.code_verifier != second.code_verifier
            assert await app.complete("browser", fresh, lambda: None) == "/history"
        assert [path for path, _ in script.recorded()] == [X, X, V]

    run(exercise())


@pytest.mark.parametrize("changed", [{"user_id": B}, *({key: "foreign"} for key in SCOPE)])
def test_e02_mismatched_saved_owner_has_no_side_effects(example, sdk, connect, run, changed):
    async def exercise():
        script = Script(exchanged(), verified(), verified(**changed))
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            await login(app)
            before = app.sessions["browser"]
            with pytest.raises(sdk.PortalUnavailable):
                await app.read("browser", before.local_id, lambda _: pytest.fail("unverified handler"))
            assert app.sessions["browser"] is before
            assert app.revisions == {OWNER: 7}

    run(exercise())


@pytest.mark.parametrize("field", SCOPE)
def test_e02_other_saved_scope_at_same_uuid_has_no_side_effects(example, sdk, connect, run, field):
    async def exercise():
        script = Script(exchanged(), verified(), verified(consumer_policy_revision=8))
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            await login(app)
            original = app.sessions["browser"]
            foreign = replace(original.grant.owner, **{field: "foreign"})
            session = replace(original, grant=replace(original.grant, owner=foreign))
            app.sessions["browser"] = session
            with pytest.raises(sdk.PortalUnavailable):
                await app.read("browser", session.local_id, lambda _: pytest.fail("foreign session reached handler"))
            assert app.sessions["browser"] is session
            assert app.revisions == {OWNER: 7}
        assert [path for path, _ in script.recorded()] == [X, V, V]

    run(exercise())


@pytest.mark.parametrize("read", [False, True])
@pytest.mark.parametrize("revision,broken", [(7, False), (8, False), (9, False), (9, True)])
def test_e03_commit_policy_floor_before_access(example, sdk, connect, run, read, revision, broken, monkeypatch):
    async def exercise():
        evidence = []
        v = verified(consumer_policy_revision=revision)
        script = Script(exchanged(), verified(), v) if read else Script(exchanged(consumer_policy_revision=revision), v)
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            if read:
                await login(app)
            other = (*OWNER[:3], B)
            foreign = ("foreign", *OWNER[1:])
            app.revisions.update({OWNER: 8, other: 2, foreign: 2})
            save = app.commit_revision

            def commit(key, observed):
                evidence.append("commit")
                if broken:
                    raise OSError("synthetic commit failure")
                save(key, observed)

            monkeypatch.setattr(app, "commit_revision", commit)
            access = (
                app.read("browser", app.sessions["browser"].local_id, lambda _: evidence.append("handler"))
                if read
                else login(app)
            )
            if broken or revision == 7:
                with pytest.raises(sdk.PortalUnavailable):
                    await access
            else:
                await access
                assert evidence == (["commit", "handler"] if read else ["commit"])
            assert "handler" not in evidence or not (broken or revision == 7)
            assert ("browser" in app.sessions) == (read or not (broken or revision == 7))
            assert app.revisions == {OWNER: max(8, revision) if not broken else 8, other: 2, foreign: 2}

    run(exercise())


@pytest.mark.parametrize("kind", ["login", "delegated", "local"])
@pytest.mark.parametrize("overshoot", [0, 1])
def test_e04_preserve_verified_observation_even_when_expired(example, sdk, connect, run, kind, overshoot):
    async def exercise():
        clock = Clock()
        deadline = datetime.fromisoformat(EARLY) if kind != "local" else NOW + timedelta(minutes=5)

        async def late(_):
            clock.now = deadline + timedelta(seconds=overshoot)
            return httpx.Response(200, json=verified(consumer_policy_revision=3))

        x = exchanged(consumer_policy_revision=2)
        v = verified(consumer_policy_revision=2)
        script = Script(x, late, x, v) if kind == "login" else Script(x, v, late, x, v)
        async with connect(script) as portal:
            app = example.Application(
                portal, clock, session_ttl=timedelta(minutes=5) if kind == "local" else timedelta(hours=1)
            )
            app.revisions[OWNER] = 2
            if kind != "login":
                await login(app)
                access = app.read("browser", app.sessions["browser"].local_id, lambda _: pytest.fail("expired handler"))
            else:
                access = login(app)
            with pytest.raises(example.LoginRequired):
                await access
            assert app.revisions[OWNER] == 3
            assert "browser" not in app.sessions
            with pytest.raises(sdk.PortalUnavailable):
                await login(app)
            assert app.revisions[OWNER] == 3

    run(exercise())


@pytest.mark.parametrize("read", [False, True])
@pytest.mark.parametrize("revoked", [False, True])
@pytest.mark.parametrize("replace", [False, True])
def test_e05_logout_and_late_replies(example, connect, run, read, revoked, replace):
    async def exercise():
        entered, release = asyncio.Event(), asyncio.Event()

        async def late(_):
            entered.set()
            await release.wait()
            return refused("backend_parent_authority_invalid") if revoked else httpx.Response(200, json=verified())

        a = [exchanged(), verified(), late] if read else [exchanged(), late]
        b = [exchanged(user_id=B), verified(user_id=B)] if replace else []
        script = Script(*a, *b)
        async with connect(script) as portal:
            app = example.Application(portal, Clock())
            if read:
                await login(app)
                cookie = app.sessions["browser"].local_id
                pending = app.read("browser", cookie, lambda _: pytest.fail("logged-out handler"))
            else:
                pending = login(app)
            task = asyncio.create_task(pending)
            await asyncio.wait_for(entered.wait(), 1)
            app.logout("browser")
            if replace:
                await login(app)
            active = app.sessions.get("browser")
            release.set()
            with pytest.raises(example.LoginRequired):
                await task
            assert app.sessions.get("browser") is active
            assert (str(active.grant.owner.user_id) if active else None) == (B if replace else None)

    run(exercise())


def test_d10_offline_example_emits_only_a_result(example, run, capsys):
    run(example.demonstration())
    output = capsys.readouterr()
    assert output.out == "Verified sign-in, fresh introspection, outage recovery and logout\n"
    assert not output.err
