from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "security/trivy/openssl_fixture.py"


@pytest.fixture(autouse=True)
def add_fixture_import_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(FIXTURE.parent))


def load_fixture() -> ModuleType:
    spec = importlib.util.spec_from_file_location("openssl_fixture", FIXTURE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bad_input_emits_only_bounded_json(tmp_path: Path) -> None:
    expected = tmp_path / "secret-path.json"
    expected.write_text("invalid-sensitive-text", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(FIXTURE), "synthetic"],
        input=expected.read_bytes(),
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 2
    assert not result.stderr
    assert len(result.stdout) <= 32768
    assert json.loads(result.stdout)["status"] == "error"
    assert json.loads(result.stdout)["reason"] == "invalid_input_or_environment"
    assert b"secret-path" not in result.stdout
    assert b"sensitive" not in result.stdout


def test_database_cases_change_only_trust_or_hostname(tmp_path: Path) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    good = fixture.app_args()
    wrong_ca = fixture.app_args(ca="untrusted-ca.pem")
    wrong_host = fixture.app_args(host="wrong-pg.any972.test")
    url = next(value for value in good if value.startswith("DATABASE_URL="))
    assert "pg.any972.test" in url and "sslmode=verify-full" in url
    assert "connect_timeout=" in url and "sslrootcert=/run/any972/ca.pem" in url
    assert url.replace("/ca.pem", "/untrusted-ca.pem") in wrong_ca
    assert url.replace("@pg.", "@wrong-pg.") in wrong_host


@pytest.mark.parametrize(("check", "reason"), [("mapped_roles", "mapped_roles"), ("private-text", "probe_failed")])
def test_probe_failure_forwards_only_owned_diagnostic_names(tmp_path: Path, check: str, reason: str) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)
    result = subprocess.CompletedProcess([], 1, json.dumps({"status": "fail", "check": check}).encode())
    with pytest.raises(module.Failure) as failure:
        fixture.probe_result(result, {"status": "pass", "check": "unknown_issuer"}, "wrong_db_rejection")
    assert failure.value.reason == reason and failure.value.code == 1


@pytest.mark.parametrize(
    ("expected", "observed", "diagnostic"),
    [
        ({"status": "pass", "check": "unknown_issuer"}, {"status": "pass"}, "wrong_db_rejection"),
        (
            {"status": "passed", "pools": ["kernel", "lbx-source", "lbx-account"]},
            {"status": "passed", "pools": ["kernel", "lbx-source"]},
            "invalid_pool_evidence",
        ),
        (
            {"status": "pass", "check": "native_tls", "versions": {"libpq_runtime": 180000}},
            {"status": "pass", "check": "native_tls", "versions": {"libpq_runtime": 180000.0}},
            "invalid_native_evidence",
        ),
        (
            {"status": "pass", "check": "unknown_issuer"},
            {"status": "pass", "check": "unknown_issuer", "extra": "private-text"},
            "wrong_db_rejection",
        ),
    ],
)
def test_probe_contract_rejects_malformed_success(
    tmp_path: Path, expected: dict, observed: dict, diagnostic: str
) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)
    valid = subprocess.CompletedProcess([], 0, json.dumps(expected).encode())
    assert fixture.probe_result(valid, expected, diagnostic) == expected
    result = subprocess.CompletedProcess([], 0, json.dumps(observed).encode())
    with pytest.raises(module.Failure, match=f"^{diagnostic}$"):
        fixture.probe_result(result, expected, diagnostic)


@pytest.mark.parametrize("reason", ["unknown_issuer", "hostname_mismatch"])
def test_negative_requires_alembic_and_not_ready_and_specific_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    calls = []

    def container(
        role: str, args: list[str], image: str, command: tuple[str, ...] = (), *, detached: bool = False
    ) -> subprocess.CompletedProcess[bytes]:
        calls.append((role, list(command), list(args)))
        if role.endswith("alembic"):
            message = (
                b"SSL error: certificate verify failed"
                if reason == "unknown_issuer"
                else b'server certificate for "pg.any972.test" (and 1 other name) does not match host name "wrong-pg.any972.test"'
            )
            return subprocess.CompletedProcess([], 1, message)
        return subprocess.CompletedProcess([], 0, json.dumps({"status": "pass", "check": reason}).encode())

    def health(role: str, path: str, status: int, value: str) -> None:
        calls.append((role, [path, status, value], []))

    monkeypatch.setattr(fixture, "container", container)
    monkeypatch.setattr(fixture, "health", health)
    fixture.negative(reason)
    assert calls[0][1][-1] == "current"
    assert calls[1][1] == []
    assert calls[2][1] == ["ready", 503, "not_ready"]
    assert calls[3][1][-3:] == ["db-rejection", "--reason", reason]
    assert calls[0][2] == calls[1][2] == calls[3][2]


def test_cleanup_targets_only_owned_resources_and_removes_volumes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    fixture.started = True
    commands = []
    container_id, network_id = "a" * 12, "b" * 12

    def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
        commands.append(args)
        result = (
            {("ps", "-aq"): container_id, ("network", "ls"): network_id}.get(args[:2], "")
            if commands.count(args) == 1
            else ""
        )
        return subprocess.CompletedProcess([], 0, result.encode())

    monkeypatch.setattr(fixture, "docker", docker)
    assert fixture.cleanup()
    label = "label=" + fixture.label
    assert commands == [
        ("ps", "-aq", "--filter", label),
        ("rm", "--force", "--volumes", container_id),
        ("network", "ls", "-q", "--filter", label),
        ("network", "rm", network_id),
        ("ps", "-aq", "--filter", label),
        ("network", "ls", "-q", "--filter", label),
    ]


@pytest.mark.parametrize("exit_code", [1, 2, 124, 130, 143])
def test_failure_cleans_partial_fixture_before_single_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exit_code: int,
) -> None:
    module = load_fixture()
    cleanup = []

    def interrupted(self: object, manifest: dict) -> None:
        raise module.Failure("test_interruption", exit_code)

    def cleaned(self: object) -> bool:
        cleanup.append(True)
        return True

    monkeypatch.setattr(module.Fixture, "verify", interrupted)
    monkeypatch.setattr(module.Fixture, "cleanup", cleaned)
    monkeypatch.setattr(module.signal, "signal", lambda *_args: None)
    assert module.main(["image"], io.BytesIO(b"{}")) == exit_code
    assert cleanup == [True]
    output = capsys.readouterr()
    assert not output.err and len(output.out.splitlines()) == 1
    assert json.loads(output.out)["cleanup"] == "passed"


def test_db_startup_failure_requires_certificate_diagnosis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)

    def stopped(*_args: object) -> None:
        raise module.Failure("service_stopped")

    monkeypatch.setattr(fixture, "health", stopped)
    monkeypatch.setattr(fixture, "docker", lambda *_args: subprocess.CompletedProcess([], 0, b"connection refused"))
    with pytest.raises(module.Failure, match="uncorroborated_startup_failure"):
        fixture.negative_health("test-api", "unknown_issuer")
    monkeypatch.setattr(
        fixture, "docker", lambda *_args: subprocess.CompletedProcess([], 0, b"SSL error: certificate verify failed")
    )
    fixture.negative_health("test-api", "unknown_issuer")


@pytest.mark.parametrize("snippet", ["HEALTH", "PRIVILEGES"])
def test_optimized_python_still_rejects_bad_evidence(snippet: str) -> None:
    module = load_fixture()
    prelude = """
import http.client
from pathlib import Path
from unittest.mock import MagicMock
Path.read_text = lambda self: 'Uid: 0 0 0 0\\nCapEff: 1\\nCapPrm: 1\\nCapBnd: 1\\nNoNewPrivs: 0'
http.client.HTTPConnection = MagicMock()
http.client.HTTPConnection.return_value.getresponse.return_value.status = 200
http.client.HTTPConnection.return_value.getresponse.return_value.read.return_value = b'{"status":"ready"}'
"""
    result = subprocess.run(
        [sys.executable, "-O", "-c", prelude + getattr(module, snippet), "ready", "503", "not_ready"],
        capture_output=True,
        check=False,
        timeout=20,
    )
    assert result.returncode != 0
