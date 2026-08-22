#!/usr/bin/env python3
"""Run every Java project_full build/test command in a fresh container copy."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml


def summarize_xml(project_root: Path) -> dict[str, object]:
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    bad_xml: list[str] = []
    reports = list(project_root.rglob("TEST-*.xml"))
    for report in reports:
        try:
            root = ET.parse(report).getroot()
        except (OSError, ET.ParseError):
            bad_xml.append(str(report.relative_to(project_root)))
            continue
        for key in totals:
            value = root.attrib.get(key)
            if value is not None:
                totals[key] += int(value)
    return {"xml_files": len(reports), **totals, "bad_xml": bad_xml}


def write_container_summary(args: argparse.Namespace) -> int:
    evidence = summarize_xml(Path(args.project_root))
    payload = {
        "status": {"build": args.build_exit, "test": args.test_exit},
        "evidence": evidence,
    }
    Path(args.output).write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return 0


def shell_payload(project: dict[str, object]) -> str:
    source_root = str(project["root"])
    build = str(project["build"]["script"])
    test = str(project["test"]["script"])
    exports = ["export project_root=/tmp/project"]
    for key, value in project.get("env", {}).items():
        exports.append(f"export {key}={shlex.quote(str(value))}")
    return "\n".join(
        [
            "set -u",
            "cp -a " + shlex.quote(source_root) + " /tmp/project",
            "chown -R smell:smell /tmp/project",
            *exports,
            "cd /tmp/project",
            "build_exit=0",
            "runuser -u smell --preserve-environment -- /bin/bash -c "
            + shlex.quote(build)
            + " || build_exit=$?",
            "test_exit=125",
            "if [ \"$build_exit\" -eq 0 ]; then",
            "  test_exit=0",
            "  runuser -u smell --preserve-environment -- /bin/bash -c "
            + shlex.quote(test)
            + " || test_exit=$?",
            "fi",
            "python3 /matrix-runner.py container-summary"
            " --project-root /tmp/project --output /evidence/result.json"
            " --build-exit \"$build_exit\" --test-exit \"$test_exit\"",
            "exit 0",
        ]
    )


def native_test_count(project_name: str, log_text: str, xml_tests: int) -> int:
    if project_name == "guava":
        matches = re.findall(
            r"Tests run: (\d+), Failures: \d+, Errors: \d+, Skipped: \d+",
            log_text,
        )
        if matches:
            return max(map(int, matches))
    if project_name == "h2database":
        executed = re.findall(
            r"^\d\d:\d\d:\d\d\s+\d\d:\d\d\.\d+\s+org\.h2\.test\.[A-Za-z0-9_.$]+\s*$",
            log_text,
            flags=re.MULTILINE,
        )
        return max(xml_tests, len(executed))
    return xml_tests


def run_matrix(args: argparse.Namespace) -> int:
    manifest = Path(args.manifest).resolve()
    runner = Path(__file__).resolve()
    run_dir = Path(args.run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    projects = yaml.safe_load(manifest.read_text(encoding="utf-8"))["projects"]
    if args.only:
        requested = set(args.only)
        projects = [
            project
            for project in projects
            if Path(str(project["root"])).name in requested
        ]
        found = {Path(str(project["root"])).name for project in projects}
        if found != requested:
            raise SystemExit(f"unknown projects requested: {sorted(requested - found)}")
    image_id = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"],
        text=True,
    ).strip()
    results: list[dict[str, object]] = []

    for index, project in enumerate(projects, start=1):
        name = Path(str(project["root"])).name
        evidence_dir = run_dir / name
        evidence_dir.mkdir()
        log_path = run_dir / f"{name}.log"
        container_name = f"java-project-full-{index:02d}"
        timeout_seconds = int(project.get("shell_timeout", 1800)) * 2 + 300
        command = [
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--hostname",
            f"project-full-{index:02d}",
            "--entrypoint",
            "/bin/bash",
            "-v",
            f"{runner}:/matrix-runner.py:ro",
            "-v",
            f"{evidence_dir}:/evidence",
            args.image,
            "-c",
            shell_payload(project),
        ]
        print(f"START {index:02d}/{len(projects)} {name}", flush=True)
        started = time.monotonic()
        timed_out = False
        with log_path.open("w", encoding="utf-8") as log:
            try:
                completed = subprocess.run(
                    command,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=timeout_seconds,
                    check=False,
                    text=True,
                )
                docker_exit = completed.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                docker_exit = 124
                subprocess.run(
                    ["docker", "rm", "-f", container_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        seconds = round(time.monotonic() - started, 1)
        result_path = evidence_dir / "result.json"
        if result_path.is_file():
            container_result = json.loads(result_path.read_text(encoding="utf-8"))
            status = container_result["status"]
            evidence = container_result["evidence"]
        else:
            status = {"build": None, "test": None}
            evidence = {
                "xml_files": 0,
                "tests": 0,
                "failures": 0,
                "errors": 0,
                "skipped": 0,
                "bad_xml": ["container summary missing"],
            }
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        evidence["tests"] = native_test_count(name, log_text, int(evidence["tests"]))
        passed = (
            docker_exit == 0
            and not timed_out
            and status["build"] == 0
            and status["test"] == 0
            and int(evidence["tests"]) > 0
            and int(evidence["failures"]) == 0
            and int(evidence["errors"]) == 0
            and not evidence["bad_xml"]
        )
        result = {
            "index": index,
            "project": name,
            "passed": passed,
            "docker_exit": docker_exit,
            "timeout": timed_out,
            "seconds": seconds,
            "status": status,
            "evidence": evidence,
            "log": str(log_path),
        }
        results.append(result)
        (run_dir / "report.json").write_text(
            json.dumps(
                {
                    "image": args.image,
                    "image_id": image_id,
                    "manifest": str(manifest),
                    "run_dir": str(run_dir),
                    "projects": results,
                    "passed": sum(item["passed"] for item in results),
                    "total": len(projects),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(
            f"DONE {index:02d}/{len(projects)} {name} pass={passed} "
            f"build={status['build']} test={status['test']} "
            f"tests={evidence['tests']} seconds={seconds}",
            flush=True,
        )
    return 0 if all(item["passed"] for item in results) else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    summary = subparsers.add_parser("container-summary")
    summary.add_argument("--project-root", required=True)
    summary.add_argument("--output", required=True)
    summary.add_argument("--build-exit", required=True, type=int)
    summary.add_argument("--test-exit", required=True, type=int)
    parser.add_argument("--image")
    parser.add_argument("--manifest")
    parser.add_argument("--run-dir")
    parser.add_argument("--only", action="append", default=[])
    args = parser.parse_args()
    if args.command is None and not (args.image and args.manifest and args.run_dir):
        parser.error("--image, --manifest and --run-dir are required")
    return args


def main() -> int:
    args = parse_args()
    if args.command == "container-summary":
        return write_container_summary(args)
    return run_matrix(args)


if __name__ == "__main__":
    sys.exit(main())
