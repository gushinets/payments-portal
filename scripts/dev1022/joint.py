"""Run DEV-1022 locally. All credentials exist only in process/container state."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import re
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

HERE = Path(__file__).resolve().parent
MARKER = "dev1022-87383"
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


@dataclass(frozen=True)
class Run:
    context: str
    engine_id: str
    project: str
    owner: str

    def record(self) -> str:
        return json.dumps(asdict(self))


def engine() -> tuple[str, str]:
    if os.environ.get("DOCKER_HOST"):
        raise SystemExit("Use a local Docker context without DOCKER_HOST.")
    context = subprocess.check_output(["docker", "context", "show"], text=True).strip()
    endpoint = subprocess.check_output(
        [
            "docker",
            "context",
            "inspect",
            context,
            "--format",
            "{{.Endpoints.docker.Host}}",
        ],
        text=True,
    ).strip()
    if not endpoint.startswith(("unix://", "npipe://")):
        raise SystemExit("Only local Docker engines are supported.")
    identity = subprocess.check_output(
        ["docker", "--context", context, "info", "--format", "{{.ID}}"], text=True
    ).strip()
    if not identity or not context:
        raise SystemExit("Docker identity unavailable.")
    return context, identity


def start_run(marker: Path, identity: tuple[str, str]) -> Run:
    run = Run(*identity, "dev1022-" + secrets.token_hex(12), secrets.token_hex(16))
    marker.parent.mkdir(exist_ok=True)
    with marker.open("x", encoding="utf-8") as file:
        file.write(run.record())
    return run


def load_run(marker: Path) -> Run:
    try:
        run = Run(**json.loads(marker.read_text(encoding="utf-8")))
        if not re.fullmatch(r"dev1022-[0-9a-f]{24}", run.project) or not re.fullmatch(
            r"[0-9a-f]{32}", run.owner
        ):
            raise ValueError
    except (OSError, ValueError, TypeError):
        raise SystemExit("Missing or invalid run marker. Refusing cleanup.") from None
    if engine() != (run.context, run.engine_id):
        raise SystemExit("Docker context or engine changed. Refusing operation.")
    return run


def resources(run: Run, kind: str, owned: bool) -> list[str]:
    args = [
        "docker",
        "--context",
        run.context,
        kind,
        "ls",
        "-q",
        "--filter",
        "label=com.docker.compose.project=" + run.project,
    ]
    if kind == "container":
        args += ["--all", "--no-trunc"]
    if kind == "network":
        args += ["--no-trunc"]
    if owned:
        args += ["--filter", "label=dev1022.run=" + run.owner]
    return subprocess.check_output(args, text=True).split()


def cleanup(marker: Path) -> None:
    run = load_run(marker)
    targets = {}
    for kind in ("container", "network", "volume"):
        found = resources(run, kind, False)
        if set(found) != set(resources(run, kind, True)):
            raise SystemExit("Foreign project resources. Refusing cleanup.")
        targets[kind] = found
    if not any(targets.values()):
        raise SystemExit("No owned resources. Refusing cleanup of stale run.")
    # Only remove the IDs and named volumes we inspected, never the project by name.
    for kind, ids in targets.items():
        if ids:
            if load_run(marker) != run:
                raise SystemExit("Run changed during cleanup.")
            # Docker addresses volumes by reusable name rather than immutable ID.
            if kind == "volume" and set(resources(run, kind, True)) != set(ids):
                raise SystemExit("Volume ownership changed. Refusing cleanup.")
            flags = ["--force"] if kind == "container" else []
            subprocess.run(
                ["docker", "--context", run.context, kind, "rm", *flags, *ids],
                check=True,
            )
    marker.unlink()


def compose(run: Run, env: dict[str, str], *args: str) -> str:
    result = subprocess.run(
        [
            "docker",
            "--context",
            run.context,
            "compose",
            "-p",
            run.project,
            "-f",
            "compose.yaml",
            *args,
        ],
        cwd=HERE,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        env={
            **os.environ,
            "COMPOSE_DISABLE_ENV_FILE": "1",
            "JOINT_RUN": run.owner,
            **env,
        },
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


def policies(run: Run, env: dict[str, str]) -> str:
    rows = compose(
        run,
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
    parser.add_argument("action", choices=["up", "down", "validate", "probe"])
    args = parser.parse_args()
    marker = HERE.parents[1] / ".harness" / MARKER
    if args.action == "down":
        cleanup(marker)
        return
    if args.action == "probe":
        run = load_run(marker)
        ids = subprocess.check_output(
            [
                "docker",
                "--context",
                run.context,
                "ps",
                "-q",
                "--no-trunc",
                "--filter",
                "label=com.docker.compose.project=" + run.project,
                "--filter",
                "label=dev1022.run=" + run.owner,
                "--filter",
                "label=com.docker.compose.service=portal-api",
            ],
            text=True,
        ).split()
        if len(ids) != 1:
            raise SystemExit("No unique owned Portal API.")
        subprocess.run(
            ["docker", "--context", run.context, "exec", "-i", ids[0], "python", "-"],
            input=(HERE / "probe.py").read_bytes(),
            check=True,
        )
        return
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
            compose(
                Run(*engine(), "dev1022-validation", "validation"),
                env,
                "config",
                "--quiet",
            )
        return
    run = start_run(marker, engine())
    if any(resources(run, kind, False) for kind in ("container", "network", "volume")):
        marker.unlink()
        raise SystemExit("Project in use. No changes made.")
    compose(
        run,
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
    if policies(run, baseline) != control:
        raise RuntimeError("Unexpected baseline policy")
    if load_run(marker) != run:
        raise SystemExit("Run changed before registration.")
    compose(run, stage_a, "up", "-d", "--wait", "--wait-timeout", "180")
    if catalog() != before:
        raise RuntimeError("Catalog changed during registration")
    if policies(run, stage_a).splitlines() != ["fitcheck|anytoolai|ru|1|f", control]:
        raise RuntimeError("Unexpected Stage A policy")
    print("Stage A ready. Run browser checks, then joint.py down.")


if __name__ == "__main__":
    main()
