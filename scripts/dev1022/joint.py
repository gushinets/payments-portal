"""Run DEV-1022 locally. All credentials exist only in process/container state."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

HERE = Path(__file__).resolve().parent
PROJECT = "dev1022-87383"
FIXTURE = (
    HERE.parents[1]
    / "docs/contracts/kernel-capability-manifest/v1/fixtures/valid-manifest.json"
)
CATALOG = "http://127.0.0.1:8000/api/catalog/products"
FIT = "http://127.0.0.1:31023"
HTTP = build_opener(ProxyHandler({}))


def settings(registered: bool, keys: dict[str, str]) -> dict[str, str]:
    products = json.loads(FIXTURE.read_text(encoding="utf-8"))["products"]
    common = {
        "tenant_id": "anytoolai",
        "region": "ru",
        "consumer_policy_revision": 1,
        "permissions": ["backend-session:exchange", "backend-session:introspect"],
    }
    registry = [
        {
            **common,
            "consumer_id": "platform-kernel",
            "technical_source_id": "platform-kernel",
            "allowed_products": [item["product_id"] for item in products],
            "backend_base_url": "http://127.0.0.1:8091",
            "callback_url": "http://127.0.0.1:8091/portal-session/callback",
            "backend_to_portal_current_secret": keys["CONTROL"],
            "portal_to_backend_current_secret": keys["KERNEL"],
        }
    ]
    if registered:
        registry.append(
            {
                **common,
                "consumer_id": "fitcheck",
                "technical_source_id": "fitcheck",
                "allowed_products": [],
                "backend_base_url": FIT,
                "callback_url": FIT + "/auth/portal/callback",
                "backend_to_portal_current_secret": keys["LOGIN"],
                "portal_to_backend_current_secret": keys["REVERSE"],
            }
        )
    public = [{k: row[k] for k in ("consumer_id", "callback_url")} for row in registry]
    return {
        **{"JOINT_" + k: v for k, v in keys.items()},
        "JOINT_PRIVATE": json.dumps(registry),
        "JOINT_PUBLIC": json.dumps(public),
    }


def compose(env: dict[str, str], *args: str) -> str:
    result = subprocess.run(
        ["docker", "compose", "-p", PROJECT, "-f", "compose.yaml", *args],
        cwd=HERE,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "COMPOSE_DISABLE_ENV_FILE": "1", **env},
    )
    return result.stdout.strip()


def catalog() -> dict[str, bytes]:
    deadline = time.monotonic() + 90
    while True:
        try:
            with HTTP.open(CATALOG, timeout=5) as response:
                listing = response.read()
            break
        except (URLError, ConnectionError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)
    if json.loads(listing)["completeness"] != "complete":
        raise RuntimeError("Incomplete catalog")
    products = json.loads(listing)["products"]
    enabled = {
        p["product_id"]
        for p in json.loads(FIXTURE.read_text())["products"]
        if p["enabled"]
    }
    if {p["product_id"] for p in products} != enabled or not enabled:
        raise RuntimeError("Simulated Kernel catalog mismatch")
    result = {"list": listing}
    for product in sorted(enabled):
        with HTTP.open(CATALOG + "/" + product, timeout=5) as response:
            result[product] = response.read()
    print("Simulated Kernel list and direct lookups:", sorted(enabled), flush=True)
    return result


def policies(env: dict[str, str]) -> str:
    rows = compose(
        env,
        "exec",
        "-T",
        "portal-db",
        "psql",
        "-U",
        "portal",
        "-Atc",
        "select consumer_id, tenant_id, region, consumer_policy_revision, snapshot_delivery_enabled "
        "from backend_consumer_policies order by consumer_id",
    )
    print("Stored policy state:", rows, flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "down", "validate"])
    args = parser.parse_args()
    keys = {
        k: secrets.token_hex(32)
        for k in (
            "PDB",
            "FDB",
            "AUTH",
            "CIPHER",
            "CONTROL",
            "KERNEL",
            "LOGIN",
            "REVERSE",
        )
    }
    baseline = settings(False, keys)
    stage_a = settings(True, keys)
    if args.action == "validate":
        for env in (baseline, stage_a):
            compose(env, "config", "--quiet")
        return
    marker = HERE.parents[1] / ".harness" / PROJECT
    if args.action == "down":
        if not marker.is_file():
            raise SystemExit("No local startup marker. Refusing cleanup.")
        compose(stage_a, "down", "--volumes")
        marker.unlink()
        return
    for resource in ("container", "network", "volume"):
        command = [
            "docker",
            resource,
            "ls",
            "-q",
            "--filter",
            "label=com.docker.compose.project=" + PROJECT,
        ]
        if resource == "container":
            command.append("--all")
        if subprocess.check_output(command).strip():
            raise SystemExit("Project in use. Inspect before cleanup. No changes made.")
    marker.parent.mkdir(exist_ok=True)
    marker.touch(exist_ok=False)
    compose(
        baseline,
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "180",
        "portal-api",
        "portal-web",
    )
    before = catalog()
    control = "platform-kernel|anytoolai|ru|1|f"
    if policies(baseline) != control:
        raise RuntimeError("Unexpected baseline policy")
    compose(stage_a, "up", "-d", "--wait", "--wait-timeout", "180")
    if catalog() != before:
        raise RuntimeError("Catalog changed during registration")
    if policies(stage_a).splitlines() != ["fitcheck|anytoolai|ru|1|f", control]:
        raise RuntimeError("Unexpected Stage A policy")
    print("Stage A ready. Run browser checks, then joint.py down.")


if __name__ == "__main__":
    main()
