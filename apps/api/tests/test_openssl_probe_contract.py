"""Offline acceptance contracts for the production-image OpenSSL probe."""

import json
import runpy
import struct
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "security/trivy"
PROBE = SCRIPTS / "verify-api-openssl.py"


@pytest.fixture(autouse=True)
def add_probe_import_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))


def manifest() -> dict:
    wheel = "/opt/api-venv/lib/python3.12/site-packages/psycopg_binary.libs"
    system = "/usr/lib/x86_64-linux-gnu"
    paths = {
        "system_ssl": f"{system}/libssl.so.3",
        "system_crypto": f"{system}/libcrypto.so.3",
        "wheel_ssl": f"{wheel}/libssl-1234.so.3",
        "wheel_crypto": f"{wheel}/libcrypto-1234.so.3",
        "wheel_libpq": f"{wheel}/libpq-1234.so.5",
    }
    return {
        "schema": 2,
        "image_id": "sha256:" + "a" * 64,
        "platform": "linux/amd64",
        "families": {
            family: {"revision": "3.5.4", "version": "OpenSSL 3.5.4 30 Sep 2025", "intent": intent}
            for family, intent in (("system", "update"), ("wheel", "retain"))
        },
        "roles": {
            role: {"path": path, "soname": path.split("/")[-1], "sha256": "b" * 64} for role, path in paths.items()
        },
        "libpq": {"build": 180000, "runtime": 180000},
        "providers": [],
        "active_providers": {"system": ["default"], "wheel": ["default"]},
    }


def test_expectations_allow_independent_families() -> None:
    data = manifest()
    runpy.run_path(str(PROBE))["validate_manifest"](data, data["image_id"])


@pytest.mark.parametrize("defect", ["image", "platform", "alias", "family", "digest", "role", "intent", "libpq"])
def test_manifest_rejects_misattribution(defect: str) -> None:
    data = manifest()
    image = data["image_id"]
    match defect:
        case "image":
            image = "sha256:" + "f" * 64
        case "platform":
            data["platform"] = "linux/arm64"
        case "alias":
            data["roles"]["wheel_ssl"] = data["roles"]["system_ssl"]
        case "family":
            data["roles"]["wheel_ssl"]["path"] = "/tmp/libssl-1234.so.3"
        case "digest":
            data["roles"]["system_ssl"]["sha256"] = ""
        case "role":
            del data["roles"]["wheel_libpq"]
        case "intent":
            data["families"]["system"]["intent"] = "whatever"
        case "libpq":
            data["libpq"]["runtime"] = True
    probe = runpy.run_path(str(PROBE))
    with pytest.raises(probe["ProbeFailure"]):
        probe["validate_manifest"](data, image)


def test_diagnostic_rejects_network_and_generic_tls_failures() -> None:
    matches = runpy.run_path(str(PROBE))["matches_rejection"]
    assert matches("SSL error: certificate verify failed", "unknown_issuer")
    assert matches('server certificate for "alternate" does not match host name "database"', "hostname_mismatch")
    assert not matches("connection refused", "unknown_issuer")
    assert not matches("SSL connection has been closed unexpectedly", "hostname_mismatch")
    assert not matches("SSL error: certificate verify failed", "hostname_mismatch")


def test_rejected_arguments_are_redacted() -> None:
    command = [sys.executable, str(PROBE), "db-rejection", "--reason", "secret-marker"]
    process = subprocess.run(command, capture_output=True, text=True, timeout=10)
    assert process.returncode == 2
    assert "secret-marker" not in process.stdout + process.stderr
    assert json.loads(process.stdout)["status"] == "error"


def test_native_probe_does_not_accept_external_fixture_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = runpy.run_path(str(PROBE))
    main = probe["main"]
    monkeypatch.setattr(sys, "argv", ["probe", "check", "--order", "ssl-first"])
    reached = []
    monkeypatch.setitem(main.__globals__, "enable_deadline", lambda: reached.append(True))
    monkeypatch.setitem(main.__globals__, "read_manifest", lambda *_args: manifest())
    monkeypatch.setitem(main.__globals__, "imports", lambda _order: None)
    monkeypatch.setitem(main.__globals__, "capture", lambda *_args: {})
    assert main() == 0
    assert reached == [True]
    monkeypatch.setattr(sys, "argv", ["probe", "check", "--order", "ssl-first", "--expected", "outside.json"])
    assert main() == 2
    assert reached == [True]


def test_elf_inspector_reads_dynamic_soname() -> None:
    inspect = runpy.run_path(str(SCRIPTS / "inspect-api-components.py"))["elf_dynamic_info"]
    elf = bytearray(512)
    elf[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", elf, 18, 62)
    struct.pack_into("<Q", elf, 40, 64)
    struct.pack_into("<HHH", elf, 58, 64, 3, 0)
    struct.pack_into("<IIQQQQIIQQ", elf, 128, 0, 3, 0, 0, 320, 32, 0, 0, 1, 0)
    struct.pack_into("<IIQQQQIIQQ", elf, 192, 0, 6, 0, 0, 384, 32, 1, 0, 8, 16)
    elf[321:331] = b"libxy.so.3"
    struct.pack_into("<qQ", elf, 384, 14, 1)
    assert inspect(elf)["soname"] == "libxy.so.3"
    struct.pack_into("<qQ", elf, 400, 14, 1)
    with pytest.raises(ValueError):
        inspect(elf)


@pytest.mark.skipif(
    "_ssl" in sys.builtin_module_names,
    reason="Built-in _ssl has no extension filename in CPython import audit events",
)
@pytest.mark.parametrize("order", ["ssl-first", "psycopg-first"])
def test_fresh_process_observes_extension_import_order(order: str) -> None:
    # The Windows API test environment has no procfs. Exercise the native
    # extension load ordering independently of the Linux-only inode check.
    script = """
import runpy, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
probe = runpy.run_path(sys.argv[1])
probe['imports'].__globals__['mapped_native'] = lambda: set()
probe['imports'](sys.argv[2])
"""
    subprocess.run([sys.executable, "-c", script, str(PROBE), order], check=True, timeout=12)


def test_application_accepts_preexisting_pbkdf2_vector() -> None:
    runpy.run_path(str(PROBE))["check_digest"]()


def test_https_fixture_sets_explicit_tls_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    import ssl
    from types import SimpleNamespace

    context = SimpleNamespace(minimum_version=None)

    class CertificateLoadReached(Exception):
        pass

    def load_cert_chain(cert: str, key: str) -> None:
        assert context.minimum_version == ssl.TLSVersion.TLSv1_2
        raise CertificateLoadReached

    context.load_cert_chain = load_cert_chain
    monkeypatch.setattr(ssl, "SSLContext", lambda protocol: context)
    with pytest.raises(CertificateLoadReached):
        runpy.run_path(str(PROBE))["serve"](8443, "unused.pem", "unused.key")


def test_simultaneous_https_and_postgres_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import contextmanager

    probe = runpy.run_path(str(PROBE))
    capture = probe["capture"]
    open_peers = set()

    @contextmanager
    def connection(name: str):
        open_peers.add(name)
        try:
            yield
        finally:
            open_peers.remove(name)

    monkeypatch.setitem(capture.__globals__, "https_get", lambda *args: connection("https"))
    monkeypatch.setitem(capture.__globals__, "database", lambda: connection("postgres"))
    monkeypatch.setitem(capture.__globals__, "check_digest", lambda: None)

    def inspect(expected: dict) -> dict:
        assert open_peers == {"https", "postgres"}
        return {"sha256": {}}

    monkeypatch.setitem(capture.__globals__, "native_checks", inspect)
    assert capture(manifest()) == {"sha256": {}}
    assert not open_peers


@pytest.mark.parametrize(
    "error,exit_code,status",
    [
        ("inventory", 2, "error"),
        ("runtime", 1, "fail"),
        ("timeout", 124, "error"),
    ],
)
def test_probe_exit_classification(
    error: str, exit_code: int, status: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    probe = runpy.run_path(str(PROBE))
    main = probe["main"]
    monkeypatch.setattr(sys, "argv", ["probe", "db-rejection", "--reason", "unknown_issuer"])
    monkeypatch.setitem(main.__globals__, "enable_deadline", lambda: None)

    def fail(reason: str) -> None:
        if error == "inventory":
            raise probe["InvalidInventory"]("manifest")
        if error == "timeout":
            raise TimeoutError("secret-marker")
        raise OSError("secret-marker")

    monkeypatch.setitem(main.__globals__, "db_rejection", fail)
    assert main() == exit_code
    output = capsys.readouterr()
    assert json.loads(output.out)["status"] == status
    assert "secret-marker" not in output.out + output.err


def test_provider_inventory_requires_inactive_installed_module() -> None:
    probe = runpy.run_path(str(PROBE))
    installed = Path("/usr/lib/x86_64-linux-gnu/ossl-modules/legacy.so")
    data = manifest()
    with pytest.raises(probe["ProbeFailure"], match="installed_providers"):
        probe["check_provider_set"](data["providers"], {installed: "system"})
    data["providers"] = [{"path": str(installed), "family": "system", "sha256": "a" * 64}]
    probe["check_provider_set"](data["providers"], {installed: "system"})
    with pytest.raises(probe["ProbeFailure"], match="installed_providers"):
        probe["check_provider_set"](data["providers"], {installed: "wheel"})


def test_unexpected_active_legacy_provider_is_rejected() -> None:
    probe = runpy.run_path(str(PROBE))
    lib = Mock()
    lib.OSSL_PROVIDER_get0_name.side_effect = {1: b"legacy", 2: b"default"}.__getitem__
    lib.OSSL_PROVIDER_do_all.side_effect = lambda _ctx, visit, data: visit(1, data) and visit(2, data)
    assert probe["check_active_providers"](lib, ["default", "legacy"]) == ["default", "legacy"]
    with pytest.raises(probe["ProbeFailure"], match="active_providers"):
        probe["check_active_providers"](lib, ["default"])


@pytest.mark.parametrize("names", [None, [], ["default", "default"], ["default", "../legacy"]])
def test_manifest_requires_reviewed_active_provider_names(names: object) -> None:
    probe = runpy.run_path(str(PROBE))
    data = manifest()
    data["active_providers"]["wheel"] = names
    with pytest.raises(probe["ProbeFailure"], match="active_providers"):
        probe["validate_manifest"](data, data["image_id"])
