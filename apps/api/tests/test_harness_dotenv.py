"""Real dotenv files through the private startup pipeline; synthetic secrets only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from apps.api.tests.support.filesystem import assert_private_path

from app.core.settings import Settings
from app.integrations.lbx.customer import sign_widget_jwt
from scripts import repo

from .support.backend_consumers import backend_consumer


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
    assert repo.read_runtime_env().get("NEXT_PUBLIC_KERNEL_WEB_BASE_URL") == (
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
    forwarded = repo.read_runtime_env()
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
    public_values = [repo.RUNTIME_JSON.read_text(), capsys.readouterr().out]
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
    forwarded = repo.read_runtime_env()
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
    for public in (repo.RUNTIME_JSON.read_text(), capsys.readouterr().out):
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
    forwarded = repo.read_runtime_env()
    assert forwarded["CATALOG_SOURCE_TIMEOUT_SECONDS"] == "1.2"
    assert forwarded["CATALOG_TOTAL_TIMEOUT_SECONDS"] == "0.8"
    assert "CATALOG_SOURCE_TIMEOUT_SECONDS" not in repo.RUNTIME_JSON.read_text(encoding="utf-8")
