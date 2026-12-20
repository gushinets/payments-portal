"""Real dotenv files through the private startup pipeline; synthetic secrets only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from argparse import Namespace
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlsplit

import pytest

from apps.api.tests.support.filesystem import assert_private_path

from app.core.settings import Settings
from app.integrations.lbx.customer import sign_widget_jwt
from scripts import repo

from .support.backend_consumers import backend_consumer


def invoke_compose(config: repo.RuntimeConfig, *arguments: str) -> tuple[list[str], dict[str, str]]:
    """Exercise the whole helper with a successful, isolated Compose process."""
    with patch.object(repo, "run") as run:
        repo.run_development_compose(config, *arguments)
    run.assert_called_once()
    assert not run.call_args.kwargs["echo"]
    return run.call_args.args[0], run.call_args.kwargs["env"]


@pytest.fixture
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> repo.RuntimeConfig:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "ROOT", tmp_path)
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    monkeypatch.setattr(repo, "tool", lambda name: name)
    monkeypatch.setattr(repo, "port_is_free", lambda port: True)
    # By default simulate a recreated service. Retained and failed launches override this.
    monkeypatch.setattr(
        repo, "_web_container_origin", lambda config: repo.runtime_metadata(config)["APP_PUBLIC_BASE_URL"]
    )
    # Teardown normally leaves no regular web instance. Recreation tests supply their own lookup.
    monkeypatch.setattr(repo, "_regular_container", Mock(side_effect=repo._NoContainer("removed")))
    # Failed builds leave the original bindings unless the test models a partial replacement.
    initial = repo.runtime_config(37, root=tmp_path)
    monkeypatch.setattr(repo, "_project_ports", lambda config: (initial.web_port, initial.postgres_port))
    for name in ("SMTP_PASSWORD", "SMTP_HOST", "LBX_SERVER_PASSWORD", "KERNEL_MOCK_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("APP_PUBLIC_BASE_URL", raising=False)
    return initial


@pytest.mark.parametrize("mock_enabled", [False, True])
@pytest.mark.parametrize("smtp_host", ["", "smtp.invalid"])
def test_launch_forwards_current_inputs_without_persisting_them(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mock_enabled: bool,
    smtp_host: str,
) -> None:
    marker = "synthetic-retention-check"
    smtp = marker + (' #$HOME"' if mock_enabled else "")
    source = repo.ROOT / ".env"
    source.write_text(f"SMTP_HOST={smtp_host}\nSMTP_PASSWORD='{smtp}'\n", encoding="utf-8")
    monkeypatch.setenv("LBX_SERVER_PASSWORD", marker)
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", str(int(mock_enabled)))
    if mock_enabled:
        monkeypatch.setenv("KERNEL_MOCK_TOKEN", marker)
        monkeypatch.setenv("KERNEL_SERVICE_TOKEN", marker)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    original = Path.write_text

    def guard(path: Path, data: str, *args: object, **kwargs: object) -> int:
        if marker in data:
            pytest.fail("private value reached a staged file")
        return original(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", guard)
    repo.cmd_up(Namespace(port_offset=37, reuse=False))
    child = command.call_args.kwargs["env"]
    if child["SMTP_PASSWORD"] != smtp or child["LBX_SERVER_PASSWORD"] != marker:
        pytest.fail("live credentials were changed")
    if mock_enabled and child.get("KERNEL_MOCK_TOKEN") != marker:
        pytest.fail("mock credential did not reach Compose")
    out = capsys.readouterr()
    if marker in str(command.call_args.args) + out.out + out.err:
        pytest.fail("private input escaped to arguments or diagnostics")
    assert not {"SMTP_PASSWORD", "DATABASE_URL", "POSTGRES_PASSWORD", "BACKEND_CONSUMERS"} & set(
        repo.read_runtime_env()
    )
    source.unlink()
    monkeypatch.delenv("LBX_SERVER_PASSWORD")
    monkeypatch.delenv("KERNEL_MOCK_TOKEN", raising=False)
    monkeypatch.delenv("KERNEL_SERVICE_TOKEN", raising=False)
    if any(marker in value for value in repo.direct_api_environment(environ={}).values()):
        pytest.fail("removed inputs were recovered")


def test_database_override_reaches_compose_and_host_only_in_memory(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = "synthetic-switch:/#@%+"
    monkeypatch.setenv("POSTGRES_PASSWORD", marker)
    monkeypatch.setenv("DATABASE_URL", "synthetic-unrelated-database")
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    repo.cmd_up(Namespace(port_offset=37, reuse=False))
    child = command.call_args.kwargs["env"]
    direct = repo.direct_api_environment(environ={"POSTGRES_PASSWORD": marker})
    for env in (child, direct):
        if env["POSTGRES_PASSWORD"] != marker:
            pytest.fail("misconfigured development database process")
    preview_url = repo.host_database_url_from_runtime(repo.read_runtime_env())
    for url in (child["DATABASE_URL"], direct["DATABASE_URL"], preview_url):
        if unquote(urlsplit(url).password or "") != marker:
            pytest.fail("database connection ignored the live setting")
    for path in (repo.RUNTIME_JSON, repo.RUNTIME_ENV):
        if "synthetic-switch" in path.read_text(encoding="utf-8"):
            pytest.fail("database input was persisted")


def test_unknown_database_role_cannot_use_the_local_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_USER", raising=False)
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(repo.HarnessError, match="POSTGRES_PASSWORD"):
        repo.host_database_url_from_runtime(
            {
                "POSTGRES_USER": "different",
                "POSTGRES_DB": "local",
                "POSTGRES_PORT": "5432",
            }
        )


def test_compose_and_host_use_saved_worktree_coordinates(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("POSTGRES_DB", "unrelated_database")
    monkeypatch.setenv("POSTGRES_PORT", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    repo.cmd_up(repo.build_parser().parse_args(["up", "--reuse"]))
    child = command.call_args.kwargs["env"]
    direct = repo.direct_api_environment()
    for env in (child, direct):
        assert env["POSTGRES_DB"] == isolated_runtime.database_name
        assert env["POSTGRES_PORT"] == str(isolated_runtime.postgres_port)
        assert urlsplit(env["DATABASE_URL"]).path == f"/{isolated_runtime.database_name}"
    assert urlsplit(child["DATABASE_URL"]).port == 5432
    assert urlsplit(direct["DATABASE_URL"]).port == isolated_runtime.postgres_port


@pytest.mark.parametrize("reset", [False, True])
def test_teardown_allows_missing_custom_role_password(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, reset: bool
) -> None:
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    monkeypatch.setenv("POSTGRES_USER", "custom_role")
    monkeypatch.setenv("POSTGRES_PASSWORD", "synthetic-before-removal")
    repo.cmd_up(Namespace(port_offset=37, reuse=False))
    monkeypatch.delenv("POSTGRES_PASSWORD")
    monkeypatch.setenv("DATABASE_URL", "synthetic-unrelated")
    with pytest.raises(repo.HarnessError, match="POSTGRES_PASSWORD"):
        repo.cmd_up(Namespace(port_offset=None, reuse=True))
    command.reset_mock()
    if reset:
        with pytest.raises(repo.HarnessError, match="Refusing reset"):
            repo.cmd_reset(Namespace(confirm="wrong-worktree"))
        command.assert_not_called()
        repo.cmd_reset(Namespace(confirm=isolated_runtime.worktree_id))
    else:
        repo.cmd_down(Namespace())
    command.assert_called_once()
    args = command.call_args.args[0]
    assert args[args.index("--project-name") + 1] == isolated_runtime.compose_project
    assert "down" in args
    assert ("--volumes" in args) is reset
    assert not command.call_args.kwargs["env"].get("DATABASE_URL")
    assert not command.call_args.kwargs["env"].get("POSTGRES_PASSWORD")


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("action", [repo.cmd_dev_api, repo.cmd_migrate_api])
def test_explicit_url_without_separate_login(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    saved: bool,
    action: Callable[[Namespace], None],
) -> None:
    if saved:
        repo.write_runtime(isolated_runtime)
    explicit = "postgresql+psycopg://localhost:5432/synthetic_explicit"
    monkeypatch.setenv("POSTGRES_USER", "custom_role")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setenv("DATABASE_URL", explicit)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    action(Namespace())
    child = command.call_args.kwargs["env"]
    assert "POSTGRES_PASSWORD" not in child
    with patch.dict(repo.os.environ, child, clear=True):
        settings = Settings(_env_file=None)
    assert settings.database_url == explicit
    assert settings.postgres_password is None
    assert "synthetic_explicit" not in repo.RUNTIME_ENV.read_text()
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(repo.HarnessError, match="POSTGRES_PASSWORD"):
        action(Namespace())
    command.assert_called_once()


def test_legacy_file_is_not_a_credential_source(isolated_runtime: repo.RuntimeConfig) -> None:
    repo.write_runtime(isolated_runtime)
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-stale\nUNRECOGNIZED=synthetic-stale\n")
    env = repo.direct_api_environment(environ={})
    if any("synthetic-stale" in value for value in env.values()):
        pytest.fail("stale credentials were revived")
    assert "synthetic-stale" not in repo.RUNTIME_ENV.read_text()
    assert env["POSTGRES_PORT"] == str(isolated_runtime.postgres_port)
    assert env["POSTGRES_DB"] == isolated_runtime.database_name
    assert_private_path(repo.RUNTIME_ENV)


def test_direct_launch_keeps_current_public_origin_and_operator_lock(
    isolated_runtime: repo.RuntimeConfig,
) -> None:
    repo.write_runtime(isolated_runtime)
    origin = "http://localhost:4040"
    (repo.ROOT / ".env").write_text(f"APP_PUBLIC_BASE_URL={origin}\n", encoding="utf-8")
    live = repo.direct_api_environment(environ={})
    assert live["APP_PUBLIC_BASE_URL"] == origin
    assert origin in live["CORS_ALLOW_ORIGINS"].split(",")
    assert live["MAPPING_OPERATOR_LOCK_FILE"] == str(repo.HARNESS_DIR / "operator" / "operator.lock")


def test_direct_bootstrap_without_dotenv_still_builds_settings(isolated_runtime: repo.RuntimeConfig) -> None:
    live = repo.direct_api_environment(environ={})
    with patch.dict(repo.os.environ, live, clear=True):
        settings = Settings(_env_file=None)
    assert settings.postgres_db == isolated_runtime.database_name
    assert settings.postgres_password


@pytest.mark.parametrize("foreign", [False, True])
def test_foreign_or_missing_json_blocks_reuse_and_teardown(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, foreign: bool
) -> None:
    repo.write_runtime(isolated_runtime)
    if foreign:
        repo.RUNTIME_JSON.write_text(json.dumps(repo.asdict(repo.runtime_config(root=repo.ROOT / "peer"))))
    else:
        repo.RUNTIME_JSON.unlink()
    existing = repo.RUNTIME_ENV.read_bytes()
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    with pytest.raises(repo.HarnessError):
        repo.cmd_down(Namespace())
    with pytest.raises(repo.HarnessError):
        repo.direct_api_environment(environ={})
    assert repo.RUNTIME_ENV.read_bytes() == existing
    command.assert_not_called()


def test_environment_replace_failure_preserves_original_offset(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    replace = repo.os.replace

    def fail_env(source: Path, target: Path) -> None:
        if target == repo.RUNTIME_ENV:
            raise PermissionError
        replace(source, target)

    monkeypatch.setattr(repo.os, "replace", fail_env)
    with pytest.raises(PermissionError):
        repo.write_runtime(repo.runtime_config(38, root=repo.ROOT))
    assert repo.load_runtime() == isolated_runtime


def test_teardown_handles_removed_mock_credentials(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", "1")
    monkeypatch.delenv("KERNEL_SERVICE_TOKEN", raising=False)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    repo.cmd_down(Namespace())
    args = command.call_args.args[0]
    assert "down" in args
    assert any("kernel-mock" in arg for arg in args)
    assert command.call_args.kwargs["env"].get("KERNEL_MOCK_TOKEN")
    assert command.call_args.kwargs["env"].get("KERNEL_SERVICE_TOKEN")
    assert "--volumes" not in args


def test_reuse_preserves_ports_and_public_origin_for_playwright(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setattr(repo, "run", Mock())
    origin = "http://localhost:4173"
    (repo.ROOT / ".env").write_text(f"APP_PUBLIC_BASE_URL={origin}\n", encoding="utf-8")
    repo.cmd_up(repo.build_parser().parse_args(["up", "--reuse"]))
    assert repo.load_runtime() == isolated_runtime
    assert f"APP_PUBLIC_BASE_URL={origin}" in repo.RUNTIME_ENV.read_text().splitlines()
    switched = repo.runtime_config(0, root=repo.ROOT)
    with patch.object(repo, "_project_ports", return_value=(switched.web_port, switched.postgres_port)):
        repo.cmd_up(repo.build_parser().parse_args(["up", "--reuse", "--port-offset", "0"]))
    assert repo.load_runtime() == switched


@pytest.mark.parametrize("reset", [False, True])
def test_teardown_never_uses_stale_settings(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, reset: bool
) -> None:
    repo.write_runtime(isolated_runtime)
    repo.RUNTIME_ENV.write_text("SMTP_PASSWORD=synthetic-stale\n", encoding="utf-8")
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    if reset:
        repo.cmd_reset(Namespace(confirm=isolated_runtime.worktree_id))
    else:
        repo.cmd_down(Namespace())
    assert "down" in command.call_args.args[0]
    assert ("--volumes" in command.call_args.args[0]) is reset
    assert "synthetic-stale" not in repo.RUNTIME_ENV.read_text()
    assert repo.load_runtime() == isolated_runtime


@pytest.mark.parametrize("reset", [False, True])
@pytest.mark.parametrize("invalid_origin", ["", "https://invalid.example/launch-only"])
def test_teardown_ignores_invalid_launch_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, reset: bool, invalid_origin: str
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://previous.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-legacy\n")
    source.write_text(f"APP_PUBLIC_BASE_URL={invalid_origin}\n", encoding="utf-8")
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    with pytest.raises(repo.HarnessError, match="APP_PUBLIC_BASE_URL"):
        repo.cmd_up(Namespace(reuse=True, port_offset=None))
    command.assert_not_called()

    if reset:
        repo.cmd_reset(Namespace(confirm=isolated_runtime.worktree_id))
    else:
        repo.cmd_down(Namespace())

    command.assert_called_once()
    args = command.call_args.args[0]
    assert args[args.index("--project-name") + 1] == isolated_runtime.compose_project
    assert "down" in args
    assert ("--volumes" in args) is reset
    metadata = repo.RUNTIME_ENV.read_text(encoding="utf-8")
    local_origin = f"http://localhost:{repo.runtime_caddy_port(isolated_runtime)}"
    assert f"APP_PUBLIC_BASE_URL={local_origin}" in metadata.splitlines()
    assert f"CORS_ALLOW_ORIGINS={local_origin}" in metadata.splitlines()
    assert "synthetic-legacy" not in metadata
    assert_private_path(repo.RUNTIME_ENV)
    assert repo.load_runtime() == isolated_runtime


def test_teardown_cannot_override_worktree_origin_from_shell(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "invalid-origin")
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "invalid-origin")
    _, environment = invoke_compose(isolated_runtime, "down")
    # Compose reads these values from the protected worktree file.
    assert "APP_PUBLIC_BASE_URL" not in environment
    assert "CORS_ALLOW_ORIGINS" not in environment


@pytest.mark.parametrize("signal", ["logs", "metrics", "traces"])
def test_observe_uses_saved_ports_with_invalid_launch_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, signal: str
) -> None:
    repo.write_runtime(isolated_runtime)
    (repo.ROOT / ".env").write_text("APP_PUBLIC_BASE_URL=\n", encoding="utf-8")
    original = repo.RUNTIME_ENV.read_bytes()
    fetch = Mock(return_value={})
    monkeypatch.setattr(repo, "fetch_json", fetch)
    args = Namespace(signal=signal, query="synthetic", trace_id="synthetic")
    repo.cmd_observe(args)
    fetch.assert_called_once()
    target = urlsplit(fetch.call_args.args[0])
    assert target.hostname == "localhost"
    assert (
        target.port
        == {
            "logs": isolated_runtime.loki_port,
            "metrics": isolated_runtime.prometheus_port,
            "traces": isolated_runtime.tempo_port,
        }[signal]
    )
    assert repo.RUNTIME_ENV.read_bytes() == original

    repo.RUNTIME_JSON.write_text(json.dumps(repo.asdict(repo.runtime_config(root=repo.ROOT / "peer"))))
    with pytest.raises(repo.HarnessError, match="does not belong"):
        repo.cmd_observe(args)
    fetch.assert_called_once()


@pytest.mark.parametrize("action", [repo.cmd_up, repo.cmd_dev_api, repo.cmd_migrate_api])
def test_effective_public_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, action: Callable[[Namespace], None]
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=\n", encoding="utf-8")
    origin = "https://portal.example.com"
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", origin)
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", origin)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    args = Namespace(reuse=False, port_offset=37)
    action(args)
    child = command.call_args.kwargs["env"]
    assert child["APP_PUBLIC_BASE_URL"] == child["CORS_ALLOW_ORIGINS"] == origin
    if action is not repo.cmd_up:
        with patch.dict(repo.os.environ, child, clear=True):
            assert Settings(_env_file=None).app_public_base_url == origin
    saved = repo.RUNTIME_ENV.read_bytes()
    assert f"APP_PUBLIC_BASE_URL={origin}" in saved.decode().splitlines()

    source.write_text(f"APP_PUBLIC_BASE_URL={origin}\n", encoding="utf-8")
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://invalid.example/private-path")
    with pytest.raises(repo.HarnessError, match="APP_PUBLIC_BASE_URL"):
        action(args)
    command.assert_called_once()
    assert repo.RUNTIME_ENV.read_bytes() == saved


@pytest.mark.parametrize("action", [repo.cmd_up, repo.cmd_dev_api, repo.cmd_migrate_api])
def test_shell_public_origin_preflight(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, action: Callable[[Namespace], None]
) -> None:
    from starlette.applications import Starlette
    from starlette.datastructures import Headers
    from starlette.middleware.cors import CORSMiddleware

    repo.write_runtime(isolated_runtime)
    (repo.ROOT / ".env").write_text("APP_PUBLIC_BASE_URL=https://previous.example\n", encoding="utf-8")
    origin = "https://portal.example.com"
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", origin + "/")
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    action(Namespace(reuse=False, port_offset=37))
    child = command.call_args.kwargs["env"]
    assert child["APP_PUBLIC_BASE_URL"] == origin + "/"
    allowed = child["CORS_ALLOW_ORIGINS"].split(",")
    cors = CORSMiddleware(Starlette(), allow_origins=allowed)
    for candidate, status in [(origin, 200), ("https://previous.example", 400)]:
        headers = Headers({"origin": candidate, "access-control-request-method": "GET"})
        assert cors.preflight_response(headers).status_code == status
    assert allowed == [f"http://localhost:{repo.runtime_caddy_port(isolated_runtime)}", origin]


@pytest.mark.parametrize(
    "configured,browser",
    [
        ("https://Portal.Example.COM:443/", "https://portal.example.com"),
        ("http://[0:0:0:0:0:0:0:1]:80/", "http://[::1]"),
        ("http://LOCALHOST:8081/", "http://localhost:8081"),
    ],
)
def test_browser_origin_serialization(configured: str, browser: str) -> None:
    local = "http://localhost:8080"
    settings = repo.development_origins(local, {}, {"APP_PUBLIC_BASE_URL": configured})
    assert settings["APP_PUBLIC_BASE_URL"] == configured
    assert settings["CORS_ALLOW_ORIGINS"].split(",") == [local, browser]


@pytest.mark.parametrize("action", [repo.cmd_dev_api, repo.cmd_migrate_api])
def test_host_override_preserves_web_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, action: Callable[[Namespace], None]
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://web.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    saved = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://temporary.example")
    command = Mock()
    monkeypatch.setattr(repo, "run", command)
    action(Namespace())
    assert command.call_args.kwargs["env"]["APP_PUBLIC_BASE_URL"] == "https://temporary.example"
    assert repo.RUNTIME_ENV.read_bytes() == saved


@pytest.mark.parametrize(
    "configured,expected,rejected",
    [
        ("https://straße.example/", "https://xn--strae-oqa.example", "https://strasse.example"),
        ("http://127.1:8081/", "http://127.0.0.1:8081", "http://127.0.0.1:8082"),
        ("http://127.999/", "http://127.0.3.231", "http://127.0.3.232"),
        ("http://0x7f000001/", "http://127.0.0.1", "http://127.0.0.2"),
        ("https://%65xample.org/", "https://example.org", "http://example.org"),
    ],
)
def test_browser_authority_preflight(configured: str, expected: str, rejected: str) -> None:
    from starlette.applications import Starlette
    from starlette.datastructures import Headers
    from starlette.middleware.cors import CORSMiddleware

    local = "http://localhost:8080"
    values = repo.development_origins(local, {}, {"APP_PUBLIC_BASE_URL": configured})
    assert values["APP_PUBLIC_BASE_URL"] == configured
    allowed = Settings.parse_cors_origins(values["CORS_ALLOW_ORIGINS"])
    assert allowed == (local, expected)
    cors = CORSMiddleware(Starlette(), allow_origins=allowed, allow_credentials=True)
    for candidate, status in [(expected, 200), (local, 200), (rejected, 400), ("null", 400)]:
        headers = Headers({"origin": candidate, "access-control-request-method": "GET"})
        response = cors.preflight_response(headers)
        assert response.status_code == status
        assert response.headers.get("access-control-allow-origin") == (candidate if status == 200 else None)


@pytest.mark.parametrize("invalid", ["http://127.0.0.999/", "https://a,b.example/", "https://a%2cb.example/"])
def test_reject_invalid_or_comma_separated_browser_host(invalid: str) -> None:
    with pytest.raises(repo.HarnessError, match="APP_PUBLIC_BASE_URL"):
        repo.development_origins("http://localhost:8080", {}, {"APP_PUBLIC_BASE_URL": invalid})


@pytest.mark.parametrize(
    "arguments",
    [
        ("config", "--quiet"),
        ("ps",),
        ("logs", "web"),
        ("exec", "-T", "web", "true"),
        ("restart", "web"),
        ("up", "-d", "--no-deps", "--force-recreate", "api"),
        ("create", "api"),
        ("create", "--no-recreate", "api"),
        ("up", "--attach", "web", "api"),
    ],
)
def test_compose_preserves_web_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-stale\n")
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://temporary.example")
    _, child = invoke_compose(isolated_runtime, *arguments)
    assert child["APP_PUBLIC_BASE_URL"] == "https://temporary.example"
    assert repo.RUNTIME_ENV.read_bytes() == original
    assert_private_path(repo.RUNTIME_ENV)


@pytest.mark.parametrize(
    "arguments",
    [
        ("-d", "--build", "api", "web"),
        ("-d", "--pull", "never"),
        ("-d", "-t", "5"),
        ("-dt", "5"),
        ("-dt5",),
    ],
)
def test_compose_updates_web_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://temporary.example")
    invoke_compose(isolated_runtime, "up", *arguments)
    assert "APP_PUBLIC_BASE_URL=https://temporary.example" in repo.RUNTIME_ENV.read_text().splitlines()


@pytest.mark.parametrize(
    "arguments",
    [
        ("up", "-d", "--no-recreate", "web"),
        ("up", "--no-start", "web"),
        ("create", "web"),
        ("create", "--no-recreate", "web"),
        ("create", "caddy"),
        ("up", "--no-start", "caddy"),
        ("up", "--no-recreate", "caddy"),
        ("create", "--pull", "never"),
    ],
)
def test_compose_creates_web_after_down(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]
) -> None:
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    origin = "https://configured.example"
    (repo.ROOT / ".env").write_text(f"APP_PUBLIC_BASE_URL={origin}\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    invoke_compose(isolated_runtime, "down")
    before = repo.RUNTIME_ENV.read_bytes()
    with patch.object(repo, "_web_container_origin", return_value=origin) as inspect:
        _, child = invoke_compose(isolated_runtime, *arguments)
    inspect.assert_called_once_with(isolated_runtime)
    assert child["APP_PUBLIC_BASE_URL"] == origin
    created = repo.RUNTIME_ENV.read_bytes()
    assert created != before
    assert f"APP_PUBLIC_BASE_URL={origin}" in created.decode().splitlines()
    expected_cors = f"http://localhost:{repo.runtime_caddy_port(isolated_runtime)},{origin}"
    assert child["CORS_ALLOW_ORIGINS"] == expected_cors
    assert f"CORS_ALLOW_ORIGINS={expected_cors}" in created.decode().splitlines()
    invoke_compose(isolated_runtime, "start", "web")
    assert repo.RUNTIME_ENV.read_bytes() == created


@pytest.mark.parametrize("arguments", [("create", "web"), ("up", "caddy"), ("up", "--no-recreate", "web")])
@pytest.mark.parametrize("problem", ["missing_login", "multiline_setting"])
def test_rejected_launch_preserves_web_origin(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...], problem: str
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    source.write_text("APP_PUBLIC_BASE_URL=https://next.example\n", encoding="utf-8")
    if problem == "missing_login":
        monkeypatch.setenv("POSTGRES_USER", "custom_role")
        monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("MAPPING_OPERATOR_LOCK_FILE", "invalid\npath")

    with patch.object(repo, "_web_container_origin") as exists:
        with pytest.raises(repo.HarnessError):
            invoke_compose(isolated_runtime, *arguments)
    assert repo.RUNTIME_ENV.read_bytes() == original
    exists.assert_not_called()


@pytest.mark.parametrize(
    "arguments,existing,updates",
    [
        (("create", "--no-recreate=true", "web"), True, False),
        (("up", "--no-recreate=1", "caddy"), True, False),
        (("create", "--no-recreate=True", "web"), False, True),
        (("create", "--no-recreate=false", "web"), None, True),
        (("up", "--no-recreate", "--no-recreate=false", "web"), None, True),
        (("up", "--no-deps=true", "caddy"), None, False),
        (("up", "--no-deps=0", "caddy"), None, True),
        (("up", "--no-deps", "--no-deps=false", "caddy"), None, True),
        (("up", "--dry-run=true", "web"), None, False),
        (("up", "--dry-run=t", "--no-recreate", "web"), None, False),
        (("up", "--dry-run", "--dry-run=false", "web"), None, True),
        (("up", "--help=true", "web"), None, False),
        (("--dry-run=false", "up", "web"), None, True),
        (("--dry-run=true", "up", "--no-recreate", "web"), None, False),
        (("up", "--no-deps=true", "caddy", "web"), None, True),
        (("--progress", "plain", "up", "-d", "web"), None, True),
        (("--parallel", "2", "up", "-d", "web"), None, True),
        (("--progress=plain", "--profile", "web", "create", "caddy"), None, True),
        (("--ansi", "never", "create", "--no-recreate", "web"), True, False),
        (("--profile", "web", "up", "api"), None, False),
    ],
)
def test_compose_boolean_options(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    existing: bool | None,
    updates: bool,
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://next.example")
    active = repo.runtime_metadata(isolated_runtime, use_launch_origin=False)["APP_PUBLIC_BASE_URL"]
    observed = active if existing else "https://next.example"
    with patch.object(repo, "_web_container_origin", return_value=observed) as inspect:
        command, child = invoke_compose(isolated_runtime, *arguments)
    assert command[-len(arguments) :] == list(arguments)
    assert child["APP_PUBLIC_BASE_URL"] == "https://next.example"
    if updates:
        assert "APP_PUBLIC_BASE_URL=https://next.example" in repo.RUNTIME_ENV.read_text().splitlines()
    else:
        assert repo.RUNTIME_ENV.read_bytes() == original
    if existing or updates:
        inspect.assert_called_once_with(isolated_runtime)
    else:
        inspect.assert_not_called()


@pytest.mark.parametrize("arguments", [("down", "--dry-run=true"), ("--dry-run", "down"), ("down", "--help")])
def test_preview_down_preserves_saved_origin(isolated_runtime: repo.RuntimeConfig, arguments: tuple[str, ...]) -> None:
    (repo.ROOT / ".env").write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    invoke_compose(isolated_runtime, *arguments)
    assert repo.RUNTIME_ENV.read_bytes() == original


def test_compose_boolean_validation_stops_at_exec(isolated_runtime: repo.RuntimeConfig) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    with pytest.raises(repo.HarnessError, match="Invalid boolean"):
        invoke_compose(isolated_runtime, "up", "--no-recreate=invalid", "web")
    payload = ("exec", "web", "echo", "--no-recreate=invalid")
    command, _ = invoke_compose(isolated_runtime, *payload)
    assert command[-len(payload) :] == list(payload)
    assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize("command", ["up", "create"])
@pytest.mark.parametrize("service", ["web", "caddy"])
def test_no_recreate_preserves_existing_web(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, command: str, service: str
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://temporary.example")
    active = repo.runtime_metadata(isolated_runtime, use_launch_origin=False)["APP_PUBLIC_BASE_URL"]
    with patch.object(repo, "_web_container_origin", return_value=active) as inspect:
        _, child = invoke_compose(isolated_runtime, command, "--no-recreate", service)
    inspect.assert_called_once_with(isolated_runtime)
    assert child["APP_PUBLIC_BASE_URL"] == "https://temporary.example"
    assert repo.RUNTIME_ENV.read_bytes() == original


def test_web_container_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    config = repo.runtime_config()
    monkeypatch.setattr(repo, "tool", lambda name: name)
    container = "a" * 64
    outputs = [Mock(stdout=container.encode()), Mock(stdout=b'"APP_PUBLIC_BASE_URL=https://actual.example"\n')]
    with patch.object(repo.subprocess, "run", side_effect=outputs) as lookup:
        assert repo._web_container_origin(config) == "https://actual.example"
    listing, inspect = lookup.call_args_list
    command = listing.args[0]
    assert command[:5] == ["docker", "container", "ls", "--all", "--quiet"]
    assert f"label=com.docker.compose.project={config.compose_project}" in command
    assert "label=com.docker.compose.service=web" in command
    assert "label=com.docker.compose.oneoff=False" in command
    assert inspect.args[0][:4] == ["docker", "container", "inspect", "--format"]
    assert "APP_PUBLIC_BASE_URL" in inspect.args[0][4]
    assert inspect.args[0][-1] == container
    for call in lookup.call_args_list:
        assert call.kwargs["check"] and call.kwargs["capture_output"]


@pytest.mark.parametrize("output", [b"", b"a" * 64 + b"\n" + b"b" * 64])
def test_ambiguous_web_container_fails_closed(monkeypatch: pytest.MonkeyPatch, output: bytes) -> None:
    monkeypatch.setattr(repo, "tool", lambda name: name)
    with patch.object(repo.subprocess, "run", return_value=Mock(stdout=output)) as lookup:
        with pytest.raises(repo.HarnessError, match="exactly one"):
            repo._web_container_origin(repo.runtime_config())
    lookup.assert_called_once()


def test_failed_lookup_preserves_metadata(isolated_runtime: repo.RuntimeConfig) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    with patch.object(repo, "_web_container_origin", side_effect=repo.HarnessError("lookup failed")):
        with pytest.raises(repo.HarnessError, match="lookup failed"):
            invoke_compose(isolated_runtime, "up", "--no-recreate", "web")
    assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize(
    "options,launches_web",
    [
        (("-d", "caddy"), True),
        (("--force-recreate", "api", "caddy"), True),
        (("--no-deps", "caddy"), False),
        (("--no-deps", "caddy", "web"), True),
        (("--no-start", "caddy"), True),
    ],
)
def test_caddy_web_dependency(
    isolated_runtime: repo.RuntimeConfig, options: tuple[str, ...], launches_web: bool
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    source.write_text("APP_PUBLIC_BASE_URL=https://next.example\n", encoding="utf-8")

    _, child = invoke_compose(isolated_runtime, "up", *options)
    assert child["APP_PUBLIC_BASE_URL"] == "https://next.example"
    expected = "https://next.example" if launches_web else "https://active.example"
    saved = repo.RUNTIME_ENV.read_text(encoding="utf-8").splitlines()
    assert f"APP_PUBLIC_BASE_URL={expected}" in saved
    assert f"CORS_ALLOW_ORIGINS=http://localhost:{repo.runtime_caddy_port(isolated_runtime)},{expected}" in saved


@pytest.mark.parametrize(
    "arguments",
    [("ps",), ("--ansi", "never", "ps"), ("logs", "web"), ("exec", "-T", "web", "true"), ("restart", "api")],
)
@pytest.mark.parametrize("problem", ["empty_origin", "removed_password", "invalid_shell", "removed_mock_credentials"])
def test_inspect_existing_stack(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...], problem: str
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-legacy\n")
    if problem == "empty_origin":
        source.write_text("APP_PUBLIC_BASE_URL=\n", encoding="utf-8")
    elif problem == "removed_password":
        monkeypatch.setenv("POSTGRES_USER", "custom_role")
        monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    elif problem == "invalid_shell":
        monkeypatch.setenv("APP_PUBLIC_BASE_URL", "invalid-origin")
        monkeypatch.setenv("CORS_ALLOW_ORIGINS", "invalid-origin")
    else:
        monkeypatch.setenv("KERNEL_MOCK_ENABLED", "1")
        monkeypatch.delenv("KERNEL_SERVICE_TOKEN", raising=False)

    command, child = invoke_compose(repo.load_worktree_runtime(), *arguments)
    assert command[-len(arguments) :] == list(arguments)
    staged = Path(command[command.index("--env-file") + 1])
    assert staged != repo.RUNTIME_ENV and not staged.exists()
    assert child["POSTGRES_DB"] == isolated_runtime.database_name
    assert child["POSTGRES_PORT"] == str(isolated_runtime.postgres_port)
    assert child.get("APP_PUBLIC_BASE_URL", "https://active.example") == "https://active.example"
    assert "invalid-origin" not in child.get("CORS_ALLOW_ORIGINS", "")
    if child.get("DATABASE_URL") or child.get("POSTGRES_PASSWORD"):
        pytest.fail("Inspection should not need database credentials")
    assert repo.RUNTIME_ENV.read_bytes() == original
    if problem == "removed_mock_credentials":
        # Only existing containers may use interpolation placeholders.
        assert child.get("KERNEL_MOCK_TOKEN") and child.get("KERNEL_SERVICE_TOKEN")
    with pytest.raises(repo.HarnessError):
        invoke_compose(isolated_runtime, "up", "-d", "web")
    assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize(
    "arguments,removes_web",
    [
        (("down", "observability"), False),
        (("down", "caddy"), False),
        (("down", "--timeout", "5", "api", "caddy"), False),
        (("down", "web"), True),
        (("down", "-v", "-t", "5"), True),
        (("down", "-vt", "5"), True),
        (("down", "-vt5"), True),
        (("down", "-vt", "5", "api"), False),
        (("down", "caddy", "web"), True),
        (("down", "--rmi", "local"), True),
        (("--progress", "plain", "down", "-t", "3"), True),
        (("--parallel", "2", "down", "--", "caddy"), False),
    ],
)
def test_compose_down_service_scope(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    removes_web: bool,
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    source.write_text("APP_PUBLIC_BASE_URL=\n", encoding="utf-8")
    monkeypatch.setenv("POSTGRES_USER", "custom_role")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    command, _ = invoke_compose(isolated_runtime, *arguments)
    assert command[-len(arguments) :] == list(arguments)
    if removes_web:
        local = f"http://localhost:{repo.runtime_caddy_port(isolated_runtime)}"
        assert f"APP_PUBLIC_BASE_URL={local}" in repo.RUNTIME_ENV.read_text().splitlines()
    else:
        assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize("missing", ["KERNEL_MOCK_TOKEN", "KERNEL_SERVICE_TOKEN"])
@pytest.mark.parametrize("entrypoint", ["create", "up", "repo:up"])
def test_missing_mock_input_blocks_launch_before_publication(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, missing: str, entrypoint: str
) -> None:
    source = repo.ROOT / ".env"
    source.write_text("APP_PUBLIC_BASE_URL=https://active.example\n", encoding="utf-8")
    repo.write_runtime(isolated_runtime)
    saved = repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()
    source.write_text("APP_PUBLIC_BASE_URL=https://next.example\nKERNEL_MOCK_ENABLED=1\n", encoding="utf-8")
    monkeypatch.delenv("KERNEL_MOCK_ENABLED", raising=False)
    for name in ("KERNEL_MOCK_TOKEN", "KERNEL_SERVICE_TOKEN"):
        monkeypatch.setenv(name, "" if name == missing else "synthetic-present")
    with patch.object(repo, "run") as run:
        with pytest.raises(repo.HarnessError, match=missing):
            if entrypoint == "repo:up":
                repo.cmd_up(Namespace(port_offset=41, reuse=True))
            else:
                invoke_compose(isolated_runtime, entrypoint, "web")
    run.assert_not_called()
    assert (repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()) == saved


def test_mock_launch_validates_effective_credentials(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", "1")
    monkeypatch.delenv("KERNEL_MOCK_TOKEN", raising=False)
    monkeypatch.setenv("KERNEL_SERVICE_TOKEN", "")
    marker = "synthetic-mock-only"
    (repo.ROOT / ".env").write_text(
        f"APP_PUBLIC_BASE_URL=https://next.example\nKERNEL_MOCK_TOKEN={marker}\nKERNEL_SERVICE_TOKEN={marker}\n",
        encoding="utf-8",
    )
    with pytest.raises(repo.HarnessError, match="KERNEL_SERVICE_TOKEN"):
        invoke_compose(isolated_runtime, "create", "web")
    assert repo.RUNTIME_ENV.read_bytes() == original
    monkeypatch.delenv("KERNEL_SERVICE_TOKEN")
    _, child = invoke_compose(isolated_runtime, "create", "web")
    if any(child.get(key) != marker for key in ("KERNEL_MOCK_TOKEN", "KERNEL_SERVICE_TOKEN")):
        pytest.fail("The enabled mock did not receive its required inputs")
    saved = repo.RUNTIME_ENV.read_text(encoding="utf-8")
    assert "APP_PUBLIC_BASE_URL=https://next.example" in saved.splitlines()
    assert marker not in saved


@pytest.mark.parametrize(
    "arguments",
    [
        ("-p", "other", "down"),
        ("--project-name=other", "up", "web"),
        ("-pother", "create", "--no-recreate", "web"),
        ("--project-name", "other", "up", "-d", "caddy"),
        ("-p=other", "run", "--rm", "caddy", "true"),
    ],
)
def test_other_compose_project_leaves_web_alone(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]
) -> None:
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://active.example")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://other.example")
    with patch.object(repo, "run") as run, patch.object(repo, "_web_container_origin") as inspect:
        repo.run_development_compose(isolated_runtime, *arguments)
    assert run.call_args.args[0][-len(arguments) :] == list(arguments)
    inspect.assert_not_called()
    assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize("entrypoint", ["dc", "repo:up"])
def test_failed_web_build_keeps_active_metadata(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, entrypoint: str
) -> None:
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://active.example")
    repo.write_runtime(isolated_runtime)
    saved = repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://attempted.example")
    failure = repo.subprocess.CalledProcessError(17, ["docker", "compose"])
    with (
        patch.object(repo, "run", side_effect=failure),
        patch.object(repo, "_web_container_origin", return_value="https://active.example"),
        pytest.raises(repo.subprocess.CalledProcessError) as exc,
    ):
        if entrypoint == "dc":
            repo.run_development_compose(isolated_runtime, "up", "-d", "--build", "web")
        else:
            repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert exc.value.returncode == 17
    assert (repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()) == saved


@pytest.mark.parametrize(
    "arguments,changes_web",
    [
        (("run", "--rm", "-T", "caddy", "true"), True),
        (("run", "--rm", "-T", "-e", "EXAMPLE", "caddy", "true"), True),
        (("run", "--rm", "-Te", "EXAMPLE", "caddy", "true"), True),
        (("run", "--rm", "-it", "caddy", "true"), True),
        (("run", "--rm", "-i", "-t", "caddy", "true"), True),
        (("run", "--rm", "-it", "api", "caddy"), False),
        (("run", "-iTu", "operator", "-Tw", "/app", "caddy", "true"), True),
        (("run", "-Tp", "8080:80", "caddy", "true"), True),
        (("run", "-Te", "caddy", "api", "true"), False),
        (("run", "-Te", "EXAMPLE", "--no-deps", "caddy", "true"), False),
        (("run", "-TeEXAMPLE", "api", "echo", "-Te", "caddy"), False),
        (("run", "-p", "8080:80", "caddy", "--no-deps", "-p", "other"), True),
        (("run", "--no-deps=false", "--name", "temporary", "caddy", "true"), True),
        (("run", "--rm", "--no-deps", "caddy", "true"), False),
        (("run", "--no-deps=true", "caddy", "true"), False),
        (("run", "-T", "api", "echo", "caddy", "--no-deps=invalid"), False),
        (("run", "--rm", "web", "true"), False),
    ],
)
def test_compose_run_tracks_regular_web_dependency(
    isolated_runtime: repo.RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    arguments: tuple[str, ...],
    changes_web: bool,
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://attempted.example")
    with (
        patch.object(repo, "run") as run,
        patch.object(repo, "_web_container_origin", return_value="https://observed.example") as inspect,
    ):
        repo.run_development_compose(isolated_runtime, *arguments)
    assert run.call_args.args[0][-len(arguments) :] == list(arguments)
    if changes_web:
        inspect.assert_called_once_with(isolated_runtime)
        assert "APP_PUBLIC_BASE_URL=https://observed.example" in repo.RUNTIME_ENV.read_text().splitlines()
    else:
        inspect.assert_not_called()
        assert repo.RUNTIME_ENV.read_bytes() == original


def test_compose_cli_preserves_exit_status_and_output(
    isolated_runtime: repo.RuntimeConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.write_runtime(isolated_runtime)
    payload = "synthetic-opaque-argument"
    failure = repo.subprocess.CalledProcessError(17, ["docker", "compose", "exec", "web", payload])
    # Windows ACL setup also uses subprocess.run. Fail only the Compose invocation.
    with patch.object(repo, "run", side_effect=failure) as compose:
        assert repo.development_compose_cli(["exec", "web", payload]) == 17
    compose.assert_called_once()
    output = capsys.readouterr()
    assert output.out == output.err == ""


def test_compose_cli_publishes_only_after_observation(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://requested.example")

    def observed(config: repo.RuntimeConfig) -> str:
        assert config == isolated_runtime
        run.assert_called_once()
        assert repo.RUNTIME_ENV.read_bytes() == original
        return "https://observed.example"

    arguments = ["-p", "other", "--project-name", isolated_runtime.compose_project, "up", "-d", "--build", "web"]
    with patch.object(repo, "run") as run, patch.object(repo, "_web_container_origin", side_effect=observed):
        assert repo.development_compose_cli(arguments) == 0
    saved = repo.RUNTIME_ENV.read_text().splitlines()
    assert "APP_PUBLIC_BASE_URL=https://observed.example" in saved
    local = f"http://localhost:{repo.runtime_caddy_port(isolated_runtime)}"
    assert f"CORS_ALLOW_ORIGINS={local},https://observed.example" in saved


@pytest.mark.parametrize("entry", ["up", "run"])
def test_partial_failure_observes_replaced_web(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://requested.example")
    failure = repo.subprocess.CalledProcessError(17, ["docker", "compose"])
    with (
        patch.object(repo, "run", side_effect=failure),
        patch.object(repo, "_web_container_origin", return_value="https://observed.example"),
        pytest.raises(repo.subprocess.CalledProcessError) as error,
    ):
        if entry == "up":
            repo.cmd_up(Namespace(port_offset=None, reuse=True))
        else:
            repo.run_development_compose(isolated_runtime, "run", "--rm", "-T", "caddy", "false")
    assert error.value.returncode == 17
    assert "APP_PUBLIC_BASE_URL=https://observed.example" in repo.RUNTIME_ENV.read_text().splitlines()


def test_failed_staged_launch_scrubs_owned_file(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://active.example")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-stale\n")
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://requested.example")
    failure = repo.subprocess.CalledProcessError(23, ["docker", "compose"])
    with (
        patch.object(repo, "run", side_effect=failure),
        patch.object(repo, "_web_container_origin", side_effect=repo.HarnessError("unavailable")),
        pytest.raises(repo.subprocess.CalledProcessError) as error,
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert error.value.returncode == 23
    assert (repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()) == original


def test_attached_process_retries_observation_until_ready() -> None:
    process = Mock()
    timeout = repo.subprocess.TimeoutExpired(["docker"], 2)
    process.wait.side_effect = [timeout, timeout, 19]
    observer = Mock(side_effect=[False, True])
    with patch.object(repo.subprocess, "Popen") as popen:
        popen.return_value.__enter__.return_value = process
        with pytest.raises(repo.subprocess.CalledProcessError) as error:
            repo.run(["docker"], echo=False, while_running=observer)
    assert error.value.returncode == 19
    assert observer.call_count == 2
    assert [call.kwargs["timeout"] for call in process.wait.call_args_list] == [2, 2, None]


def test_attached_up_publishes_before_exit(isolated_runtime: repo.RuntimeConfig) -> None:
    repo.write_runtime(isolated_runtime)

    def attached(*args: object, **kwargs: object) -> None:
        observe = kwargs.get("while_running")
        assert callable(observe)
        observe()
        assert "APP_PUBLIC_BASE_URL=https://attached.example" in repo.RUNTIME_ENV.read_text().splitlines()

    with (
        patch.object(repo, "run", side_effect=attached),
        patch.object(repo, "_web_container_origin", return_value="https://attached.example"),
    ):
        repo.run_development_compose(isolated_runtime, "up", "web")


@pytest.mark.parametrize("shell", [None, "", "synthetic-shell"])
@pytest.mark.parametrize("local", [None, "", "synthetic-local"])
def test_direct_url_fresh_settings(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, shell: str | None, local: str | None
) -> None:
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/synthetic")
    if shell is None:
        monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("POSTGRES_PASSWORD", shell)
    if local is not None:
        (repo.ROOT / ".env").write_text(f"POSTGRES_PASSWORD={local}\n", encoding="utf-8")
    # Import the real settings module alongside the disposable dotenv in a fresh interpreter.
    source = repo.API_DIR / "app" / "core" / "settings.py"
    (repo.ROOT / "isolated_settings.py").write_bytes(source.read_bytes())
    child = repo.direct_api_environment()
    child["PYTHONPATH"] = str(repo.API_DIR)
    child["EXPECTED_MODE"] = (local if shell is None else shell) or ""
    check = (
        "import os, isolated_settings as module\n"
        "assert module.settings.postgres_password == (os.environ['EXPECTED_MODE'] or None)\n"
        "assert module.settings.database_url == os.environ['DATABASE_URL']"
    )
    result = repo.subprocess.run(
        [repo.sys.executable, "-c", check], cwd=repo.ROOT, env=child, capture_output=True, timeout=30
    )
    assert result.returncode == 0


def test_rewrite_failure_blocks_legacy_reuse(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    repo.RUNTIME_ENV.write_text("SMTP_PASSWORD=synthetic-stale\n", encoding="utf-8")
    monkeypatch.setattr(repo.os, "replace", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        repo.direct_api_environment(environ={})
    assert repo.load_runtime() == isolated_runtime
    assert not list(repo.HARNESS_DIR.glob("*.tmp"))


@pytest.mark.parametrize("override", [None, "https://override.invalid/tools", ""])
def test_real_dotenv_forwards_kernel_web_build_origin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    override: str | None,
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    monkeypatch.delenv("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", raising=False)
    (tmp_path / ".env").write_text("NEXT_PUBLIC_KERNEL_WEB_BASE_URL=https://kernel.invalid/tools\n", encoding="utf-8")
    if override is not None:
        monkeypatch.setenv("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", override)

    repo.write_runtime(repo.runtime_config(root=tmp_path))
    assert repo.development_settings(repo.load_runtime()).get("NEXT_PUBLIC_KERNEL_WEB_BASE_URL") == (
        "https://kernel.invalid/tools" if override is None else override
    )


@pytest.mark.parametrize("override", [False, True])
def test_real_dotenv_forwards_backend_consumers_privately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    override: bool,
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "ROOT", tmp_path)
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    monkeypatch.delenv("BACKEND_CONSUMERS", raising=False)
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", "0")
    incoming = "synthetic-incoming-" + "i" * 32
    outgoing = "synthetic-outgoing-" + "o" * 32
    consumer = backend_consumer(
        backend_to_portal_current_secret=incoming,
        backend_to_portal_previous_secret=None,
        portal_to_backend_current_secret=outgoing,
    ).model_dump(mode="json")
    consumer["backend_to_portal_current_secret"] = incoming
    consumer["portal_to_backend_current_secret"] = outgoing
    registry = json.dumps([consumer])
    (tmp_path / ".env").write_text(f"BACKEND_CONSUMERS='{registry}'\n", encoding="utf-8")
    if override:
        consumer["consumer_policy_revision"] = 2
        registry = json.dumps([consumer])
        monkeypatch.setenv("BACKEND_CONSUMERS", registry)

    repo.write_runtime(repo.runtime_config(root=tmp_path))
    forwarded = repo.development_settings(repo.load_runtime())
    assert json.loads(forwarded.get("BACKEND_CONSUMERS", "[]")) == [consumer]
    for name, value in forwarded.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert len(settings.backend_consumers) == 1
    configured = settings.backend_consumers[0]
    assert configured.consumer_policy_revision == (2 if override else 1)
    assert configured.backend_to_portal_current_secret.get_secret_value() == incoming
    assert configured.portal_to_backend_current_secret.get_secret_value() == outgoing
    assert_private_path(repo.RUNTIME_ENV)
    public_values = [repo.RUNTIME_JSON.read_text(), repo.RUNTIME_ENV.read_text(), capsys.readouterr().out]
    public_values.extend(value for name, value in forwarded.items() if name.startswith("NEXT_PUBLIC_"))
    for public in public_values:
        assert incoming not in public and outgoing not in public


@pytest.mark.parametrize(
    "wire,expected",
    [
        ("'synthetic-password\"'", 'synthetic-password"'),
        ('"synthetic-password\'"', "synthetic-password'"),
        (r'"synthetic-\"quote\"\\path"', 'synthetic-"quote"\\path'),
        (r"'synthetic-\'quote\'\\path'", "synthetic-'quote'\\path"),
        ("'  synthetic #$value  ' # comment", "  synthetic #$value  "),
        ('"synthetic #value" # comment', "synthetic #value"),
        ('synthetic-password"', 'synthetic-password"'),
        ("synthetic-password'", "synthetic-password'"),
        ("synthetic#value # comment", "synthetic#value"),
        ("'$literal-secret'", "$literal-secret"),
        ('""', ""),
        ("''", ""),
    ],
)
def test_dotenv_preserves_matching_quotes_escapes_and_literal_values(tmp_path: Path, wire: str, expected: str) -> None:
    path = tmp_path / ".env"
    path.write_text(f"# synthetic input\nSECRET={wire}\n", encoding="utf-8")
    assert repo.read_dotenv(path) == {"SECRET": expected}


@pytest.mark.parametrize("wire", ["'synthetic", '"synthetic', "'synthetic'junk", '"synthetic"junk'])
def test_dotenv_refuses_invalid_quoting_without_echoing_values(tmp_path: Path, wire: str) -> None:
    path = tmp_path / ".env"
    path.write_text(f"SECRET={wire}\n", encoding="utf-8")
    with pytest.raises(repo.HarnessError) as caught:
        repo.read_dotenv(path)
    assert "synthetic" not in str(caught.value)


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize(
    "password_wire,signing_wire,password,signing",
    [
        ("'synthetic-password\"'", "'synthetic-signing\"'", 'synthetic-password"', 'synthetic-signing"'),
        ('"synthetic-password\'"', '"synthetic-signing\'"', "synthetic-password'", "synthetic-signing'"),
        (
            r'"synthetic-password\\path\"end"',
            r'"synthetic-signing\\path\"end"',
            'synthetic-password\\path"end',
            'synthetic-signing\\path"end',
        ),
        (r'"synthetic\tpassword"', r'"synthetic\tsigning"', "synthetic\tpassword", "synthetic\tsigning"),
        (r'"synthetic\vpassword"', r'"synthetic\vsigning"', "synthetic\vpassword", "synthetic\vsigning"),
        (r'"synthetic\fpassword"', r'"synthetic\fsigning"', "synthetic\fpassword", "synthetic\fsigning"),
        (r'"synthetic\apassword"', r'"synthetic\asigning"', "synthetic\apassword", "synthetic\asigning"),
        (r'"synthetic\bpassword"', r'"synthetic\bsigning"', "synthetic\bpassword", "synthetic\bsigning"),
        (r'"synthetic\\vpassword"', r'"synthetic\\u000bsigning"', r"synthetic\vpassword", r"synthetic\u000bsigning"),
        ("'synthetic$HOME'", "'synthetic${HOME}$$value'", "synthetic$HOME", "synthetic${HOME}$$value"),
    ],
)
def test_real_dotenv_preserves_lbx_credentials_through_settings_and_widget_signature(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    override: bool,
    password_wire: str,
    signing_wire: str,
    password: str,
    signing: str,
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "ROOT", tmp_path)
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    for name in ("LBX_SERVER_PASSWORD", "LBX_WIDGET_SIGNING_SECRET", "LBX_BASE_URL", "LBX_SERVER_USERNAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", "0")
    monkeypatch.setenv("KERNEL_BASE_URL", "")
    monkeypatch.setenv("KERNEL_SERVICE_TOKEN", "")
    (tmp_path / ".env").write_text(
        "LBX_BASE_URL=https://billing.test\nLBX_SERVER_USERNAME=synthetic-user\n"
        f"LBX_SERVER_PASSWORD={password_wire}\nLBX_WIDGET_SIGNING_SECRET={signing_wire}\n",
        encoding="utf-8",
    )
    if override:
        password, signing = "process-password'\" #$", "process-signing'\" #$"
        monkeypatch.setenv("LBX_SERVER_PASSWORD", password)
        monkeypatch.setenv("LBX_WIDGET_SIGNING_SECRET", signing)
    repo.write_runtime(repo.runtime_config(root=tmp_path))
    forwarded = repo.development_settings(repo.load_runtime())
    assert forwarded["LBX_SERVER_PASSWORD"] == password
    assert forwarded["LBX_WIDGET_SIGNING_SECRET"] == signing
    for name, value in forwarded.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.lbx_server_password.get_secret_value() == password
    assert settings.lbx_widget_signing_secret.get_secret_value() == signing
    credential = sign_widget_jwt(
        customer_id="345", secret=settings.lbx_widget_signing_secret, issued_at=1000
    ).get_secret_value()
    message, signature = credential.rsplit(".", 1)
    expected = (
        base64.urlsafe_b64encode(hmac.new(signing.encode(), message.encode(), hashlib.sha256).digest())
        .rstrip(b"=")
        .decode()
    )
    assert hmac.compare_digest(signature, expected)
    assert_private_path(repo.RUNTIME_ENV)
    for public in (repo.RUNTIME_JSON.read_text(), repo.RUNTIME_ENV.read_text(), capsys.readouterr().out):
        assert password not in public and signing not in public and credential not in public


@pytest.mark.parametrize("escape", [r"\n", r"\r"])
def test_dotenv_decoded_line_breaks_cannot_enter_forwarded_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, escape: str
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "ROOT", tmp_path)
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    monkeypatch.delenv("LBX_SERVER_PASSWORD", raising=False)
    (tmp_path / ".env").write_text(f'LBX_SERVER_PASSWORD="synthetic{escape}password"\n', encoding="utf-8")
    with pytest.raises(repo.HarnessError, match="LBX_SERVER_PASSWORD must be a single-line value"):
        repo.write_runtime(repo.runtime_config(root=tmp_path))
    assert not repo.RUNTIME_ENV.exists()


@pytest.mark.parametrize("control,escape", [("\a", r"\a"), ("\b", r"\b"), ("\t", r"\t"), ("\v", r"\v"), ("\f", r"\f")])
def test_runtime_uses_compose_control_escapes(control: str, escape: str) -> None:
    # Compose's dotenv grammar accepts these escapes, not JSON's \u000b/\u000c.
    assert repo.quote_runtime_value("synthetic" + control + "value") == '"synthetic' + escape + 'value"'


@pytest.mark.parametrize("code", [*range(0, 7), *range(14, 32)])
def test_runtime_refuses_unrepresentable_controls_without_echo(code: int) -> None:
    with pytest.raises(repo.HarnessError) as caught:
        repo.quote_runtime_value("private-synthetic" + chr(code) + "secret")
    assert "private-synthetic" not in str(caught.value)


def test_invalid_runtime_control_preserves_previous_private_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "ROOT", tmp_path)
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    monkeypatch.setattr(repo, "read_dotenv", lambda: {})
    monkeypatch.setenv("KERNEL_MOCK_ENABLED", "0")
    monkeypatch.setenv("LBX_WIDGET_SIGNING_SECRET", "synthetic-good")
    config = repo.runtime_config(root=tmp_path)
    repo.write_runtime(config)
    previous = repo.RUNTIME_ENV.read_bytes()
    monkeypatch.setenv("LBX_WIDGET_SIGNING_SECRET", "private-synthetic" + chr(1) + "secret")
    with pytest.raises(repo.HarnessError) as caught:
        repo.write_runtime(config)
    assert "private-synthetic" not in str(caught.value)
    assert repo.RUNTIME_ENV.read_bytes() == previous
    assert "private-synthetic" not in repo.RUNTIME_JSON.read_text()


def test_local_runtime_forwards_catalog_deadlines_with_environment_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = tmp_path / ".harness"
    monkeypatch.setattr(repo, "HARNESS_DIR", harness)
    monkeypatch.setattr(repo, "RUNTIME_ENV", harness / "runtime.env")
    monkeypatch.setattr(repo, "RUNTIME_JSON", harness / "runtime.json")
    reader = repo.read_dotenv
    monkeypatch.setattr(repo, "read_dotenv", lambda: reader(tmp_path / ".env"))
    monkeypatch.delenv("CATALOG_SOURCE_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("CATALOG_TOTAL_TIMEOUT_SECONDS", "0.8")
    (tmp_path / ".env").write_text(
        "CATALOG_SOURCE_TIMEOUT_SECONDS=1.2\nCATALOG_TOTAL_TIMEOUT_SECONDS=0.9\n", encoding="utf-8"
    )

    repo.write_runtime(repo.runtime_config(root=tmp_path))
    forwarded = repo.development_settings(repo.load_runtime())
    assert forwarded["CATALOG_SOURCE_TIMEOUT_SECONDS"] == "1.2"
    assert forwarded["CATALOG_TOTAL_TIMEOUT_SECONDS"] == "0.8"
    assert "CATALOG_SOURCE_TIMEOUT_SECONDS" not in repo.RUNTIME_JSON.read_text(encoding="utf-8")


@pytest.mark.parametrize("foreign", [True, False])
def test_json_only_staged_launch(isolated_runtime: repo.RuntimeConfig, foreign: bool) -> None:
    repo.write_runtime(isolated_runtime)
    repo.RUNTIME_ENV.unlink()
    if foreign:
        repo.RUNTIME_JSON.write_text(json.dumps(repo.asdict(repo.runtime_config(root=repo.ROOT / "peer"))))
    saved = repo.RUNTIME_JSON.read_bytes()
    failure = repo.subprocess.CalledProcessError(17, ["docker"])
    with patch.object(repo, "run", side_effect=failure) as run:
        if foreign:
            with pytest.raises(repo.HarnessError):
                repo.cmd_up(Namespace(port_offset=41, reuse=True))
            run.assert_not_called()
            assert not repo.RUNTIME_ENV.exists()
        else:
            with (
                patch.object(repo, "_web_container_origin", return_value="https://active.example"),
                pytest.raises(repo.subprocess.CalledProcessError),
            ):
                repo.cmd_up(Namespace(port_offset=41, reuse=True))
            assert f"POSTGRES_PORT={isolated_runtime.postgres_port}" in repo.RUNTIME_ENV.read_text().splitlines()
    assert saved == repo.RUNTIME_JSON.read_bytes()


@pytest.mark.parametrize("failed", [True, False])
@pytest.mark.parametrize("command", [("up", "web"), ("run", "--rm", "-T", "caddy", "true")])
def test_newer_launch_wins(isolated_runtime: repo.RuntimeConfig, failed: bool, command: tuple[str, ...]) -> None:
    repo.write_runtime(isolated_runtime)
    newer = repo.runtime_config(41, root=repo.ROOT)

    def overlap(*args: object, **kwargs: object) -> None:
        repo.write_runtime(newer)
        if failed:
            raise repo.subprocess.CalledProcessError(17, ["docker"])

    with (
        patch.object(repo, "run", side_effect=overlap),
        patch.object(repo, "_project_ports", return_value=(newer.web_port, newer.postgres_port)),
    ):
        assert repo.development_compose_cli(list(command)) == (17 if failed else 0)
    assert repo.load_runtime() == newer
    assert repo.RUNTIME_ENV.read_text() == repo.metadata_contents(repo.runtime_metadata(newer))


@pytest.mark.parametrize("replaced", [True, False])
def test_failed_launch_uses_observed_ports(isolated_runtime: repo.RuntimeConfig, replaced: bool) -> None:
    repo.write_runtime(isolated_runtime)
    actual = repo.runtime_config(41, root=repo.ROOT) if replaced else isolated_runtime
    failure = repo.subprocess.CalledProcessError(17, ["docker"])
    with (
        patch.object(repo, "run", side_effect=failure),
        patch.object(repo, "_web_container_origin", return_value="https://active.example"),
        patch.object(repo, "_project_ports", return_value=(actual.web_port, actual.postgres_port)),
        pytest.raises(repo.subprocess.CalledProcessError) as error,
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert error.value.returncode == 17
    assert repo.load_runtime() == actual
    assert f"POSTGRES_PORT={actual.postgres_port}" in repo.RUNTIME_ENV.read_text().splitlines()


@pytest.mark.parametrize("entry", ["up", "create", "direct", "reuse"])
def test_rejection_scrubs_owned_metadata(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "https://active.example")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-stale\n")
    if entry == "reuse":
        monkeypatch.setenv("KERNEL_MOCK_ENABLED", "true")
    elif entry == "create":
        monkeypatch.setenv("KERNEL_MOCK_ENABLED", "1")
        monkeypatch.setenv("KERNEL_MOCK_TOKEN", "")
    else:
        monkeypatch.setenv("APP_PUBLIC_BASE_URL", "invalid")
    with patch.object(repo, "run") as run, pytest.raises(repo.HarnessError):
        if entry == "reuse":
            repo.cmd_up(Namespace(port_offset=None, reuse=True))
        elif entry == "direct":
            repo.direct_api_environment()
        else:
            repo.run_development_compose(isolated_runtime, entry, "web")
    run.assert_not_called()
    assert (repo.RUNTIME_ENV.read_bytes(), repo.RUNTIME_JSON.read_bytes()) == original


def test_origin_scrub_is_stable(isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PUBLIC_BASE_URL", "http://portal$preview.localhost:4100")
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    for _ in range(2):
        invoke_compose(isolated_runtime, "ps")
        assert repo.RUNTIME_ENV.read_bytes() == original


@pytest.mark.parametrize("nested", [True, False])
def test_direct_url_keeps_dotenv_discovery(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, nested: bool
) -> None:
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    monkeypatch.delenv("KERNEL_MAX_RETRIES", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/synthetic")
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    api = repo.ROOT / "apps" / "api"
    api.mkdir(parents=True)
    dotenv = api / ".env" if nested else repo.ROOT / ".env"
    dotenv.write_text(("" if nested else "export ") + "KERNEL_MAX_RETRIES=0\n", encoding="utf-8")
    (api / "isolated_settings.py").write_bytes((repo.API_DIR / "app/core/settings.py").read_bytes())
    child = repo.direct_api_environment()
    child["PYTHONPATH"] = str(repo.API_DIR)
    check = "import isolated_settings as module\nassert module.settings.kernel_max_retries == 0"
    result = repo.subprocess.run(
        [repo.sys.executable, "-c", check], cwd=api, env=child, capture_output=True, timeout=30
    )
    assert result.returncode == 0


def test_project_port_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    config = repo.runtime_config()
    monkeypatch.setattr(repo, "tool", lambda name: name)
    outputs = [
        Mock(stdout=b"a" * 64),
        Mock(stdout=b'[{"HostPort":"30101"},{"HostPort":"30101"}]'),
        Mock(stdout=b"b" * 64),
        Mock(stdout=b'[{"HostPort":"32101"}]'),
    ]
    with patch.object(repo.subprocess, "run", side_effect=outputs) as lookup:
        assert repo._project_ports(config) == (30101, 32101)
    for index, service, port in [(0, "web", "3000/tcp"), (2, "postgres", "5432/tcp")]:
        listing = lookup.call_args_list[index].args[0]
        assert f"label=com.docker.compose.project={config.compose_project}" in listing
        assert f"label=com.docker.compose.service={service}" in listing
        assert "label=com.docker.compose.oneoff=False" in listing
        template = lookup.call_args_list[index + 1].args[0][4]
        assert ".NetworkSettings.Ports" in template and port in template


@pytest.mark.parametrize("fresh", [True, False])
def test_last_actual_replacement_wins(isolated_runtime: repo.RuntimeConfig, fresh: bool) -> None:
    if not fresh:
        repo.write_runtime(isolated_runtime)
    requested = repo.runtime_config(41, root=repo.ROOT)

    def overlap(*args: object, **kwargs: object) -> None:
        if fresh:
            repo.load_worktree_runtime()
        else:
            repo.write_runtime(repo.runtime_config(42, root=repo.ROOT))

    with (
        patch.object(repo, "run", side_effect=overlap),
        patch.object(repo, "_project_ports", return_value=(requested.web_port, requested.postgres_port)),
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert repo.load_worktree_runtime() == requested
    assert repo.RUNTIME_ENV.read_text() == repo.metadata_contents(repo.runtime_metadata(requested))


@pytest.mark.parametrize("scrub", [True, False])
def test_metadata_publication_is_serialized(isolated_runtime: repo.RuntimeConfig, scrub: bool) -> None:
    repo.write_runtime(isolated_runtime)
    newer = repo.runtime_config(41, root=repo.ROOT) if scrub else isolated_runtime
    started = Event()
    finished = Event()
    original = repo._sync_runtime_metadata

    def replace() -> None:
        started.set()
        repo._write_runtime_metadata(newer, environ={"APP_PUBLIC_BASE_URL": "https://new.example"})
        finished.set()

    def pause(*args: object) -> str:
        pool.submit(replace)
        assert started.wait(5)
        finished.wait(0.5)
        return "https://old.example"

    def before_scrub(metadata: dict[str, str]) -> None:
        pause()
        original(metadata)

    with ThreadPoolExecutor(max_workers=1) as pool:
        if scrub:
            with patch.object(repo, "_sync_runtime_metadata", side_effect=before_scrub):
                repo._scrub_owned_runtime()
        else:
            with patch.object(repo, "_web_container_origin", side_effect=pause):
                invoke_compose(isolated_runtime, "up", "-d", "web")
    assert finished.is_set()
    assert repo.load_runtime() == newer
    lines = repo.RUNTIME_ENV.read_text().splitlines()
    assert "APP_PUBLIC_BASE_URL=https://new.example" in lines
    assert f"POSTGRES_PORT={newer.postgres_port}" in lines


@pytest.mark.parametrize("existing", [False, True])
def test_recover_interrupted_json_publication(isolated_runtime: repo.RuntimeConfig, existing: bool) -> None:
    if existing:
        repo.write_runtime(repo.runtime_config(root=repo.ROOT))
    replace = repo.os.replace

    def fail_json(source: Path, target: Path) -> None:
        if target == repo.RUNTIME_JSON:
            raise PermissionError
        replace(source, target)

    with (
        patch.object(repo.os, "replace", side_effect=fail_json),
        patch.object(repo, "run"),
        pytest.raises(PermissionError),
    ):
        repo.cmd_up(Namespace(port_offset=37, reuse=True))
    assert repo.load_worktree_runtime() == isolated_runtime
    assert repo.load_runtime() == isolated_runtime
    assert repo.direct_api_environment(environ={})["POSTGRES_PORT"] == str(isolated_runtime.postgres_port)
    invoke_compose(isolated_runtime, "down")


@pytest.mark.parametrize("scale", [("--scale", "web=0"), ("--scale=web=0",)])
def test_scale_zero_clears_origin(isolated_runtime: repo.RuntimeConfig, scale: tuple[str, ...]) -> None:
    repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": "https://old.example"})
    with (
        patch.object(repo, "run"),
        patch.object(repo, "_web_container_origin", side_effect=repo.HarnessError("missing web")),
        patch.object(repo.subprocess, "run", return_value=Mock(stdout=b"")),
    ):
        assert repo.development_compose_cli(["up", "-d", *scale, "web"]) == 0
    assert "https://old.example" not in repo.RUNTIME_ENV.read_text()


def test_scrub_without_node(isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": "https://custom.example"})
    clean = repo.RUNTIME_ENV.read_bytes()
    with repo.RUNTIME_ENV.open("a", encoding="utf-8") as legacy:
        legacy.write("SMTP_PASSWORD=synthetic-stale\n")
    repo.browser_origin.cache_clear()

    def missing_node(name: str) -> str:
        if name == "node":
            raise repo.HarnessError("Required executable is missing")
        return name

    monkeypatch.setattr(repo, "tool", missing_node)
    invoke_compose(isolated_runtime, "ps")
    assert repo.RUNTIME_ENV.read_bytes() == clean


@pytest.mark.parametrize("original_last", [True, False])
def test_dc_uses_observed_replacement_order(isolated_runtime: repo.RuntimeConfig, original_last: bool) -> None:
    repo.write_runtime(isolated_runtime)
    newer = repo.runtime_config(41, root=repo.ROOT)
    actual = isolated_runtime if original_last else newer
    origin = "https://original.example" if original_last else "https://newer.example"

    def overlap(*args: object, **kwargs: object) -> None:
        repo._write_runtime_metadata(newer, environ={"APP_PUBLIC_BASE_URL": "https://newer.example"})

    with (
        patch.object(repo, "run", side_effect=overlap),
        patch.object(repo, "_project_ports", return_value=(actual.web_port, actual.postgres_port)),
        patch.object(repo, "_web_container_origin", return_value=origin),
    ):
        assert repo.development_compose_cli(["up", "-d", "--build", "web", "postgres"]) == 0
    assert repo.load_runtime() == actual
    assert repo.RUNTIME_ENV.read_text() == repo.metadata_contents(
        repo.runtime_metadata(actual, environ={"APP_PUBLIC_BASE_URL": origin})
    )


def test_down_observes_same_offset_recreation(isolated_runtime: repo.RuntimeConfig) -> None:
    repo.write_runtime(isolated_runtime)
    origin = "https://replacement.example"

    def recreate(*args: object, **kwargs: object) -> None:
        repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": origin})

    with (
        patch.object(repo, "run", side_effect=recreate),
        patch.object(repo, "_regular_container", return_value="a" * 64),
        patch.object(repo, "_web_container_origin", return_value=origin),
    ):
        assert repo.development_compose_cli(["down"]) == 0
    assert f"APP_PUBLIC_BASE_URL={origin}" in repo.RUNTIME_ENV.read_text().splitlines()


@pytest.mark.parametrize("missing", [True, False])
def test_failed_scale_checks_removal(isolated_runtime: repo.RuntimeConfig, missing: bool) -> None:
    origin = "https://retained.example"
    repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": origin})
    result = repo._NoContainer("absent") if missing else repo.HarnessError("ambiguous")
    with (
        patch.object(repo, "run", side_effect=repo.subprocess.CalledProcessError(17, ["docker"])),
        patch.object(repo, "_regular_container", side_effect=result),
        patch.object(repo, "_web_container_origin", side_effect=repo.HarnessError("unavailable")),
    ):
        assert repo.development_compose_cli(["up", "-d", "--scale", "web=0", "web", "independent"]) == 17
    assert (origin in repo.RUNTIME_ENV.read_text()) is not missing


@pytest.mark.parametrize("arguments", [("up", "-d", "web", "postgres"), ("ps",)])
def test_compose_reads_one_snapshot(isolated_runtime: repo.RuntimeConfig, arguments: tuple[str, ...]) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    newer = repo.runtime_config(41, root=repo.ROOT)

    def delayed_read(command: list[str], *, env: dict[str, str], **kwargs: object) -> None:
        repo.write_runtime(newer)
        source = Path(command[command.index("--env-file") + 1])
        assert env["POSTGRES_PORT"] == str(isolated_runtime.postgres_port)
        assert source.read_bytes() == original
        assert_private_path(source)

    with (
        patch.object(repo, "run", side_effect=delayed_read),
        patch.object(repo, "_project_ports", return_value=(newer.web_port, newer.postgres_port)),
    ):
        repo.run_development_compose(isolated_runtime, *arguments)
    assert repo.load_runtime() == newer


@pytest.mark.parametrize("restored", [True, False])
def test_successful_offset_switch_checks_bindings(isolated_runtime: repo.RuntimeConfig, restored: bool) -> None:
    repo.write_runtime(isolated_runtime)
    requested = repo.runtime_config(41, root=repo.ROOT)
    actual = isolated_runtime if restored else requested

    def complete(*args: object, **kwargs: object) -> None:
        if restored:
            repo.write_runtime(isolated_runtime)

    with (
        patch.object(repo, "run", side_effect=complete),
        patch.object(repo, "_project_ports", return_value=(actual.web_port, actual.postgres_port)),
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert repo.load_runtime() == actual
    assert repo.RUNTIME_ENV.read_text() == repo.metadata_contents(repo.runtime_metadata(actual))


@pytest.mark.parametrize(
    "arguments",
    [
        ("create", "--scale", "web=0", "web"),
        ("create", "--scale=web=0", "web"),
        ("scale", "web=0"),
        ("scale", "--", "web=0"),
    ],
)
def test_create_and_scale_confirm_web_removal(isolated_runtime: repo.RuntimeConfig, arguments: tuple[str, ...]) -> None:
    repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": "https://old.example"})
    with (
        patch.object(repo, "run"),
        patch.object(repo, "_regular_container", side_effect=repo._NoContainer("removed")),
        patch.object(repo, "_web_container_origin", side_effect=repo.HarnessError("missing web")),
    ):
        assert repo.development_compose_cli(list(arguments)) == 0
    assert repo.RUNTIME_ENV.read_text() == repo.metadata_contents(
        repo.runtime_metadata(isolated_runtime, use_launch_origin=False)
    )


def test_compose_pins_public_ports(isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write_runtime(isolated_runtime)
    requested = repo.runtime_config(41, root=repo.ROOT)
    metadata = repo.runtime_metadata(requested)
    ports = {key: value for key, value in metadata.items() if key.endswith("_PORT") or key == "POSTGRES_PORT_TEST"}
    for key in ports:
        monkeypatch.setenv(key, "9999")
    with (
        patch.object(repo, "run") as run,
        patch.object(repo, "_project_ports", return_value=(requested.web_port, requested.postgres_port)),
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    child = run.call_args.kwargs["env"]
    assert {key: child.get(key) for key in ports} == ports


def test_mixed_bindings_do_not_report_success(
    isolated_runtime: repo.RuntimeConfig, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.write_runtime(isolated_runtime)
    requested = repo.runtime_config(41, root=repo.ROOT)
    with (
        patch.object(repo, "run"),
        patch.object(repo, "_project_ports", return_value=(isolated_runtime.web_port, requested.postgres_port)),
        pytest.raises(repo.HarnessError, match="bindings"),
    ):
        repo.cmd_up(Namespace(port_offset=41, reuse=True))
    assert not capsys.readouterr().out
    assert repo.load_runtime() == isolated_runtime


@pytest.mark.parametrize(
    "operation",
    [
        ("up", "-d", "postgres"),
        ("up", "-d", "web"),
        ("up", "-d", "api"),
        ("stop", "postgres"),
        ("kill", "postgres"),
    ],
)
def test_scoped_mutation_excludes_offset_change(
    isolated_runtime: repo.RuntimeConfig, operation: tuple[str, ...]
) -> None:
    repo.write_runtime(isolated_runtime)
    started = Event()
    release = Event()

    def compose(command: list[str], **kwargs: object) -> None:
        if command[-1] == operation[-1]:
            started.set()
            assert release.wait(10)

    with patch.object(repo, "run", side_effect=compose), ThreadPoolExecutor(max_workers=1) as pool:
        scoped = pool.submit(repo.development_compose_cli, list(operation))
        try:
            assert started.wait(5)
            assert repo.development_compose_cli(["ps"]) == 0
            with pytest.raises(repo.HarnessError, match="Compose"):
                repo.cmd_up(Namespace(port_offset=41, reuse=True))
        finally:
            release.set()
        assert scoped.result() == 0
    assert repo.load_runtime() == isolated_runtime


@pytest.mark.parametrize("replicas", ["1", "0", "00"])
@pytest.mark.parametrize("no_deps", [False, True])
def test_scale_caddy_dependency(isolated_runtime: repo.RuntimeConfig, no_deps: bool, replicas: str) -> None:
    repo.write_runtime(isolated_runtime)
    origin = "https://replacement.example"
    with patch.object(repo, "_web_container_origin", return_value=origin) as inspect:
        invoke_compose(isolated_runtime, "scale", *(["--no-deps"] if no_deps else []), f"caddy={replicas}")
    assert inspect.called is not no_deps
    assert (origin in repo.RUNTIME_ENV.read_text()) is not no_deps


@pytest.mark.parametrize(
    "args",
    [("scale", "web=00"), ("up", "-d", "--scale", "web=00", "web"), ("create", "--scale=web=00", "web")],
)
def test_numeric_zero_removes_web(isolated_runtime: repo.RuntimeConfig, args: tuple[str, ...]) -> None:
    repo._write_runtime_metadata(isolated_runtime, environ={"APP_PUBLIC_BASE_URL": "https://old.example"})
    with (
        patch.object(repo, "run"),
        patch.object(repo, "_web_container_origin", side_effect=repo._NoContainer("removed")),
    ):
        assert repo.development_compose_cli(list(args)) == 0
    assert "https://old.example" not in repo.RUNTIME_ENV.read_text()


@pytest.mark.parametrize("operation", [("up", "-d"), ("stop",), ("kill",)])
def test_offset_switch_allows_inspection_but_blocks_mutation(
    isolated_runtime: repo.RuntimeConfig, operation: tuple[str, ...]
) -> None:
    repo.write_runtime(isolated_runtime)
    requested = repo.runtime_config(41, root=repo.ROOT)
    started = Event()
    release = Event()

    def compose(command: list[str], **kwargs: object) -> None:
        if command[-1] == "--build":
            started.set()
            assert release.wait(10)

    with (
        patch.object(repo, "run", side_effect=compose),
        patch.object(repo, "_project_ports", return_value=(requested.web_port, requested.postgres_port)),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        launch = pool.submit(repo.cmd_up, Namespace(port_offset=41, reuse=True))
        try:
            assert started.wait(5)
            assert repo.development_compose_cli(["ps"]) == 0
            assert repo.development_compose_cli([*operation, "postgres"]) == 1
        finally:
            release.set()
        launch.result()
    assert repo.load_runtime() == requested
    invoke_compose(requested, *operation, "postgres")


@pytest.mark.parametrize("status", [0, 17])
def test_staging_cleanup_preserves_compose_result(isolated_runtime: repo.RuntimeConfig, status: int) -> None:
    repo.write_runtime(isolated_runtime)
    origin = "https://recreated.example"
    failure = repo.subprocess.CalledProcessError(status, ["docker"]) if status else None
    cleanup = repo.tempfile.TemporaryDirectory.cleanup

    def fail_cleanup(directory: repo.tempfile.TemporaryDirectory[str]) -> None:
        cleanup(directory)
        raise OSError("simulated directory still in use")

    with (
        patch.object(repo.tempfile.TemporaryDirectory, "cleanup", fail_cleanup),
        patch.object(repo, "run", side_effect=failure),
        patch.object(repo, "_web_container_origin", return_value=origin),
    ):
        assert repo.development_compose_cli(["up", "-d", "web"]) == status
    assert f"APP_PUBLIC_BASE_URL={origin}" in repo.RUNTIME_ENV.read_text().splitlines()


@pytest.mark.parametrize(
    "options",
    [
        ("-T", "-e", "DATABASE_URL"),
        ("-T", "-u", "operator", "-e", "DATABASE_URL"),
        ("-Tu", "operator", "-e", "DATABASE_URL"),
        ("-Tw", "/app", "-e", "DATABASE_URL"),
        ("-iTe", "DATABASE_URL"),
        ("-it", "-e", "DATABASE_URL"),
        ("-i", "-t", "-e", "DATABASE_URL"),
        ("-ite", "DATABASE_URL"),
        ("-iTeDATABASE_URL",),
        ("-Tuoperator", "-Te=DATABASE_URL"),
        ("--index", "1", "--env", "DATABASE_URL"),
        ("-u", "operator", "--env=DATABASE_URL"),
        ("-w", "/app", "-eDATABASE_URL"),
    ],
)
def test_exec_forwards_requested_shell_variable(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch, options: tuple[str, ...]
) -> None:
    repo.write_runtime(isolated_runtime)
    original = repo.RUNTIME_ENV.read_bytes()
    synthetic = "postgresql+psycopg://localhost/synthetic_management"
    monkeypatch.setenv("DATABASE_URL", synthetic)
    monkeypatch.setenv("POSTGRES_PASSWORD", "synthetic-unused")
    arguments = ("--ansi", "never", "exec", *options, "api", "true")
    command, child = invoke_compose(isolated_runtime, *arguments)
    assert command[-len(arguments) :] == list(arguments)
    assert child["DATABASE_URL"] == synthetic
    assert not child.get("POSTGRES_PASSWORD")
    assert repo.RUNTIME_ENV.read_bytes() == original


def test_exec_keeps_payload_and_assignments_opaque(
    isolated_runtime: repo.RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.write_runtime(isolated_runtime)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/synthetic_unused")
    monkeypatch.setenv("POSTGRES_PASSWORD", "synthetic-requested")
    args = ("exec", "-e", "POSTGRES_PASSWORD", "-e", "DATABASE_URL=synthetic", "api", "echo", "-e", "DATABASE_URL")
    command, child = invoke_compose(isolated_runtime, *args)
    assert command[-len(args) :] == list(args)
    assert child["POSTGRES_PASSWORD"] == "synthetic-requested"
    assert not child.get("DATABASE_URL")
    for action in ("ps", "down"):
        _, inspected = invoke_compose(isolated_runtime, action)
        assert not inspected.get("POSTGRES_PASSWORD")
        assert not inspected.get("DATABASE_URL")
