from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_final_image_openssl_fixture() -> None:
    image = os.environ.get("ANY972_TEST_IMAGE")
    expected = os.environ.get("ANY972_EXPECTED_JSON")
    if not image and not expected:
        pytest.skip("Set ANY972_TEST_IMAGE and ANY972_EXPECTED_JSON for the disposable Docker fixture")
    assert image and expected, "Both image fixture inputs are required"
    result = subprocess.run(
        [
            shutil.which("sh") or "sh",
            str(ROOT / "security/trivy/verify-api-postgres.sh"),
            image,
            "--openssl-contract",
            str(Path(expected).resolve()),
        ],
        capture_output=True,
        timeout=680,
        check=False,
    )
    assert len(result.stdout) <= 32768 and not result.stderr
    report = json.loads(result.stdout)
    assert result.returncode == 0, (report.get("failure_stage"), report.get("reason"))
    assert report["schema_version"] == 2
    assert report["status"] == "pass" and report["cleanup"] == "passed"
    assert report["uid"] > 0
    assert report["checks"]["migration_cycle"] == "passed"
    assert report["checks"]["https_pools"] == "passed"
    assert report["checks"]["unknown_issuer"] == report["checks"]["hostname_mismatch"] == "passed"
    assert [probe["order"] for probe in report["probes"]] == ["ssl-first", "psycopg-first"]
    manifest = json.loads(Path(expected).read_bytes())
    for probe in report["probes"]:
        assert probe["active_providers"] == manifest["active_providers"]
        assert probe["providers"] == manifest["providers"]
