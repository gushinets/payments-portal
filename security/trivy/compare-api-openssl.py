"""Compare two local linux/amd64 production API images using one fresh Trivy DB."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import TypedDict

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.repo import IMAGE_DIGEST, TRIVY_IMAGE_REPORT_TYPES, read_trivy_report, trivy_result_layers  # noqa: E402

SIDES = ("baseline", "candidate")


class Build(TypedDict):
    image_id: str
    base_digest: str
    source_commit: str


def run(command: list[str]) -> str:
    # Disable ambient Trivy overrides (filters, skip paths, scanner options).
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TRIVY_")}
    process = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    if process.returncode:
        # Scanner or parser diagnostics could embed matching bytes.
        raise RuntimeError(f"{Path(command[0]).name} failed with status {process.returncode}")
    return process.stdout.strip()


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_config_digest(stage: Path, image: str) -> str:
    # Docker's top-level and platform inspect IDs may name OCI indexes/manifests.
    # Hash the actual config bytes from Docker's single-platform export.
    archive_path = stage / "identity.tar"
    run(["docker", "image", "save", "--platform", "linux/amd64", "--output", str(archive_path), image])
    with tarfile.open(archive_path, "r:") as archive:

        def read_metadata(name: str) -> bytes:
            member = archive.getmember(name)
            if not member.isfile() or member.size > 16 * 1024 * 1024:
                raise ValueError("Invalid Docker export metadata")
            with archive.extractfile(member) as stream:
                return stream.read()

        [entry] = json.loads(read_metadata("manifest.json"))
        name = entry["Config"]
        if not re.fullmatch(r"(blobs/sha256/[0-9a-f]{64}|[0-9a-f]{64}\.json)", name):
            raise ValueError("Unexpected Docker config path")
        data = read_metadata(name)
        digest = hashlib.sha256(data).hexdigest()
        config = json.loads(data)
        if digest != Path(name).stem or (config["os"], config["architecture"]) != ("linux", "amd64"):
            raise ValueError("Invalid exported image config identity or platform")
    archive_path.unlink()
    return f"sha256:{digest}"


def check_report(path: Path, image: str, config_digest: str) -> int:
    report = read_trivy_report(path, expected_types=TRIVY_IMAGE_REPORT_TYPES)
    metadata = report["Metadata"]
    # Docker's containerd image store can report the inspected image index ID
    # where a classic image store reports the underlying config digest.
    if metadata["ImageID"] not in (image, config_digest) or report["ArtifactName"] != image:
        raise ValueError("Unexpected scanned image identity")
    if "ImageConfig" in metadata or any("CreatedBy" in layer for layer in metadata.get("Layers", [])):
        raise ValueError("Incomplete image metadata redaction")
    inventories = set()
    secrets = 0
    for result in report.get("Results", []):
        if any("CreatedBy" in layer for layer in trivy_result_layers(result)):
            raise ValueError("Incomplete result layer redaction")
        for package in result.get("Packages", []):
            if package.get("Name") and package.get("Version"):
                name = package["Name"]
                if result.get("Type") == "python-pkg":
                    name = re.sub(r"[-_.]+", "-", name).lower()
                inventories.add((result["Class"], result.get("Type"), name))
        for finding in result.get("Secrets", []):
            if "Code" in finding or "Match" in finding:
                raise ValueError("Incomplete secret redaction")
            secrets += 1
        for finding in result.get("Misconfigurations", []):
            if "Code" in finding.get("CauseMetadata", {}):
                raise ValueError("Incomplete misconfiguration redaction")
    required = {("os-pkgs", "debian", name) for name in ("libssl3t64", "openssl", "openssl-provider-legacy")}
    required.add(("lang-pkgs", "python-pkg", "psycopg-binary"))
    if not required <= inventories:
        raise ValueError("Missing required OpenSSL or psycopg-binary vulnerability scan inventory")
    return secrets


def compare(work: Path, scanner: Path, builds: dict[str, Build]) -> Path:
    if builds["baseline"]["image_id"] == builds["candidate"]["image_id"]:
        raise ValueError("Expected distinct baseline and candidate IDs")
    platform_ids = {}
    for side, build in builds.items():
        for key in ("image_id", "base_digest"):
            if not re.fullmatch(IMAGE_DIGEST, build[key]):
                raise ValueError(f"Expected immutable sha256 {key}")
        if not re.fullmatch("[0-9a-f]{40}", build["source_commit"]):
            raise ValueError("Expected full source commit SHA")
        image = build["image_id"]
        if run(["docker", "image", "inspect", "--format", "{{.Id}}", image]) != image:
            raise ValueError("Local image identity mismatch")
        platform_id, platform = run(
            [
                "docker",
                "image",
                "inspect",
                "--platform",
                "linux/amd64",
                "--format",
                "{{.Id}} {{.Os}}/{{.Architecture}}",
                image,
            ]
        ).split()
        if not re.fullmatch(IMAGE_DIGEST, platform_id) or platform != "linux/amd64":
            raise ValueError("Local platform image identity mismatch")
        platform_ids[side] = platform_id

    work.mkdir(parents=True, exist_ok=True)
    published = work / uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=work) as temporary:
        stage = Path(temporary)
        config_digests = {side: local_config_digest(stage, builds[side]["image_id"]) for side in SIDES}
        if config_digests["baseline"] == config_digests["candidate"]:
            raise ValueError("Expected distinct baseline and candidate image configs")
        cache = stage / "cache"
        reports = stage / "reports"
        reports.mkdir()
        common = [str(scanner), "image", "--cache-dir", str(cache), "--config", "trivy.yaml"]
        run([*common, "--download-db-only"])
        files = {
            "scanner": scanner,
            "trivy.yaml": ROOT / "trivy.yaml",
            ".trivyignore.yaml": ROOT / ".trivyignore.yaml",
            "db": cache / "db/trivy.db",
            "db_metadata": cache / "db/metadata.json",
        }
        hashes = {name: sha256(path) for name, path in files.items()}
        metadata = json.loads(files["db_metadata"].read_bytes())
        updated, next_update = (datetime.fromisoformat(metadata[k]) for k in ("UpdatedAt", "NextUpdate"))
        if metadata["Version"] != 2 or not updated <= datetime.now(UTC) < next_update:
            raise ValueError("Expired or invalid Trivy vulnerability database")
        version = re.fullmatch(r"Version: (\d+\.\d+\.\d+)", run([str(scanner), "--version"]).splitlines()[0])
        if not version:
            raise ValueError("Unexpected Trivy version output")
        flags = [
            "--skip-db-update",
            "--skip-java-db-update",
            "--offline-scan",
            "--platform",
            "linux/amd64",
            "--image-src",
            "docker",
            "--ignorefile",
            ".trivyignore.yaml",
            "--scanners",
            "vuln,secret",
            "--list-all-pkgs",
            "--format",
            "json",
            "--timeout",
            "15m",
            "--exit-code",
            "0",
        ]
        for side in SIDES:
            run([*common, *flags, "--output", str(reports / f"{side}-image.json"), builds[side]["image_id"]])
            if any(sha256(path) != hashes[name] for name, path in files.items()):
                raise ValueError("Scanner, policy or DB changed during scan")
        if {path.name for path in reports.iterdir()} != {f"{side}-image.json" for side in SIDES}:
            raise ValueError("Incomplete report pair")
        run([sys.executable, "scripts/repo.py", "trivy", "redact", str(reports)])
        images = {}
        for side in SIDES:
            path = reports / f"{side}-image.json"
            build = builds[side]
            secrets = check_report(path, build["image_id"], config_digests[side])
            images[side] = {
                "image_id": build["image_id"],
                "platform": "linux/amd64",
                "platform_inspect_id": platform_ids[side],
                "config_digest": config_digests[side],
                "secrets": secrets,
                "unverified_build_inputs": {
                    "source_commit": build["source_commit"],
                    "base_digest": build["base_digest"],
                },
            }
        for side in SIDES:
            images[side]["report_sha256"] = sha256(reports / f"{side}-image.json")
        provenance = {
            "images": images,
            "trivy_version": version[1],
            "sha256": hashes,
            "scan_flags": flags,
            "db_updated_at": updated.isoformat(),
            "db_next_update": next_update.isoformat(),
            "compared_at": datetime.now(UTC).isoformat(),
        }
        (reports / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
        # Discard the scanner cache before making evidence visible.
        shutil.rmtree(cache)
        reports.rename(published)
    return published


def interrupted(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for side in SIDES:
        parser.add_argument(side, metavar=side.upper(), help="full docker image ID")
        parser.add_argument(
            f"--{side}-base", required=True, help="caller-declared, unverified build input base digest (sha256:...)"
        )
        parser.add_argument(
            f"--{side}-source", required=True, help="caller-declared, unverified build input source commit"
        )
    args = vars(parser.parse_args())
    scanner = shutil.which("trivy")
    if scanner is None:
        parser.exit(1, "Trivy executable unavailable\n")
    builds: dict[str, Build] = {
        side: {"image_id": args[side], "source_commit": args[f"{side}_source"], "base_digest": args[f"{side}_base"]}
        for side in SIDES
    }
    signal.signal(signal.SIGTERM, interrupted)
    try:
        print(compare(ROOT / ".harness/any972", Path(scanner).resolve(), builds))
    except (Exception, KeyboardInterrupt) as exc:
        # Never echo third-party parser exceptions or report content.
        parser.exit(1, f"Comparison failed ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
