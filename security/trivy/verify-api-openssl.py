#!/usr/bin/env python3
"""Verify independently reviewed native library identities in one fresh API process."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, TypedDict


class Family(TypedDict):
    intent: str
    revision: str
    version: str


class Library(TypedDict):
    path: str
    sha256: str
    soname: str


class Provider(TypedDict):
    path: str
    sha256: str
    family: str


class Versions(TypedDict):
    system_revision: str
    wheel_revision: str
    python_ssl: str
    system_crypto: str
    wheel_crypto: str
    libpq_build: int
    libpq_runtime: int


class Evidence(TypedDict):
    paths: dict[str, str]
    sha256: dict[str, str]
    versions: Versions
    providers: list[Provider]
    active_providers: dict[str, list[str]]


class Manifest(TypedDict):
    schema: int
    image_id: str
    platform: str
    families: dict[str, Family]
    roles: dict[str, Library]
    libpq: dict[str, int]
    providers: list[Provider]
    active_providers: dict[str, list[str]]


ROLES = {
    "system_ssl": "libssl",
    "system_crypto": "libcrypto",
    "wheel_ssl": "libssl",
    "wheel_crypto": "libcrypto",
    "wheel_libpq": "libpq",
}
HEX = r"[0-9a-f]{64}"
FAMILIES = {"system", "wheel"}
PROVIDER_NAME = r"[a-zA-Z0-9_-]{1,64}"
MAX_PROVIDERS = 16
FIXTURE_DIR = Path("/run/any972")
HTTPS_HOST = "https.any972.test"
HTTPS_PORT = 8443
PROBE_FAILURES = frozenset(
    {
        "accepted_invalid_peer",
        "arguments",
        "canonical_path",
        "crypto_version",
        "database_config",
        "database_query",
        "database_rejection",
        "database_tls",
        "active_providers",
        "digest",
        "elf",
        "families",
        "family_path",
        "fresh_process",
        "https_response",
        "https_socket",
        "https_url",
        "image_id",
        "import_order",
        "installed_providers",
        "intent",
        "libpq",
        "libpq_version",
        "library_identity",
        "manifest",
        "mapped_inode",
        "mapped_path",
        "mapped_roles",
        "needed",
        "password_hash",
        "path",
        "platform",
        "probe_error",
        "provider_identity",
        "providers",
        "python_ssl_version",
        "revision",
        "roles",
        "search_path",
        "sha256",
        "soname",
        "system_revision",
        "timeout",
        "version",
        "wheel_inventory",
        "wheel_revision",
    }
)


class ProbeFailure(Exception):
    """Fixed check name, safe to include in output."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise ProbeFailure(code)


def validate_manifest(raw: Any, image_id: str) -> Manifest:
    def keys(value: Any, names: set[str]) -> bool:
        return isinstance(value, dict) and set(value) == names

    def valid(value: Any, pattern: str) -> bool:
        return isinstance(value, str) and re.fullmatch(pattern, value) is not None

    require(keys(raw, set(Manifest.__annotations__)), "manifest")
    require(type(raw["schema"]) is int and raw["schema"] == 2, "manifest")
    require(valid(image_id, "sha256:" + HEX) and raw["image_id"] == image_id, "image_id")
    require(raw["platform"] == "linux/amd64", "platform")
    require(keys(raw["families"], FAMILIES), "families")
    for item in raw["families"].values():
        require(keys(item, set(Family.__annotations__)), "families")
        require(item["intent"] in ("baseline", "retain", "update"), "intent")
        require(valid(item["revision"], r"[a-zA-Z0-9.+~:-]{1,100}"), "revision")
        require(valid(item["version"], r"OpenSSL [0-9a-zA-Z. +()-]{1,100}"), "version")
    require(keys(raw["roles"], set(ROLES)), "roles")
    sonames = set()
    for role, lib in raw["roles"].items():
        require(keys(lib, set(Library.__annotations__)), "roles")
        require(valid(lib["sha256"], HEX), "digest")
        require(valid(lib["path"], r"/[\w/.-]{1,512}"), "path")
        path = PurePosixPath(lib["path"])
        require(str(path) == lib["path"] and ".." not in path.parts, "path")
        wheel = role.startswith("wheel_")
        if wheel:
            require(
                path.parent.name == "psycopg_binary.libs" and "site-packages" in path.parts,
                "family_path",
            )
        else:
            require(path.parent == PurePosixPath("/usr/lib/x86_64-linux-gnu"), "family_path")
        name_pattern = ROLES[role] + (r"-[0-9a-f]+" if wheel else "") + r"\.so\.\d+(?:\.\d+)*"
        require(
            valid(path.name, name_pattern) and valid(lib["soname"], name_pattern),
            "soname",
        )
        require(lib["soname"] not in sonames, "soname")
        sonames.add(lib["soname"])
    wheel_dirs = {PurePosixPath(lib["path"]).parent for role, lib in raw["roles"].items() if role.startswith("wheel_")}
    require(len(wheel_dirs) == 1, "family_path")
    require(keys(raw["libpq"], {"build", "runtime"}), "libpq")
    require(all(type(v) is int and v > 0 for v in raw["libpq"].values()), "libpq")
    providers = raw["providers"]
    require(isinstance(providers, list) and len(providers) <= MAX_PROVIDERS, "providers")
    provider_paths = set()
    for provider in providers:
        require(keys(provider, set(Provider.__annotations__)), "providers")
        require(
            provider["family"] in ("system", "wheel") and valid(provider["sha256"], HEX),
            "providers",
        )
        require(valid(provider["path"], r"/[\w/.-]+/ossl-modules/[\w.-]+\.so"), "providers")
        path = PurePosixPath(provider["path"])
        require(
            ".." not in path.parts and str(path) == provider["path"] and path not in provider_paths,
            "providers",
        )
        provider_paths.add(path)
    active = raw["active_providers"]
    require(keys(active, FAMILIES), "active_providers")
    for names in active.values():
        require(
            isinstance(names, list)
            and len(names) <= MAX_PROVIDERS
            and all(valid(name, PROVIDER_NAME) for name in names)
            and "default" in names
            and names == sorted(set(names)),
            "active_providers",
        )
    return raw


def elf_reader() -> Any:
    import runpy

    return runpy.run_path(str(Path(__file__).with_name("inspect-api-components.py")))["elf_dynamic_info"]


def mapped_native() -> set[Path]:
    """Bind the on-disk bytes to the inode actually mapped by this process."""
    paths = set()
    for line in Path("/proc/self/maps").read_text().splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) != 6 or not fields[5].startswith("/"):
            continue
        path = Path(fields[5])
        if not (re.match(r"lib(?:ssl|crypto|pq)[.-]", path.name) or "ossl-modules" in path.parts):
            continue
        require(re.fullmatch(r"[0-9a-f]+-[0-9a-f]+", fields[0]) is not None, "mapped_path")
        # The kernel owns this symlink. Verify it matches the maps entry before
        # opening anything at the target, including an unexpected library.
        target = os.readlink(f"/proc/self/map_files/{fields[0]}")
        require(target == fields[5] and not target.endswith(" (deleted)"), "mapped_path")
        path = Path(target)
        require(path.resolve(strict=True) == path, "mapped_path")
        # Overlayfs can report the backing device in maps and the overlay
        # device in stat. Check the kernel's mapping target and inode.
        require(
            path.stat().st_ino == int(fields[4]),
            "mapped_inode",
        )
        paths.add(path)
    return paths


def imports(order: str) -> None:
    require(
        "ssl" not in sys.modules and "psycopg" not in sys.modules and not mapped_native(),
        "fresh_process",
    )
    # Psycopg can import Python ssl transitively. Observe the actual extension
    # loads rather than assuming that top-level import order proves native order.
    seen: list[str] = []

    def observe(event: str, args: tuple) -> None:
        if event == "import" and args[0] in ("_ssl", "_hashlib", "psycopg_binary.pq") and args[1]:
            seen.append(args[0])

    sys.addaudithook(observe)
    sequence = ("ssl", "psycopg") if order == "ssl-first" else ("psycopg", "ssl")
    for module in sequence:
        __import__(module)
    require("_ssl" in seen and "psycopg_binary.pq" in seen, "import_order")
    require((seen[0] == "psycopg_binary.pq") == (order == "psycopg-first"), "import_order")


def check_provider_set(expected: list[Provider], installed: dict[Path, str]) -> None:
    require({Path(p["path"]): p["family"] for p in expected} == installed, "installed_providers")


def installed_providers(system_dir: Path) -> dict[Path, str]:
    import importlib.metadata

    # An installed module need not be active; check its bytes and ELF family
    # without loading it into the process or enabling the legacy provider.
    try:
        system = {p: "system" for p in (system_dir / "ossl-modules").iterdir() if p.suffix == ".so"}
    except FileNotFoundError:
        system = {}
    wheel_files = importlib.metadata.files("psycopg-binary")
    require(wheel_files is not None, "wheel_inventory")
    wheel = {
        Path(entry.locate()).resolve(strict=True): "wheel"
        for entry in wheel_files
        if "ossl-modules" in entry.parts and entry.suffix == ".so"
    }
    require(not (system.keys() & wheel.keys()), "installed_providers")
    return system | wheel


def check_active_providers(lib: ctypes.CDLL, expected: list[str]) -> list[str]:
    """Enumerate this libcrypto's default context after real TLS use."""
    get_name = lib.OSSL_PROVIDER_get0_name
    get_name.argtypes = [ctypes.c_void_p]
    get_name.restype = ctypes.c_char_p
    callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    names: list[str] = []

    @callback
    def collect(provider: int, _data: int | None) -> int:
        name = get_name(provider)
        if not name or not re.fullmatch(PROVIDER_NAME.encode("ascii"), name) or len(names) >= MAX_PROVIDERS:
            return 0
        names.append(name.decode("ascii"))
        return 1

    enumerate_providers = lib.OSSL_PROVIDER_do_all
    enumerate_providers.argtypes = [ctypes.c_void_p, callback, ctypes.c_void_p]
    enumerate_providers.restype = ctypes.c_int
    require(enumerate_providers(None, collect, None) == 1, "active_providers")
    names.sort()
    require(names == expected, "active_providers")
    return names


def native_checks(expected: Manifest) -> Evidence:
    import _hashlib
    import _ssl
    import hashlib
    import importlib.metadata
    import ssl
    import subprocess

    import psycopg
    from psycopg_binary import _psycopg, pq

    roles = expected["roles"]
    families = expected["families"]
    mapped = mapped_native()
    required_paths = {Path(lib["path"]) for lib in roles.values()}
    provider_paths = {Path(item["path"]) for item in expected["providers"]}
    require(required_paths <= mapped <= required_paths | provider_paths, "mapped_roles")
    read_elf = elf_reader()

    def inspect(path: Path, deps: set[str], search: str | None = None) -> tuple[dict, str]:
        require(path.resolve(strict=True) == path, "canonical_path")
        content = path.read_bytes()
        elf = read_elf(content)
        require(elf is not None, "elf")
        actual = {name for name in elf["needed"] if re.match(r"lib(?:ssl|crypto|pq)[.-]", Path(name).name)}
        require(actual == {roles[role]["soname"] for role in deps}, "needed")
        require(elf["rpath"] + elf["runpath"] == ([] if search is None else [search]), "search_path")
        return elf, hashlib.sha256(content).hexdigest()

    edges = {
        "system_ssl": {"system_crypto"},
        "system_crypto": set(),
        "wheel_ssl": {"wheel_crypto"},
        "wheel_crypto": set(),
        "wheel_libpq": {"wheel_ssl", "wheel_crypto"},
    }
    paths = {}
    hashes = {}
    for role, lib in roles.items():
        path = Path(lib["path"])
        elf, digest = inspect(path, edges[role], "$ORIGIN" if role == "wheel_libpq" else None)
        require(
            elf["soname"] == lib["soname"] and digest == lib["sha256"],
            "library_identity",
        )
        paths[role] = str(path.resolve(strict=True))
        hashes[role] = digest
    for module, dependencies, search in (
        (_ssl, {"system_ssl", "system_crypto"}, None),
        (_hashlib, {"system_crypto"}, None),
        (pq, {"wheel_libpq"}, "$ORIGIN/../psycopg_binary.libs"),
        (_psycopg, {"wheel_libpq"}, "$ORIGIN/../psycopg_binary.libs"),
    ):
        extension = Path(module.__file__).resolve(strict=True)
        inspect(extension, dependencies, search)
        if search:
            require(
                (extension.parent / "../psycopg_binary.libs").resolve() == Path(roles["wheel_libpq"]["path"]).parent,
                "search_path",
            )
    check_provider_set(expected["providers"], installed_providers(Path(roles["system_crypto"]["path"]).parent))
    installed = []
    for provider in expected["providers"]:
        path = Path(provider["path"])
        elf, digest = inspect(path, {provider["family"] + "_crypto"})
        require(digest == provider["sha256"] and elf["soname"] in (None, path.name), "provider_identity")
        installed.append(Provider(path=str(path), sha256=digest, family=provider["family"]))
    revision = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Version}", "libssl3t64"],
        timeout=4,
        stderr=subprocess.DEVNULL,
    ).decode()
    require(revision == families["system"]["revision"], "system_revision")
    wheel_revision = importlib.metadata.version("psycopg-binary")
    require(
        wheel_revision == psycopg.__version__ == families["wheel"]["revision"],
        "wheel_revision",
    )
    require(ssl.OPENSSL_VERSION == families["system"]["version"], "python_ssl_version")
    build_version, runtime_version = psycopg.pq.__build_version__, psycopg.pq.version()
    require(
        psycopg.pq.__impl__ == "binary"
        and build_version == expected["libpq"]["build"]
        and runtime_version == expected["libpq"]["runtime"],
        "libpq_version",
    )
    providers = {}
    crypto_versions = {}
    for family in FAMILIES:
        lib = ctypes.CDLL(roles[family + "_crypto"]["path"], mode=os.RTLD_NOLOAD | os.RTLD_NOW)
        version = lib.OpenSSL_version
        version.argtypes = [ctypes.c_int]
        version.restype = ctypes.c_char_p
        crypto_versions[family] = version(0).decode("ascii")
        require(crypto_versions[family] == families[family]["version"], "crypto_version")
        providers[family] = check_active_providers(lib, expected["active_providers"][family])
    return {
        "paths": paths,
        "sha256": hashes,
        "versions": {
            "system_revision": revision,
            "wheel_revision": wheel_revision,
            "python_ssl": ssl.OPENSSL_VERSION,
            "system_crypto": crypto_versions["system"],
            "wheel_crypto": crypto_versions["wheel"],
            "libpq_build": build_version,
            "libpq_runtime": runtime_version,
        },
        "providers": installed,
        "active_providers": providers,
    }


def check_digest() -> None:
    import hashlib
    from app.domains.identity.passwords import hash_password, verify_password

    require(
        hashlib.sha256(b"abc").hexdigest() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        "sha256",
    )
    password = "probe-password"
    encoded = "pbkdf2_sha256$120000$fixture-salt$f8232304a27c0160513490d8ee9b8eb7cb4bfb33ea27cf365ed0d6dd17c63246"
    require(
        verify_password(password, encoded)
        and not verify_password("different", encoded)
        and verify_password(password, hash_password(password)),
        "password_hash",
    )


@contextmanager
def https_get() -> Iterator[None]:
    import http.client
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.load_verify_locations(cafile=str(FIXTURE_DIR / "ca.pem"))
    conn = http.client.HTTPSConnection(
        HTTPS_HOST,
        HTTPS_PORT,
        context=context,
        timeout=5,
    )
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        require(response.status == 200 and response.read(3) == b"ok", "https_response")
        # A second response over the original TLS socket confirms it remained
        # connected throughout the PostgreSQL and native-object observations.
        sock = conn.sock
        require(isinstance(sock, ssl.SSLSocket) and sock.version() is not None, "https_socket")
        yield
        conn.request("GET", "/health")
        response = conn.getresponse()
        require(conn.sock is sock and response.status == 200 and response.read(3) == b"ok", "https_socket")
    finally:
        conn.close()


@contextmanager
def database() -> Iterator[None]:
    from app.core.database import engine

    require(
        engine.url.drivername == "postgresql+psycopg"
        and engine.url.query.get("sslmode") == "verify-full"
        and bool(engine.url.query.get("sslrootcert")),
        "database_config",
    )
    try:
        with engine.connect() as connection:
            require(
                connection.exec_driver_sql("SELECT 1").scalar_one() == 1,
                "database_query",
            )
            require(
                connection.exec_driver_sql(
                    "SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()"
                ).scalar_one()
                is True,
                "database_tls",
            )
            yield
    finally:
        engine.dispose()


def matches_rejection(message: str, reason: str) -> bool:
    # libpq reports this OpenSSL verification error for the fixture's unrelated CA.
    if reason == "unknown_issuer":
        return "SSL error: certificate verify failed" in message
    return (
        reason == "hostname_mismatch"
        and re.search(
            r'server certificate for "[^"\n]+" .*does not match host name "[^"\n]+"',
            message,
        )
        is not None
    )


def db_rejection(reason: str) -> None:
    from sqlalchemy.exc import OperationalError
    import psycopg

    try:
        with database():
            pass
    except OperationalError as error:
        require(
            isinstance(error.orig, psycopg.OperationalError) and matches_rejection(str(error.orig), reason),
            "database_rejection",
        )
        return
    raise ProbeFailure("accepted_invalid_peer")


def serve(port: int, cert: str, key: str) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import ssl

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            body = b"ok" if self.path == "/health" else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request: object, client_address: object) -> None:
            pass

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    with Server(("0.0.0.0", port), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


def capture(expected: Manifest) -> Evidence:
    with https_get(), database():
        check_digest()
        return native_checks(expected)


class InvalidInventory(ProbeFailure):
    pass


def read_manifest(image_id: str) -> Manifest:
    try:
        with (FIXTURE_DIR / "expected.json").open("rb") as stream:
            raw = stream.read(32769)
        require(len(raw) <= 32768, "manifest")
        return validate_manifest(json.loads(raw), image_id)
    except ProbeFailure as error:
        raise InvalidInventory(error.args[0]) from None
    except TimeoutError:
        raise
    except (OSError, ValueError, RecursionError):
        raise InvalidInventory("manifest") from None


def enable_deadline() -> None:
    import signal

    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise InvalidInventory("platform")

    def timeout(signum: int, frame: object) -> None:
        raise TimeoutError()

    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(40)


class InvalidArguments(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise InvalidArguments()


def main() -> int:
    result = {}
    try:
        parser = Parser()
        commands = parser.add_subparsers(dest="command", required=True)
        check = commands.add_parser("check")
        check.add_argument("--order", choices=("ssl-first", "psycopg-first"), required=True)
        reject = commands.add_parser("db-rejection")
        reject.add_argument("--reason", choices=("unknown_issuer", "hostname_mismatch"), required=True)
        commands.add_parser("serve-https")
        args = parser.parse_args()
        if args.command == "serve-https":
            serve(HTTPS_PORT, str(FIXTURE_DIR / "server.pem"), str(FIXTURE_DIR / "server.key"))
            return 0
        enable_deadline()
        if args.command == "check":
            result["order"] = args.order
            expected = read_manifest(os.environ.get("PROBE_IMAGE_ID", ""))
            imports(args.order)
            result.update(capture(expected), check="native_tls")
        else:
            db_rejection(args.reason)
            result["check"] = args.reason
        result["status"] = "pass"
        code = 0
    except InvalidArguments:
        result.update(status="error", check="arguments")
        code = 2
    except TimeoutError:
        result.update(status="error", check="timeout")
        code = 124
    except InvalidInventory as error:
        result.update(status="error", check=error.args[0])
        code = 2
    except ProbeFailure as error:
        result.update(status="fail", check=error.args[0])
        code = 1
    except Exception:
        result.update(status="fail", check="probe_error")
        code = 1
    if code and result["check"] not in PROBE_FAILURES:
        result["check"] = "probe_error"
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
