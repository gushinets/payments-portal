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
def test_negative_requires_alembic_and_failed_startup_and_specific_probe(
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

    def negative_health(role: str, rejection: str) -> None:
        calls.append((role, [rejection], []))

    monkeypatch.setattr(fixture, "container", container)
    monkeypatch.setattr(fixture, "negative_health", negative_health)
    fixture.negative(reason)
    assert calls[0][1][-1] == "current"
    assert calls[1][1] == []
    assert calls[2][:2] == (reason + "-api", [reason])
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

    def docker(*args: str, timeout: float) -> subprocess.CompletedProcess[bytes]:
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
        ("network", "ls", "-q", "--filter", label),
        ("rm", "--force", "--volumes", container_id),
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

    monkeypatch.setattr(fixture, "poll", stopped)
    state, logs = b"exited 3", b"connection refused"

    def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess([], 0, state if args[0] == "inspect" else logs)

    monkeypatch.setattr(fixture, "docker", docker)
    with pytest.raises(module.Failure, match="uncorroborated_startup_failure"):
        fixture.negative_health("test-api", "unknown_issuer")
    startup = b"INFO: Waiting for application startup.\n"
    rejection = b"SSL error: certificate verify failed\nERROR: Application startup failed. Exiting.\n"
    logs = startup + rejection
    fixture.negative_health("test-api", "unknown_issuer")
    for logs in (rejection, startup + rejection + b"x" * module.MAX_JSON):
        with pytest.raises(module.Failure, match="uncorroborated_startup_failure"):
            fixture.negative_health("test-api", "unknown_issuer")
    logs = startup + rejection
    for state in (b"exited 0", b"running 3"):
        with pytest.raises(module.Failure, match="uncorroborated_startup_failure"):
            fixture.negative_health("test-api", "unknown_issuer")


@pytest.mark.parametrize("serving", [b"Application startup complete.", b"Uvicorn running on http://0.0.0.0:8000"])
def test_negative_api_rejects_serving_before_first_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, serving: bytes
) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)
    logs = (
        b"INFO: Waiting for application startup.\nINFO: "
        + serving
        + b"\nSSL error: certificate verify failed\nERROR: Application startup failed. Exiting.\n"
    )
    commands = []

    def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
        commands.append(args)
        if args[0] == "exec":
            return subprocess.CompletedProcess([], 1, b"")
        if args[0] == "inspect":
            state = b"false" if args[2] == "{{.State.Running}}" else b"exited 3"
            return subprocess.CompletedProcess([], 0, state)
        return subprocess.CompletedProcess([], 0, logs)

    monkeypatch.setattr(fixture, "docker", docker)
    with pytest.raises(module.Failure, match="^accepted_invalid_peer$"):
        fixture.negative_health("test-api", "unknown_issuer")
    assert [args[0] for args in commands] == ["exec", "inspect", "inspect", "logs"]
    assert commands[-1] == ("logs", fixture.name + "-test-api")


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


@pytest.mark.parametrize("http_status", [200, 503, 404])
def test_negative_api_rejects_any_http_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, http_status: int
) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)
    prelude = """
import http.client
from unittest.mock import MagicMock
http.client.HTTPConnection = MagicMock()
response = http.client.HTTPConnection.return_value.getresponse.return_value
response.status = HTTP_STATUS
response.read.return_value = b'{"status":"not_ready"}'
""".replace("HTTP_STATUS", str(http_status))

    def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
        if args[0] == "exec":
            return subprocess.run(
                [sys.executable, "-c", prelude + args[4], *args[5:]], capture_output=True, check=False, timeout=10
            )
        if args[0] == "inspect":
            return subprocess.CompletedProcess([], 0, b"false")
        return subprocess.CompletedProcess([], 0, b"SSL error: certificate verify failed")

    monkeypatch.setattr(fixture, "docker", docker)
    with pytest.raises(module.Failure, match="^accepted_invalid_peer$"):
        fixture.negative_health("test-api", "unknown_issuer")


def test_cleanup_after_removal_timeout_visits_other_resources_and_verifies_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    fixture.started = True
    cids = ["a" * 12, "b" * 12]
    network = "c" * 12
    calls: list[tuple[str, ...]] = []
    timeouts: list[float] = []

    def docker(*args: str, timeout: float = 90) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        timeouts.append(timeout)
        if args[0] == "rm" and args[-1] == cids[0]:
            raise subprocess.TimeoutExpired("docker", timeout)
        inventory = {("ps", "-aq"): " ".join(cids), ("network", "ls"): network}
        output = inventory.get(args[:2], "") if calls.count(args) == 1 else ""
        return subprocess.CompletedProcess([], 0, output.encode())

    monkeypatch.setattr(fixture, "docker", docker)
    assert not fixture.cleanup()
    assert ("rm", "--force", "--volumes", cids[1]) in calls
    assert ("network", "rm", network) in calls
    label = "label=" + fixture.label
    assert calls[-2:] == [("ps", "-aq", "--filter", label), ("network", "ls", "-q", "--filter", label)]
    assert all(0 < timeout < 45 for timeout in timeouts)


@pytest.mark.parametrize("appears", [True, False])
@pytest.mark.parametrize("resource", ["network", "network_eof", "network_eof_transient", "container"])
def test_cleanup_reconciles_interrupted_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appears: bool, resource: str
) -> None:
    module = load_fixture()
    fixture = module.Fixture("image", tmp_path)
    now = 0.0
    removed = False
    lookup_failed = False
    resource_id = "a" * 12
    listing = ("ps", "-aq") if resource == "container" else ("network", "ls")

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    def docker(*args: str, timeout: float = 90) -> subprocess.CompletedProcess[bytes]:
        nonlocal removed, lookup_failed
        if args[:2] == ("network", "create"):
            if resource.startswith("network_eof"):
                return subprocess.CompletedProcess([], 1, b"EOF")
            raise module.Failure("interrupted", 143)
        if args[0] == "run":
            raise subprocess.TimeoutExpired("docker run", timeout)
        if resource == "network_eof_transient" and args[:2] == listing and not lookup_failed:
            assert args[-1].startswith("name=")
            lookup_failed = True
            return subprocess.CompletedProcess([], 1, b"temporary inventory error")
        output = b""
        if args[:2] == listing and appears and now >= 1 and not removed:
            assert "label=" + fixture.label in args
            output = resource_id.encode()
        if args[0] == "rm" or args[:2] == ("network", "rm"):
            assert args[-1] == resource_id
            removed = True
        return subprocess.CompletedProcess([], 0, output)

    monkeypatch.setattr(module.time, "monotonic", lambda: now)
    monkeypatch.setattr(module.time, "sleep", sleep)
    monkeypatch.setattr(fixture, "docker", docker)
    if resource == "network":
        with pytest.raises(module.Failure, match="interrupted") as error:
            fixture.services()
        assert error.value.code == 143
    elif resource.startswith("network_eof"):
        with pytest.raises(module.Failure, match="command_failed") as error:
            fixture.services()
        assert error.value.code == 1
    else:
        with pytest.raises(subprocess.TimeoutExpired):
            fixture.container("pg", [], "image", detached=True)
    assert fixture.cleanup() is appears
    assert removed is appears
    assert 0 < now < 45


def test_attached_container_program_failure_finishes_create(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    monkeypatch.setattr(fixture, "docker", lambda *_args: subprocess.CompletedProcess([], 1, b""))
    assert fixture.container("probe", [], "image").returncode == 1
    assert fixture.pending_create is None


def test_https_readiness_connects_to_fixture_even_with_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = load_fixture().Fixture("image", tmp_path)
    peers = []
    prelude = """
import json,socket,ssl
context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ssl.create_default_context = lambda **kwargs: context
def connect(address, *args, **kwargs):
    print(json.dumps(address))
    raise SystemExit(74)
socket.create_connection = connect
"""

    def poll(args: tuple[str, ...], role: str) -> None:
        if role == "https":
            result = subprocess.run(
                [sys.executable, "-c", prelude + args[4]], capture_output=True, check=False, timeout=10
            )
            assert result.returncode == 74
            peers.append(json.loads(result.stdout))

    monkeypatch.setenv("https_proxy", "http://synthetic-proxy.invalid:3128")
    monkeypatch.setenv("no_proxy", "localhost")
    monkeypatch.setattr(fixture, "docker", lambda *_args: subprocess.CompletedProcess([], 0, b""))
    monkeypatch.setattr(fixture, "container", lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, b""))
    monkeypatch.setattr(fixture, "poll", poll)
    fixture.services()
    assert peers == [["https.any972.test", 8443]]
