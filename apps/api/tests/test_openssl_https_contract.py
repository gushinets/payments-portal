"""Exercise verification-cause handling at the HTTPX transport boundary."""

import asyncio
from pathlib import Path
import runpy
import ssl
import subprocess
import sys

import httpx
import pytest


SCRIPT = Path(__file__).resolve().parents[3] / "security/trivy/verify-api-tls.py"


def test_optimized_python_cannot_skip_tls_assertions() -> None:
    result = subprocess.run([sys.executable, "-O", str(SCRIPT)], capture_output=True, timeout=20)
    assert result.returncode == 2
    assert b"optimized" in result.stderr


@pytest.mark.parametrize("code,accepted", [(20, True), (62, False), (None, False)])
def test_wrong_ca_requires_issuer_error(code: int | None, accepted: bool) -> None:
    require_rejection = runpy.run_path(str(SCRIPT))["require_http_rejection"]

    def reject(request: httpx.Request) -> httpx.Response:
        if code is None:
            raise httpx.ConnectError("unreachable")
        error = ssl.SSLCertVerificationError("fixture error")
        error.verify_code = code
        raise httpx.ConnectError("handshake failed") from error

    async def exercise() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as pool:
            await require_rejection(pool, "https://fixture.test/health", {20, 21})

    if accepted:
        asyncio.run(exercise())
    else:
        with pytest.raises(AssertionError):
            asyncio.run(exercise())
