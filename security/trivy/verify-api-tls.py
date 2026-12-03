"""Controlled TLS checks against the actual outbound pools; run inside the API image.

Usage: PYTHONPATH=apps/api python security/trivy/verify-api-tls.py
No credentials, external network, installed bundle edits or persistent keys are used.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from collections.abc import Callable

import httpx


async def require_http_rejection(pool: httpx.AsyncClient, url: str, codes: set[int]) -> None:
    try:
        await pool.get(url, timeout=5)
    except httpx.ConnectError as error:
        cause: BaseException | None = error
        seen: set[int] = set()
        while cause is not None and id(cause) not in seen:
            if isinstance(cause, ssl.SSLCertVerificationError) and cause.verify_code in codes:
                return
            seen.add(id(cause))
            cause = cause.__cause__ or cause.__context__
        raise AssertionError("Unexpected HTTPS connection failure") from None
    raise AssertionError("Invalid HTTPS peer accepted")


async def check_fixture(make_pools: Callable[[], dict[str, httpx.AsyncClient]], options: argparse.Namespace) -> None:
    for url, ca, rejection in (
        (options.fixture_url, options.ca, set()),
        (options.fixture_url, options.untrusted_ca, {20, 21}),
        (options.wrong_host_url, options.ca, {62}),
    ):
        pools = make_pools()
        try:
            for pool in pools.values():
                context = pool._transport._pool._ssl_context
                assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
                context.load_verify_locations(cafile=ca)
                if rejection:
                    await require_http_rejection(pool, url, rejection)
                else:
                    response = await pool.get(url, timeout=5)
                    assert response.status_code == 200 and response.content == b"ok"
        finally:
            for pool in pools.values():
                await pool.aclose()


def handshake(client_context: ssl.SSLContext, server_context: ssl.SSLContext, hostname: str) -> None:
    client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    server_in, server_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = client_context.wrap_bio(client_in, client_out, server_hostname=hostname)
    server = server_context.wrap_bio(server_in, server_out, server_side=True)
    client_done = server_done = False
    for _ in range(20):
        if not client_done:
            try:
                client.do_handshake()
                client_done = True
            except ssl.SSLWantReadError:
                pass
        server_in.write(client_out.read())
        if not server_done:
            try:
                server.do_handshake()
                server_done = True
            except ssl.SSLWantReadError:
                pass
        client_in.write(server_out.read())
        if client_done and server_done:
            return
    raise AssertionError("TLS handshake did not finish")


def rejected(context: ssl.SSLContext, server: ssl.SSLContext, hostname: str, code: int) -> None:
    try:
        handshake(context, server, hostname)
    except ssl.SSLCertVerificationError as error:
        assert error.verify_code == code, (error.verify_code, error.verify_message)
    else:
        raise AssertionError("Invalid peer certificate was accepted")


async def main(options: argparse.Namespace) -> None:
    # Isolated synthetic configuration, including before the settings singleton import.
    os.environ.update(
        APP_ENV="test",
        INSTANCE_TENANT_ID="anytoolai",
        INSTANCE_REGION="ru",
        APP_PUBLIC_BASE_URL="http://localhost:3000",
        DATABASE_URL="sqlite+pysqlite:///:memory:",
        POSTGRES_DB="anytoolai_test",
        POSTGRES_USER="anytoolai",
        POSTGRES_PASSWORD=secrets.token_urlsafe(32),
        POSTGRES_HOST="localhost",
        POSTGRES_PORT="5432",
        CORS_ALLOW_ORIGINS="http://localhost:3000",
        SKIP_LEGAL_SEED="true",
        BILLING_WORKER_ENABLED="false",
        OTEL_SDK_DISABLED="true",
        SENTRY_DSN="",
        SENTRY_RELEASE="",
        KERNEL_BASE_URL="https://localhost",
        KERNEL_SERVICE_TOKEN="simulated-kernel-token",
        LBX_BASE_URL="https://localhost",
        LBX_SERVER_USERNAME="simulated",
        LBX_SERVER_PASSWORD=secrets.token_urlsafe(32),
        LBX_WIDGET_SIGNING_SECRET="simulated",
        LBX_SELLER_ORGANIZATION_ID="21",
    )
    import certifi
    from app.core.settings import Settings
    from app.domains.catalog.contracts import SourceProvenance
    from app.integrations.kernel.client import PlatformKernelClient
    from app.integrations.lbx.client import LbxServerClient

    configuration = Settings(_env_file=None)

    def make_pools() -> dict[str, httpx.AsyncClient]:
        kernel = PlatformKernelClient(configuration, provenance=SourceProvenance.SIMULATED)
        lbx = LbxServerClient(configuration)
        return {
            "kernel": kernel._http,
            "lbx-source": lbx._http,
            "lbx-account": lbx._account_http,
        }

    pools = make_pools()
    bundle = Path(certifi.where())
    expected = ssl.create_default_context(cafile=str(bundle)).get_ca_certs(binary_form=True)
    try:
        with tempfile.TemporaryDirectory(prefix="portal-tls-") as directory:
            certificate, key = (
                Path(directory) / "peer.pem",
                Path(directory) / "peer.key",
            )
            command = [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                str(key),
                "-out",
                str(certificate),
            ]
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                returncode = await process.wait()
            except asyncio.CancelledError:
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
            if returncode != 0:
                raise subprocess.CalledProcessError(returncode, command)
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.minimum_version = ssl.TLSVersion.TLSv1_2
            server.load_cert_chain(certificate, key)
            for name, pool in pools.items():
                # Intentionally inspect the pinned HTTPX/httpcore pool: this is the
                # context actually used on connections, not an independently built client.
                context = pool._transport._pool._ssl_context
                assert context.verify_mode == ssl.CERT_REQUIRED
                assert context.check_hostname
                assert set(context.get_ca_certs(binary_form=True)) == set(expected)
                rejected(context, server, "localhost", 18)  # self-signed / untrusted
                # Add only to this disposable in-memory context; never edit certifi.
                context.load_verify_locations(cafile=str(certificate))
                handshake(context, server, "localhost")
                rejected(context, server, "wrong-host.test", 62)  # hostname mismatch
                if not options.fixture_url:
                    print(
                        f"{name}: certifi bundle matched; untrusted rejected; trusted accepted; hostname mismatch rejected"
                    )
    finally:
        for pool in pools.values():
            await pool.aclose()
    if not options.fixture_url:
        print(
            json.dumps(
                {
                    "certifi": certifi.__version__,
                    "bundle": str(bundle),
                    "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
                    "emsign_g3_present": "emSign ECC Root CA - G3" in bundle.read_text(),
                }
            )
        )
    if options.require_patched:
        assert tuple(map(int, certifi.__version__.split("."))) >= (2026, 10, 19)
        assert "emSign ECC Root CA - G3" not in bundle.read_text()
    if options.fixture_url:
        await check_fixture(make_pools, options)
        print(json.dumps({"status": "passed", "pools": list(pools)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    if not __debug__:
        parser.exit(2, "TLS verification requires non-optimized Python\n")
    parser.add_argument("--require-patched", action="store_true")
    parser.add_argument("--fixture-url")
    parser.add_argument("--wrong-host-url")
    parser.add_argument("--ca", type=Path)
    parser.add_argument("--untrusted-ca", type=Path)
    args = parser.parse_args()
    inputs = (args.fixture_url, args.wrong_host_url, args.ca, args.untrusted_ca)
    if any(inputs) and not all(inputs):
        parser.error("fixture mode requires both URLs and both CA paths")
    if args.fixture_url and (args.fixture_url, args.wrong_host_url) != (
        "https://https.any972.test:8443/health",
        "https://wrong-https.any972.test:8443/health",
    ):
        parser.error("fixture URLs must identify the two local fixture aliases")
    try:
        asyncio.run(main(args))
    except Exception:
        if not args.fixture_url:
            raise
        print(json.dumps({"status": "failed", "reason": "https_verification_failed"}))
        sys.exit(1)
