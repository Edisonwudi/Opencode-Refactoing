#!/usr/bin/env python3
"""Offline acceptance for the AutoRefactor prepared Linux image. Requires Python 3.8+, Git and Docker."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
IMAGE = "autorefactor-java:acceptance-v1"
IMAGE_ID = "sha256:5a7179c8809395511ad31cb1bde79014898dddf184fef80578465b76367fc07f"
IMAGE_CONFIG_ID = "sha256:cb215655a6c3b8d7f14cf0f842e1292b13ac1f12b7d6a08b83ee831da1e7f3cf"
ARCHIVE = "autorefactor-java-acceptance-v1.tar"


def output(*command):
    return subprocess.check_output(command, text=True).strip()


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_source(target, report):
    bundle = ROOT / "source.bundle"
    manifest_path = ROOT / "release.json"
    packaged = manifest_path.is_file() or bundle.is_file()
    if packaged:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest["image_id"] != IMAGE_ID:
            raise ValueError("Release manifest has a different image ID")
        for name in ("source.bundle", ARCHIVE, "accept.py"):
            print(f"Verifying {name}", flush=True)
            if sha256(ROOT / name) != manifest["sha256"][name]:
                raise ValueError(f"SHA-256 mismatch: {name}")
        source = bundle
        revision = manifest["source_commit"]
        report["verified_sha256"] = manifest["sha256"]
    else:
        source = ROOT
        revision = output("git", "-C", ROOT, "rev-parse", "HEAD")
    # Test the committed tree, with Linux line endings even on a Windows checkout.
    subprocess.run(["git", "-c", "core.autocrlf=false", "clone", "-q", "--no-checkout",
                    "--no-local", str(source), str(target)], check=True)
    subprocess.run(["git", "-C", target, "-c", "core.autocrlf=false", "checkout", "-q",
                    "--detach", revision], check=True)
    report["source_commit"] = output("git", "-C", target, "rev-parse", "HEAD")
    if packaged and output("git", "-C", target, "rev-list", "--all", "--count") != "1":
        raise ValueError("Release source must contain exactly one snapshot commit")
    if report["source_commit"] != revision:
        raise ValueError("Source commit mismatch")


def prepare_image(archive):
    subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], check=True)
    # Docker engines expose either the OCI manifest ID or the image configuration ID.
    def installed_id(reference):
        probe = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", reference],
                               capture_output=True, text=True)
        return probe.stdout.strip() if probe.returncode == 0 else ""

    allowed = {IMAGE_ID, IMAGE_CONFIG_ID}
    for reference in (IMAGE_ID, IMAGE_CONFIG_ID, IMAGE):
        value = installed_id(reference)
        if value in allowed:
            return value
    if not archive.is_file():
        raise FileNotFoundError(f"Supply the release image archive: {archive}")
    if installed_id(IMAGE):
        raise ValueError(f"The local tag {IMAGE} points to another image")
    subprocess.run(["docker", "load", "-i", archive], check=True)
    value = installed_id(IMAGE)
    if value not in allowed:
        raise ValueError("Loaded image does not match the release manifest")
    return value


def run_stage(stage, source, evidence, args, image_id):
    logfile = evidence / (stage + ".log")
    print(f"Running {stage} -> {logfile}", flush=True)
    name = "autorefactor-accept-" + uuid.uuid4().hex
    cmd = ["docker", "run", "--name", name, "--rm", "--pull=never", "--network", "none",
           "--hostname", "acceptance", "--add-host", "acceptance:127.0.0.1",
           "-v", f"{source}:/agent-src:ro", "-v", f"{evidence}:/evidence",
           "-e", "PYTHONPATH=/opt/opencode-refactor/runtime/python", image_id, *args]
    with logfile.open("wb") as log:
        try:
            rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=3600).returncode
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
            raise
    result = {"exit_code": rc, "log": logfile.name, "passed": rc == 0}
    if stage != "self-check":
        detail = evidence / stage / "result.json"
        if detail.is_file():
            result["native"] = json.loads(detail.read_text(encoding="utf-8"))
        result["passed"] = result["passed"] and result.get("native", {}).get("passed", False)
    print(f"{stage}: {'PASS' if result['passed'] else 'FAIL'}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "runs" / "acceptance",
                        help="parent directory for unique per-run reports")
    parser.add_argument("--image-archive", type=Path, default=ROOT / ARCHIVE,
                        help="docker save archive to load if the frozen image is absent")
    options = parser.parse_args()
    started = dt.datetime.now(dt.timezone.utc)
    evidence = options.output.resolve() / (started.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8])
    evidence.mkdir(parents=True)
    report = {"status": "FAIL", "started_utc": started.isoformat(), "image": IMAGE,
              "image_id": IMAGE_ID, "stages": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="autorefactor-accept-") as scratch:
            source = Path(scratch) / "source"
            prepare_source(source, report)
            image_id = prepare_image(options.image_archive.resolve())
            report["docker_image_id"] = image_id
            checks = {"self-check": ["self-check", "--dataset-smoke-dataset",
                                     "/agent-src/dataset/java/delivery_schema/mysterious_name.csv",
                                     "--dataset-smoke-sample-id", "1"]}
            for project in ("stirling", "kerby"):
                checks[project] = ["bash", "-c", 'exec python3 /opt/opencode-refactor/scripts/acceptance_certificates.py "$1"',
                                   "acceptance", project]
            for stage, args in checks.items():
                report["stages"][stage] = run_stage(stage, source, evidence, args, image_id)
            if all(stage["passed"] for stage in report["stages"].values()):
                report["status"] = "PASS"
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        report["error"] = str(error) or type(error).__name__
        print(report["error"], file=sys.stderr)
    finally:
        report["finished_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        path = evidence / "summary.json"
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"{report['status']} | {path}", flush=True)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
