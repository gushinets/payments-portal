#!/usr/bin/env python3
"""Cross-platform repository and agent harness for Payment Portal."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import tomllib
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager, suppress
from dataclasses import dataclass, asdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, get_type_hints


ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
API_LOCK = API_DIR / "uv.lock"
REPOSITORY_VENV = ROOT / ".venv"
HARNESS_DIR = ROOT / ".harness"
RUNTIME_JSON = HARNESS_DIR / "runtime.json"
RUNTIME_ENV = HARNESS_DIR / "runtime.env"
LEGAL_DIR = ROOT / "docs" / "legal" / "ru" / "2026-07-11"
LEGAL_MANIFEST = LEGAL_DIR / "manifest.json"
GENERATED_DB = ROOT / "docs" / "generated" / "db-schema.md"
GENERATED_OPENAPI = ROOT / "docs" / "generated" / "openapi.json"
GENERATED_API_CONTRACTS = (
    ROOT / "apps" / "web" / "src" / "generated" / "api-contracts"
)
API_CONTRACT_GENERATOR = ROOT / "scripts" / "generate-api-contracts.mjs"
GENERATED_TOKENS = ROOT / "apps" / "web" / "src" / "app" / "tokens.generated.css"
GENERATED_LEGAL_PY = ROOT / "apps" / "api" / "app" / "generated" / "legal_manifest.py"
GENERATED_LEGAL_JSON = ROOT / "apps" / "web" / "src" / "generated" / "legal-manifest.json"
LOCALES_SOURCE = ROOT / "config" / "locales.json"
GENERATED_LOCALES_PY = ROOT / "apps" / "api" / "app" / "generated" / "locales.py"
GENERATED_LOCALES_TS = ROOT / "apps" / "web" / "src" / "generated" / "locales.ts"
REGISTRATION_ACCEPTANCE_TEXT_SOURCE = (
    ROOT / "apps" / "api" / "app" / "domains" / "legal" / "acceptance_text.py"
)
GENERATED_REGISTRATION_ACCEPTANCE_TS = (
    ROOT / "apps" / "web" / "src" / "generated" / "registration-acceptance.ts"
)
API_TEST_PATH = "apps/api/tests"
LEGAL_DOCS_ROOT = ROOT / "docs" / "legal" / "ru"
LOCAL_INSTANCE_TENANT_ID = "anytoolai"
LOCAL_INSTANCE_REGION = "ru"
LINEAR_ISSUE_KEY = r"(?:DEV|ANY)-[1-9][0-9]*"
PR_INLINE_PATTERN = re.compile(r"<!--|`+")
PR_QUOTE = re.compile(r" {0,3}>[ \t]?")
PR_LIST_ITEM = re.compile(r" {0,3}(?:[-+*]|[0-9]{1,9}[.)])(?: {1,4}(?! )|[ \t])")
PR_LINK_TITLE = r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*"""
PR_DEFINITION = re.compile(
    r" {0,3}\[([^\[\]\n]{1,999})\]:[ \t]*(<[^<>\n]+>|[^\s<>]+)" + PR_LINK_TITLE
)
PR_LINK = re.compile(
    r"(?P<image>!?)\[(?P<label>[^\[\]\n]*)\]"
    r"(?:\([ \t]*(?P<target><[^<>\n]*>|[^\s<>)]+)" + PR_LINK_TITLE + r"\)"
    r"|\[(?P<ref>[^\[\]\n]*)\])?"
)
FENCE_PATTERN = re.compile(r" {0,3}(`{3,}|~{3,})")

REMOVED_LEGACY_PERSISTED_ENUM_NAMES = frozenset(
    {
        "BillingPeriod",
        "BundleProductStatus",
        "BundleStatus",
        "CheckoutSessionStatus",
        "EntitlementSource",
        "EntitlementStatus",
        "OrderItemType",
        "OrderStatus",
        "PaymentStatus",
        "PaymentWebhookEventStatus",
        "PlanLimitOveragePolicy",
        "PlanLimitResetPolicy",
        "PlanPriceComponentType",
        "PlanStatus",
        "ProductStatus",
        "RefundStatus",
        "SubscriptionEventType",
        "SubscriptionRenewalMode",
        "SubscriptionScopeType",
        "SubscriptionStatus",
        "WebhookEventStatus",
    }
)


class HarnessError(RuntimeError):
    pass


@dataclass(frozen=True)
class PythonImport:
    line: int
    targets: tuple[str, ...]


@dataclass(frozen=True)
class RuntimeConfig:
    worktree_id: str
    compose_project: str
    web_port: int
    api_port: int
    postgres_port: int
    grafana_port: int
    loki_port: int
    prometheus_port: int
    tempo_port: int
    otlp_grpc_port: int
    otlp_http_port: int
    database_name: str

    @property
    def kernel_mock_port(self) -> int:
        return self.api_port + 9000

    @property
    def test_postgres_port(self) -> int:
        return self.postgres_port + 10000


@dataclass(frozen=True)
class TrivyGateSummary:
    report: str
    critical_vulnerabilities: int
    fixable_high_vulnerabilities: int
    high_or_critical_misconfigurations: int
    high_or_critical_secrets: int

    @property
    def blocking_findings(self) -> int:
        return (
            self.critical_vulnerabilities
            + self.fixable_high_vulnerabilities
            + self.high_or_critical_misconfigurations
            + self.high_or_critical_secrets
        )


def run(
    command: list[str],
    *,
    cwd: Path = ROOT,
    check: bool = True,
    capture: bool = False,
    env: dict[str, str] | None = None,
    echo: bool = True,
    while_running: Callable[[], bool] | None = None,
) -> subprocess.CompletedProcess[str]:
    if echo:
        print(f"+ {subprocess.list2cmdline(command)}")
    if while_running is not None:
        if capture:
            raise HarnessError("An attached command requires inherited output")
        with subprocess.Popen(command, cwd=cwd, text=True, env=env) as process:
            while True:
                try:
                    status = process.wait(timeout=2 if while_running else None)
                    break
                except subprocess.TimeoutExpired:
                    if while_running():
                        while_running = None
        result = subprocess.CompletedProcess(command, status)
        if check:
            result.check_returncode()
        return result
    return subprocess.run(
        command,
        cwd=cwd,
        check=check,
        text=True,
        capture_output=capture,
        env=env,
    )


def tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise HarnessError(f"Required executable is missing: {name}")
    return path


def python_312_executable() -> str:
    if sys.version_info[:2] != (3, 12):
        raise HarnessError(
            "Python 3.12 is required for repository-managed API operations; "
            f"found {sys.version.split()[0]}"
        )
    return str(Path(sys.executable).resolve())


def uv_environment(
    *,
    environ: dict[str, str] | None = None,
    project_environment: Path | None = None,
    python: str | None = None,
) -> dict[str, str]:
    """Build the environment for every repository-managed uv subprocess."""
    environment = dict(os.environ if environ is None else environ)
    environment.pop("VIRTUAL_ENV", None)
    environment["UV_PROJECT_ENVIRONMENT"] = str(
        (project_environment or (ROOT / ".venv")).resolve()
    )
    environment["UV_PYTHON"] = python or python_312_executable()
    environment["UV_PYTHON_DOWNLOADS"] = "never"
    return environment


def runtime_config(port_offset: int = 0, *, root: Path = ROOT) -> RuntimeConfig:
    canonical = str(root.resolve()).replace("\\", "/").lower()
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    slot = (int(digest[:8], 16) % 700) + port_offset
    if not 0 <= slot <= 999:
        raise HarnessError("Port offset places the worktree outside the supported range")
    worktree_id = digest[:8]
    return RuntimeConfig(
        worktree_id=worktree_id,
        compose_project=f"payments-{worktree_id}",
        web_port=30000 + slot,
        api_port=31000 + slot,
        postgres_port=32000 + slot,
        grafana_port=33000 + slot,
        loki_port=34000 + slot,
        prometheus_port=35000 + slot,
        tempo_port=36000 + slot,
        otlp_grpc_port=37000 + slot,
        otlp_http_port=38000 + slot,
        database_name=f"payments_{worktree_id}",
    )


def canonical_check_environment(
    *, root: Path = ROOT, environ: dict[str, str] | None = None
) -> dict[str, str]:
    environment = dict(os.environ if environ is None else environ)
    temp_dir = (root / ".harness" / "tmp").resolve()
    temp_dir.mkdir(parents=True, exist_ok=True)
    for variable in ("TEMP", "TMP", "TMPDIR"):
        environment[variable] = str(temp_dir)
    # Repository source and engineering artifacts are UTF-8 on every host.
    environment["PYTHONUTF8"] = "1"
    if os.name == "nt":
        git = shutil.which("git", path=environment.get("PATH", ""))
        if git:
            bash = Path(git).resolve().parents[1] / "bin" / "bash.exe"
            if bash.is_file():
                # Prefer native Git Bash over Windows' WSL bash launcher.
                environment["PATH"] = str(bash.parent) + os.pathsep + environment.get("PATH", "")
    environment["BILLING_WORKER_ENABLED"] = "false"
    environment["PURCHASE_TEST_TERMS_ENABLED"] = "false"
    environment["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
    environment["INSTANCE_TENANT_ID"] = LOCAL_INSTANCE_TENANT_ID
    environment["INSTANCE_REGION"] = LOCAL_INSTANCE_REGION
    return environment


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            print(
                f"Port {port} bind failed: errno={exc.errno} ({exc.strerror})",
                file=sys.stderr,
            )
            return False
    return True


def runtime_caddy_port(config: RuntimeConfig) -> int:
    return config.otlp_http_port + 1000


def dotenv_value(value: str, line_number: int) -> str:
    """Decode one line without expansion or an API-environment dependency."""
    if not value.startswith(("'", '"')):
        return re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
    quote = value[0]
    pattern = (
        r"'((?:\\'|[^'])*)'\s*(?:#.*)?"
        if quote == "'"
        else r'"((?:\\"|[^"])*)"\s*(?:#.*)?'
    )
    match = re.fullmatch(pattern, value)
    if match is None:
        raise HarnessError(f"Invalid dotenv quoting at line {line_number}")
    escapes = {
        "\\": "\\",
        "'": "'",
        '"': '"',
        "a": "\a",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
    }
    escape_pattern = r"\\([\\'])" if quote == "'" else r"""\\([\\'"abfnrtv])"""
    return re.sub(escape_pattern, lambda item: escapes[item[1]], match[1])


def read_dotenv(path: Path | None = None) -> dict[str, str]:
    if path is None:
        if os.getenv("PYTHON_DOTENV_DISABLED", "").lower() in {"1", "true", "t", "yes", "y"}:
            return {}
        path = ROOT / ".env"
    if not path.exists():
        return {}

    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = dotenv_value(value.strip(), line_number)
    return values


def is_loopback_hostname(hostname: str) -> bool:
    normalized_hostname = hostname.strip().lower()
    if normalized_hostname == "localhost" or normalized_hostname.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized_hostname).is_loopback
    except ValueError:
        return False


def validate_production_caddy_domain(value: str) -> str:
    candidate = value.strip()
    if not candidate:
        raise HarnessError("CADDY_DOMAIN is required")
    if "://" in candidate:
        raise HarnessError("CADDY_DOMAIN must not include a URL scheme")

    parsed = urllib.parse.urlparse(f"//{candidate}")
    if (
        not parsed.hostname
        or parsed.path
        or parsed.params
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
        or parsed.port is not None
    ):
        raise HarnessError("CADDY_DOMAIN must be a bare public hostname")
    if is_loopback_hostname(parsed.hostname):
        raise HarnessError("CADDY_DOMAIN must not use a loopback host in production")
    return candidate


def validate_production_deployment_environment(*, environ: dict[str, str] | None = None) -> None:
    environment = os.environ if environ is None else environ
    if (
        environment.get("KERNEL_MOCK_ENABLED", "0") != "0"
        or any(
            value
            for name, value in environment.items()
            if name.startswith("KERNEL_MOCK_") and name != "KERNEL_MOCK_ENABLED"
        )
        or "kernel-mock" in environment.get("COMPOSE_PROFILES", "")
        or "docker-compose.kernel-mock.dev.yml" in environment.get("COMPOSE_FILE", "")
    ):
        raise HarnessError("Production deployment must not select Kernel mock inputs or profiles")
    validate_production_caddy_domain(environment.get("CADDY_DOMAIN", ""))


def run_private_acl(command: list[str]) -> subprocess.CompletedProcess[bytes]:
    """Apply private-path ACLs without publishing local metadata to stdout."""
    return subprocess.run(command, check=True, capture_output=True, timeout=15)


def protect_private_directory(
    path: Path,
    *,
    os_name: str | None = None,
    environ: dict[str, str] | None = None,
    runner: Callable[[list[str]], object] = run_private_acl,
    icacls_path: str | None = None,
) -> None:
    if (os.name if os_name is None else os_name) != "nt":
        path.chmod(0o700)
        return

    protect_windows_path_acl(
        path,
        permission="(OI)(CI)F",
        failure_message="Failed to protect harness directory ACLs on Windows",
        environ=environ,
        runner=runner,
        icacls_path=icacls_path,
    )


def windows_current_user(*, environ: dict[str, str] | None = None) -> str:
    environment = os.environ if environ is None else environ
    username = environment.get("USERNAME") or environment.get("USER")
    if not username:
        raise HarnessError("Cannot protect runtime.env on Windows: current user is unknown")
    domain = environment.get("USERDOMAIN")
    computer = environment.get("COMPUTERNAME")
    if domain and domain != computer:
        return f"{domain}\\{username}"
    return username


def protect_windows_path_acl(
    path: Path,
    *,
    permission: str,
    failure_message: str,
    environ: dict[str, str] | None = None,
    runner: Callable[[list[str]], object] = run_private_acl,
    icacls_path: str | None = None,
) -> None:
    principal = windows_current_user(environ=environ)
    command = [
        icacls_path or tool("icacls"),
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"{principal}:{permission}",
    ]
    try:
        runner(command)
    except (HarnessError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise HarnessError(failure_message) from exc


def protect_runtime_env_file(
    path: Path,
    *,
    os_name: str | None = None,
    environ: dict[str, str] | None = None,
    runner: Callable[[list[str]], object] = run_private_acl,
    icacls_path: str | None = None,
) -> None:
    if (os.name if os_name is None else os_name) != "nt":
        path.chmod(0o600)
        return

    protect_windows_path_acl(
        path,
        permission="RW",
        failure_message="Failed to protect runtime.env ACLs on Windows",
        environ=environ,
        runner=runner,
        icacls_path=icacls_path,
    )


def _write_runtime_file(
    path: Path, contents: str, *, protect: Callable[[Path], None] | None = None
) -> None:
    temporary_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        if protect is not None:
            temporary_path.touch()
            protect(temporary_path)
        temporary_path.write_text(contents, encoding="utf-8")
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def write_protected_runtime_env_file(path: Path, contents: str) -> None:
    _write_runtime_file(path, contents, protect=protect_runtime_env_file)


LOCAL_POSTGRES_USER = "anytoolai"


def local_postgres_defaults(*, test_worktree_id: str | None = None) -> dict[str, str]:
    """Public local bootstrap convention from ANY-830, never a private input."""
    role = LOCAL_POSTGRES_USER
    if test_worktree_id is not None:
        role = f"{role}_test_{test_worktree_id}"
    return {
        "POSTGRES_USER": role,
        "POSTGRES_PASSWORD": f"{role.replace('_', '-')}-local-only",
    }


def development_database_login(
    environ: Mapping[str, str], *, default_user: str = LOCAL_POSTGRES_USER,
) -> dict[str, str]:
    user = environ.get("POSTGRES_USER", default_user)
    password = environ.get("POSTGRES_PASSWORD")
    if password is None and user == LOCAL_POSTGRES_USER:
        return local_postgres_defaults()
    if not password:
        raise HarnessError("Set POSTGRES_PASSWORD for the development database role")
    return {"POSTGRES_USER": user, "POSTGRES_PASSWORD": password}


def runtime_metadata(
    config: RuntimeConfig, *, use_launch_origin: bool = True, environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Only worktree coordinates and public origins may enter the generated file."""
    caddy_origin = f"http://localhost:{runtime_caddy_port(config)}"
    return {
        "COMPOSE_PROJECT_NAME": config.compose_project,
        "APP_ENV": "development",
        "INSTANCE_TENANT_ID": LOCAL_INSTANCE_TENANT_ID,
        "INSTANCE_REGION": LOCAL_INSTANCE_REGION,
        "POSTGRES_DB": config.database_name,
        "POSTGRES_USER": LOCAL_POSTGRES_USER,
        "POSTGRES_HOST": "postgres",
        "POSTGRES_PORT": str(config.postgres_port),
        "POSTGRES_PORT_TEST": str(config.test_postgres_port),
        "WEB_PORT": str(config.web_port),
        "API_PORT": str(config.api_port),
        "CADDY_PORT": str(runtime_caddy_port(config)),
        "KERNEL_MOCK_PORT": str(config.kernel_mock_port),
        "NEXT_PUBLIC_API_BASE_URL": caddy_origin,
        **development_origins(caddy_origin, read_dotenv() if use_launch_origin else {}, environ if use_launch_origin else {}),
        "GRAFANA_PORT": str(config.grafana_port),
        "LOKI_PORT": str(config.loki_port),
        "PROMETHEUS_PORT": str(config.prometheus_port),
        "TEMPO_PORT": str(config.tempo_port),
        "OTLP_GRPC_PORT": str(config.otlp_grpc_port),
        "OTLP_HTTP_PORT": str(config.otlp_http_port),
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://observability:4318",
        "OTEL_SERVICE_NAME": "payment-portal-api",
    }


_BROWSER_ORIGIN_SCRIPT = """
try {
  const url = new URL(require("node:fs").readFileSync(0, "utf8"));
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password ||
      url.pathname !== "/" || url.search || url.hash || url.origin.includes(",")) {
    process.exit(1);
  }
  process.stdout.write(url.origin);
} catch {
  process.exit(1);
}
"""


class _ParserUnavailable(HarnessError):
    pass


@lru_cache(maxsize=32)
def browser_origin(value: str) -> str:
    """Match the web app's WHATWG host parsing, including IDNs and numeric IPv4."""
    # Generated worktree origins also need to work during teardown without Node.
    if re.fullmatch(r"http://localhost:[1-9][0-9]{0,4}", value) and not value.endswith(":80"):
        return value
    try:
        result = subprocess.run(
            [tool("node"), "-e", _BROWSER_ORIGIN_SCRIPT],
            input=value, encoding="utf-8", capture_output=True, timeout=10, check=False,
            env={key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ},
        )
    except (HarnessError, OSError, subprocess.SubprocessError, UnicodeError):
        raise _ParserUnavailable("Could not parse APP_PUBLIC_BASE_URL with Node.js") from None
    if result.returncode or not result.stdout:
        raise HarnessError("APP_PUBLIC_BASE_URL must be a valid HTTP(S) origin for the CORS list")
    return result.stdout


def development_origins(
    caddy_origin: str, local_env: dict[str, str], environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    process = os.environ if environ is None else environ
    app_public_base_url = process.get("APP_PUBLIC_BASE_URL", local_env.get("APP_PUBLIC_BASE_URL", caddy_origin))
    try:
        origin = urllib.parse.urlsplit(app_public_base_url)
        valid = (
            origin.scheme in {"http", "https"} and origin.hostname and origin.username is None
            and origin.path in {"", "/"} and not origin.query and not origin.fragment
            and (origin.port is None or origin.port > 0)
            and "\\" not in app_public_base_url
            and not any(char.isspace() or ord(char) < 32 for char in app_public_base_url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise HarnessError("APP_PUBLIC_BASE_URL must be a public HTTP(S) origin")
    public_origin = browser_origin(app_public_base_url)
    cors_allow_origins = caddy_origin
    if public_origin != caddy_origin:
        cors_allow_origins = f"{caddy_origin},{public_origin}"
    return {
        "APP_PUBLIC_BASE_URL": app_public_base_url,
        "CORS_ALLOW_ORIGINS": cors_allow_origins,
    }


def development_settings(config: RuntimeConfig) -> dict[str, str]:
    """Resolve server settings for this invocation. Never serialize this mapping."""
    local_env = read_dotenv()
    login = development_database_login(os.environ)
    user = urllib.parse.quote(login["POSTGRES_USER"], safe="")
    password = urllib.parse.quote(login["POSTGRES_PASSWORD"], safe="")
    values = {
        **development_origins(f"http://localhost:{runtime_caddy_port(config)}", local_env),
        **login,
        "DATABASE_URL": (
            f"postgresql+psycopg://{user}:{password}@postgres:5432/{config.database_name}"
        ),
        "SMTP_HOST": local_env.get("SMTP_HOST", ""),
        "SMTP_PORT": local_env.get("SMTP_PORT", "587"),
        "SMTP_USERNAME": local_env.get("SMTP_USERNAME", ""),
        "SMTP_PASSWORD": local_env.get("SMTP_PASSWORD", ""),
        "SMTP_FROM_EMAIL": local_env.get("SMTP_FROM_EMAIL", "support@any-tool-ai.ru"),
        "SMTP_USE_TLS": local_env.get("SMTP_USE_TLS", "true"),
        "NEXT_PUBLIC_KERNEL_WEB_BASE_URL": os.environ.get(
            "NEXT_PUBLIC_KERNEL_WEB_BASE_URL", local_env.get("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", "")
        ),
    }
    # Runtime settings pass through independently of the mock. Keep private values
    # out of runtime.json/doctor/stdout and web; BACKEND_CALLBACKS is the public projection.
    for name in (
        "KERNEL_BASE_URL", "KERNEL_SERVICE_TOKEN", "PURCHASE_TEST_TERMS_ENABLED", "PAID_ACCESS_CLOCK_SKEW_SECONDS",
        "BACKEND_CONSUMERS", "BACKEND_CALLBACKS",
        "PREFLIGHT_TOTAL_TIMEOUT_SECONDS",
        "CATALOG_SOURCE_TIMEOUT_SECONDS", "CATALOG_TOTAL_TIMEOUT_SECONDS",
        "LBX_BASE_URL", "LBX_SERVER_USERNAME", "LBX_SERVER_PASSWORD",
        "LBX_WIDGET_SIGNING_SECRET", "LBX_SELLER_ORGANIZATION_ID",
        "LBX_CUSTOMER_PAYMENT_DELAY_DAYS",
        "LBX_CURRENCY_ID", "LBX_CURRENCY",
        "LBX_CONNECT_TIMEOUT_SECONDS", "LBX_READ_TIMEOUT_SECONDS",
        "LBX_MAX_RESPONSE_BYTES", "LBX_MAX_GET_ATTEMPTS",
        "LBX_RETRY_DELAY_SECONDS", "LBX_MAX_RETRY_DELAY_SECONDS",
        "BILLING_WORKER_ENABLED", "BILLING_WORKER_URGENT_CONCURRENCY",
        "BILLING_WORKER_NORMAL_CONCURRENCY", "BILLING_WORKER_IO_TIMEOUT_SECONDS",
        "BILLING_WORKER_DELIVERY_CONCURRENCY",
        "BILLING_WORKER_SCAN_BATCH_SIZE",
        "BILLING_WIDGET_ACTIVATION_WINDOW_SECONDS",
        "MAPPING_OPERATOR_LOCK_FILE",
    ):
        value = os.environ.get(name, local_env.get(name, ""))
        if "\n" in value or "\r" in value:
            raise HarnessError(f"{name} must be a single-line value")
        if value:
            values[name] = value
    values.setdefault("MAPPING_OPERATOR_LOCK_FILE", "/run/payments-portal/operator.lock")
    if kernel_mock_enabled():
        values["KERNEL_MOCK_ENABLED"] = "1"
        for name in (
            "KERNEL_MOCK_TOKEN",
            "KERNEL_MOCK_SCENARIO",
            "KERNEL_MOCK_DELAY_SECONDS",
        ):
            value = os.environ.get(name, local_env.get(name, ""))
            if "\n" in value or "\r" in value:
                raise HarnessError(f"{name} must be a single-line development value")
            if value:
                values[name] = value
    for value in values.values():
        validate_runtime_value(value)
    return values


def metadata_contents(metadata: Mapping[str, str]) -> str:
    return "".join(f"{key}={quote_runtime_value(value)}\n" for key, value in metadata.items())


def write_runtime(config: RuntimeConfig) -> None:
    development_settings(config)  # Validate before replacing either metadata file.
    _write_runtime_metadata(config)


def _prepare_runtime_directories() -> None:
    HARNESS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    protect_private_directory(HARNESS_DIR)
    lock_directory = HARNESS_DIR / "operator"
    lock_directory.mkdir(exist_ok=True, mode=0o700)
    protect_private_directory(lock_directory)


_metadata_state = threading.local()


@contextmanager
def _metadata_lock() -> Iterator[None]:
    """Serialize short worktree transactions across shells, never the Compose process."""
    if getattr(_metadata_state, "active", False):
        yield
        return
    HARNESS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (HARNESS_DIR / "runtime.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        _metadata_state.active = True
        try:
            yield
        finally:
            _metadata_state.active = False
            # Closing the descriptor releases the OS lock, including on process exit.


@_metadata_lock()
def _write_runtime_metadata(
    config: RuntimeConfig, *, use_launch_origin: bool = True, environ: Mapping[str, str] | None = None,
) -> None:
    metadata = runtime_metadata(config, use_launch_origin=use_launch_origin, environ=environ)
    _prepare_runtime_directories()
    # Leave only public coordinates pending if the second replacement is interrupted.
    pending = RUNTIME_JSON.with_suffix(".pending.json")
    _write_runtime_file(pending, json.dumps(asdict(config), indent=2) + "\n")
    try:
        write_protected_runtime_env_file(RUNTIME_ENV, metadata_contents(metadata))
    except OSError:
        pending.unlink(missing_ok=True)
        raise
    os.replace(pending, RUNTIME_JSON)


def validate_runtime_value(value: str) -> None:
    if any(ord(char) < 32 and char not in "\a\b\t\v\f" for char in value):
        raise HarnessError("Unsupported control character in runtime configuration")


def quote_runtime_value(value: str) -> str:
    # Compose dotenv has its own escape grammar: JSON emits unsupported \u
    # escapes for controls such as vertical tab, silently changing signing keys.
    escapes = {
        "\\": r"\\",
        '"': r"\"",
        "$": "$$",
        "\a": r"\a",
        "\b": r"\b",
        "\t": r"\t",
        "\v": r"\v",
        "\f": r"\f",
    }
    validate_runtime_value(value)
    if any(char in "$#'\\\"" or char.isspace() or ord(char) < 32 for char in value):
        return '"' + "".join(escapes.get(char, char) for char in value) + '"'
    return value


def kernel_mock_enabled() -> bool:
    local_env = read_dotenv()
    enabled = os.environ.get("KERNEL_MOCK_ENABLED", local_env.get("KERNEL_MOCK_ENABLED", "0"))
    if enabled not in {"0", "1"}:
        raise HarnessError("KERNEL_MOCK_ENABLED must be 0 or 1")
    if enabled == "1" and os.environ.get("APP_ENV", local_env.get("APP_ENV", "development")) != "development":
        raise HarnessError("The optional Kernel mock requires APP_ENV=development")
    return enabled == "1"


def compose_command(config: RuntimeConfig, *, env_file: Path | None = None) -> list[str]:
    command = [
        tool("docker"),
        "compose",
        "--project-name",
        config.compose_project,
        "--env-file",
        str(RUNTIME_ENV if env_file is None else env_file),
        "-f",
        str(ROOT / "docker-compose.yml"),
        "-f",
        str(ROOT / "docker-compose.agent.yml"),
    ]
    if kernel_mock_enabled():
        command.extend(["-f", str(ROOT / "docker-compose.kernel-mock.dev.yml")])
    return command


def test_compose_command(config: RuntimeConfig) -> list[str]:
    return [
        tool("docker"),
        "compose",
        "--project-name",
        f"{config.compose_project}-tests",
        "--env-file",
        os.devnull,
        "-f",
        str(ROOT / "docker-compose.test.yml"),
    ]


def worktree_test_postgres_environment(config: RuntimeConfig) -> dict[str, str]:
    # Keep development credentials separate and bind authentication to the worktree.
    return {
        **local_postgres_defaults(test_worktree_id=config.worktree_id),
        "POSTGRES_PORT_TEST": str(config.test_postgres_port),
    }


def cmd_doctor(_: argparse.Namespace) -> None:
    failures: list[str] = []
    commands = (
        ["git", "--version"],
        ["python", "--version"],
        ["uv", "--version"],
        ["node", "--version"],
        ["npm", "--version"],
        ["docker", "--version"],
    )
    for command in commands:
        try:
            executable = tool(command[0])
            result = run([executable, *command[1:]], capture=True)
            output = (result.stdout or result.stderr).strip()
            print(output)
            if command[0] == "python" and sys.version_info[:2] != (3, 12):
                failures.append(
                    "Python 3.12 is required for the repository; "
                    f"found {sys.version.split()[0]}"
                )
            if command[0] == "npm":
                check_npm_version(output)
            if command[0] == "uv":
                required_version = tomllib.loads(
                    (ROOT / "apps/api/pyproject.toml").read_text(encoding="utf-8")
                )["tool"]["uv"]["required-version"]
                installed_match = re.search(r"\buv\s+(\d+\.\d+\.\d+)", output)
                if not installed_match or required_version != f"=={installed_match.group(1)}":
                    failures.append(
                        f"Installed uv does not satisfy apps/api/pyproject.toml "
                        f"required-version {required_version!r}"
                    )
        except (HarnessError, subprocess.CalledProcessError) as exc:
            failures.append(str(exc))
    try:
        run([tool("docker"), "compose", "version"], capture=True)
    except (HarnessError, subprocess.CalledProcessError) as exc:
        failures.append(str(exc))
    required = [
        ROOT / ".env.example",
        ROOT / "package-lock.json",
        ROOT / "apps/api/pyproject.toml",
        API_LOCK,
    ]
    for path in required:
        if not path.exists():
            failures.append(f"Missing required file: {path.relative_to(ROOT)}")
    conflicting_venv = API_DIR / ".venv"
    if conflicting_venv.exists():
        failures.append(
            "Conflicting API environment found at apps/api/.venv; "
            "repository tooling uses .venv and will not delete either environment"
        )
    if REPOSITORY_VENV.exists():
        print(f"Canonical API environment: {REPOSITORY_VENV.relative_to(ROOT)}")
    else:
        print("Canonical API environment: .venv (will be created by repo:setup)")
    config = runtime_config()
    busy = [port for port in runtime_ports(config) if not port_is_free(port)]
    if busy:
        failures.append(
            f"Preferred ports are busy: {busy}. Use repo.py up --port-offset <n>."
        )
    if failures:
        raise HarnessError("Environment diagnostic failed:\n- " + "\n- ".join(failures))
    print(json.dumps(asdict(config), indent=2))
    print("Environment diagnostic passed.")


def runtime_ports(config: RuntimeConfig) -> Iterable[int]:
    ports = (
        config.web_port,
        config.api_port,
        runtime_caddy_port(config),
        config.postgres_port,
        config.grafana_port,
        config.loki_port,
        config.prometheus_port,
        config.tempo_port,
        config.otlp_grpc_port,
        config.otlp_http_port,
    )
    return (*ports, config.kernel_mock_port) if kernel_mock_enabled() else ports


def check_npm_version(installed_version: str) -> None:
    manifest = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    required_version = manifest["devEngines"]["packageManager"]["version"]
    if installed_version != required_version:
        raise HarnessError(
            f"npm {required_version} is required for dependency install policy; "
            f"found {installed_version}. Use the Node.js version documented in README.md."
        )


def cmd_setup(_: argparse.Namespace) -> None:
    python_312_executable()
    tool("uv")
    npm = tool("npm")
    check_npm_version(run([npm, "--version"], capture=True).stdout.strip())
    sync_api()
    run([npm, "run", "deps:install"])
    run([npm, "run", "playwright:install"])
    config = runtime_config()
    write_runtime(config)
    print(f"Setup complete for worktree {config.worktree_id}.")


def api_uv_command(action: str, *arguments: str) -> list[str]:
    return [tool("uv"), action, "--directory", str(API_DIR), *arguments]


def sync_api() -> None:
    run(
        api_uv_command("sync", "--locked", "--dev", "--no-build"),
        env=uv_environment(),
    )


def cmd_sync_api(_: argparse.Namespace) -> None:
    sync_api()


def cmd_lock_api(_: argparse.Namespace) -> None:
    run(api_uv_command("lock"), env=uv_environment())


def cmd_check_api_lock(_: argparse.Namespace) -> None:
    run(api_uv_command("lock", "--check", "--no-build"), env=uv_environment())


@contextmanager
def _compose_mutation_lock(*, exclusive: bool) -> Iterator[None]:
    """Exclude offset changes while commands consume or publish worktree coordinates."""
    HARNESS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (HARNESS_DIR / "compose.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                # The CRT only provides exclusive byte-range locks. Each scoped
                # command reserves one byte. An offset switch needs the whole range.
                slots = 256
                for slot in range(1 if exclusive else slots):
                    handle.seek(slot)
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, slots if exclusive else 1)
                        break
                    except PermissionError:
                        if exclusive or slot == slots - 1:
                            raise
            else:
                import fcntl

                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(handle, mode | fcntl.LOCK_NB)
        except OSError as exc:
            raise HarnessError(
                "Cannot reserve worktree ports. Finish the concurrent Compose operation and retry."
            ) from exc
        # Closing the file releases the lock even on failure or process termination.
        yield


def cmd_up(args: argparse.Namespace) -> None:
    with _compose_mutation_lock(exclusive=args.port_offset is not None or not args.reuse):
        _launch_worktree(args)


def _launch_worktree(args: argparse.Namespace) -> None:
    saved = _scrub_owned_runtime()
    if args.reuse and args.port_offset is None:
        config = saved or runtime_config(root=ROOT)
    else:
        config = runtime_config(args.port_offset or 0, root=ROOT)
    busy = [port for port in runtime_ports(config) if not port_is_free(port)]
    if busy and not args.reuse:
        raise HarnessError(
            f"Ports are busy: {busy}. If this worktree already runs, pass --reuse; "
            "otherwise choose --port-offset."
        )
    _run_development_compose(config, ("up", "-d", "--build"), initialize_runtime=True)
    print(json.dumps(asdict(load_worktree_runtime(initialize=False)), indent=2))


@_metadata_lock()
def load_runtime(*, initialize: bool = True) -> RuntimeConfig:
    if initialize and not RUNTIME_JSON.exists():
        config = runtime_config(root=ROOT)
        write_runtime(config)
        return config
    return _read_coordinates(RUNTIME_JSON)


def _read_coordinates(path: Path) -> RuntimeConfig:
    try:
        config = RuntimeConfig(**json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        reason = f"{exc.msg} at line {exc.lineno}, column {exc.colno}"
    except UnicodeDecodeError:
        reason = "expected UTF-8"
    except TypeError:
        reason = "expected runtime settings"
    else:
        for name, expected_type in get_type_hints(RuntimeConfig).items():
            # JSON booleans must not be accepted as integer ports.
            if type(getattr(config, name)) is not expected_type:
                reason = f"{name!r} must be {expected_type.__name__}"
                break
        else:
            return config
    raise HarnessError(
        f"Invalid worktree runtime file {path}: {reason}. "
        "See docs/engineering/TESTING.md#recovering-worktree-runtime-metadata."
    )


def _recover_pending_coordinates() -> None:
    pending = RUNTIME_JSON.with_suffix(".pending.json")
    if pending.exists() and RUNTIME_ENV.exists():
        # Never adopt an orphan env file or overwrite another worktree's JSON.
        if RUNTIME_JSON.exists():
            _validate_owner(_read_coordinates(RUNTIME_JSON))
        proposed = _read_coordinates(pending)
        _validate_owner(proposed)
        expected = runtime_metadata(proposed, use_launch_origin=False)
        lines = set(RUNTIME_ENV.read_text(encoding="utf-8").splitlines())
        if all(
            f"{key}={quote_runtime_value(value)}" in lines
            for key, value in expected.items() if key not in {"APP_PUBLIC_BASE_URL", "CORS_ALLOW_ORIGINS"}
        ):
            os.replace(pending, RUNTIME_JSON)
        else:
            pending.unlink()  # Interrupted before the env replacement.


@_metadata_lock()
def load_worktree_runtime(*, initialize: bool = True) -> RuntimeConfig:
    _recover_pending_coordinates()
    expected = runtime_config(root=ROOT)
    try:
        config = load_runtime(initialize=False)
    except FileNotFoundError:
        if RUNTIME_ENV.exists():
            raise HarnessError(
                f"Missing {RUNTIME_JSON} for an existing worktree. "
                "See docs/engineering/TESTING.md#recovering-worktree-runtime-metadata."
            ) from None
        if initialize:
            # Bootstrap only worktree defaults. Launchers apply live settings before use.
            _write_runtime_metadata(expected, use_launch_origin=False)
        return expected
    _validate_owner(config)
    return config


def _validate_owner(config: RuntimeConfig) -> None:
    expected = runtime_config(root=ROOT)
    if (
        config.worktree_id != expected.worktree_id
        or config.compose_project != expected.compose_project
        or config.database_name != expected.database_name
    ):
        raise HarnessError(
            f"Saved runtime file {RUNTIME_JSON} does not belong to this worktree. "
            "See docs/engineering/TESTING.md#recovering-worktree-runtime-metadata."
        )


# These commands use existing containers. Never apply interpolation-only
# values to config, build, run, create or up, which need real launch inputs.
_EXISTING_CONTAINER_COMMANDS = frozenset({
    "attach", "cp", "events", "exec", "images", "kill", "logs", "pause", "port",
    "ps", "restart", "rm", "start", "stats", "stop", "top", "unpause", "wait",
})


def development_compose_environment(config: RuntimeConfig, *, command: str) -> dict[str, str]:
    if command == "down" or command in _EXISTING_CONTAINER_COMMANDS:
        # Compose still interpolates the model even when it won't create a container.
        environment = {**os.environ, "DATABASE_URL": "", "POSTGRES_PASSWORD": ""}
        # Resolve coordinates and the saved web origin from the protected env file.
        environment.pop("POSTGRES_USER", None)
        environment.pop("APP_PUBLIC_BASE_URL", None)
        environment.pop("CORS_ALLOW_ORIGINS", None)
        if kernel_mock_enabled():
            environment.update(KERNEL_MOCK_TOKEN="teardown-only", KERNEL_SERVICE_TOKEN="teardown-only")
        if command != "down" and "APP_PUBLIC_BASE_URL" in os.environ:
            # Forward a valid one-off shell override without requiring it for diagnostics.
            try:
                environment.update(development_origins(f"http://localhost:{runtime_caddy_port(config)}", {}))
            except HarnessError:
                pass  # The saved web origin remains authoritative for this invocation.
    else:
        settings = development_settings(config)
        if settings.get("KERNEL_MOCK_ENABLED") == "1":
            # The development overlay requires both inputs during Compose interpolation.
            for name in ("KERNEL_MOCK_TOKEN", "KERNEL_SERVICE_TOKEN"):
                if not settings.get(name):
                    raise HarnessError(f"{name} is required when the development Kernel mock is enabled")
        environment = {**settings, **os.environ, "DATABASE_URL": settings["DATABASE_URL"]}
    # Docker gives the shell precedence over --env-file. Keep the server and
    # the generated connection URL on the same saved worktree coordinates.
    coordinates = runtime_metadata(config, use_launch_origin=False)
    environment.update({
        key: value for key, value in coordinates.items()
        if key.endswith("_PORT") or key in {"POSTGRES_PORT_TEST", "POSTGRES_DB", "NEXT_PUBLIC_API_BASE_URL"}
    })
    return environment


class _NoContainer(HarnessError):
    pass


def _regular_container(config: RuntimeConfig, service: str) -> str:
    docker = tool("docker")
    try:
        result = subprocess.run(
            [
                docker, "container", "ls", "--all", "--quiet", "--no-trunc",
                "--filter", f"label=com.docker.compose.project={config.compose_project}",
                "--filter", f"label=com.docker.compose.service={service}",
                "--filter", "label=com.docker.compose.oneoff=False",
            ],
            check=True, capture_output=True, timeout=15,
        )
        container = result.stdout.decode("ascii").strip()
        if not container:
            raise _NoContainer(f"Expected exactly one regular {service} container for this worktree")
        if not re.fullmatch(r"[0-9a-f]{64}", container):
            raise HarnessError(f"Expected exactly one regular {service} container for this worktree")
        return container
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HarnessError("Cannot identify the worktree container") from None


def _published_port(config: RuntimeConfig, service: str, port: int) -> int:
    container = _regular_container(config, service)
    template = '{{json (index .NetworkSettings.Ports "' + str(port) + '/tcp")}}'
    try:
        result = subprocess.run(
            [tool("docker"), "container", "inspect", "--format", template, container],
            check=True, capture_output=True, timeout=15,
        )
        # IPv4 and IPv6 bindings may publish the same host port.
        ports = {int(binding["HostPort"]) for binding in json.loads(result.stdout)}
        if len(ports) == 1:
            return ports.pop()
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
        pass
    raise HarnessError(f"Cannot confirm the published {service} port")


def _project_ports(config: RuntimeConfig) -> tuple[int, int]:
    return _published_port(config, "web", 3000), _published_port(config, "postgres", 5432)


def _web_container_origin(config: RuntimeConfig) -> str:
    """Read only the public URL of this worktree's regular (possibly stopped) web service."""
    docker = tool("docker")
    container = _regular_container(config, "web")
    try:
        # Filter inside Docker's formatter. Never collect the container's full environment.
        template = (
            '{{range .Config.Env}}{{if eq (index (split . "=") 0) "APP_PUBLIC_BASE_URL"}}'
            '{{println (json .)}}{{end}}{{end}}'
        )
        inspected = subprocess.run(
            [docker, "container", "inspect", "--format", template, container],
            check=True, capture_output=True, timeout=15,
        )
        entry = json.loads(inspected.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HarnessError("Cannot read the web container's public URL") from None
    if not isinstance(entry, str) or not entry.startswith("APP_PUBLIC_BASE_URL="):
        raise HarnessError("Missing APP_PUBLIC_BASE_URL in the web container")
    return entry.partition("=")[2]


def _compose_boolean(name: str, value: str) -> bool:
    """Match Go's strconv.ParseBool, used by Compose for explicit boolean flags."""
    if value in {"1", "t", "T", "true", "TRUE", "True"}:
        return True
    if value in {"0", "f", "F", "false", "FALSE", "False"}:
        return False
    raise HarnessError(f"Invalid boolean value for {name}")


@dataclass(frozen=True)
class _ComposeWebAction:
    command: str
    preview: bool = False
    targets_web: bool = False
    project: str | None = None
    attached: bool = False
    remove_web: bool = False
    exec_environment: frozenset[str] = frozenset()


# Consume separate values both before and after the subcommand. Inline values
# (--progress=plain, -fpath) already occupy a single argument.
_COMPOSE_VALUE_OPTIONS = frozenset({
    "--ansi", "--parallel", "--progress", "--profile",
    "--file", "-f", "--env-file", "--project-directory", "--workdir", "--insecure-registry",
    "--attach", "--no-attach", "--exit-code-from", "--pull", "--scale",
    "--timeout", "-t", "--wait-timeout", "--rmi",
})


_RUN_VALUE_OPTIONS = frozenset({
    "--cap-add", "--cap-drop", "--entrypoint", "--env", "--env-from-file", "--label",
    "--name", "--publish", "--user", "--volume",
})

# Both subcommands use -t for TTY, unlike the timeout option on down.
# -p selects the project on exec and a published port on run. Both take a value.
_EXEC_SHORT_VALUES = frozenset({"-e", "-f", "-p", "-u", "-w"})
_SHORT_VALUES_BY_COMMAND = {
    "run": _EXEC_SHORT_VALUES | {"-l", "-v"},
    "up": frozenset({"-f", "-p", "-t"}),
    "down": frozenset({"-f", "-p", "-t"}),
}


def _compose_short_options(
    item: str, options: Iterator[str], value_flags: frozenset[str],
) -> Iterator[tuple[str, str | None]]:
    """Read one short flag group without rewriting the command passed to Compose."""
    group = item[1:]
    while group:
        flag, group = "-" + group[0], group[1:]
        if flag in value_flags:
            # A value-taking flag owns the entire suffix, or the next argument.
            value = group.removeprefix("=") if group else next(options, None)
            if value is None:
                raise HarnessError(f"Missing value for Compose option {flag}")
            yield flag, value
            return
        if group.startswith("="):
            yield flag, group[1:]
            return
        yield flag, None


def _exec_environment_names(options: Iterator[str]) -> frozenset[str]:
    """Collect bare Compose exec environment names before the service, never its payload."""
    names: set[str] = set()
    for item in options:
        if item == "--" or not item.startswith("-"):
            break
        if not item.startswith("--"):
            for flag, value in _compose_short_options(item, options, _EXEC_SHORT_VALUES):
                if flag == "-e" and value and "=" not in value:
                    names.add(value)
            continue
        if item == "--env":
            entry = next(options, "")
        elif item.startswith("--env="):
            entry = item.partition("=")[2]
        else:
            if item in _COMPOSE_VALUE_OPTIONS or item in {"--index", "--user", "--project-name"}:
                next(options, None)
            continue
        # Explicit NAME=value arguments already reach Compose unchanged.
        if entry and "=" not in entry:
            names.add(entry)
    return frozenset(names)


def _zero_replicas(assignment: str) -> bool:
    # Compose accepts decimal counts with leading zeroes. Leave invalid input to Compose.
    return re.fullmatch(r"[+-]?0+", assignment.partition("=")[2]) is not None


def _compose_web_action(arguments: tuple[str, ...]) -> _ComposeWebAction:
    """Read only the command and options needed to select the saved origin."""
    command = ""
    project = None
    remove_web = False
    options = iter(arguments)
    services: list[str] = []
    flags = {"--no-deps": False, "--no-recreate": False, "--dry-run": False, "--help": False, "--detach": False}
    for item in options:
        if item == "--":
            if command == "run":
                services.append(next(options, ""))
            else:
                services.extend(options)
            break
        if command in _SHORT_VALUES_BY_COMMAND and item.startswith("-") and not item.startswith("--"):
            for short, argument in _compose_short_options(item, options, _SHORT_VALUES_BY_COMMAND[command]):
                if short == "-p" and command != "run":
                    if not argument:
                        raise HarnessError("Missing Compose project name")
                    project = argument
                elif short in {"-d", "-h"}:
                    option = "--detach" if short == "-d" else "--help"
                    flags[option] = argument is None or _compose_boolean(option, argument)
            continue
        # After 'run', -p publishes a port. All words after its service are opaque.
        if item == "--project-name" or (command != "run" and item == "-p"):
            project = next(options, "")
            if not project:
                raise HarnessError("Missing Compose project name")
            continue
        if item.startswith("--project-name=") or (command != "run" and item.startswith("-p")):
            project = item.partition("=")[2] if item.startswith("--") else item[2:].removeprefix("=")
            if not project:
                raise HarnessError("Missing Compose project name")
            continue
        if command in {"up", "create"} and (item == "--scale" or item.startswith("--scale=")):
            scale = next(options, "") if item == "--scale" else item.partition("=")[2]
            if not scale:
                raise HarnessError("Missing value for Compose option --scale")
            if scale.startswith("web="):
                remove_web = _zero_replicas(scale)
            continue
        if item in _COMPOSE_VALUE_OPTIONS or (command == "run" and item in _RUN_VALUE_OPTIONS):
            if next(options, None) is None:
                raise HarnessError(f"Missing value for Compose option {item}")
            continue
        name, separator, value = item.partition("=")
        if name == "-h":
            name = "--help"
        elif name == "-d":
            name = "--detach"
        if name in flags:
            # A bare flag enables it. For repeated flags the last assignment wins.
            flags[name] = not separator or _compose_boolean(name, value)
        elif not command and not item.startswith("-"):
            command = item
            if command == "exec":
                return _ComposeWebAction(command, project=project, exec_environment=_exec_environment_names(options))
            if command not in {"up", "create", "down", "run", "scale"}:
                return _ComposeWebAction(command, project=project)
        elif not item.startswith("-"):
            services.append(item)
            if command == "run":
                break

    # Caddy brings up its web dependency. Scoped down removes only named services.
    targets_web = command in {"up", "create", "down"} and (not services or "web" in services)
    if command == "scale":
        # Positional assignments also follow an optional end-of-options marker.
        for assignment in services:
            if assignment.startswith("web="):
                targets_web = True
                remove_web = _zero_replicas(assignment)
            # Even zero Caddy replicas can start the regular web dependency.
            elif assignment.startswith("caddy=") and not flags["--no-deps"]:
                targets_web = True
    if command in {"up", "create", "run"} and "caddy" in services and not flags["--no-deps"]:
        targets_web = True
    return _ComposeWebAction(
        command,
        preview=flags["--dry-run"] or flags["--help"],
        targets_web=targets_web,
        project=project,
        attached=command in {"up", "run"} and not flags["--detach"],
        remove_web=remove_web,
    )


@_metadata_lock()
def _scrub_owned_runtime() -> RuntimeConfig | None:
    if not RUNTIME_JSON.exists() and not RUNTIME_ENV.exists():
        return None
    saved = load_worktree_runtime(initialize=False)
    _sync_saved_web_metadata(saved)
    return saved


def run_development_compose(config: RuntimeConfig, *arguments: str) -> None:
    action = _compose_web_action(arguments)
    local_project = action.project is None or action.project == config.compose_project
    mutating = action.command in {"up", "create", "down", "run", "scale", "start", "restart", "rm", "stop", "kill"}
    if local_project and mutating and not action.preview:
        with _compose_mutation_lock(exclusive=False):
            _run_development_compose(config, arguments, action=action)
    else:
        _run_development_compose(config, arguments, action=action)


def _run_development_compose(
    config: RuntimeConfig, arguments: tuple[str, ...], *,
    action: _ComposeWebAction | None = None, initialize_runtime: bool = False,
) -> None:
    """Keep Playwright aligned with the regular web container, even on partial failure."""
    action = action or _compose_web_action(arguments)
    local_project = action.project is None or action.project == config.compose_project
    with _metadata_lock():
        saved = _scrub_owned_runtime() if local_project else None
        if local_project and not initialize_runtime:
            if saved is None:
                _write_runtime_metadata(config, use_launch_origin=False)
                saved = config
            else:
                config = saved
            # The owned file has just been rebuilt from the public allowlist.
            # Capture it before another launch can change the offset or origin.
            interpolation = RUNTIME_ENV.read_text(encoding="utf-8")
        else:
            interpolation = metadata_contents(runtime_metadata(config, use_launch_origin=False))
    environment = development_compose_environment(config, command=action.command)
    # Compose resolves exec -e NAME from its process environment. Restore only
    # explicitly requested shell values after setting inspection defaults.
    for name in action.exec_environment:
        if name in os.environ:
            environment[name] = os.environ[name]
    affects_web = local_project and not action.preview and action.targets_web
    observe_web = affects_web and action.command != "down"

    @_metadata_lock()
    def publish() -> bool:
        # Observe under the same lock as the eventual write, including same-port replacements.
        current = load_worktree_runtime(initialize=False) if RUNTIME_JSON.exists() or RUNTIME_ENV.exists() else None
        if action.command == "down" or action.remove_web:
            # A removal can succeed before a sibling fails. Conversely a concurrent
            # launch can already have recreated web even after a successful down.
            try:
                _regular_container(config, "web")
            except _NoContainer:
                ensure_runtime_metadata(current or config, use_launch_origin=False)
                return True

        active = config
        if current != saved or (initialize_runtime and current is not None and current != config):
            # A diagnostic command can bootstrap defaults while a launch is running.
            # Resolve competing launches by the actual bindings, never by start order.
            ports = _project_ports(config)
            if ports != (config.web_port, config.postgres_port):
                if current is None or ports != (current.web_port, current.postgres_port):
                    raise HarnessError(
                        "Docker web and PostgreSQL bindings do not match the requested or saved ports. "
                        "Inspect the worktree services and rerun repo:up with the intended offset."
                    )
                active = current
        observed = _web_container_origin(active)
        public = {"APP_PUBLIC_BASE_URL": observed}
        if active != current:
            _write_runtime_metadata(active, environ=public)
        else:
            ensure_runtime_metadata(active, environ=public)
        return observed == environment.get("APP_PUBLIC_BASE_URL")

    def reconcile() -> bool:
        try:
            return publish()
        except (HarnessError, OSError, UnicodeError):
            return False

    def execute(command: list[str]) -> None:
        monitor = reconcile if observe_web and action.attached else None
        try:
            run(command, env=environment, echo=False, while_running=monitor)
        except (subprocess.CalledProcessError, KeyboardInterrupt):
            if affects_web:
                reconcile()
            raise

    # Compose opens --env-file after the lock is released. Never hand it a
    # path another invocation can replace while this command is running.
    _prepare_runtime_directories()
    temporary = tempfile.TemporaryDirectory(dir=HARNESS_DIR)
    try:
        staged = Path(temporary.name) / "compose.env"
        write_protected_runtime_env_file(staged, interpolation)
        execute([*compose_command(config, env_file=staged), *arguments])
        if affects_web:
            publish()
    finally:
        # Windows can retain a directory handle briefly. Cleanup of this public-only
        # snapshot must not mask Compose's exit status or a publication error.
        with suppress(OSError):
            temporary.cleanup()


def development_compose_cli(arguments: list[str]) -> int:
    """Keep stdout usable for pipelines and never echo an exec/run payload on failure."""
    try:
        run_development_compose(load_worktree_runtime(), *arguments)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (HarnessError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_down(_: argparse.Namespace) -> None:
    config = load_worktree_runtime()
    run_development_compose(config, "down")


def test_runtime_config() -> RuntimeConfig:
    config = load_worktree_runtime(initialize=False)
    if not 1 <= config.test_postgres_port <= 65535:
        raise HarnessError(f"Invalid test PostgreSQL port in {RUNTIME_JSON}; expected 1–65535")
    return config


def cmd_test_db(args: argparse.Namespace) -> None:
    config = test_runtime_config()
    environment = {**os.environ, **worktree_test_postgres_environment(config)}
    if args.action == "up":
        run([*test_compose_command(config), "up", "-d", "--pull", "never", "--wait", "postgres"], env=environment)
        return
    run([*test_compose_command(config), "down"], env=environment)


def cmd_reset(args: argparse.Namespace) -> None:
    config = load_worktree_runtime()
    expected = f"payments-{config.worktree_id}"
    if config.compose_project != expected or not config.database_name.startswith("payments_"):
        raise HarnessError("Refusing reset: runtime state is not harness-scoped")
    if args.confirm != config.worktree_id:
        raise HarnessError(f"Refusing reset: pass --confirm {config.worktree_id}")
    run_development_compose(config, "down", "--volumes", "--remove-orphans")
    print("Current worktree runtime state was removed.")


def normalize_legal_markdown(raw: str) -> str:
    source = raw.replace("\r\n", "\n")
    if source.startswith("---"):
        closing = source.find("\n---", 3)
        if closing >= 0:
            source = source[closing + 4 :]
    return source.strip()


def computed_legal_manifest() -> dict:
    manifest = json.loads(LEGAL_MANIFEST.read_text(encoding="utf-8"))
    for document in manifest["documents"]:
        source = (LEGAL_DIR / document["file"]).read_text(encoding="utf-8")
        normalized = normalize_legal_markdown(source)
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        document["contentHash"] = f"sha256:{digest}"
    return manifest


def render_legal_python(manifest: dict) -> str:
    return (
        '"""Generated by scripts/repo.py legal generate. Do not edit."""\n\n'
        f"LEGAL_MANIFEST = {repr(manifest)}\n"
    )


def render_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def locale_contract() -> list[dict[str, str | bool]]:
    try:
        source = json.loads(LOCALES_SOURCE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise HarnessError(f"Unable to read locale contract: {LOCALES_SOURCE}") from error

    if not isinstance(source, dict) or set(source) != {"schemaVersion", "locales"}:
        raise HarnessError(
            "Locale contract must contain only schemaVersion and locales"
        )
    if source["schemaVersion"] != 1:
        raise HarnessError("Unsupported locale contract schemaVersion")

    raw_locales = source["locales"]
    if not isinstance(raw_locales, list) or len(raw_locales) != 7:
        raise HarnessError("Locale contract must define exactly seven locales")

    required_fields = {
        "routeLocale",
        "languageTag",
        "intlLocale",
        "displayName",
        "default",
    }
    locales: list[dict[str, str | bool]] = []
    route_locales: set[str] = set()
    default_count = 0
    for index, raw_locale in enumerate(raw_locales):
        if not isinstance(raw_locale, dict) or set(raw_locale) != required_fields:
            raise HarnessError(
                f"Locale contract entry {index} must contain exactly "
                + ", ".join(sorted(required_fields))
            )

        route_locale = raw_locale["routeLocale"]
        language_tag = raw_locale["languageTag"]
        intl_locale = raw_locale["intlLocale"]
        display_name = raw_locale["displayName"]
        is_default = raw_locale["default"]
        if not isinstance(route_locale, str) or not re.fullmatch(
            r"[a-z]{2}", route_locale
        ):
            raise HarnessError(
                f"Locale contract entry {index} has an invalid routeLocale"
            )
        if route_locale in route_locales:
            raise HarnessError(f"Duplicate routeLocale in locale contract: {route_locale}")
        if not all(
            isinstance(value, str) and value
            for value in (language_tag, intl_locale, display_name)
        ):
            raise HarnessError(
                f"Locale contract entry {index} has an invalid locale value"
            )
        if not isinstance(is_default, bool):
            raise HarnessError(
                f"Locale contract entry {index} must use a boolean default"
            )

        route_locales.add(route_locale)
        default_count += int(is_default)
        locales.append(
            {
                "routeLocale": route_locale,
                "languageTag": language_tag,
                "intlLocale": intl_locale,
                "displayName": display_name,
                "default": is_default,
            }
        )

    if default_count != 1:
        raise HarnessError("Locale contract must define exactly one default locale")
    return locales


def render_locales_typescript(locales: list[dict[str, str | bool]]) -> str:
    route_locales = [locale["routeLocale"] for locale in locales]
    default_locale = next(
        locale["routeLocale"] for locale in locales if locale["default"]
    )
    lines = [
        "// Generated from config/locales.json. Do not edit.",
        "",
        "export const SUPPORTED_ROUTE_LOCALES = [",
        *(f"  {json.dumps(locale)}," for locale in route_locales),
        "] as const;",
        "",
        "export type RouteLocale = (typeof SUPPORTED_ROUTE_LOCALES)[number];",
        "",
        f"export const DEFAULT_ROUTE_LOCALE: RouteLocale = {json.dumps(default_locale)};",
        "",
        "const ROUTE_LOCALE_SET: ReadonlySet<string> = new Set(",
        "  SUPPORTED_ROUTE_LOCALES,",
        ");",
        "",
        "export function isRouteLocale(value: unknown): value is RouteLocale {",
        '  return typeof value === "string" && ROUTE_LOCALE_SET.has(value);',
        "}",
    ]
    for export_name, field in (
        ("LANGUAGE_TAG_BY_ROUTE_LOCALE", "languageTag"),
        ("INTL_LOCALE_BY_ROUTE_LOCALE", "intlLocale"),
        ("DISPLAY_NAME_BY_ROUTE_LOCALE", "displayName"),
    ):
        lines.extend(["", f"export const {export_name} = {{"])
        lines.extend(
            f"  {json.dumps(locale['routeLocale'])}: "
            f"{json.dumps(locale[field], ensure_ascii=False)},"
            for locale in locales
        )
        lines.append("} as const satisfies Record<RouteLocale, string>;")
    lines.append("")
    return "\n".join(lines)


def render_locales_python(locales: list[dict[str, str | bool]]) -> str:
    route_locales = [locale["routeLocale"] for locale in locales]
    default_locale = next(
        locale["routeLocale"] for locale in locales if locale["default"]
    )
    literal_values = ", ".join(repr(locale) for locale in route_locales)
    lines = [
        '"""Generated from config/locales.json. Do not edit."""',
        "",
        "from typing import Final, Literal, TypeGuard",
        "",
        f"RouteLocale = Literal[{literal_values}]",
        "",
        "SUPPORTED_ROUTE_LOCALES: Final[tuple[RouteLocale, ...]] = (",
        *(f"    {locale!r}," for locale in route_locales),
        ")",
        f"DEFAULT_ROUTE_LOCALE: Final[RouteLocale] = {default_locale!r}",
        "",
        "_ROUTE_LOCALE_SET: Final[frozenset[str]] = frozenset(",
        "    SUPPORTED_ROUTE_LOCALES",
        ")",
        "",
        "",
        "def is_route_locale(value: object) -> TypeGuard[RouteLocale]:",
        "    return isinstance(value, str) and value in _ROUTE_LOCALE_SET",
    ]
    for export_name, field in (
        ("LANGUAGE_TAG_BY_ROUTE_LOCALE", "languageTag"),
        ("INTL_LOCALE_BY_ROUTE_LOCALE", "intlLocale"),
        ("DISPLAY_NAME_BY_ROUTE_LOCALE", "displayName"),
    ):
        lines.extend(
            [
                "",
                "",
                f"{export_name}: Final[dict[RouteLocale, str]] = {{",
                *(
                    f"    {locale['routeLocale']!r}: {locale[field]!r},"
                    for locale in locales
                ),
                "}",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def write_or_check(path: Path, content: str, *, check: bool) -> bool:
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return False
    if check:
        print(f"Generated artifact is stale: {path.relative_to(ROOT)}")
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    print(f"Updated {path.relative_to(ROOT)}")
    return True


def generate_legal(*, check: bool) -> bool:
    manifest = computed_legal_manifest()
    stale = write_or_check(LEGAL_MANIFEST, render_json(manifest), check=check)
    stale |= write_or_check(GENERATED_LEGAL_JSON, render_json(manifest), check=check)
    stale |= write_or_check(GENERATED_LEGAL_PY, render_legal_python(manifest), check=check)
    return stale


def import_api() -> tuple[object, object]:
    api_root = str(ROOT / "apps" / "api")
    if api_root not in sys.path:
        sys.path.insert(0, api_root)
    from apps.api.tests.support.settings import configure_api_test_environment

    configure_api_test_environment()
    from app.core.database import Base  # type: ignore
    from app.main import app as fastapi_app  # type: ignore
    importlib.import_module("app.models")

    return Base, fastapi_app


def render_db_schema() -> str:
    Base, _ = import_api()
    lines = [
        "# Generated Database Schema",
        "",
        "Generated from SQLAlchemy metadata. Do not edit directly.",
        "",
    ]
    for table in sorted(Base.metadata.tables.values(), key=lambda item: item.name):
        lines.extend([f"## `{table.name}`", "", "| Column | Type | Nullable | Key |", "|---|---|---:|---|"])
        for column in table.columns:
            key = "PK" if column.primary_key else "FK" if column.foreign_keys else ""
            lines.append(f"| `{column.name}` | `{column.type}` | {'yes' if column.nullable else 'no'} | {key} |")
        if table.constraints or table.indexes:
            lines.extend(["", "Indexes and constraints:", ""])
            for constraint in sorted((item for item in table.constraints if getattr(item, "name", None)), key=lambda item: item.name):
                lines.append(f"- `{constraint.name}`")
            for index in sorted(table.indexes, key=lambda item: item.name):
                lines.append(f"- `{index.name}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_openapi() -> str:
    _, app = import_api()
    return json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generated_files(directory: Path) -> dict[Path, Path]:
    if not directory.is_dir():
        return {}
    return {
        path.relative_to(directory): path
        for path in directory.rglob("*")
        if path.is_file()
    }


def sync_or_check_generated_directory(
    expected_directory: Path,
    committed_directory: Path,
    *,
    check: bool,
) -> bool:
    expected = generated_files(expected_directory)
    committed = generated_files(committed_directory)
    stale_paths = {
        relative_path
        for relative_path in expected.keys() | committed.keys()
        if relative_path not in expected
        or relative_path not in committed
        or expected[relative_path].read_bytes()
        != committed[relative_path].read_bytes()
    }
    if not stale_paths:
        return False

    if check:
        for relative_path in sorted(stale_paths):
            print(
                "Generated artifact is stale: "
                f"{(committed_directory / relative_path).relative_to(ROOT)}"
            )
        return True

    if committed_directory.exists() and not committed_directory.is_dir():
        committed_directory.unlink()
    committed_directory.mkdir(parents=True, exist_ok=True)

    for relative_path in committed.keys() - expected.keys():
        committed[relative_path].unlink()
    for relative_path, source in expected.items():
        destination = committed_directory / relative_path
        if not destination.exists() or source.read_bytes() != destination.read_bytes():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)

    for directory in sorted(
        (path for path in committed_directory.rglob("*") if path.is_dir()),
        reverse=True,
    ):
        if not any(directory.iterdir()):
            directory.rmdir()

    print(f"Updated {committed_directory.relative_to(ROOT)}")
    return True


def generate_api_contracts(openapi: str, *, check: bool) -> bool:
    with tempfile.TemporaryDirectory(prefix="anytoolai-api-contracts-") as temp:
        temp_directory = Path(temp)
        openapi_path = temp_directory / "openapi.json"
        expected_directory = temp_directory / "generated"
        openapi_path.write_text(openapi, encoding="utf-8", newline="\n")
        run(
            [
                tool("node"),
                str(API_CONTRACT_GENERATOR),
                str(openapi_path),
                str(expected_directory),
            ]
        )
        return sync_or_check_generated_directory(
            expected_directory,
            GENERATED_API_CONTRACTS,
            check=check,
        )


def render_tokens() -> str:
    values = json.loads((ROOT / "docs/design-system/bundle3/tokens.json").read_text(encoding="utf-8"))
    colors = values["colors"]
    gradients = values["gradients"]
    typography = values["typography"]
    layout = values["layout"]
    radius = values["radius"]
    return "\n".join(
        [
            "/* Generated from docs/design-system/bundle3/tokens.json. Do not edit. */",
            ":root {",
            f"  --bg: {colors['background'].lower()};",
            f"  --bg2: {colors['backgroundSecondary'].lower()};",
            f"  --bg3: {colors['backgroundTertiary'].lower()};",
            f"  --surface-nav: {colors['surfaceNav']};",
            f"  --surf1: {colors['surfaceCard']};",
            f"  --surf2: {colors['surfaceHover']};",
            f"  --surf3: {colors['surfaceActive']};",
            f"  --border: {colors['border']};",
            f"  --border2: {colors['borderStrong']};",
            f"  --txt: {colors['text'].lower()};",
            f"  --txt2: {colors['textSecondary']};",
            f"  --txt3: {colors['textDisabled']};",
            f"  --acc: {colors['accent'].lower()};",
            f"  --acc2: {colors['accentDeep'].lower()};",
            f"  --accent-foreground: {colors['accentForeground'].lower()};",
            f"  --acc-glow: {colors['accentGlow']};",
            f"  --accent-secondary: {colors['accentSecondary']};",
            f"  --accent-secondary-text: {colors['accentSecondaryText']};",
            f"  --teal: {colors['teal'].lower()};",
            f"  --teal-glow: {colors['tealGlow']};",
            f"  --green: {colors['success'].lower()};",
            f"  --green-bg: {colors['successBackground']};",
            f"  --green-bdr: {colors['successBorder']};",
            f"  --red: {colors['error'].lower()};",
            f"  --red-bg: {colors['errorBackground']};",
            f"  --amber: {colors['warning'].lower()};",
            f"  --acc-grad: {gradients['accent']};",
            f"  --headline-grad: {gradients['headline']};",
            f"  --font-headline: {json.dumps(typography['headline'])}, sans-serif;",
            f"  --font-body: {json.dumps(typography['body'])}, sans-serif;",
            f"  --font-mono: {json.dumps(typography['mono'])}, monospace;",
            f"  --max: {layout['maxWidth']};",
            f"  --grid-gap: {layout['gridGap']};",
            f"  --dashboard-rail-width: {layout['dashboardRailWidth']};",
            f"  --radius-input: {radius['input']};",
            f"  --radius-button: {radius['button']};",
            f"  --radius-card: {radius['card']};",
            f"  --radius-panel: {radius['panel']};",
            f"  --radius-hero: {radius['hero']};",
            f"  --radius-pill: {radius['pill']};",
            "}",
            "",
        ]
    )


def registration_acceptance_texts() -> dict[str, str]:
    required_names = {
        "REGISTRATION_PERSONAL_CONSENT_TEXT",
        "REGISTRATION_OFFER_CONSENT_TEXT",
    }
    tree = ast.parse(
        REGISTRATION_ACCEPTANCE_TEXT_SOURCE.read_text(encoding="utf-8"),
        filename=str(REGISTRATION_ACCEPTANCE_TEXT_SOURCE),
    )
    values: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id not in required_names:
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError) as error:
            raise HarnessError(
                f"Registration acceptance text must be a string literal: {target.id}"
            ) from error
        if not isinstance(value, str):
            raise HarnessError(
                f"Registration acceptance text must be a string literal: {target.id}"
            )
        values[target.id] = value

    missing = sorted(required_names - values.keys())
    if missing:
        raise HarnessError(
            "Missing canonical registration acceptance text: " + ", ".join(missing)
        )
    return values


def render_registration_acceptance_typescript() -> str:
    values = registration_acceptance_texts()
    lines = [
        "// Generated from apps/api/app/domains/legal/acceptance_text.py. Do not edit.",
        "",
    ]
    for name in (
        "REGISTRATION_PERSONAL_CONSENT_TEXT",
        "REGISTRATION_OFFER_CONSENT_TEXT",
    ):
        lines.append(
            f"export const {name} = {json.dumps(values[name], ensure_ascii=False)} as const;"
        )
    lines.append("")
    return "\n".join(lines)


def generate_all(*, check: bool) -> bool:
    stale = generate_legal(check=check)
    locales = locale_contract()
    openapi = render_openapi()
    stale |= write_or_check(
        GENERATED_LOCALES_TS,
        render_locales_typescript(locales),
        check=check,
    )
    stale |= write_or_check(
        GENERATED_LOCALES_PY,
        render_locales_python(locales),
        check=check,
    )
    stale |= write_or_check(GENERATED_DB, render_db_schema(), check=check)
    stale |= write_or_check(GENERATED_OPENAPI, openapi, check=check)
    stale |= generate_api_contracts(openapi, check=check)
    stale |= write_or_check(GENERATED_TOKENS, render_tokens(), check=check)
    stale |= write_or_check(
        GENERATED_REGISTRATION_ACCEPTANCE_TS,
        render_registration_acceptance_typescript(),
        check=check,
    )
    return stale


def cmd_generate(args: argparse.Namespace) -> None:
    stale = generate_all(check=args.check)
    if args.check and stale:
        raise HarnessError("Generated artifacts are stale; run npm run generate")


def cmd_legal(args: argparse.Namespace) -> None:
    stale = generate_legal(check=args.action == "check")
    if args.action == "check" and stale:
        raise HarnessError("Legal generated artifacts are stale")


MARKDOWN_LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
CURRENT_LEGAL_VERSION = re.compile(
    r"Current RU legal source version:\s*`([^`]+)`"
)
MIGRATION_LEGAL_VERSION = re.compile(r'"version":\s*"([^"]+)"')
GENERATED_PY_LEGAL_VERSION = re.compile(r"'version':\s*'([^']+)'")
CANONICAL_METADATA_TABLE_ENTRY = re.compile(
    r"^\|\s*`(?P<table>[^`|]+)`\s*\|\s*[^|\n]+\|\s*[^|\n]+\|\s*$",
    re.MULTILINE,
)
TOP_LEVEL_STATUS = re.compile(r"^Status:[^\r\n]*$", re.IGNORECASE | re.MULTILINE)
LEVEL_2_HEADING = re.compile(r"^##(?:[ \t]+|$)", re.MULTILINE)
INITIAL_MIGRATION = (
    ROOT
    / "apps"
    / "api"
    / "alembic"
    / "versions"
    / "20260924_0001_clean_first_install.py"
)
EXTERNAL_BILLING_ADR = (
    ROOT
    / "docs"
    / "architecture"
    / "decisions"
    / "0005-external-billing-boundary.md"
)
EXTERNAL_BILLING_DESIGN = (
    ROOT
    / "docs"
    / "superpowers"
    / "specs"
    / "2026-09-15-external-billing-boundary-design.md"
)
PORTAL_KERNEL_ACCESS_DESIGN = (
    ROOT
    / "docs"
    / "superpowers"
    / "specs"
    / "2026-09-15-portal-kernel-access-contract-design.md"
)
EXTERNAL_BILLING_AUTHORITY_CHAIN = (
    EXTERNAL_BILLING_ADR,
    EXTERNAL_BILLING_DESIGN,
    PORTAL_KERNEL_ACCESS_DESIGN,
)
LIVE_SOURCE_AMENDMENT = (
    ROOT
    / "docs"
    / "superpowers"
    / "specs"
    / "2026-10-15-live-source-commercial-admission-design-amendment.md"
)
CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN = (
    *EXTERNAL_BILLING_AUTHORITY_CHAIN,
    LIVE_SOURCE_AMENDMENT,
)
KERNEL_INTEGRATION_MAP = ROOT / "docs" / "integrations" / "platform-kernel.md"
CORE_AUTHORITY_LINKS = {
    ROOT / "AGENTS.md": (
        ROOT / "README.md",
        ROOT / "ARCHITECTURE.md",
        ROOT / "docs" / "PRODUCT.md",
        ROOT / "docs" / "architecture" / "contours.md",
        ROOT / "docs" / "architecture" / "region-resolver-contract.md",
        ROOT / "docs" / "architecture" / "payment-providers.md",
        ROOT / "docs" / "architecture" / "payment-portal-data-model.md",
        *CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
        KERNEL_INTEGRATION_MAP,
        ROOT / "docs" / "product" / "ru-mvp.md",
        ROOT / "docs" / "DESIGN.md",
        ROOT / "docs" / "SECURITY.md",
        ROOT / "docs" / "RELIABILITY.md",
        ROOT / "docs" / "engineering" / "AGENT_WORKFLOW.md",
        ROOT / "docs" / "engineering" / "CODING_CONVENTIONS.md",
        ROOT / "docs" / "exec-plans",
    ),
    ROOT / "docs" / "README.md": (
        ROOT / "ARCHITECTURE.md",
        ROOT / "docs" / "PRODUCT.md",
        ROOT / "docs" / "product" / "ru-mvp.md",
        ROOT / "docs" / "DESIGN.md",
        ROOT / "docs" / "architecture" / "contours.md",
        ROOT / "docs" / "architecture" / "region-resolver-contract.md",
        ROOT / "docs" / "architecture" / "payment-providers.md",
        ROOT / "docs" / "architecture" / "payment-portal-data-model.md",
        *CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
        KERNEL_INTEGRATION_MAP,
        ROOT / "docs" / "engineering" / "AGENT_WORKFLOW.md",
        ROOT / "docs" / "engineering" / "CODING_CONVENTIONS.md",
        ROOT / "docs" / "RELIABILITY.md",
        ROOT / "docs" / "SECURITY.md",
        ROOT / "docs" / "legal" / "README.md",
        ROOT / "docs" / "exec-plans" / "README.md",
    ),
    ROOT / "README.md": CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ROOT / "apps" / "api" / "AGENTS.md": CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ROOT / "ARCHITECTURE.md": (
        *CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
        KERNEL_INTEGRATION_MAP,
    ),
    ROOT / "docs" / "PRODUCT.md": CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ROOT / "docs" / "RELIABILITY.md": CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ROOT / "docs" / "architecture" / "contours.md": (
        *CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ),
    ROOT / "docs" / "architecture" / "payment-providers.md": (
        EXTERNAL_BILLING_ADR,
        EXTERNAL_BILLING_DESIGN,
    ),
    ROOT / "docs" / "architecture" / "decisions" / "0001-multi-contour-billing.md": (
        EXTERNAL_BILLING_ADR,
    ),
    ROOT
    / "docs"
    / "architecture"
    / "decisions"
    / "0002-plan-based-checkout-identity.md": (
        EXTERNAL_BILLING_ADR,
    ),
    ROOT
    / "docs"
    / "architecture"
    / "decisions"
    / "0004-billing-authority-and-consistency.md": (
        EXTERNAL_BILLING_ADR,
    ),
    ROOT / "docs" / "architecture" / "decisions" / "README.md": (
        EXTERNAL_BILLING_ADR,
    ),
    ROOT / "docs" / "architecture" / "billing-authority.md": (
        *EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ),
    ROOT / "docs" / "architecture" / "payment-portal-data-model.md": (
        EXTERNAL_BILLING_ADR,
        EXTERNAL_BILLING_DESIGN,
    ),
    ROOT / "docs" / "architecture" / "platform-kernel-contract.md": (
        EXTERNAL_BILLING_ADR,
        PORTAL_KERNEL_ACCESS_DESIGN,
    ),
    ROOT / "docs" / "engineering" / "CODING_CONVENTIONS.md": (
        *CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
    ),
    KERNEL_INTEGRATION_MAP: CURRENT_EXTERNAL_BILLING_AUTHORITY_CHAIN,
}

SUPERSEDED_BILLING_PLANS = (
    "ANY-165-payment-provider-boundary.md",
    "ANY-166-cloudpayments-browser-checkout-adapter.md",
    "ANY-167-cloudpayments-notification-adapter.md",
    "ANY-78-subscriptions-entitlements.md",
)


def engineering_markdown_files() -> Iterable[Path]:
    yield ROOT / "README.md"
    yield ROOT / "AGENTS.md"
    yield ROOT / "ARCHITECTURE.md"
    for path in (ROOT / "docs").rglob("*.md"):
        if LEGAL_DOCS_ROOT in path.parents:
            continue
        yield path
    for subtree in (ROOT / "apps" / "api", ROOT / "apps" / "web"):
        yield from subtree.rglob("AGENTS.md")


def resolved_markdown_links(source: Path, content: str, *, root: Path) -> set[Path]:
    resolved: set[Path] = set()
    for target in MARKDOWN_LINK.findall(content):
        clean = target.split("#", 1)[0].strip()
        if not clean or clean.startswith(("http://", "https://", "mailto:")):
            continue
        candidate = (source.parent / urllib.parse.unquote(clean)).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            continue
        resolved.add(candidate)
    return resolved


def check_required_markdown_link_content(
    source: Path,
    content: str,
    required: Iterable[Path],
    *,
    root: Path,
) -> list[str]:
    linked = resolved_markdown_links(source, content, root=root)
    return [
        (
            f"Missing core authority link in {source.relative_to(root)}: "
            f"{target.relative_to(root)}"
        )
        for target in required
        if target.resolve() not in linked
    ]


def check_required_markdown_links(
    source: Path, required: Iterable[Path], *, root: Path = ROOT
) -> list[str]:
    if not source.exists():
        return []
    return check_required_markdown_link_content(
        source,
        source.read_text(encoding="utf-8"),
        required,
        root=root,
    )


def markdown_header_region(content: str) -> str:
    heading = LEVEL_2_HEADING.search(content)
    return content if heading is None else content[: heading.start()]


def normalized_top_level_statuses(content: str) -> list[str]:
    return [
        " ".join(match.group(0).lower().split())
        for match in TOP_LEVEL_STATUS.finditer(markdown_header_region(content))
    ]


def check_external_billing_documentation_precedence(
    *, root: Path = ROOT
) -> list[str]:
    required_statuses = {
        Path("docs/architecture/decisions/0005-external-billing-boundary.md"): (
            "status: accepted"
        ),
        Path(
            "docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md"
        ): "status: accepted implementation baseline",
        Path(
            "docs/superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md"
        ): "status: accepted implementation baseline",
        Path("docs/architecture/decisions/0002-plan-based-checkout-identity.md"): (
            "status: superseded for new billing development"
        ),
        Path(
            "docs/architecture/decisions/0004-billing-authority-and-consistency.md"
        ): "status: superseded for new billing development",
        Path("docs/architecture/billing-authority.md"): (
            "status: historical/superseded reference only; not current-state "
            "or target authority"
        ),
        Path("docs/architecture/payment-providers.md"): (
            "status: historical boundary reference; direct-provider runtime removed"
        ),
        Path("docs/architecture/payment-portal-data-model.md"): (
            "status: authoritative current-state schema reference"
        ),
        Path("docs/architecture/platform-kernel-contract.md"): (
            "status: superseded planned contract; retained historical context only"
        ),
        Path("docs/RELIABILITY.md"): (
            "status: authoritative operational requirements; target "
            "external-billing semantics delegated"
        ),
        Path("docs/architecture/contours.md"): (
            "status: authoritative target architecture; implemented product remains `ru`"
        ),
        Path("docs/PRODUCT.md"): "status: authoritative",
    }

    required_header_markers = {
        Path("docs/architecture/billing-authority.md"): (
            "historical/superseded only — not current state or target authority",
            "does not describe the current repository or runtime",
        ),
        Path("docs/architecture/payment-providers.md"): (
            "removed direct-provider reference — not target architecture",
        ),
        Path("docs/architecture/payment-portal-data-model.md"): (
            "current as-built schema reference",
        ),
        Path("docs/architecture/platform-kernel-contract.md"): (
            "superseded contract notice",
        ),
    }

    required_document_markers = {
        Path("AGENTS.md"): (
            "for all new billing work, follow this target authority chain in order:",
        ),
        Path("docs/RELIABILITY.md"): (
            "target external-billing authority",
        ),
        Path("docs/architecture/contours.md"): (
            "target billing ownership authority:",
        ),
        Path("docs/PRODUCT.md"): (
            "target billing ownership and authoritative facts follow, in precedence order,",
        ),
    }

    stale_executable_authority_markers = {
        Path("docs/RELIABILITY.md"): (
            "any-497 external billing command flows and reconciliation remain future work",
        ),
        Path("docs/architecture/contours.md"): ("billing ownership: [adr 0004]",),
        Path("docs/PRODUCT.md"): (
            "private regional entitlement/access api for platform kernel is planned "
            "under any-79",
        ),
    }

    documents: dict[Path, str] = {}
    errors: list[str] = []
    required_documents = dict.fromkeys(
        (*required_statuses, *required_header_markers, *required_document_markers)
    )
    for relative in required_documents:
        path = root / relative
        rendered_path = path.relative_to(root).as_posix()
        if not path.exists():
            errors.append(
                f"Missing external-billing authority document: {rendered_path}"
            )
            continue
        documents[relative] = path.read_text(encoding="utf-8")

    for relative, expected_status in required_statuses.items():
        content = documents.get(relative)
        if content is None:
            continue
        statuses = normalized_top_level_statuses(content)
        if statuses != [expected_status]:
            rendered_statuses = (
                ", ".join(repr(status) for status in statuses) or "none"
            )
            errors.append(
                "Incorrect external-billing documentation classification in "
                f"{(root / relative).relative_to(root).as_posix()}: expected exactly "
                f"one active status {expected_status!r}, found {rendered_statuses}"
            )

    for relative, markers in required_header_markers.items():
        content = documents.get(relative)
        if content is None:
            continue
        normalized = " ".join(markdown_header_region(content).lower().split())
        for marker in markers:
            if marker not in normalized:
                errors.append(
                    "Incorrect external-billing documentation classification in "
                    f"{(root / relative).relative_to(root).as_posix()}: expected header "
                    f"marker {marker!r}"
                )

    for relative, markers in required_document_markers.items():
        content = documents.get(relative)
        if content is None:
            continue
        normalized = " ".join(content.lower().split())
        for marker in markers:
            if marker not in normalized:
                errors.append(
                    "Incorrect external-billing documentation classification in "
                    f"{(root / relative).relative_to(root).as_posix()}: expected "
                    f"document marker {marker!r}"
                )

    for relative, markers in stale_executable_authority_markers.items():
        path = root / relative
        if not path.exists():
            continue
        normalized = " ".join(path.read_text(encoding="utf-8").lower().split())
        for marker in markers:
            if marker in normalized:
                errors.append(
                    "Stale executable billing authority in "
                    f"{path.relative_to(root).as_posix()}: marker {marker!r}"
                )

    active = root / "docs/exec-plans/active"
    superseded = root / "docs/exec-plans/superseded"
    for filename in SUPERSEDED_BILLING_PLANS:
        active_plan = active / filename
        retained_plan = superseded / filename
        if active_plan.exists():
            errors.append(
                "Superseded billing execution plan must not remain active: "
                f"{active_plan.relative_to(root).as_posix()}"
            )
        if not retained_plan.exists():
            errors.append(
                "Missing retained superseded billing execution plan: "
                f"{retained_plan.relative_to(root).as_posix()}"
            )
    return errors


def check_expected_legal_versions(
    expected: str,
    sources: Iterable[tuple[str, Iterable[str], int]],
) -> list[str]:
    errors: list[str] = []
    for label, versions, expected_count in sources:
        found = list(versions)
        if len(found) != expected_count or set(found) != {expected}:
            rendered = ", ".join(found) if found else "none"
            errors.append(
                f"Current legal version mismatch in {label}: expected "
                f"{expected_count} occurrence(s) of {expected}, found {rendered}"
            )
    return errors


def check_documented_metadata_tables(table_names: Iterable[str], documented: str) -> list[str]:
    documented_tables = {
        match.group("table") for match in CANONICAL_METADATA_TABLE_ENTRY.finditer(documented)
    }
    return [
        f"Implemented table missing from canonical data model: {table}"
        for table in sorted(table_names)
        if table not in documented_tables
    ]


def check_knowledge_hierarchy() -> list[str]:
    errors: list[str] = []
    for source, required in CORE_AUTHORITY_LINKS.items():
        errors.extend(check_required_markdown_links(source, required))

    expected = LEGAL_DIR.name
    source_manifest = json.loads(LEGAL_MANIFEST.read_text(encoding="utf-8"))
    web_manifest_path = ROOT / "apps" / "web" / "src" / "generated" / "legal-manifest.json"
    web_manifest = json.loads(web_manifest_path.read_text(encoding="utf-8"))
    api_manifest_path = ROOT / "apps" / "api" / "app" / "generated" / "legal_manifest.py"
    version_sources = [
        (
            "docs/README.md",
            CURRENT_LEGAL_VERSION.findall(
                (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
            ),
            1,
        ),
        (
            "docs/legal/README.md",
            CURRENT_LEGAL_VERSION.findall(
                (ROOT / "docs" / "legal" / "README.md").read_text(encoding="utf-8")
            ),
            1,
        ),
        (
            str(LEGAL_MANIFEST.relative_to(ROOT)),
            [document["version"] for document in source_manifest["documents"]],
            6,
        ),
        (
            str(web_manifest_path.relative_to(ROOT)),
            [document["version"] for document in web_manifest["documents"]],
            6,
        ),
        (
            str(api_manifest_path.relative_to(ROOT)),
            GENERATED_PY_LEGAL_VERSION.findall(
                api_manifest_path.read_text(encoding="utf-8")
            ),
            6,
        ),
        (
            str(INITIAL_MIGRATION.relative_to(ROOT)),
            MIGRATION_LEGAL_VERSION.findall(
                INITIAL_MIGRATION.read_text(encoding="utf-8")
            ),
            6,
        ),
    ]
    errors.extend(check_expected_legal_versions(expected, version_sources))
    return errors


def check_docs() -> list[str]:
    errors: list[str] = []
    required = [
        ROOT / "AGENTS.md",
        ROOT / "ARCHITECTURE.md",
        ROOT / "docs/README.md",
        ROOT / "docs/architecture/payment-portal-data-model.md",
        ROOT / "docs/architecture/contours.md",
        ROOT / "docs/architecture/region-resolver-contract.md",
        ROOT / "docs/architecture/payment-providers.md",
        ROOT / "docs/product/ru-mvp.md",
    ]
    for path in required:
        if not path.exists():
            errors.append(f"Missing authoritative document: {path.relative_to(ROOT)}")
    errors.extend(check_knowledge_hierarchy())
    errors.extend(check_external_billing_documentation_precedence())
    for path in engineering_markdown_files():
        if not path.exists():
            continue
        content = path.read_text(encoding="utf-8")
        if CYRILLIC.search(content):
            errors.append(f"Engineering Markdown must be English: {path.relative_to(ROOT)}")
        for target in MARKDOWN_LINK.findall(content):
            clean = target.split("#", 1)[0].strip()
            if not clean or clean.startswith(("http://", "https://", "mailto:")):
                continue
            candidate = (path.parent / urllib.parse.unquote(clean)).resolve()
            try:
                candidate.relative_to(ROOT.resolve())
            except ValueError:
                errors.append(f"Link leaves repository in {path.relative_to(ROOT)}: {target}")
                continue
            if not candidate.exists():
                errors.append(f"Broken link in {path.relative_to(ROOT)}: {target}")
    Base, _ = import_api()
    documented = (ROOT / "docs/architecture/payment-portal-data-model.md").read_text(encoding="utf-8")
    errors.extend(check_documented_metadata_tables(Base.metadata.tables, documented))
    if (ROOT / "docs/project").exists() and any((ROOT / "docs/project").iterdir()):
        errors.append("Superseded docs/project directory still contains files")
    return errors


def cmd_docs(_: argparse.Namespace) -> None:
    errors = check_docs()
    if errors:
        raise HarnessError("Documentation checks failed:\n- " + "\n- ".join(errors))
    print("Documentation checks passed.")


def python_module_for_path(path: Path, app_root: Path) -> tuple[str, bool]:
    parts = list(path.relative_to(app_root.parent).with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts.pop()
    return ".".join(parts), is_package


def resolve_python_imports(path: Path, app_root: Path) -> list[PythonImport]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    current_module, is_package = python_module_for_path(path, app_root)
    current_package = current_module if is_package else current_module.rpartition(".")[0]
    imports: list[PythonImport] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(
                PythonImport(line=node.lineno, targets=(alias.name,))
                for alias in node.names
            )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue

        if node.level:
            package_parts = current_package.split(".") if current_package else []
            keep = max(0, len(package_parts) - node.level + 1)
            base_parts = package_parts[:keep]
            if node.module:
                base_parts.extend(node.module.split("."))
            base = ".".join(base_parts)
        else:
            base = node.module or ""

        targets = [base] if base else []
        targets.extend(
            f"{base}.{alias.name}" if base else alias.name
            for alias in node.names
            if alias.name != "*"
        )
        imports.append(PythonImport(line=node.lineno, targets=tuple(targets)))

    return imports


def module_matches(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(f"{prefix}.")


def router_module(module: str) -> bool:
    return module.endswith(".router") or ".router." in module


_REMOVED_API_COMPATIBILITY_PATHS = {
    Path("apps/api/app/auth.py"): (
        "app.auth",
        "the owning identity modules and app.http.dependencies",
    ),
    Path("apps/api/app/database.py"): ("app.database", "app.core.database"),
    Path("apps/api/app/legal.py"): ("app.legal", "app.domains.legal.router"),
    Path("apps/api/app/legal_consents.py"): (
        "app.legal_consents",
        "app.domains.legal.service",
    ),
    Path("apps/api/app/settings.py"): ("app.settings", "app.core.settings"),
    Path("apps/api/app/domains/identity/session.py"): (
        "app.domains.identity.session",
        "app.core.settings or app.domains.identity.services.auth",
    ),
    Path("apps/api/app/domains/identity/models.py"): (
        "app.domains.identity.models",
        "app.models",
    ),
    Path("apps/api/app/domains/legal/models.py"): (
        "app.domains.legal.models",
        "app.models",
    ),
    Path("apps/api/app/domains/identity/services/account.py"): (
        "app.domains.identity.services.account",
        "the authenticated app.models.User",
    ),
    Path("apps/api/app/health.py"): ("app.health", "app.http.health"),
    Path("apps/api/app/http_dependencies.py"): (
        "app.http_dependencies",
        "app.http.dependencies",
    ),
    Path("apps/api/app/http_errors.py"): ("app.http_errors", "app.http.errors"),
}


def check_removed_api_compatibility(root: Path = ROOT) -> list[str]:
    """Reject removed post-reset compatibility modules and their imports."""
    errors: list[str] = []
    removed_modules = {
        module: replacement
        for module, replacement in _REMOVED_API_COMPATIBILITY_PATHS.values()
    }

    for relative, (module, replacement) in _REMOVED_API_COMPATIBILITY_PATHS.items():
        if (root / relative).exists():
            errors.append(
                f"{relative.as_posix()} is a removed compatibility path; "
                f"import from {replacement} instead of {module}"
            )

    for source_root in (root / "apps/api", root / "scripts"):
        if not source_root.exists():
            continue
        for path in sorted(source_root.rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                targets: set[str] = set()
                if isinstance(node, ast.Import):
                    targets.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    module = node.module or ""
                    if module:
                        targets.add(module)
                        targets.update(
                            f"{module}.{alias.name}"
                            for alias in node.names
                            if alias.name != "*"
                        )
                else:
                    continue

                imported_removed_modules = {
                    removed_module
                    for target in targets
                    for removed_module in removed_modules
                    if module_matches(target, removed_module)
                }
                for removed_module in sorted(imported_removed_modules):
                    errors.append(
                        f"{relative}:{node.lineno} imports removed compatibility module "
                        f"{removed_module}; import from "
                        f"{removed_modules[removed_module]} instead"
                    )

    return errors


_REMOVED_LEGACY_MODEL_NAMES = frozenset(
    {
        "Bundle",
        "BundleProduct",
        "CheckoutSession",
        "Entitlement",
        "EntrypointSession",
        "Order",
        "OrderItem",
        "Payment",
        "PaymentProviderAccount",
        "PaymentWebhookEvent",
        "Plan",
        "PlanLimit",
        "PlanPriceComponent",
        "Product",
        "ProductAccessState",
        "Refund",
        "Subscription",
        "SubscriptionEvent",
        "Trial",
    }
)
_REMOVED_LEGACY_TABLE_NAMES = frozenset(
    {
        "bundle_products",
        "bundles",
        "checkout_sessions",
        "entitlements",
        "entrypoint_sessions",
        "order_items",
        "orders",
        "payment_provider_accounts",
        "payment_webhook_events",
        "payments",
        "plan_limits",
        "plan_price_components",
        "plans",
        "product_access_states",
        "products",
        "refunds",
        "subscription_events",
        "subscriptions",
        "trials",
    }
)
_REMOVED_DIRECT_PROVIDER_MODULES = (
    "app.cloudpayments",
    "app.integrations.cloudpayments",
    "app.payment_providers",
)
_REMOVED_DIRECT_PROVIDER_NAMES = frozenset(
    {"PaymentProviderAdapter", "PaymentProviderRegistry"}
)
_IDENTITY_RECOVERY_PATHS = frozenset(
    {
        ("domains", "identity", "password_reset.py"),
        ("domains", "identity", "passwords.py"),
        ("domains", "identity", "session.py"),
        ("domains", "identity", "services", "auth.py"),
        ("domains", "identity", "services", "password_reset.py"),
        ("infrastructure", "persistence", "identity.py"),
        ("infrastructure", "persistence", "password_reset.py"),
        ("infrastructure", "queries", "identity.py"),
    }
)
_IDENTITY_RECOVERY_FORBIDDEN_MODEL_NAMES = frozenset(
    {"EntrypointSession", "Product", "Plan", "Subscription", "Entitlement"}
)
_IDENTITY_RECOVERY_FORBIDDEN_NAMES = _IDENTITY_RECOVERY_FORBIDDEN_MODEL_NAMES | {
    "PaymentProviderAdapter",
    "PaymentProviderRegistry",
}
_IDENTITY_RECOVERY_FORBIDDEN_MODULES = (
    "app.domains.billing",
    "app.domains.identity.services.account",
    "app.domains.identity.services.checkout",
    "app.infrastructure.queries.orders",
    "app.infrastructure.queries.payments",
    "app.infrastructure.queries.plans",
    "app.infrastructure.queries.products",
    "app.infrastructure.queries.subscriptions",
    "app.integrations",
    "app.payment_providers",
)


def _is_identity_legal_surface(path_parts: tuple[str, ...]) -> bool:
    return (
        path_parts in _IDENTITY_RECOVERY_PATHS
        or path_parts[:2] == ("domains", "legal")
        or path_parts
        in {
            ("infrastructure", "queries", "legal.py"),
            ("models", "identity.py"),
            ("models", "legal.py"),
        }
    )


def _identity_boundary_names(tree: ast.AST) -> list[tuple[int, str]]:
    names: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add((node.lineno, node.id))
        elif isinstance(node, ast.Attribute):
            names.add((node.lineno, node.attr))
        elif isinstance(node, ast.alias):
            names.add((node.lineno, node.asname or node.name.rsplit(".", 1)[-1]))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add((node.lineno, node.name))
        elif isinstance(node, ast.arg):
            names.add((node.lineno, node.arg))
        elif isinstance(node, ast.keyword) and node.arg is not None:
            names.add((node.lineno, node.arg))
    return sorted(names)


def _canonical_model_references(
    tree: ast.AST,
    forbidden_names: frozenset[str],
) -> list[tuple[int, str, str]]:
    """Find direct references to selected canonical persisted model symbols."""
    module_aliases: dict[str, str] = {}
    references: set[tuple[int, str, str]] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if module_matches(alias.name, "app.models"):
                    bound_name = alias.asname or alias.name.split(".", 1)[0]
                    module_aliases[bound_name] = (
                        alias.name if alias.asname else bound_name
                    )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        for alias in node.names:
            target = f"{module}.{alias.name}" if module else alias.name
            if (
                module_matches(module, "app.models")
                and alias.name in forbidden_names
            ):
                references.add((node.lineno, alias.name, module))
            elif module_matches(target, "app.models") and alias.name[:1].islower():
                module_aliases[alias.asname or alias.name] = target

    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Attribute)
            or node.attr not in forbidden_names
        ):
            continue
        dotted = _dotted_python_name(node)
        if dotted is None:
            continue
        prefix, _, symbol = dotted.rpartition(".")
        for alias, module in module_aliases.items():
            if prefix == alias or prefix.startswith(f"{alias}."):
                suffix = prefix[len(alias) :].lstrip(".")
                canonical_module = f"{module}.{suffix}" if suffix else module
                if module_matches(canonical_module, "app.models"):
                    references.add((node.lineno, symbol, canonical_module))
                break

    return sorted(references)


def _owns_fastapi_api_router(tree: ast.AST) -> bool:
    factories: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and module_matches(
            node.module or "", "fastapi"
        ):
            for alias in node.names:
                if alias.name == "APIRouter":
                    factories.add(alias.asname or alias.name)
                elif node.module == "fastapi" and alias.name == "routing":
                    factories.add(f"{alias.asname or alias.name}.APIRouter")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "fastapi":
                    factories.add(f"{alias.asname or 'fastapi'}.APIRouter")
                elif alias.name == "fastapi.routing":
                    factories.add(f"{alias.asname or 'fastapi.routing'}.APIRouter")

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and _dotted_python_name(node.value) in factories
        ):
            factories.add(node.targets[0].id)

    return any(
        isinstance(node, ast.Call) and _dotted_python_name(node.func) in factories
        for node in ast.walk(tree)
    )


def _dotted_python_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_python_name(node.value)
        if prefix is not None:
            return f"{prefix}.{node.attr}"
    return None


def _sqlalchemy_session_symbols(tree: ast.AST) -> tuple[set[str], set[str]]:
    direct_names: set[str] = set()
    module_names: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == "sqlalchemy.orm":
                direct_names.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "Session"
                )
            elif node.module == "sqlalchemy":
                module_names.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "orm"
                )
            continue
        if not isinstance(node, ast.Import):
            continue
        for alias in node.names:
            if alias.name == "sqlalchemy.orm":
                module_names.add(alias.asname or "sqlalchemy.orm")
            elif alias.name == "sqlalchemy":
                module_names.add(
                    f"{alias.asname}.orm" if alias.asname else "sqlalchemy.orm"
                )

    return direct_names, module_names


def _references_sqlalchemy_session(
    node: ast.expr,
    direct_names: set[str],
    module_names: set[str],
) -> bool:
    for candidate in ast.walk(node):
        dotted = _dotted_python_name(candidate)
        if dotted in direct_names or any(
            dotted == f"{module}.Session" for module in module_names
        ):
            return True
        if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
            if candidate.value in direct_names or any(
                candidate.value == f"{module}.Session" for module in module_names
            ):
                return True
    return False


class _PersistenceTransactionOwnershipVisitor(ast.NodeVisitor):
    forbidden_methods = frozenset({"begin", "commit", "rollback"})

    def __init__(self, direct_names: set[str], module_names: set[str]) -> None:
        self.direct_names = direct_names
        self.module_names = module_names
        self.session_scopes: list[set[str]] = [set()]
        self.violations: list[tuple[int, str]] = []

    def _is_session_reference(self, node: ast.expr) -> bool:
        dotted = _dotted_python_name(node)
        return dotted in self.direct_names or any(
            dotted == f"{module}.Session" for module in self.module_names
        )

    def _is_session_receiver(self, node: ast.expr) -> bool:
        return (isinstance(node, ast.Name) and node.id in self.session_scopes[-1]) or (
            self._is_session_reference(node)
        )

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        arguments = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
        shadowed_names = {argument.arg for argument in arguments}
        session_names = self.session_scopes[-1] - shadowed_names
        session_names.update(
            argument.arg
            for argument in arguments
            if argument.annotation is not None
            and _references_sqlalchemy_session(
                argument.annotation,
                self.direct_names,
                self.module_names,
            )
        )
        self.session_scopes.append(session_names)
        for statement in node.body:
            self.visit(statement)
        self.session_scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name):
            if _references_sqlalchemy_session(
                node.annotation,
                self.direct_names,
                self.module_names,
            ):
                self.session_scopes[-1].add(node.target.id)
            else:
                self.session_scopes[-1].discard(node.target.id)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        value_is_session = self._is_session_receiver(node.value) or (
            isinstance(node.value, ast.Call)
            and self._is_session_reference(node.value.func)
        )
        for target in node.targets:
            if isinstance(target, ast.Name):
                if value_is_session:
                    self.session_scopes[-1].add(target.id)
                else:
                    self.session_scopes[-1].discard(target.id)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in self.forbidden_methods
            and self._is_session_receiver(node.func.value)
        ):
            self.violations.append((node.lineno, node.func.attr))
        self.generic_visit(node)


class _PresentationPersistenceOrchestrationVisitor(
    _PersistenceTransactionOwnershipVisitor
):
    forbidden_methods = frozenset(
        {
            "add",
            "add_all",
            "begin",
            "begin_nested",
            "commit",
            "delete",
            "execute",
            "flush",
            "get",
            "merge",
            "query",
            "refresh",
            "rollback",
            "scalar",
            "scalars",
        }
    )


class _ApplicationQueryCompositionVisitor(_PersistenceTransactionOwnershipVisitor):
    forbidden_methods = frozenset({"execute", "get", "query", "scalar", "scalars"})


def _is_refactored_application_persistence_surface(
    path_parts: tuple[str, ...],
) -> bool:
    """Identify active inward surfaces with established focused persistence helpers."""
    return (
        path_parts[:3] == ("domains", "identity", "services")
        or path_parts == ("domains", "legal", "service.py")
        or path_parts
        in {
            ("domains", "billing", "service", "account.py"),
            ("domains", "billing", "service", "catalog.py"),
        }
    )


def check_persistence_transaction_ownership(root: Path = ROOT) -> list[str]:
    app_root = root / "apps/api/app"
    focused_roots = (
        app_root / "infrastructure/queries",
        app_root / "infrastructure/persistence",
    )
    errors: list[str] = []

    for focused_root in focused_roots:
        if not focused_root.exists():
            continue
        for path in sorted(focused_root.rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            direct_names, module_names = _sqlalchemy_session_symbols(tree)
            if not direct_names and not module_names:
                continue
            visitor = _PersistenceTransactionOwnershipVisitor(
                direct_names, module_names
            )
            visitor.visit(tree)
            errors.extend(
                f"{relative}:{line} calls SQLAlchemy Session.{method}(); focused persistence "
                "helpers must not own or finalize the outer business transaction "
                "(see ARCHITECTURE.md)"
                for line, method in visitor.violations
            )

    return errors


def check_removed_billing_architecture(root: Path = ROOT) -> list[str]:
    """Reject executable legacy billing and direct-provider architecture."""
    app_root = root / "apps/api/app"
    errors: list[str] = []
    for relative in (
        Path("scripts/cloudpayments_sandbox_verify.py"),
        Path("apps/api/app/commands/expire_subscriptions.py"),
    ):
        if (root / relative).exists():
            errors.append(
                f"{relative.as_posix()} recreates a removed provider/lifecycle command"
            )

    web_root = root / "apps/web/src"
    if web_root.exists():
        for path in sorted(web_root.rglob("*")):
            if path.suffix not in {".js", ".jsx", ".ts", ".tsx"}:
                continue
            source = path.read_text(encoding="utf-8")
            if "cloudpayments" in source.lower():
                errors.append(
                    f"{path.relative_to(root).as_posix()} references removed CloudPayments "
                    "runtime; do not restore provider-specific executable architecture "
                    "(see ADR 0005)"
                )

    if not app_root.exists():
        return errors

    for path in sorted(app_root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        path_parts = path.relative_to(app_root).parts
        source = path.read_text(encoding="utf-8")

        if (
            path_parts[0] == "payment_providers"
            or path_parts[:2] == ("integrations", "cloudpayments")
            or path_parts == ("cloudpayments.py",)
        ):
            errors.append(
                f"{relative} recreates removed direct-provider/CloudPayments runtime; "
                "External Billing is a separate boundary (see ADR 0005)"
            )
        elif "cloudpayments" in source.lower():
            errors.append(
                f"{relative} references removed CloudPayments runtime; "
                "do not restore provider-specific executable architecture (see ADR 0005)"
            )

        try:
            tree = ast.parse(source, filename=str(path))
            imports = resolve_python_imports(path, app_root)
        except SyntaxError:
            continue

        for imported in imports:
            for target in imported.targets:
                if any(
                    module_matches(target, module)
                    for module in _REMOVED_DIRECT_PROVIDER_MODULES
                ):
                    errors.append(
                        f"{relative}:{imported.line} imports removed direct-provider "
                        f"runtime {target}; External Billing must not use an adapter registry "
                        "(see ADR 0005)"
                    )

        for line, name in _identity_boundary_names(tree):
            if name in _REMOVED_DIRECT_PROVIDER_NAMES:
                errors.append(
                    f"{relative}:{line} references removed {name}; External Billing must "
                    "not be modeled as direct-provider runtime (see ADR 0005)"
                )

        for line, symbol, module in _canonical_model_references(
            tree,
            _REMOVED_LEGACY_MODEL_NAMES,
        ):
            errors.append(
                f"{relative}:{line} references removed legacy billing model "
                f"{symbol} from {module}"
            )

        if path_parts[0] != "models":
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in _REMOVED_LEGACY_MODEL_NAMES:
                errors.append(
                    f"{relative}:{node.lineno} defines removed legacy billing model "
                    f"{node.name}; use only the approved external-billing persistence graph"
                )
            if (
                isinstance(node, ast.ClassDef)
                and node.name in REMOVED_LEGACY_PERSISTED_ENUM_NAMES
            ):
                errors.append(
                    f"{relative}:{node.lineno} defines removed legacy persisted enum "
                    f"{node.name}"
                )
            if not (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
            ):
                continue
            table_name = node.value.split(".", 1)[0]
            if table_name in _REMOVED_LEGACY_TABLE_NAMES:
                errors.append(
                    f"{relative}:{node.lineno} references removed legacy billing table "
                    f"{table_name}"
                )
            elif table_name == "external_billing_accounts":
                errors.append(
                    f"{relative}:{node.lineno} references forbidden table "
                    "external_billing_accounts; external_billing_account_id is opaque "
                    "configuration scope, not a Portal ORM entity (see ADR 0005)"
                )

    migrations_root = root / "apps/api/alembic/versions"
    if migrations_root.exists():
        for path in sorted(migrations_root.glob("*.py")):
            relative = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                ):
                    continue
                table_name = node.value.split(".", 1)[0]
                if table_name in _REMOVED_LEGACY_TABLE_NAMES:
                    errors.append(
                        f"{relative}:{node.lineno} references removed legacy billing table "
                        f"{table_name}"
                    )
                elif table_name == "external_billing_accounts":
                    errors.append(
                        f"{relative}:{node.lineno} references forbidden table "
                        "external_billing_accounts (see ADR 0005)"
                    )

    return errors


def check_python_boundaries(root: Path = ROOT) -> list[str]:
    app_root = root / "apps/api/app"
    if not app_root.exists():
        return []

    errors: list[str] = []
    for path in sorted(app_root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        path_parts = path.relative_to(app_root).parts
        is_sentry_adapter = path_parts == ("infrastructure", "sentry.py")
        in_core = path_parts[0] == "core"
        in_domains = path_parts[0] == "domains"
        in_integrations = path_parts[0] == "integrations"
        in_persistence_infrastructure = (
            len(path_parts) >= 2
            and path_parts[0] == "infrastructure"
            and path_parts[1] in {"persistence", "queries"}
        )
        is_http_dependencies = path_parts == ("http", "dependencies.py")
        is_refactored_application_persistence = (
            _is_refactored_application_persistence_surface(path_parts)
        )
        is_domain_service_or_model = in_domains and path.name in {"service.py", "models.py"}
        is_domain_service_tree = (
            in_domains
            and len(path_parts) >= 3
            and path_parts[2] in {"service.py", "service", "services", "application"}
        )
        is_router = path.name == "router.py"
        source = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=str(path))
            imports = resolve_python_imports(path, app_root)
        except SyntaxError as error:
            errors.append(
                f"{relative}:{error.lineno or 1} cannot be parsed for dependency boundaries; "
                "fix the Python syntax before running architecture checks"
            )
            continue

        if path_parts in _IDENTITY_RECOVERY_PATHS:
            forbidden_model_references = set(
                _canonical_model_references(
                    tree,
                    _IDENTITY_RECOVERY_FORBIDDEN_MODEL_NAMES,
                )
            )
            for imported in imports:
                for target in imported.targets:
                    module, _, symbol = target.rpartition(".")
                    if (
                        symbol in _IDENTITY_RECOVERY_FORBIDDEN_MODEL_NAMES
                        and module_matches(module, "app.models")
                    ):
                        forbidden_model_references.add(
                            (imported.line, symbol, module)
                        )
                    if any(
                        module_matches(target, module_name)
                        for module_name in _IDENTITY_RECOVERY_FORBIDDEN_MODULES
                    ):
                        errors.append(
                            f"{relative}:{imported.line} imports {target}; "
                            "identity/recovery must not depend on entrypoint, commerce, "
                            "provider, or trial ownership (see ADR 0005)"
                        )
            errors.extend(
                f"{relative}:{line} references {symbol} from {module}; "
                "identity/recovery must not depend on entrypoint, commerce, provider, "
                "or trial ownership (see ADR 0005)"
                for line, symbol, module in sorted(forbidden_model_references)
            )
            for line, name in _identity_boundary_names(tree):
                lowered_name = name.lower()
                if name in _IDENTITY_RECOVERY_FORBIDDEN_NAMES:
                    errors.append(
                        f"{relative}:{line} references {name}; identity/recovery "
                        "must not use entrypoint, commerce, or provider authority "
                        "(see ADR 0005)"
                    )
                elif "entrypoint" in lowered_name or "trial" in lowered_name:
                    errors.append(
                        f"{relative}:{line} references {name}; identity/recovery "
                        "must not require entrypoint or Portal trial state (see ADR 0005)"
                    )
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and re.search(r"\btrial(?:s|ing)?\b", node.value, re.IGNORECASE)
                ):
                    errors.append(
                        f"{relative}:{node.lineno} references Portal trial vocabulary; "
                        "identity/recovery must not require Portal trial state "
                        "(see ADR 0005)"
                    )

        if _is_identity_legal_surface(path_parts):
            for line, name in _identity_boundary_names(tree):
                lowered_name = name.lower()
                if "customer" in lowered_name or lowered_name == "outer_id":
                    errors.append(
                        f"{relative}:{line} references {name}; identity/legal "
                        "must not allocate or bind external billing customers or promote "
                        "PII/provider values into cross-system identity (see ADR 0005)"
                    )
                elif (
                    re.search(r"(?:external|billing|provider)_.*_?id$", lowered_name)
                    and lowered_name
                    not in {"external_billing_account_id", "billing_offer_id"}
                ):
                    errors.append(
                        f"{relative}:{line} references {name}; identity/legal "
                        "must not promote provider identifiers into cross-system identity "
                        "(see ADR 0005)"
                    )
            for imported in imports:
                for target in imported.targets:
                    lowered_target = target.lower()
                    if (
                        "customer" in lowered_target
                        or lowered_target.endswith(".outer_id")
                        or "external_billing" in lowered_target
                    ):
                        errors.append(
                            f"{relative}:{imported.line} imports {target}; "
                            "identity/legal must not own external billing customer "
                            "allocation or binding (see ADR 0005)"
                        )
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                ):
                    continue
                lowered_value = node.value.lower()
                if "customer" in lowered_value or re.search(
                    r"\bouter_id\b", lowered_value
                ):
                    errors.append(
                        f"{relative}:{node.lineno} contains external customer identity "
                        "vocabulary; identity/legal must not own billing customer "
                        "allocation or binding (see ADR 0005)"
                    )

        is_active_domain_presentation = in_domains and _owns_fastapi_api_router(tree)

        for imported in imports:
            rules: list[tuple[str, Callable[[str], bool], str]] = []
            if not is_sentry_adapter:
                rules.append(
                    (
                        "Sentry SDK adapter boundary",
                        lambda target: module_matches(target, "sentry_sdk"),
                        "import app.infrastructure.sentry instead",
                    )
                )
            if in_core:
                rules.append(
                    (
                        "core dependency direction",
                        lambda target: module_matches(target, "app.domains")
                        or module_matches(target, "app.integrations"),
                        "move the dependency to wiring or shared core infrastructure",
                    )
                )
            if in_domains:
                rules.append(
                    (
                        "domain-to-integration dependency",
                        lambda target: module_matches(target, "app.integrations"),
                        "inject a provider-independent service instead of importing an integration",
                    )
                )
            if is_domain_service_or_model:
                rules.append(
                    (
                        "domain service/model-to-router dependency",
                        router_module,
                        "import a service, model, contract, or session dependency instead of a router",
                    )
                )
            if is_domain_service_tree:
                rules.append(
                    (
                        "domain service/application-to-transport dependency",
                        lambda target: module_matches(target, "fastapi")
                        or module_matches(target, "starlette"),
                        "keep FastAPI and Starlette dependencies in presentation modules",
                    )
                )
            if is_refactored_application_persistence:
                rules.append(
                    (
                        "refactored Application persistence boundary",
                        lambda target: module_matches(target, "sqlalchemy")
                        and target not in {"sqlalchemy.orm", "sqlalchemy.orm.Session"},
                        "delegate SQLAlchemy query construction and storage mechanics to focused "
                        "infrastructure capabilities",
                    )
                )
            if is_active_domain_presentation or is_http_dependencies:
                rules.append(
                    (
                        "HTTP Presentation persistence boundary",
                        lambda target: (
                            module_matches(target, "app.infrastructure.queries")
                            or module_matches(target, "app.infrastructure.persistence")
                            or (
                                module_matches(target, "sqlalchemy")
                                and target
                                not in {"sqlalchemy.orm", "sqlalchemy.orm.Session"}
                            )
                        ),
                        "delegate SQLAlchemy query construction and persistence orchestration to "
                        "an inward application/service use case",
                    )
                )
            if in_integrations:
                rules.append(
                    (
                        "integration-to-domain-router dependency",
                        lambda target: module_matches(target, "app.domains")
                        and router_module(target),
                        "call a domain service instead of importing a domain router",
                    )
                )
            if in_persistence_infrastructure:
                rules.append(
                    (
                        "persistence dependency direction",
                        lambda target: (
                            module_matches(target, "fastapi")
                            or module_matches(target, "starlette")
                            or module_matches(target, "app.domains")
                            or module_matches(target, "app.integrations")
                        ),
                        "keep persistence dependent only on models and neutral infrastructure",
                    )
                )
            if is_router:
                rules.append(
                    (
                        "router-to-router dependency",
                        router_module,
                        "import a service, contract, or session dependency instead of a router",
                    )
                )

            for rule_name, predicate, remediation in rules:
                target = next(
                    (candidate for candidate in imported.targets if predicate(candidate)),
                    None,
                )
                if target:
                    errors.append(
                        f"{relative}:{imported.line} imports {target}; violates {rule_name}; "
                        f"{remediation} (see ARCHITECTURE.md)"
                    )

        if is_active_domain_presentation or is_http_dependencies:
            direct_names, module_names = _sqlalchemy_session_symbols(tree)
            if direct_names or module_names:
                visitor = _PresentationPersistenceOrchestrationVisitor(
                    direct_names,
                    module_names,
                )
                visitor.visit(tree)
                owner = (
                    "active domain Presentation"
                    if is_active_domain_presentation
                    else "HTTP dependency composition"
                )
                errors.extend(
                    f"{relative}:{line} calls SQLAlchemy Session.{method}(); {owner} must "
                    "delegate persistence orchestration to an inward application/service use case "
                    "(see ARCHITECTURE.md)"
                    for line, method in visitor.violations
                )

        if is_refactored_application_persistence:
            direct_names, module_names = _sqlalchemy_session_symbols(tree)
            if direct_names or module_names:
                visitor = _ApplicationQueryCompositionVisitor(
                    direct_names,
                    module_names,
                )
                visitor.visit(tree)
                errors.extend(
                    f"{relative}:{line} calls SQLAlchemy Session.{method}(); refactored "
                    "Application code must delegate query composition to focused infrastructure "
                    "capabilities (see ARCHITECTURE.md)"
                    for line, method in visitor.violations
                )

    return errors


def check_canonical_persisted_model_layer(root: Path = ROOT) -> list[str]:
    """Protect canonical persisted-model ownership and removed import facades."""
    app_root = root / "apps/api/app"
    if not app_root.exists():
        return []

    errors: list[str] = []
    billing_model_facade = app_root / "domains/billing/models.py"
    canonical_enum_module = (app_root / "models/enums.py").resolve()
    canonical_enum_relative = "apps/api/app/models/enums.py"
    try:
        canonical_enum_tree = ast.parse(
            canonical_enum_module.read_text(encoding="utf-8"),
            filename=str(canonical_enum_module),
        )
    except (OSError, UnicodeError):
        return [
            f"{canonical_enum_relative} cannot read canonical enum authority; "
            "restore a readable Python source file declaring persisted enums"
        ]
    except SyntaxError as error:
        return [
            f"{canonical_enum_relative}:{error.lineno or 1} cannot parse canonical enum authority; "
            "fix the Python syntax before running canonical model-layer checks"
        ]
    canonical_enum_names = {
        node.name for node in canonical_enum_tree.body if isinstance(node, ast.ClassDef)
    }
    if not canonical_enum_names:
        return [
            f"{canonical_enum_relative} canonical enum authority declares no top-level classes; "
            "restore canonical persisted enum declarations"
        ]
    forbidden_billing_enum_names = canonical_enum_names | REMOVED_LEGACY_PERSISTED_ENUM_NAMES
    if billing_model_facade.exists():
        errors.append(
            "apps/api/app/domains/billing/models.py is forbidden; import ORM models from app.models"
        )

    for path in sorted(app_root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            resolved_imports = {
                imported.line: imported.targets
                for imported in resolve_python_imports(path, app_root)
            }
        except SyntaxError as error:
            errors.append(
                f"{relative}:{error.lineno or 1} cannot be parsed for canonical model-layer checks"
            )
            continue

        if path.resolve() != canonical_enum_module:
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name in canonical_enum_names:
                    errors.append(
                        f"{relative}:{node.lineno} defines protected persisted enum {node.name}; "
                        "define it only in apps/api/app/models/enums.py"
                    )

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_targets = tuple(alias.name for alias in node.names)
                if any(
                    module_matches(target, "app.domains.billing.models")
                    for target in imported_targets
                ):
                    errors.append(
                        f"{relative}:{node.lineno} imports ORM models through "
                        "app.domains.billing.models; import them from app.models"
                    )
                if any(
                    module_matches(target, "app.domains.billing.enums")
                    for target in imported_targets
                ):
                    errors.append(
                        f"{relative}:{node.lineno} imports the removed billing enum façade; "
                        "import persisted enums from app.models"
                    )
                if any(
                    module_matches(target, "app.domains.legal.enums")
                    for target in imported_targets
                ):
                    errors.append(
                        f"{relative}:{node.lineno} imports the removed legal enum façade; "
                        "import persisted enums from app.models"
                    )
                continue

            if not isinstance(node, ast.ImportFrom):
                continue

            imported_targets = resolved_imports.get(node.lineno, ())
            if any(
                module_matches(target, "app.domains.billing.models")
                for target in imported_targets
            ):
                errors.append(
                    f"{relative}:{node.lineno} imports ORM models through "
                    "app.domains.billing.models; import them from app.models"
                )
            if any(
                module_matches(target, "app.domains.legal.enums")
                for target in imported_targets
            ):
                errors.append(
                    f"{relative}:{node.lineno} imports the removed legal enum façade; "
                    "import persisted enums from app.models"
                )

            billing_enum_module = "app.domains.billing.enums"
            if billing_enum_module in imported_targets:
                for alias in node.names:
                    if alias.name in {"enums", "*"}:
                        errors.append(
                            f"{relative}:{node.lineno} imports {alias.name} through the removed "
                            "billing enum façade; import it from app.models"
                        )
            for alias in node.names:
                if alias.name in forbidden_billing_enum_names and (
                    f"{billing_enum_module}.{alias.name}" in imported_targets
                ):
                    errors.append(
                        f"{relative}:{node.lineno} imports {alias.name} through the removed "
                        "billing enum façade; import it from app.models"
                    )

    return errors


def cmd_architecture(_: argparse.Namespace) -> None:
    errors = check_removed_api_compatibility()
    errors.extend(check_removed_billing_architecture())
    errors.extend(check_python_boundaries())
    errors.extend(check_persistence_transaction_ownership())
    errors.extend(check_canonical_persisted_model_layer())
    limits = json.loads((ROOT / "architecture-limits.json").read_text(encoding="utf-8"))
    default_limit = int(limits["defaultMaxLines"])
    exceptions = limits["exceptions"]
    source_roots = (ROOT / "apps/api/app", ROOT / "apps/web/src")
    for source_root in source_roots:
        for path in source_root.rglob("*"):
            if path.suffix not in {".py", ".ts", ".tsx", ".css"} or "generated" in path.parts:
                continue
            relative = path.relative_to(ROOT).as_posix()
            configured = exceptions.get(relative, {})
            maximum = int(configured.get("maxLines", default_limit))
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            if line_count > maximum:
                errors.append(
                    f"{relative} has {line_count} lines (limit {maximum}); split it or document a bounded exception"
                )
    if errors:
        raise HarnessError("Architecture checks failed:\n- " + "\n- ".join(errors))
    print("Architecture checks passed.")


def cmd_harness_smoke(_: argparse.Namespace) -> None:
    config = runtime_config()
    assert config.compose_project == f"payments-{config.worktree_id}"
    assert config.database_name == f"payments_{config.worktree_id}"
    ports = tuple(runtime_ports(config))
    assert runtime_caddy_port(config) in ports
    assert len(set(ports)) == len(ports)
    write_runtime(config)
    env = read_runtime_env()
    caddy_origin = f"http://localhost:{runtime_caddy_port(config)}"
    assert env["APP_ENV"] == "development"
    assert env["INSTANCE_TENANT_ID"] == LOCAL_INSTANCE_TENANT_ID
    assert env["INSTANCE_REGION"] == LOCAL_INSTANCE_REGION
    assert env["CADDY_PORT"] == str(runtime_caddy_port(config))
    assert env["NEXT_PUBLIC_API_BASE_URL"] == caddy_origin
    cors_origins = set(env["CORS_ALLOW_ORIGINS"].split(","))
    assert caddy_origin in cors_origins
    assert browser_origin(env["APP_PUBLIC_BASE_URL"]) in cors_origins
    if not re.fullmatch(r"payments-[0-9a-f]{8}", config.compose_project):
        raise HarnessError("Invalid deterministic Compose project name")
    alternative = None
    for suffix in range(1, 100):
        candidate = runtime_config(root=ROOT.parent / f"{ROOT.name}-worktree-{suffix}")
        if set(runtime_ports(candidate)).isdisjoint(runtime_ports(config)):
            alternative = candidate
            break
    if alternative is None:
        raise HarnessError("Could not derive a collision-free second-worktree port set")
    assert alternative.worktree_id != config.worktree_id
    assert alternative.compose_project != config.compose_project
    assert alternative.database_name != config.database_name
    print(
        json.dumps(
            {"current_worktree": asdict(config), "second_worktree": asdict(alternative)},
            indent=2,
        )
    )
    print("Harness smoke check passed.")


def _next_pr_marker(line: str, start: int) -> tuple[int, int, bool]:
    """Return the next comment opener or code span, or the end of the line."""
    for marker in PR_INLINE_PATTERN.finditer(line, start):
        if marker[0] == "<!--":
            return marker.start(), marker.end(), True
        # Compare whole backtick runs once. A partial closing run leaves the text visible.
        close = line.find("`", marker.end())
        if close == -1:
            continue
        end = close + len(marker[0])
        if line.startswith(marker[0], close) and not line.startswith("`", end):
            return marker.start(), end, False
    return len(line), len(line), False


def _visible_pr_text(line: str, in_comment: bool, in_paragraph: bool) -> tuple[str, bool]:
    """Mask comments and paired code spans without joining adjacent URLs."""
    # An indented code block cannot interrupt a paragraph.
    if not (in_comment or in_paragraph) and re.match(r" {4}| {0,3}\t", line):
        return "", False
    visible: list[str] = []
    start = 0
    while start < len(line):
        if in_comment:
            end = line.find("-->", start)
            if end == -1:
                break
            start = end + 3
            in_comment = False
        else:
            before, end, in_comment = _next_pr_marker(line, start)
            visible.append(line[start:before])
            if end > before and not in_comment:
                # A completed span forms a paragraph but cannot open another span.
                visible.append("\ufffc")
            start = end
    return " ".join(visible), in_comment


def _pr_quote_content(line: str, limit: int | None) -> tuple[int, str]:
    """Inside code or a comment, only consume markers of the enclosing quote."""
    depth = start = 0
    while depth != limit and (marker := PR_QUOTE.match(line, start)):
        depth += 1
        start = marker.end()
    return depth, line[start:]


def _pr_block_content(
    line: str, quote_depth: int, indent: int, literal: bool
) -> tuple[int, int, str]:
    """Measure code indentation relative to the enclosing list item."""
    depth, line = _pr_quote_content(line, quote_depth if literal else None)
    if depth != quote_depth or (line.strip() and not line.startswith(" " * indent)):
        indent = 0
        literal = False
    if not literal and (item := PR_LIST_ITEM.match(line, indent)):
        # Keep the outer margin for later siblings of a nested item.
        return depth, indent or item.end(), line[item.end() :]
    return depth, indent, line[indent:]


def _pr_fence(line: str, fence: str) -> str:
    marker = FENCE_PATTERN.match(line)
    if not marker:
        return fence
    run = marker[1]
    rest = line[marker.end() :]
    if fence:
        return "" if run.startswith(fence) and not rest.strip() else fence
    return "" if run[0] == "`" and "`" in rest else run


def _pr_reference_key(label: str) -> str:
    return " ".join(label.split()).casefold()


def _pr_definition(
    line: str, following: str, depth: int, references: dict[str, str]
) -> tuple[str, int]:
    """Hide definitions and count any extra line used for a destination."""
    if not line.lstrip().startswith("["):
        return line, 0
    extra = 0
    candidate = line
    if line.rstrip().endswith(":") and following:
        next_depth, destination = _pr_quote_content(following.rstrip("\r\n"), None)
        if next_depth == depth:
            candidate += " " + destination.lstrip()
            extra = 1
    match = PR_DEFINITION.fullmatch(candidate)
    if not match:
        return line, 0
    # The first definition wins, even when it follows the Linear section.
    references.setdefault(_pr_reference_key(match[1]), match[2].strip("<>"))
    return "", extra


def _pr_rendered_line(raw: str, visible: str, nested: bool) -> str:
    # Headings inside quotes or lists must not delimit top-level PR sections.
    ending = "\n" if raw.endswith("\n") else ""
    if not visible.strip():
        return ending
    prefix = "> " if nested else ""
    return prefix + visible + ending


def _visible_pr_markdown(markdown: str) -> tuple[str, dict[str, str]]:
    """Mask code, definitions and comments before locating top-level sections."""
    references: dict[str, str] = {}
    rendered_lines: list[str] = []
    fence = ""
    quote_depth = list_indent = 0
    in_comment = in_paragraph = False
    lines = markdown.splitlines(keepends=True)
    lines.append("")  # Look ahead once for a reference destination on the next line.
    index = 0
    while index < len(lines) - 1:
        raw = lines[index]
        index += 1
        depth, indent, line = _pr_block_content(
            raw.rstrip("\r\n"), quote_depth, list_indent, bool(fence) or in_comment
        )
        if (depth, indent) != (quote_depth, list_indent):
            quote_depth, list_indent = depth, indent
            fence = ""
            in_comment = in_paragraph = False

        was_fenced = bool(fence)
        if not in_comment:
            fence = _pr_fence(line, fence)
        visible = ""
        if not (was_fenced or fence):
            visible, in_comment = _visible_pr_text(line, in_comment, in_paragraph)
        if not in_paragraph:
            visible, extra = _pr_definition(visible, lines[index], depth, references)
            index += extra
        in_paragraph = bool(visible.strip()) and not re.match(r" {0,3}#{1,6}(?:[ \t]|$)", visible)
        rendered_lines.append(_pr_rendered_line(raw, visible, bool(depth or indent)))
    return "".join(rendered_lines), references


def _pr_linear_urls(section: str, references: dict[str, str]) -> list[str]:
    """Count actual destinations at the point of use, without expanding the document."""
    urls: list[str] = []

    def collect(match: re.Match[str]) -> str:
        target = match["target"]
        if target is None:
            key = _pr_reference_key(match["ref"] or match["label"])
            target = references.get(key)
        if target is None:
            return match[0]
        if not match["image"] and match["label"].strip():
            urls.append(target.strip("<>"))
        return " "

    # Remaining backtick pairs may span soft line breaks within a paragraph.
    if "`" in section:
        section = "\n\n".join(
            _visible_pr_text(part, False, True)[0] for part in section.split("\n\n")
        )
    plain = PR_LINK.sub(collect, section)
    urls.extend(re.findall(r"https?://[^\s<>)]+", plain))
    return [url for url in urls if re.match(r"https?://linear\.app(?:/|:|$)", url, re.IGNORECASE)]


def validate_pr_metadata(title: str, body: str) -> None:
    title_match = re.fullmatch(rf"({LINEAR_ISSUE_KEY}) - \S.*", title)
    if title_match is None:
        raise HarnessError(
            'Invalid PR title. Required format: "DEV-<number> - <summary>" '
            'or "ANY-<number> - <summary>".'
        )

    visible, references = _visible_pr_markdown(body)
    sections = re.findall(
        r"^ {0,3}## Linear issue[ \t]*(?:\n|\Z)(.*?)(?=(?:^ {0,3}#{1,2}(?:[ \t]|$))|\Z)",
        visible,
        re.MULTILINE | re.DOTALL,
    )
    if len(sections) != 1:
        raise HarnessError(
            "The PR body must contain exactly one rendered '## Linear issue' section."
        )

    linear_urls = _pr_linear_urls(sections[0], references)
    issue = (
        re.fullmatch(
            rf"https://linear\.app/paveldik/issue/({LINEAR_ISSUE_KEY})(?:/[A-Za-z0-9_-]+)?/?",
            linear_urls[0],
        )
        if len(linear_urls) == 1 else None
    )
    if issue is None:
        raise HarnessError(
            "The PR body must contain exactly one full Linear issue URL in "
            "the '## Linear issue' section: https://linear.app/paveldik/issue/<key> "
            "with DEV-<number> or ANY-<number> and an optional /slug."
        )
    if title_match[1] != issue[1]:
        raise HarnessError(
            f"PR title issue {title_match[1]} does not match Linear URL issue {issue[1]}."
        )


def cmd_pr_metadata(args: argparse.Namespace) -> None:
    validate_pr_metadata(args.title, args.body)
    print("PR metadata is valid.")


def cmd_validate_production_env(_: argparse.Namespace) -> None:
    validate_production_deployment_environment()
    print("Production deployment environment is valid.")


TRIVY_PRODUCTION_SERVICES = ("postgres", "caddy")
TRIVY_IMAGE_REPORT_TYPES = ("container_image",)
TRIVY_REPORT_TYPES = {
    # Trivy classifies a filesystem target with Git metadata as a repository.
    "filesystem.json": ("filesystem", "repository"),
    "compose.json": ("filesystem", "repository"),
    "api-image.json": TRIVY_IMAGE_REPORT_TYPES,
    "web-image.json": TRIVY_IMAGE_REPORT_TYPES,
    **{
        f"{service}-image.json": TRIVY_IMAGE_REPORT_TYPES
        for service in TRIVY_PRODUCTION_SERVICES
    },
}
IMAGE_DIGEST = r"sha256:[0-9a-f]{64}"
IMAGE_REFERENCE = (
    r"(?:[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]+)?/)?"
    r"(?:[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*/)*"
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?@" + IMAGE_DIGEST
)
OCI_IMAGE_MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
TRIVY_PLATFORM = r"[a-z0-9]+/[a-z0-9]+(?:[-_][a-z0-9]+)*(?:/[a-z0-9]+(?:\.[a-z0-9]+)*)?"
TRIVY_FINDING_LISTS = ("Vulnerabilities", "Misconfigurations", "Secrets")


@dataclass(frozen=True)
class ProductionScanTarget:
    requested_reference: str
    platform: str | None


@dataclass(frozen=True)
class ProductionImageManifest:
    digest: str
    platform: str | None


@dataclass(frozen=True)
class ProductionImageScan:
    report: str
    platform: str
    scanned_reference: str
    platform_manifest_digest: str
    image_config_digest: str


def production_scan_target(compose: Path, service: str) -> ProductionScanTarget:
    environment = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
    environment.pop("COMPOSE_ENV_FILES", None)
    command = [
        tool("docker"),
        "compose",
        "-f",
        str(compose),
        "config",
        "--no-interpolate",
        "--no-env-resolution",
        "--format",
        "json",
    ]
    try:
        model = json.loads(run(command, capture=True, env=environment).stdout)
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise HarnessError(
            f"Cannot read production Compose configuration for {service}"
        ) from exc

    services = model.get("services") if isinstance(model, dict) else None
    definition = services.get(service) if isinstance(services, dict) else None
    if not isinstance(definition, dict):
        raise HarnessError(f"Production Compose is missing required service {service}")

    reference = definition.get("image")
    if not isinstance(reference, str) or not re.fullmatch(IMAGE_REFERENCE, reference):
        raise HarnessError(
            f"Production Compose service {service} needs a literal digest-pinned image"
        )

    platform = definition.get("platform")
    if "platform" in definition and (
        not isinstance(platform, str) or not re.fullmatch(TRIVY_PLATFORM, platform)
    ):
        raise HarnessError(
            f"Production Compose service {service} has an invalid or unresolved platform"
        )
    return ProductionScanTarget(reference, platform)


def oci_platform(config: object) -> str | None:
    if not isinstance(config, dict):
        return None
    parts = [config.get("os"), config.get("architecture")]
    if "variant" in config:
        parts.append(config["variant"])
    if all(isinstance(part, str) for part in parts):
        platform = "/".join(parts)
        if re.fullmatch(TRIVY_PLATFORM, platform):
            return platform
    return None


def normalize_trivy_platform(platform: str) -> str:
    # Match containerd architecture aliases and default variants within the supported
    # OS/architecture[/variant] syntax. Preserve descriptor spelling in evidence.
    os_name, arch, *variants = platform.split("/")
    variant = variants[0] if variants else ""
    if os_name == "macos":
        os_name = "darwin"
    if arch in {"i386", "armhf", "armel"}:
        arch, variant = {
            "i386": ("386", ""),
            "armhf": ("arm", "v7"),
            "armel": ("arm", "v6"),
        }[arch]
    elif arch in {"amd64", "x86_64", "x86-64"}:
        arch, variant = "amd64", "" if variant == "v1" else variant
    elif arch in {"arm64", "aarch64"}:
        arch = "arm64"
        variant = {
            "8": "",
            "v8": "",
            "v8.0": "",
            "9": "v9",
            "9.0": "v9",
            "v9.0": "v9",
        }.get(variant, variant)
    elif arch == "arm":
        variant = {"": "v7", "5": "v5", "6": "v6", "7": "v7", "8": "v8"}.get(
            variant, variant
        )
    return f"{os_name}/{arch}/{variant}" if variant else f"{os_name}/{arch}"


def trivy_image_platform_matches(descriptor: str, configuration: str) -> bool:
    expected = normalize_trivy_platform(descriptor)
    actual = normalize_trivy_platform(configuration)
    # OCI image configs may omit the variant present on the pinned descriptor.
    return actual == expected or (
        configuration.count("/") == 1
        and actual.split("/")[:2] == expected.split("/")[:2]
    )


def production_image_manifests(
    manifest: object, target: ProductionScanTarget
) -> tuple[ProductionImageManifest, ...]:
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 2:
        raise HarnessError(
            f"Invalid registry manifest for {target.requested_reference}"
        )
    if isinstance(manifest.get("config"), dict) and isinstance(
        manifest.get("layers"), list
    ):
        return (
            ProductionImageManifest(
                target.requested_reference.rsplit("@", 1)[1], target.platform
            ),
        )

    descriptors = manifest.get("manifests")
    if not isinstance(descriptors, list):
        raise HarnessError(
            f"Invalid registry image index for {target.requested_reference}"
        )

    configured = normalize_trivy_platform(target.platform) if target.platform else None
    matches: dict[str, str] = {}
    for descriptor in descriptors:
        if not isinstance(descriptor, dict):
            raise HarnessError(f"Invalid descriptor in {target.requested_reference}")
        annotations = descriptor.get("annotations")
        if isinstance(annotations, dict) and (
            annotations.get("vnd.docker.reference.type") == "attestation-manifest"
        ):
            continue
        platform = oci_platform(descriptor.get("platform"))
        digest = descriptor.get("digest")
        if (
            descriptor.get("mediaType") not in OCI_IMAGE_MANIFEST_TYPES
            or platform is None
            or "unknown" in platform.split("/")
            or not isinstance(digest, str)
            or not re.fullmatch(IMAGE_DIGEST, digest)
        ):
            raise HarnessError(
                f"Invalid runtime descriptor in {target.requested_reference}"
            )
        if configured and normalize_trivy_platform(platform) != configured:
            continue
        if platform in matches:
            raise HarnessError(
                f"Duplicate {platform} image manifest in {target.requested_reference}"
            )
        matches[platform] = digest

    if not matches:
        raise HarnessError(
            f"No matching image manifests in {target.requested_reference}"
        )
    # Keep the existing service report names for amd64 when it is selected.
    platforms = sorted(
        matches, key=lambda platform: (platform != "linux/amd64", platform)
    )
    return tuple(
        ProductionImageManifest(matches[platform], platform) for platform in platforms
    )


def production_report_name(service: str, platform: str | None = None) -> str:
    suffix = f"-{platform.replace('/', '-')}" if platform else ""
    return f"{service}-image{suffix}.json"


def scan_image_manifest(
    requested: str, manifest: ProductionImageManifest, path: Path
) -> ProductionImageScan:
    digest = manifest.digest
    scanned = f"{requested.rsplit('@', 1)[0]}@{digest}"
    run(
        [
            tool("trivy"),
            "image",
            "--config",
            "trivy.yaml",
            "--ignorefile",
            ".trivyignore.yaml",
            "--image-src",
            "remote",
            "--scanners",
            "vuln,secret",
            "--format",
            "json",
            "--output",
            str(path),
            "--exit-code",
            "0",
            "--no-progress",
            "--timeout",
            "15m",
            scanned,
        ]
    )
    report = read_trivy_report(path, expected_types=TRIVY_IMAGE_REPORT_TYPES)
    metadata = report["Metadata"]
    actual_platform = oci_platform(metadata.get("ImageConfig"))
    repo_digests = metadata.get("RepoDigests")
    if (
        report["ArtifactName"] != scanned
        or not isinstance(repo_digests, list)
        or not any(
            isinstance(item, str) and item.endswith(f"@{digest}")
            for item in repo_digests
        )
        or not actual_platform
        or "unknown" in actual_platform.split("/")
        or (
            manifest.platform
            and not trivy_image_platform_matches(manifest.platform, actual_platform)
        )
    ):
        raise HarnessError(
            f"Trivy report {path} does not identify the selected platform image"
        )
    return ProductionImageScan(
        path.name,
        manifest.platform or actual_platform,
        scanned,
        digest,
        metadata["ImageID"],
    )


def scan_production_image(report_dir: Path, service: str) -> None:
    target = production_scan_target(ROOT / "docker-compose.prod.yml", service)
    requested = target.requested_reference
    try:
        manifest = json.loads(
            run(
                [tool("docker"), "buildx", "imagetools", "inspect", "--raw", requested],
                capture=True,
            ).stdout
        )
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise HarnessError(f"Cannot read registry manifest for {requested}") from exc

    scans = [
        scan_image_manifest(
            requested,
            entry,
            report_dir
            / production_report_name(service, entry.platform if index else None),
        )
        for index, entry in enumerate(production_image_manifests(manifest, target))
    ]
    revision = run([tool("git"), "rev-parse", "HEAD"], capture=True).stdout.strip()
    provenance_dir = report_dir / "provenance"
    provenance_dir.mkdir(exist_ok=True)
    provenance = {
        "source_revision": revision,
        "compose_file": "docker-compose.prod.yml",
        "service": service,
        "requested_reference": requested,
        "requested_digest_kind": "index"
        if "manifests" in manifest
        else "image_manifest",
        "configured_platform": target.platform,
        "scans": [asdict(scan) for scan in scans],
    }
    (provenance_dir / f"{service}.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )


def expected_production_image_scans(report_dir: Path) -> dict[str, ProductionImageScan]:
    expected: dict[str, ProductionImageScan] = {}
    for service in TRIVY_PRODUCTION_SERVICES:
        path = report_dir / "provenance" / f"{service}.json"
        try:
            provenance = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise HarnessError(
                f"Cannot read production scan provenance {path}"
            ) from exc
        scans = provenance.get("scans") if isinstance(provenance, dict) else None
        if not isinstance(scans, list) or not scans:
            raise HarnessError(f"No production image scans recorded in {path}")

        platforms = set()
        for index, entry in enumerate(scans):
            if not isinstance(entry, dict):
                raise HarnessError(f"Invalid production image scan recorded in {path}")
            platform = entry.get("platform")
            reference = entry.get("scanned_reference")
            digest = entry.get("platform_manifest_digest")
            image_id = entry.get("image_config_digest")
            if (
                not isinstance(platform, str)
                or not re.fullmatch(TRIVY_PLATFORM, platform)
                or platform in platforms
                or not isinstance(reference, str)
                or not re.fullmatch(IMAGE_REFERENCE, reference)
                or digest != reference.rsplit("@", 1)[1]
                or not isinstance(image_id, str)
                or not re.fullmatch(IMAGE_DIGEST, image_id)
            ):
                raise HarnessError(f"Invalid production image scan recorded in {path}")
            name = production_report_name(service, platform if index else None)
            if entry.get("report") != name:
                raise HarnessError(
                    f"Expected report {name} in production scan provenance {path}"
                )
            platforms.add(platform)
            expected[name] = ProductionImageScan(
                name, platform, reference, digest, image_id
            )
    return expected


def read_trivy_report(
    path: Path, *, expected_types: tuple[str, ...] | None = None
) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise HarnessError(f"Cannot read Trivy report {path}") from exc

    artifact_type = report.get("ArtifactType") if isinstance(report, dict) else None
    if (
        not isinstance(report, dict)
        or report.get("SchemaVersion") != 2
        or not isinstance(artifact_type, str)
        or not artifact_type.strip()
        or (expected_types is not None and artifact_type not in expected_types)
        or not isinstance(report.get("ArtifactName"), str)
        or not report["ArtifactName"].strip()
    ):
        raise HarnessError(
            f"Invalid Trivy report {path}: unexpected Trivy v2 report type or header"
        )
    if artifact_type in TRIVY_IMAGE_REPORT_TYPES:
        metadata = report.get("Metadata")
        image_id = metadata.get("ImageID") if isinstance(metadata, dict) else None
        if not isinstance(image_id, str) or not re.fullmatch(IMAGE_DIGEST, image_id):
            raise HarnessError(
                f"Invalid Trivy report {path}: missing or invalid image ID"
            )

    # Trivy omits Results when the scan has no result targets.
    results = report.get("Results", [])
    if not isinstance(results, list):
        raise HarnessError(f"Invalid Trivy report {path}: Results must be a list")
    for result in results:
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("Target"), str)
            or not result["Target"].strip()
            or not isinstance(result.get("Class"), str)
            or not result["Class"].strip()
        ):
            raise HarnessError(
                f"Invalid Trivy report {path}: invalid result target or class"
            )
        for key in TRIVY_FINDING_LISTS:
            if key not in result:
                continue
            findings = result[key]
            if not isinstance(findings, list) or any(
                not isinstance(finding, dict)
                or not isinstance(finding.get("Severity"), str)
                or not finding["Severity"].strip()
                or (
                    key == "Vulnerabilities"
                    and "FixedVersion" in finding
                    and not isinstance(finding["FixedVersion"], str)
                )
                for finding in findings
            ):
                raise HarnessError(
                    f"Invalid Trivy report {path}: invalid {key} findings"
                )
    return report


def summarize_trivy_report(
    path: Path,
    *,
    expected_types: tuple[str, ...] | None = None,
    image_scan: ProductionImageScan | None = None,
) -> TrivyGateSummary:
    report = read_trivy_report(path, expected_types=expected_types)
    if image_scan and (
        report["ArtifactName"] != image_scan.scanned_reference
        or report["Metadata"]["ImageID"] != image_scan.image_config_digest
    ):
        raise HarnessError(
            f"Trivy report {path} does not match production scan provenance"
        )
    results = report.get("Results", [])
    critical_vulnerabilities = 0
    fixable_high_vulnerabilities = 0
    high_or_critical_misconfigurations = 0
    high_or_critical_secrets = 0

    for result in results:
        if not isinstance(result, dict):
            raise HarnessError(f"Invalid Trivy report {path}: result must be an object")
        for vulnerability in result.get("Vulnerabilities") or []:
            severity = vulnerability.get("Severity")
            if severity == "CRITICAL":
                critical_vulnerabilities += 1
            elif severity == "HIGH" and vulnerability.get("FixedVersion"):
                fixable_high_vulnerabilities += 1
        for misconfiguration in result.get("Misconfigurations") or []:
            if misconfiguration.get("Severity") in {"HIGH", "CRITICAL"}:
                high_or_critical_misconfigurations += 1
        for secret in result.get("Secrets") or []:
            if secret.get("Severity") in {"HIGH", "CRITICAL"}:
                high_or_critical_secrets += 1

    return TrivyGateSummary(
        report=path.name,
        critical_vulnerabilities=critical_vulnerabilities,
        fixable_high_vulnerabilities=fixable_high_vulnerabilities,
        high_or_critical_misconfigurations=high_or_critical_misconfigurations,
        high_or_critical_secrets=high_or_critical_secrets,
    )


def trivy_result_layers(result: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Docker history can accompany image findings and package inventory in Trivy v2."""
    for section in (*TRIVY_FINDING_LISTS, "Packages", "CustomResources"):
        for record in result.get(section, []):
            if "Layer" in record:
                layer = record["Layer"]
                if not isinstance(layer, dict):
                    raise HarnessError("Invalid Trivy result layer")
                yield layer


def redact_trivy_report(path: Path) -> int:
    report = read_trivy_report(path)
    redacted_secrets = 0
    for result in report.get("Results", []):
        for layer in trivy_result_layers(result):
            layer.pop("CreatedBy", None)
        for secret in result.get("Secrets", []):
            secret.pop("Match", None)
            secret.pop("Code", None)
            redacted_secrets += 1
        for finding in result.get("Misconfigurations", []):
            cause = finding.get("CauseMetadata")
            if isinstance(cause, dict):
                cause.pop("Code", None)

    metadata = report.get("Metadata")
    if isinstance(metadata, dict):
        # The image configuration and layer commands can contain embedded values.
        metadata.pop("ImageConfig", None)
        layers = metadata.get("Layers")
        if isinstance(layers, list):
            for layer in layers:
                if isinstance(layer, dict):
                    layer.pop("CreatedBy", None)

    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return redacted_secrets


def cmd_trivy(args: argparse.Namespace) -> None:
    report_dir = Path(args.report_dir)
    if args.action == "scan-production-image":
        if args.service is None:
            raise HarnessError("scan-production-image requires --service")
        scan_production_image(report_dir, args.service)
        return

    if args.action == "verify-compose-fixture":
        try:
            report = json.loads(report_dir.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise HarnessError(f"Cannot read Trivy report {report_dir}: {exc}") from exc
        results = report.get("Results", [])
        if not isinstance(results, list):
            raise HarnessError(
                f"Invalid Trivy report {report_dir}: Results must be a list"
            )
        messages = {
            finding.get("Message", "")
            for result in results
            if isinstance(result, dict)
            for finding in result.get("Misconfigurations") or []
            if isinstance(finding, dict) and finding.get("ID") == "ANY-COMPOSE-003"
        }
        missing_services = [
            service
            for service in (
                "var-run-short-syntax",
                "run-short-syntax",
                "var-run-long-syntax",
                "run-long-syntax",
            )
            if not any(service in message for message in messages)
        ]
        if missing_services:
            raise HarnessError(
                "Docker socket policy missed Compose fixture service(s): "
                + ", ".join(missing_services)
            )
        print("Verified Docker socket paths in short and long Compose syntax.")
        return

    if args.action == "verify-iac-fixture":
        try:
            report = json.loads(report_dir.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise HarnessError(f"Cannot read Trivy report {report_dir}: {exc}") from exc
        results = report.get("Results", [])
        if not isinstance(results, list):
            raise HarnessError(
                f"Invalid Trivy report {report_dir}: Results must be a list"
            )
        covered_fixtures = {
            Path(result.get("Target", "")).name
            for result in results
            if isinstance(result, dict) and result.get("Misconfigurations")
        }
        expected_fixtures = {"insecure-pod.json", "insecure-pod.yaml"}
        missing = sorted(expected_fixtures - covered_fixtures)
        if missing:
            raise HarnessError(
                "Trivy did not scan non-Compose IaC fixture(s): " + ", ".join(missing)
            )
        print("Verified non-Compose IaC scanner coverage for YAML and JSON.")
        return

    if args.action == "redact":
        reports = sorted(report_dir.glob("*.json"))
        redacted = sum(redact_trivy_report(path) for path in reports)
        print(f"Redacted secret values from {len(reports)} report(s): {redacted}")
        return

    missing = [name for name in TRIVY_REPORT_TYPES if not (report_dir / name).is_file()]
    if missing:
        raise HarnessError("Missing Trivy reports: " + ", ".join(missing))

    production_scans = expected_production_image_scans(report_dir)
    report_names = dict.fromkeys((*TRIVY_REPORT_TYPES, *production_scans))
    missing = [name for name in report_names if not (report_dir / name).is_file()]
    if missing:
        raise HarnessError("Missing Trivy reports: " + ", ".join(missing))
    summaries = [
        summarize_trivy_report(
            report_dir / name,
            expected_types=TRIVY_REPORT_TYPES.get(name, TRIVY_IMAGE_REPORT_TYPES),
            image_scan=production_scans.get(name),
        )
        for name in report_names
    ]
    if args.action == "verify-reports":
        print(f"Verified {len(summaries)} required Trivy reports.")
        return

    for summary in summaries:
        print(
            f"{summary.report}: blocking={summary.blocking_findings} "
            f"critical_vulnerabilities={summary.critical_vulnerabilities} "
            f"fixable_high_vulnerabilities={summary.fixable_high_vulnerabilities} "
            f"high_or_critical_misconfigurations="
            f"{summary.high_or_critical_misconfigurations} "
            f"high_or_critical_secrets={summary.high_or_critical_secrets}"
        )

    blocking_findings = sum(summary.blocking_findings for summary in summaries)
    if blocking_findings:
        raise HarnessError(
            f"Trivy policy rejected {blocking_findings} finding(s); "
            "review the redacted workflow artifact for details"
        )
    print("Trivy policy passed.")


def cmd_check(args: argparse.Namespace) -> None:
    coverage = getattr(args, "coverage", False)
    check_env = canonical_check_environment()
    cmd_docs(argparse.Namespace())
    cmd_generate(argparse.Namespace(check=True))
    cmd_architecture(argparse.Namespace())
    cmd_lint(argparse.Namespace(target="api"))
    run([tool("npm"), "run", "test:install-policy"], env=check_env)
    run([tool("npm"), "run", "test:boundaries:web"], env=check_env)
    run(
        [tool("npm"), "--workspace", "@anytoolai/web", "run",
         "test:components:coverage" if coverage else "test:components"],
        env=check_env,
    )
    run([tool("npm"), "run", "lint:web"], env=check_env)
    (cmd_coverage if coverage else cmd_test)(
        argparse.Namespace(target="api-fast", junitxml=None),
        environment=check_env,
    )
    if not args.fast:
        web_build_env = dict(check_env)
        web_build_env.setdefault(
            "APP_PUBLIC_BASE_URL", "https://payments.example.test"
        )
        run([tool("npm"), "run", "build:web"], env=web_build_env)
        cmd_test(
            argparse.Namespace(target="api-postgres", junitxml=None),
            environment=check_env,
        )
        if os.getenv("RUN_E2E") == "true":
            run([tool("npm"), "run", "test:e2e"], env=check_env)
        else:
            print("SKIP: browser suite requires RUN_E2E=true and a running harness stack")


def host_database_url_from_runtime(env: dict[str, str]) -> str:
    login = env if "POSTGRES_PASSWORD" in env else development_database_login(
        os.environ, default_user=env["POSTGRES_USER"],
    )
    user = urllib.parse.quote(login["POSTGRES_USER"], safe="")
    password = urllib.parse.quote(login["POSTGRES_PASSWORD"], safe="")
    database = urllib.parse.quote(env["POSTGRES_DB"], safe="")
    return f"postgresql+psycopg://{user}:{password}@127.0.0.1:{env['POSTGRES_PORT']}/{database}"


def direct_api_environment(*, environ: dict[str, str] | None = None) -> dict[str, str]:
    base_environment = dict(os.environ if environ is None else environ)
    runtime_env = read_runtime_env(environ=base_environment)
    local_env = read_dotenv()
    defaults = {
        **runtime_env,
        "MAPPING_OPERATOR_LOCK_FILE": str(HARNESS_DIR / "operator" / "operator.lock"),
        **local_env,
        **base_environment,
    }
    if base_environment.get("DATABASE_URL", "").strip():
        # Keep an explicit blank above dotenv in source precedence. The API
        # treats it as absent only for a complete development connection URL.
        if "POSTGRES_PASSWORD" in defaults and not defaults["POSTGRES_PASSWORD"].strip():
            defaults["POSTGRES_PASSWORD"] = ""
    else:
        login = development_database_login(base_environment)
        defaults.update(login)
        defaults["POSTGRES_DB"] = runtime_env["POSTGRES_DB"]
        defaults["POSTGRES_PORT"] = runtime_env["POSTGRES_PORT"]
        defaults["DATABASE_URL"] = host_database_url_from_runtime({**runtime_env, **login})
    defaults.setdefault("APP_ENV", "development")
    defaults.setdefault("INSTANCE_TENANT_ID", LOCAL_INSTANCE_TENANT_ID)
    defaults.setdefault("INSTANCE_REGION", LOCAL_INSTANCE_REGION)
    defaults.setdefault("SKIP_LEGAL_SEED", "true")
    if defaults.get("MAPPING_OPERATOR_LOCK_FILE") == "/run/payments-portal/operator.lock":
        defaults["MAPPING_OPERATOR_LOCK_FILE"] = str(HARNESS_DIR / "operator" / "operator.lock")
    return defaults


def cmd_dev_api(_: argparse.Namespace) -> None:
    run(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--reload",
            "--no-access-log",
            "--app-dir",
            "apps/api",
        ],
        env=direct_api_environment(),
    )


def cmd_billing_customer(args: argparse.Namespace) -> None:
    environment = direct_api_environment()
    environment["PYTHONPATH"] = os.pathsep.join(
        value
        for value in (str(ROOT / "apps/api"), environment.get("PYTHONPATH", ""))
        if value
    )
    command = [
        sys.executable,
        "-m",
        "app.cli.billing_customers",
        args.action,
        "--user-id",
        str(args.user_id),
    ]
    result = subprocess.run(command, cwd=ROOT, env=environment, check=False)
    raise SystemExit(result.returncode)


def cmd_billing_purchase(args: argparse.Namespace) -> None:
    environment = direct_api_environment()
    environment["PYTHONPATH"] = os.pathsep.join(
        value for value in (str(ROOT / "apps/api"), environment.get("PYTHONPATH", "")) if value
    )
    command = [
        sys.executable,
        "-m",
        "app.cli.billing_purchases",
        args.action,
    ]
    for name in (
        "user_id", "purchase_id", "recipient_id",
        "resolution", "case_id", "expected_case_digest",
        "expected_observation_id", "expected_reconciliation_fence",
        "operation_id", "expected_operation_fence", "expected_digest", "evidence_file", "reason", "reference",
    ):
        value = getattr(args, name, None)
        if value is not None:
            command.extend(["--" + name.replace("_", "-"), str(value)])
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        check=False,
    )
    raise SystemExit(result.returncode)


def cmd_migrate_api(_: argparse.Namespace) -> None:
    run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "apps/api/alembic.ini",
            "upgrade",
            "head",
        ],
        env=direct_api_environment(),
    )


def api_pytest_command(*args: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        *args,
        API_TEST_PATH,
    ]


def api_test_marker_args(target: str) -> list[str]:
    if target == "api-fast":
        return ["-m", "not postgres"]
    if target == "api-postgres":
        return ["-m", "postgres"]
    if target == "api":
        return []
    raise HarnessError(f"Unsupported API test target: {target}")


def api_test_environment(target: str, environment: dict[str, str]) -> dict[str, str]:
    from apps.api.tests.support.settings import api_test_environment as isolated_environment
    from apps.api.tests.support.settings import parse_test_postgres_port

    environment = isolated_environment(environ=environment)
    if target == "api-fast":
        return environment

    test_database_url_name = "TEST_POSTGRES_DATABASE_URL"
    if configured_url := environment.get(test_database_url_name):
        from sqlalchemy.engine import make_url
        from sqlalchemy.exc import ArgumentError

        from apps.api.tests.support.postgres import validate_test_database_ports

        try:
            database_url = make_url(configured_url)
        except (ArgumentError, ValueError):
            raise HarnessError(f"{test_database_url_name} is not a valid database URL") from None
        try:
            validate_test_database_ports(database_url)
        except ValueError as exc:
            raise HarnessError(str(exc)) from exc
        return environment

    explicit_names = (
        "POSTGRES_USER_TEST",
        "POSTGRES_PASSWORD_TEST",
        "POSTGRES_PORT_TEST",
        "POSTGRES_DB_TEST",
        "POSTGRES_HOST_TEST",
    )
    present_names = [name for name in explicit_names if name in environment]
    required_names = explicit_names[:4]
    if present_names:
        missing_names = [name for name in required_names if not environment.get(name)]
        if missing_names:
            raise HarnessError(
                "Incomplete PostgreSQL test configuration; set "
                + ", ".join(required_names)
                + " together, missing: "
                + ", ".join(missing_names)
            )
        try:
            parse_test_postgres_port(environment["POSTGRES_PORT_TEST"], "POSTGRES_PORT_TEST")
        except ValueError as exc:
            raise HarnessError(str(exc)) from exc
        # Preserve the individual fields until the fixture assigns its generated database name.
        return environment

    config = test_runtime_config()
    test_port = config.test_postgres_port
    local_test = worktree_test_postgres_environment(config)
    published = run(
        [*test_compose_command(config), "port", "postgres", "5432"],
        check=False,
        capture=True,
        env={**environment, **local_test},
    )
    if published.returncode or published.stdout.strip() != f"127.0.0.1:{test_port}":
        raise HarnessError(
            f"This worktree's test PostgreSQL is not running on 127.0.0.1:{test_port}. "
            "Start it with: python scripts/repo.py test-db up"
        )

    database_environment = {
        **local_test,
        "POSTGRES_PORT": str(test_port),
        "POSTGRES_DB": f"{config.database_name}_tests",
    }
    environment[test_database_url_name] = host_database_url_from_runtime(database_environment)
    return environment


def cmd_test(
    args: argparse.Namespace,
    *,
    environment: dict[str, str] | None = None,
) -> None:
    from scripts.api_test_runner import (
        DEFAULT_POSTGRES_WORKERS,
        ReportPublicationError,
        RunnerError,
        merge_junit,
        run_api_tests,
        stage_junit_report,
    )

    junitxml = Path(args.junitxml).resolve() if args.junitxml else None
    if junitxml is not None:
        try:
            with stage_junit_report(junitxml) as staged_report:
                merge_junit([], staged_report, [f"API test run has not completed: preparing {args.target}"])
        except ReportPublicationError as exc:
            raise HarnessError(f"{exc}. Any existing report may be from a previous run.") from exc
    try:
        workers = getattr(args, "workers", None)
        for count in getattr(args, "worker_counts", ()):
            try:
                workers = int(count)
            except ValueError:
                raise argparse.ArgumentTypeError(f"argument --workers: invalid int value: {count!r}") from None
        if workers is None:
            workers = 1 if args.target == "api-fast" else DEFAULT_POSTGRES_WORKERS
        if not 1 <= workers <= DEFAULT_POSTGRES_WORKERS:
            raise argparse.ArgumentTypeError(f"Workers must be 1–{DEFAULT_POSTGRES_WORKERS}")
        if args.target == "api-fast" and workers != 1:
            raise HarnessError("api-fast supports only --workers 1")
        check_env = api_test_environment(
            args.target,
            canonical_check_environment() if environment is None else environment,
        )
        result = run_api_tests(
            root=ROOT,
            artifacts=HARNESS_DIR / "api-tests",
            target=args.target,
            workers=workers,
            environment=check_env,
            arguments=getattr(args, "pytest_args", ()),
            junitxml=junitxml,
        )
    except ReportPublicationError as exc:
        raise HarnessError(str(exc)) from exc
    except (argparse.ArgumentTypeError, HarnessError, OSError, RunnerError) as exc:
        if junitxml is not None:
            try:
                with stage_junit_report(junitxml) as staged_report:
                    merge_junit([], staged_report, [f"API test startup failed: {exc}"])
            except ReportPublicationError as publication_error:
                raise HarnessError(f"API test startup failed: {exc}\n{publication_error}") from publication_error
        if isinstance(exc, RunnerError):
            raise HarnessError(str(exc)) from exc
        raise
    if result.returncode:
        raise SystemExit(result.returncode)


def api_coverage_xml_path() -> Path:
    return ROOT / ".harness" / "coverage" / "api" / "coverage.xml"


def cmd_coverage(
    args: argparse.Namespace,
    *,
    environment: dict[str, str] | None = None,
) -> None:
    # Coverage stays serial, including the standalone complete-API command.
    check_env = api_test_environment(
        args.target,
        canonical_check_environment() if environment is None else environment,
    )
    coverage_xml = api_coverage_xml_path()
    coverage_xml.parent.mkdir(parents=True, exist_ok=True)
    run(
        api_pytest_command(
            *api_test_marker_args(args.target),
            "--cov=apps/api/app",
            "--cov-report=term-missing",
            f"--cov-report=xml:{coverage_xml}",
        ),
        env=check_env,
    )


def cmd_lint(args: argparse.Namespace) -> None:
    check_env = canonical_check_environment()
    if args.target == "api":
        api_root = ROOT / "apps" / "api"
        run([sys.executable, "-m", "ruff", "check", "."], cwd=api_root, env=check_env)
        run(
            [sys.executable, "-m", "ruff", "format", "--check", "."],
            cwd=api_root,
            env=check_env,
        )


@_metadata_lock()
def ensure_runtime_metadata(
    config: RuntimeConfig, *, use_launch_origin: bool = True, environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    metadata = runtime_metadata(config, use_launch_origin=use_launch_origin, environ=environ)
    _sync_runtime_metadata(metadata)
    return metadata


def _sync_runtime_metadata(metadata: Mapping[str, str]) -> None:
    expected = metadata_contents(metadata)
    if not RUNTIME_ENV.exists() or RUNTIME_ENV.read_text(encoding="utf-8") != expected:
        write_protected_runtime_env_file(RUNTIME_ENV, expected)


@_metadata_lock()
def read_runtime_env(*, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    existing = RUNTIME_ENV.exists()
    config = load_worktree_runtime()
    if not existing:
        return ensure_runtime_metadata(config, environ=environ)

    _sync_saved_web_metadata(config)
    return runtime_metadata(config, environ=environ)


@_metadata_lock()
def _sync_saved_web_metadata(config: RuntimeConfig) -> None:
    """Scrub legacy fields without letting a temporary override replace the web launch origin."""
    stored = runtime_metadata(config, use_launch_origin=False)
    lines = RUNTIME_ENV.read_text(encoding="utf-8").splitlines() if RUNTIME_ENV.exists() else []
    for number, line in enumerate(lines, 1):
        if line.startswith("APP_PUBLIC_BASE_URL="):
            try:
                raw = line.partition("=")[2]
                saved = dotenv_value(raw, number)
                if raw.startswith('"'):
                    saved = saved.replace("$$", "$")
                stored.update(development_origins(stored["NEXT_PUBLIC_API_BASE_URL"], {}, {"APP_PUBLIC_BASE_URL": saved}))
            except _ParserUnavailable:
                # The URL passed structural checks. Preserve its spelling for Playwright
                # without copying arbitrary legacy CORS entries or bypassing launch validation.
                if "," not in saved and not any(ord(char) < 32 or ord(char) == 127 for char in saved):
                    stored["APP_PUBLIC_BASE_URL"] = saved
                    canonical = saved.rstrip("/")
                    caddy = stored["NEXT_PUBLIC_API_BASE_URL"]
                    cors = f"{caddy},{canonical}"
                    if f"CORS_ALLOW_ORIGINS={quote_runtime_value(cors)}" in lines:
                        stored["CORS_ALLOW_ORIGINS"] = cors
            except HarnessError:
                pass  # Invalid legacy origin. Retain only safe worktree defaults.
            break
    _sync_runtime_metadata(stored)


def fetch_json(url: str) -> object:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)


def cmd_observe(args: argparse.Namespace) -> None:
    config = load_worktree_runtime(initialize=False)
    if args.signal == "logs":
        query = args.query or f'{{service_name="payment-portal-api"}} |= `{args.request_id}`'
        base = f"http://localhost:{config.loki_port}/loki/api/v1/query_range"
        url = base + "?" + urllib.parse.urlencode({"query": query, "limit": 100})
    elif args.signal == "metrics":
        if not args.query:
            raise HarnessError("Metrics require --query <PromQL>")
        base = f"http://localhost:{config.prometheus_port}/api/v1/query"
        url = base + "?" + urllib.parse.urlencode({"query": args.query})
    else:
        if not args.trace_id:
            raise HarnessError("Traces require --trace-id")
        url = f"http://localhost:{config.tempo_port}/api/traces/{args.trace_id}"
    print(json.dumps(fetch_json(url), ensure_ascii=True, indent=2))


def cmd_image_up(args: argparse.Namespace) -> None:
    # Importable both through the CLI and repository tests.
    sys.path.insert(0, str(ROOT))
    from scripts.image_deploy import deploy

    try:
        deploy(args)
    except ValueError as exc:
        raise HarnessError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    sub.add_parser("setup").set_defaults(func=cmd_setup)
    up = sub.add_parser("up")
    up.add_argument("--port-offset", type=int)
    up.add_argument("--reuse", action="store_true")
    up.set_defaults(func=cmd_up)
    sub.add_parser("down").set_defaults(func=cmd_down)
    test_db = sub.add_parser("test-db")
    test_db.add_argument("action", choices=("up", "stop"))
    test_db.set_defaults(func=cmd_test_db)
    reset = sub.add_parser("reset")
    reset.add_argument("--confirm", required=True)
    reset.set_defaults(func=cmd_reset)
    generate = sub.add_parser("generate")
    generate.add_argument("--check", action="store_true")
    generate.set_defaults(func=cmd_generate)
    legal = sub.add_parser("legal")
    legal.add_argument("action", choices=("generate", "check"))
    legal.set_defaults(func=cmd_legal)
    docs = sub.add_parser("docs")
    docs.add_argument("action", choices=("check",))
    docs.set_defaults(func=cmd_docs)
    architecture = sub.add_parser("architecture")
    architecture.add_argument("action", choices=("check",))
    architecture.set_defaults(func=cmd_architecture)
    sub.add_parser("harness-smoke").set_defaults(func=cmd_harness_smoke)
    lint = sub.add_parser("lint")
    lint.add_argument("target", choices=("api",))
    lint.set_defaults(func=cmd_lint)
    test = sub.add_parser("test")
    test.add_argument("target", choices=("api-fast", "api-postgres", "api"))
    test.add_argument("--junitxml")
    # Keep the raw values until cmd_test can report an invalid count in JUnit.
    test.add_argument("--workers", dest="worker_counts", action="append", default=[], metavar="COUNT")
    test.add_argument("--pytest-args", nargs=argparse.REMAINDER, default=[],
                      help="Selectors and diagnostic pytest options (must be last)")
    test.set_defaults(func=cmd_test)
    coverage = sub.add_parser("coverage")
    coverage.add_argument("target", choices=("api", "api-fast"))
    coverage.set_defaults(func=cmd_coverage)
    check = sub.add_parser("check")
    check.add_argument("--fast", action="store_true")
    check.add_argument("--coverage", action="store_true", help="Collect API-fast and component coverage in their test runs")
    check.set_defaults(func=cmd_check)
    sub.add_parser("dev-api").set_defaults(func=cmd_dev_api)
    customer = sub.add_parser(
        "billing-customer", help="Read-only billing customer diagnosis"
    )
    customer.add_argument("action", choices=("diagnose",))
    customer.add_argument("--user-id", type=uuid.UUID, required=True)
    customer.set_defaults(func=cmd_billing_customer)
    purchase = sub.add_parser(
        "billing-purchase", help="Billing evidence, GET-only rechecks and audited resolutions"
    )
    purchase.add_argument("action", choices=(
        "inspect", "inspect-operation", "inspect-invalidation", "retry-invalidation",
        "recover", "reconcile", "resolve-review", "resolve-purchase", "close-late-case",
    ))
    # The application CLI owns required options for each subcommand.
    purchase.add_argument("--user-id", type=uuid.UUID)
    purchase.add_argument("--purchase-id", type=uuid.UUID)
    purchase.add_argument("--recipient-id")
    purchase.add_argument(
        "--resolution", choices=("restore-original", "bind-original", "select-primary", "release-closed-agreement")
    )
    for name in ("case-id", "expected-observation-id", "operation-id", "expected-operation-fence"):
        purchase.add_argument("--" + name, type=uuid.UUID)
    purchase.add_argument("--expected-case-digest")
    purchase.add_argument("--expected-digest")
    purchase.add_argument("--evidence-file", type=Path)
    purchase.add_argument("--expected-reconciliation-fence", type=int)
    purchase.add_argument("--reason")
    purchase.add_argument("--reference")
    purchase.set_defaults(func=cmd_billing_purchase)
    sub.add_parser("sync-api").set_defaults(func=cmd_sync_api)
    sub.add_parser("lock-api").set_defaults(func=cmd_lock_api)
    sub.add_parser("check-api-lock").set_defaults(func=cmd_check_api_lock)
    sub.add_parser("migrate-api").set_defaults(func=cmd_migrate_api)
    sub.add_parser("validate-production-env").set_defaults(func=cmd_validate_production_env)
    image_up = sub.add_parser("image-up")
    image_up.add_argument("--env-file", type=Path, required=True)
    image_up.add_argument("--project", required=True)
    image_up.add_argument("--lock-file", type=Path, required=True)
    image_up.add_argument("--network-overlay", type=Path, help="operator Compose overlay for shared edge networks")
    image_up.add_argument("--frontend-only", action="store_true")
    image_up.set_defaults(func=cmd_image_up)
    metadata = sub.add_parser("pr-metadata")
    metadata.add_argument("--title", default=os.environ.get("PR_TITLE", ""))
    metadata.add_argument("--body", default=os.environ.get("PR_BODY", ""))
    metadata.set_defaults(func=cmd_pr_metadata)
    trivy = sub.add_parser("trivy")
    trivy.add_argument(
        "action",
        choices=(
            "gate",
            "redact",
            "scan-production-image",
            "verify-reports",
            "verify-compose-fixture",
            "verify-iac-fixture",
        ),
    )
    trivy.add_argument("report_dir")
    trivy.add_argument("--service", choices=TRIVY_PRODUCTION_SERVICES)
    trivy.set_defaults(func=cmd_trivy)
    observe = sub.add_parser("observe")
    observe.add_argument("signal", choices=("logs", "metrics", "traces"))
    observe.add_argument("--request-id")
    observe.add_argument("--trace-id")
    observe.add_argument("--query")
    observe.set_defaults(func=cmd_observe)
    return parser


def reexec_in_repository_venv_if_required() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in {
        "billing-customer",
        "billing-purchase",
        "check",
        "check-api-lock",
        "coverage",
        "dev-api",
        "generate",
        "lint",
        "lock-api",
        "migrate-api",
        "sync-api",
        "test",
    }:
        return
    python = (
        REPOSITORY_VENV / "Scripts" / "python.exe"
        if os.name == "nt"
        else REPOSITORY_VENV / "bin" / "python"
    )
    if not python.exists():
        return
    if Path(sys.prefix).resolve() == REPOSITORY_VENV.resolve():
        return
    if sys.argv[1] in {"test", "check"}:
        # End interpreter options before the repository-owned script.
        command = [str(python), "--", str(Path(__file__).resolve()), *sys.argv[1:]]
        if os.name == "nt":
            # The child shares the console. Give it time to handle Ctrl+C and
            # clean up before this launcher exits.
            with subprocess.Popen(command, cwd=ROOT) as child:  # NOSONAR(S8705) Fixed interpreter and script.
                try:
                    returncode = child.wait()
                except KeyboardInterrupt:
                    child.wait()
                    returncode = 130
            raise SystemExit(returncode)
        # Preserve the process that the POSIX caller signals and waits on.
        os.chdir(ROOT)
        os.execv(  # NOSONAR(S8705) Fixed interpreter/script; CLI data stays after the script.
            str(python), command
        )
    result = subprocess.run(
        [str(python), str(Path(__file__).resolve()), *sys.argv[1:]],
        cwd=ROOT,
        check=False,
    )
    raise SystemExit(result.returncode)


def main() -> int:
    try:
        reexec_in_repository_venv_if_required()
        # Script execution starts with scripts/ on sys.path; shared test
        # configuration is repository-owned and also used by module callers.
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        args = build_parser().parse_args()
        args.func(args)
    except (argparse.ArgumentTypeError, HarnessError, subprocess.CalledProcessError, OSError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and sys.argv[1:2] == ["up"]:
            return exc.returncode
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, argparse.ArgumentTypeError) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
