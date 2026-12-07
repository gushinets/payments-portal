#!/usr/bin/env python3
"""Own the isolated, synthetic TLS fixtures for one immutable API image."""

from __future__ import annotations

import json
import re
import runpy
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import FrameType
from typing import BinaryIO, NotRequired, TypedDict, TypeVar

from openssl_probe_contract import DatabaseProbeResult, HttpsProbeResult, Manifest, NativeProbeResult, RejectionReason

HERE = Path(__file__).resolve().parent
PG_IMAGE = "postgres:18.4-alpine3.22@sha256:774521500f4c22761b25a6bdb772a0a3c2e8dd32468210bdad9231c5752ea398"
RUN = "/run/any972"
PROBE = "/probe/verify-api-openssl.py"
TLS = "/probe/verify-api-tls.py"
PG = "pg.any972.test"
HTTPS = "https://https.any972.test:8443/health"
MAX_JSON = 32768
REPORT_SCHEMA = 2
ProbeResult = TypeVar("ProbeResult", DatabaseProbeResult, NativeProbeResult, HttpsProbeResult)
HBA = """local all all trust
hostssl all all all scram-sha-256
hostnossl all all all reject
"""
HTTP_SERVED = 73
HEALTH_RESPONSE = """
import http.client,json,sys
c=http.client.HTTPConnection('127.0.0.1',8000,timeout=3)
c.request('GET','/api/health/'+sys.argv[1])
r=c.getresponse()
"""
REJECT_HTTP = HEALTH_RESPONSE + f"raise SystemExit({HTTP_SERVED})"
HEALTH = (
    HEALTH_RESPONSE
    + """
if r.status!=int(sys.argv[2]) or json.loads(r.read(1024))['status']!=sys.argv[3]:
    raise SystemExit(1)
"""
)
PRIVILEGES = """
from pathlib import Path
s=dict(line.split(':',1) for line in Path('/proc/1/status').read_text().splitlines() if ':' in line)
uid=int(s['Uid'].split()[1])
if uid<=0 or int(s['NoNewPrivs'])!=1 or any(int(s[k],16) for k in ('CapEff','CapPrm','CapBnd')):
    raise SystemExit(1)
print(uid)
"""


class FixtureReport(TypedDict):
    schema_version: int
    checks: dict[str, str]
    probes: list[NativeProbeResult]
    status: NotRequired[str]
    image_id: NotRequired[str]
    platform: NotRequired[str]
    uid: NotRequired[int]
    cleanup: NotRequired[str]
    failure_stage: NotRequired[str]
    reason: NotRequired[str]


class Failure(Exception):
    def __init__(self, reason: str, code: int = 1) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


def require(result: subprocess.CompletedProcess[bytes]) -> bytes:
    if result.returncode:
        raise Failure("command_failed", 2 if result.returncode in (125, 126, 127) else 1)
    return result.stdout


def mount(path: Path, target: str) -> list[str]:
    return ["--volume", f"{path}:{target}:ro"]


def read_json(stream: BinaryIO) -> dict:
    raw = stream.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise Failure("invalid_manifest", 2)
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise Failure("invalid_manifest", 2)
    return manifest


class Fixture:
    def __init__(self, image: str, directory: Path) -> None:
        self.image = image
        self.dir = directory
        self.name = f"any972-{secrets.token_hex(12)}"
        self.label = f"com.anytoolai.any972={self.name}"
        self.password = secrets.token_hex(24)
        self.deadline = time.monotonic() + 600
        self.stage = "input"
        self.report: FixtureReport = {"schema_version": REPORT_SCHEMA, "checks": {}, "probes": []}
        self.started = False
        self.pending_create: tuple[str, ...] | None = None
        self.probe = runpy.run_path(str(HERE / "verify-api-openssl.py"))

    def command(self, *args: str, timeout: float = 90) -> subprocess.CompletedProcess[bytes]:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Failure("timeout", 124)
        # Keep child logs private, and bound the bytes ever parsed or returned.
        with tempfile.TemporaryFile(dir=self.dir) as output:
            result = subprocess.run(
                args,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=min(timeout, remaining),
                check=False,
            )
            output.seek(0)
            return subprocess.CompletedProcess(args, result.returncode, output.read(MAX_JSON + 1))

    def docker(self, *args: str, timeout: float = 90) -> subprocess.CompletedProcess[bytes]:
        return self.command("docker", *args, timeout=timeout)

    def create(
        self, listing: tuple[str, ...], name: str, *args: str, attached: bool = False
    ) -> subprocess.CompletedProcess[bytes]:
        self.started = True
        self.pending_create = (*listing, "--filter", "label=" + self.label, "--filter", f"name=^/?{name}$")
        result = self.docker(*args)
        # A failed create response can leave the daemon working. An attached
        # container can also return its program's exit status after creating it.
        code = result.returncode
        if code == 0 or (attached and code > 0 and code not in (125, 130, 143)):
            self.pending_create = None
        return result

    def certificates(self) -> None:
        self.stage = "certificates"
        for ca in ("ca", "untrusted-ca"):
            require(
                self.command(
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-subj",
                    f"/CN=ANY972-{ca}",
                    "-addext",
                    "basicConstraints=critical,CA:TRUE",
                    "-keyout",
                    str(self.dir / f"{ca}.key"),
                    "-out",
                    str(self.dir / f"{ca}.pem"),
                )
            )
        for name, hostname in (("pg", PG), ("server", "https.any972.test")):
            key, csr, cert, ext = (self.dir / f"{name}.{suffix}" for suffix in ("key", "csr", "pem", "ext"))
            ext.write_text(
                f"subjectAltName=DNS:{hostname}\nextendedKeyUsage=serverAuth\n",
                encoding="ascii",
            )
            require(
                self.command(
                    "openssl",
                    "req",
                    "-new",
                    "-nodes",
                    "-newkey",
                    "rsa:2048",
                    "-subj",
                    f"/CN={hostname}",
                    "-keyout",
                    str(key),
                    "-out",
                    str(csr),
                )
            )
            require(
                self.command(
                    "openssl",
                    "x509",
                    "-req",
                    "-in",
                    str(csr),
                    "-CA",
                    str(self.dir / "ca.pem"),
                    "-CAkey",
                    str(self.dir / "ca.key"),
                    "-set_serial",
                    str(secrets.randbits(120) + 1),
                    "-days",
                    "1",
                    "-extfile",
                    str(ext),
                    "-out",
                    str(cert),
                )
            )
        # Only the HTTPS service sees this key. Its host parent is a private tempdir.
        for filename in (
            "server.key",
            "server.pem",
            "pg.pem",
            "ca.pem",
            "untrusted-ca.pem",
            "expected.json",
        ):
            (self.dir / filename).chmod(0o444)
        (self.dir / "pg.key").chmod(0o600)
        (self.dir / "pg_hba.conf").write_text(HBA, encoding="ascii")
        (self.dir / "pg_hba.conf").chmod(0o444)

    def container(
        self,
        role: str,
        args: list[str],
        image: str,
        command: tuple[str, ...] = (),
        *,
        detached: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        name = self.name + "-" + role
        return self.create(
            ("ps", "-aq"),
            name,
            "run",
            *(["--detach"] if detached else []),
            "--pull=never",
            "--name",
            name,
            "--label",
            self.label,
            "--network",
            self.name,
            *args,
            image,
            *command,
            attached=not detached,
        )

    def app_args(self, host: str = PG, ca: str = "ca.pem") -> list[str]:
        env = {
            "APP_ENV": "production",
            "APP_PUBLIC_BASE_URL": "https://payments.example.test",
            "INSTANCE_TENANT_ID": "anytoolai",
            "INSTANCE_REGION": "ru",
            "DATABASE_URL": f"postgresql+psycopg://anytoolai:{self.password}@{host}:5432/any972"
            f"?sslmode=verify-full&sslrootcert={RUN}/{ca}&connect_timeout=3",
            "POSTGRES_DB": "any972",
            "POSTGRES_USER": "anytoolai",
            "POSTGRES_PASSWORD": self.password,
            "POSTGRES_HOST": host,
            "POSTGRES_PORT": "5432",
            "CORS_ALLOW_ORIGINS": "https://payments.example.test",
            "SKIP_LEGAL_SEED": "true",
            "BILLING_WORKER_ENABLED": "false",
            "OTEL_SDK_DISABLED": "true",
            "PROBE_IMAGE_ID": self.image,
            "PYTHONPATH": "/app/apps/api",
        }
        args = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges:true"]
        for key, value in env.items():
            args.extend(["--env", f"{key}={value}"])
        for name in ("ca.pem", "untrusted-ca.pem", "expected.json"):
            args.extend(mount(self.dir / name, f"{RUN}/{name}"))
        for name in (
            "verify-api-openssl.py",
            "openssl_probe_contract.py",
            "inspect-api-components.py",
            "verify-api-tls.py",
        ):
            args.extend(mount(HERE / name, "/probe/" + name))
        return args

    def poll(self, args: tuple[str, ...], role: str) -> None:
        end = min(self.deadline, time.monotonic() + 60)
        while time.monotonic() < end:
            result = self.docker(*args)
            if result.returncode == HTTP_SERVED:
                raise Failure("accepted_invalid_peer")
            if result.returncode == 0:
                return
            running = require(self.docker("inspect", "--format", "{{.State.Running}}", self.name + "-" + role))
            if running.strip() != b"true":
                raise Failure("service_stopped")
            time.sleep(1)
        raise Failure("timeout", 124)

    def services(self) -> None:
        self.stage = "network"
        require(
            self.create(
                ("network", "ls", "-q"),
                self.name,
                "network",
                "create",
                "--internal",
                "--label",
                self.label,
                self.name,
            )
        )
        self.stage = "postgres"
        args = [
            "--network-alias",
            PG,
            "--network-alias",
            "wrong-pg.any972.test",
            "--tmpfs",
            "/var/lib/postgresql:rw",
            "--env",
            "POSTGRES_DB=any972",
            "--env",
            "POSTGRES_USER=anytoolai",
            "--env",
            f"POSTGRES_PASSWORD={self.password}",
            "--entrypoint",
            "sh",
        ]
        for name in ("pg.pem", "pg.key", "pg_hba.conf"):
            args.extend(mount(self.dir / name, f"{RUN}/{name}"))
        # PostgreSQL checks the ownership and mode of its key inside the container.
        start = (
            "cp /run/any972/pg.key /tmp/pg.key && chown postgres:postgres /tmp/pg.key "
            "&& chmod 0600 /tmp/pg.key && exec docker-entrypoint.sh postgres "
            "-c ssl=on -c ssl_cert_file=/run/any972/pg.pem -c ssl_key_file=/tmp/pg.key "
            "-c hba_file=/run/any972/pg_hba.conf -c password_encryption=scram-sha-256"
        )
        require(self.container("pg", args, PG_IMAGE, ("-ec", start), detached=True))
        self.poll(
            (
                "exec",
                self.name + "-pg",
                "pg_isready",
                "-h",
                "127.0.0.1",
                "-U",
                "anytoolai",
                "-d",
                "any972",
            ),
            "pg",
        )
        self.stage = "https"
        args = [
            "--network-alias",
            "https.any972.test",
            "--network-alias",
            "wrong-https.any972.test",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            *mount(HERE / "verify-api-openssl.py", PROBE),
            *mount(HERE / "openssl_probe_contract.py", "/probe/openssl_probe_contract.py"),
            *mount(HERE / "inspect-api-components.py", "/probe/inspect-api-components.py"),
        ]
        for name in ("server.key", "server.pem", "ca.pem"):
            args.extend(mount(self.dir / name, f"{RUN}/{name}"))
        require(
            self.container(
                "https",
                args,
                self.image,
                ("python", PROBE, "serve-https"),
                detached=True,
            )
        )
        self.poll(
            (
                "exec",
                self.name + "-https",
                "python",
                "-c",
                "import ssl,urllib.request as u; "
                f"tls=u.HTTPSHandler(context=ssl.create_default_context(cafile='{RUN}/ca.pem')); "
                f"raise SystemExit(u.build_opener(u.ProxyHandler({{}}),tls).open('{HTTPS}',timeout=3).status!=200)",
            ),
            "https",
        )

    def health(self, role: str, path: str, status: int, value: str) -> None:
        self.poll(
            (
                "exec",
                self.name + "-" + role,
                "python",
                "-c",
                HEALTH,
                path,
                str(status),
                value,
            ),
            role,
        )

    def passed(self) -> None:
        self.report["checks"][self.stage] = "passed"

    def negative_health(self, role: str, reason: RejectionReason) -> None:
        name = self.name + "-" + role
        try:
            self.poll(("exec", name, "python", "-c", REJECT_HTTP, "ready"), role)
        except Failure as exc:
            if exc.reason != "service_stopped":
                raise
        else:
            raise Failure("accepted_invalid_peer")

        state = require(self.docker("inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", name))
        # A container can start serving and exit between polls. Check the full
        # bounded Uvicorn startup sequence, including containers already stopped.
        logs = require(self.docker("logs", name))
        if b"Application startup complete." in logs or b"Uvicorn running on " in logs:
            raise Failure("accepted_invalid_peer")
        waiting = logs.find(b"Waiting for application startup.")
        failed = logs.find(b"Application startup failed. Exiting.")
        if not (
            re.fullmatch(rb"exited [1-9][0-9]*", state.strip())
            and len(logs) <= MAX_JSON
            and 0 <= waiting < failed
            and self.probe["matches_rejection"](logs[waiting:failed].decode(errors="replace"), reason)
        ):
            raise Failure("uncorroborated_startup_failure")

    def negative(self, reason: RejectionReason) -> None:
        self.stage = reason
        args = (
            self.app_args(ca="untrusted-ca.pem")
            if reason == "unknown_issuer"
            else self.app_args(host="wrong-pg.any972.test")
        )
        result = self.container(
            reason + "-alembic",
            args,
            self.image,
            ("python", "-m", "alembic", "-c", "apps/api/alembic.ini", "current"),
        )
        if result.returncode != 1 or not self.probe["matches_rejection"](
            result.stdout.decode(errors="replace"), reason
        ):
            raise Failure("expected_alembic_rejection")
        role = reason + "-api"
        require(self.container(role, args, self.image, detached=True))
        self.negative_health(role, reason)
        result = self.container(
            reason + "-probe",
            args,
            self.image,
            ("python", PROBE, "db-rejection", "--reason", reason),
        )
        expected: DatabaseProbeResult = {"status": "pass", "check": reason}
        self.probe_result(result, expected, "wrong_db_rejection")
        self.passed()

    def probe_result(
        self, result: subprocess.CompletedProcess[bytes], expected: ProbeResult, mismatch: str
    ) -> ProbeResult:
        """Verify a complete typed expectation before passing evidence inward."""
        raw = result.stdout
        try:
            payload = json.loads(raw) if len(raw) <= MAX_JSON else None
        except (ValueError, UnicodeError, RecursionError):
            payload = None
        if result.returncode:
            code = result.returncode if result.returncode in (1, 2, 124, 130, 143) else 2
            diagnostic = payload.get("check") if isinstance(payload, dict) else None
            if isinstance(diagnostic, str) and diagnostic in self.probe.get("PROBE_FAILURES", ()):
                raise Failure(diagnostic, code)
            raise Failure("probe_failed", code)
        if not isinstance(payload, dict):
            raise Failure("invalid_probe_output")
        # Compare JSON types as well as values. Python equality treats floats
        # and booleans as equal to certain integers.
        try:
            matches = json.dumps(payload, sort_keys=True) == json.dumps(expected, sort_keys=True)
        except RecursionError:
            raise Failure("invalid_probe_output") from None
        if not matches:
            raise Failure(mismatch)
        return expected

    def verify(self, manifest: dict) -> None:
        self.stage = "image"
        info = (
            require(
                self.docker(
                    "image",
                    "inspect",
                    "--format",
                    "{{.Id}} {{.Os}}/{{.Architecture}}",
                    self.image,
                )
            )
            .decode()
            .split()
        )
        if len(info) != 2 or not re.fullmatch(r"sha256:[a-f0-9]{64}", info[0]) or info[1] != "linux/amd64":
            raise Failure("unsupported_image", 2)
        self.image, platform = info
        self.report.update(image_id=self.image, platform=platform)
        if manifest.get("image_id") != self.image or manifest.get("platform") != platform:
            raise Failure("manifest_image_mismatch", 2)
        try:
            approved: Manifest = self.probe["validate_manifest"](manifest, self.image)
        except self.probe["ProbeFailure"]:
            raise Failure("invalid_manifest", 2) from None
        self.certificates()
        self.services()
        args = self.app_args()
        self.stage = "migration_cycle"
        for i, (action, revision) in enumerate((("upgrade", "head"), ("downgrade", "base"), ("upgrade", "head"))):
            require(
                self.container(
                    f"migrate-{i}",
                    args,
                    self.image,
                    (
                        "python",
                        "-m",
                        "alembic",
                        "-c",
                        "apps/api/alembic.ini",
                        action,
                        revision,
                    ),
                )
            )
        self.passed()
        self.stage = "api"
        require(self.container("api", args, self.image, detached=True))
        self.health("api", "live", 200, "alive")
        self.health("api", "ready", 200, "ready")
        self.report["checks"].update(liveness="passed", readiness="passed")
        self.report["uid"] = int(require(self.docker("exec", self.name + "-api", "python", "-c", PRIVILEGES)))
        self.passed()
        for order in ("ssl-first", "psycopg-first"):
            self.stage = order
            result = self.container(
                order,
                args,
                self.image,
                ("python", PROBE, "check", "--order", order),
            )
            families = approved["families"]
            expected_native: NativeProbeResult = {
                "order": order,
                "status": "pass",
                "check": "native_tls",
                "sha256": {name: item["sha256"] for name, item in approved["roles"].items()},
                "paths": {name: item["path"] for name, item in approved["roles"].items()},
                "versions": {
                    "system_revision": families["system"]["revision"],
                    "wheel_revision": families["wheel"]["revision"],
                    "system_crypto": families["system"]["version"],
                    "wheel_crypto": families["wheel"]["version"],
                    "python_ssl": families["system"]["version"],
                    "libpq_build": approved["libpq"]["build"],
                    "libpq_runtime": approved["libpq"]["runtime"],
                },
                "providers": approved["providers"],
                "active_providers": approved["active_providers"],
            }
            self.report["probes"].append(self.probe_result(result, expected_native, "invalid_native_evidence"))
            self.passed()
        self.stage = "https_pools"
        expected_https: HttpsProbeResult = {"status": "passed", "pools": ["kernel", "lbx-source", "lbx-account"]}
        self.probe_result(
            self.container(
                "tls",
                args,
                self.image,
                (
                    "python",
                    TLS,
                    "--require-patched",
                    "--fixture-url",
                    HTTPS,
                    "--wrong-host-url",
                    "https://wrong-https.any972.test:8443/health",
                    "--ca",
                    RUN + "/ca.pem",
                    "--untrusted-ca",
                    RUN + "/untrusted-ca.pem",
                ),
            ),
            expected_https,
            "invalid_pool_evidence",
        )
        self.passed()
        for reason in ("unknown_issuer", "hostname_mismatch"):
            self.negative(reason)
        self.stage = "trusted_recheck"
        require(
            self.container(
                "trusted-alembic",
                args,
                self.image,
                ("python", "-m", "alembic", "-c", "apps/api/alembic.ini", "current"),
            )
        )
        require(self.container("trusted-api", args, self.image, detached=True))
        self.health("trusted-api", "ready", 200, "ready")
        self.passed()

    def cleanup_command(self, args: tuple[str, ...], remaining_steps: int, *, max_wait: float = 5.0) -> bytes | None:
        # Share the remaining deadline so every removal and both final inventories get a turn.
        budget = min(max_wait, (self.deadline - time.monotonic()) / remaining_steps)
        if budget <= 0:
            return None
        try:
            result = self.docker(*args, timeout=budget)
        except (Failure, OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip() if result.returncode == 0 else None

    def cleanup(self) -> bool:
        if not self.started:
            return True
        self.deadline = time.monotonic() + 45
        owned = "label=" + self.label
        inventories = (
            (("ps", "-aq", "--filter", owned), ("rm", "--force", "--volumes")),
            (("network", "ls", "-q", "--filter", owned), ("network", "rm")),
        )
        ok = self.reconcile_create()
        removals: list[tuple[str, ...]] = []
        for listing, remove in inventories:
            ids = self.cleanup_command(listing, 4)
            if ids is None:
                ok = False
                continue
            for resource_id in ids.split():
                if re.fullmatch(rb"[0-9a-f]{12,64}", resource_id):
                    removals.append((*remove, resource_id.decode("ascii")))
                else:
                    ok = False

        for index, command in enumerate(removals):
            if self.cleanup_command(command, len(removals) - index + len(inventories)) is None:
                ok = False
        for index, (listing, _) in enumerate(inventories):
            if self.cleanup_command(listing, len(inventories) - index) != b"":
                ok = False
        return ok

    def reconcile_create(self) -> bool:
        if self.pending_create is None:
            return True
        # A disconnected Docker client can leave a creation in flight. Reserve
        # cleanup time for owned resources and report uncertainty if it never appears.
        end = self.deadline - 10
        while time.monotonic() < end:
            result = self.cleanup_command(self.pending_create, 4, max_wait=min(5, end - time.monotonic()))
            if result is None:
                break
            if re.fullmatch(rb"[0-9a-f]{12,64}", result):
                self.pending_create = None
                return True
            time.sleep(min(0.25, max(0, end - time.monotonic())))
        return False


def main(args: list[str], manifest_stream: BinaryIO) -> int:
    report: FixtureReport = {
        "schema_version": REPORT_SCHEMA,
        "status": "error",
        "checks": {},
        "probes": [],
        "cleanup": "passed",
    }
    code = 2
    fixture = None

    def interrupt(number: int, _frame: FrameType | None) -> None:
        raise Failure("interrupted", 130 if number == signal.SIGINT else 143)

    signals = [signal.SIGTERM, signal.SIGINT]
    if hasattr(signal, "SIGHUP"):
        signals.append(signal.SIGHUP)
    interrupted_cleanup = []

    def during_cleanup(number: int, _frame: FrameType | None) -> None:
        interrupted_cleanup.append(number)

    for number in signals:
        signal.signal(number, interrupt)
    try:
        if len(args) != 1 or not args[0] or args[0].startswith("-"):
            raise Failure("usage", 2)
        manifest = read_json(manifest_stream)
        with tempfile.TemporaryDirectory(prefix="any972-") as directory:
            fixture = Fixture(args[0], Path(directory))
            report = fixture.report
            (fixture.dir / "expected.json").write_text(json.dumps(manifest), encoding="utf-8")
            try:
                fixture.verify(manifest)
            finally:
                # Finish the bounded cleanup even if another termination request arrives.
                for number in signals:
                    signal.signal(number, during_cleanup)
                report["cleanup"] = "failed"
                try:
                    if fixture.cleanup():
                        report["cleanup"] = "passed"
                except (Failure, OSError, ValueError, subprocess.TimeoutExpired):
                    # An interrupted verification retains its exit code and stage.
                    pass
            if interrupted_cleanup:
                interrupt(interrupted_cleanup[0], None)
            if report["cleanup"] != "passed":
                raise Failure("cleanup_failed")
        code = 0
    except (
        Failure,
        OSError,
        ValueError,
        RecursionError,
        subprocess.TimeoutExpired,
    ) as exc:
        if isinstance(exc, Failure):
            reason, code = exc.reason, exc.code
        elif isinstance(exc, subprocess.TimeoutExpired):
            reason, code = "timeout", 124
        else:
            reason, code = "invalid_input_or_environment", 2
        report.update(failure_stage=fixture.stage if fixture else "input", reason=reason)
    report["status"] = {0: "pass", 1: "fail"}.get(code, "error")
    output = json.dumps(report, separators=(",", ":"))
    if len(output) + 1 > MAX_JSON:
        code = 2
        output = json.dumps(
            {
                "schema_version": REPORT_SCHEMA,
                "status": "error",
                "reason": "report_size",
                "failure_stage": "output",
                "cleanup": report["cleanup"],
            }
        )
    print(output)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], sys.stdin.buffer))
