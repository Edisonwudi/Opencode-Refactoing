#!/usr/bin/env python3
"""Check that Java project_full uses unfiltered project-level native tests."""

from __future__ import annotations

import csv
import re
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docker" / "java-refactor-delivery" / "projects.java.docker.yaml"
DATASET_DIR = ROOT / "dataset" / "java" / "delivery_schema"


def _dataset_project_roots() -> set[str]:
    roots: set[str] = set()
    for csv_path in sorted(DATASET_DIR.glob("*.csv")):
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            roots.update(row["project_path"] for row in csv.DictReader(handle))
    return roots


def _assert_unfiltered(stage: str, root: str, script: str) -> None:
    forbidden = {
        "Maven module selection (-pl)": r"(?<![A-Za-z0-9_])-pl(?:\s|=)",
        "Maven test-class filter (-Dtest)": r"(?<![A-Za-z0-9_])-Dtest(?:\s|=)",
        "Gradle test filter (--tests)": r"(?<![A-Za-z0-9_])--tests\b",
        "empty Maven test allowance (-DfailIfNoTests=false)": (
            r"(?<![A-Za-z0-9_])-DfailIfNoTests=false\b"
        ),
        "empty Surefire selection allowance": (
            r"(?<![A-Za-z0-9_])-Dsurefire\.failIfNoSpecifiedTests=false\b"
        ),
        "selected Gradle module task": (
            r"(?<!\S):[^\s:]+:(?:assemble|build|check|classes|compileJava|test)\b"
        ),
    }
    for description, pattern in forbidden.items():
        if re.search(pattern, script):
            raise AssertionError(f"{root} {stage} narrows project_full via {description}")


def main() -> None:
    if not MANIFEST.is_file():
        raise AssertionError(f"missing canonical Java project manifest: {MANIFEST}")

    payload = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    projects = payload.get("projects") if isinstance(payload, dict) else None
    if not isinstance(projects, list) or not projects:
        raise AssertionError("Java project manifest must contain a non-empty projects list")

    configured_roots: set[str] = set()
    for project in projects:
        root = project.get("root")
        if not isinstance(root, str) or not root.startswith("/opt/projects/"):
            raise AssertionError(f"invalid image project root: {root!r}")
        if root in configured_roots:
            raise AssertionError(f"duplicate image project root: {root}")
        configured_roots.add(root)

        if project.get("language") != "java":
            raise AssertionError(f"{root} must declare language: java")
        env = project.get("env")
        if not isinstance(env, dict):
            raise AssertionError(f"{root} must declare an environment mapping")
        if root in {"/opt/projects/h2database", "/opt/projects/guava"}:
            if "JAVA_TOOL_OPTIONS" in env:
                raise AssertionError(
                    f"{root} must omit JAVA_TOOL_OPTIONS instead of setting it empty"
                )
        for stage in ("build", "test"):
            stage_config = project.get(stage)
            script = stage_config.get("script") if isinstance(stage_config, dict) else None
            if not isinstance(script, str) or not script.strip():
                raise AssertionError(f"{root} must declare a non-empty {stage}.script")
            _assert_unfiltered(stage, root, script)

        test_script = project["test"]["script"]
        if re.search(
            r"(?<![A-Za-z0-9_])-D(?:skipTests|maven\.test\.skip)(?:\s|$|=true\b)",
            test_script,
        ):
            raise AssertionError(f"{root} test.script must not skip native tests")
        if not re.search(r"(?:^|[\s;])(?:test|package|verify|check)(?:\s|$)", test_script):
            raise AssertionError(f"{root} test.script must invoke the native test lifecycle")

        if root == "/opt/projects/tika" and not re.search(
            r"(?:^|[\s;])package(?:\s|$)", test_script
        ):
            raise AssertionError(
                "Tika project_full must package preceding reactor artifacts while testing"
            )
        if root == "/opt/projects/h2database" and not (
            "clean test-compile" in test_script
            and "src/test/META-INF/services/javax.annotation.processing.Processor"
            in test_script
            and "target/test-classes/META-INF/services/javax.annotation.processing.Processor"
            in test_script
        ):
            raise AssertionError(
                "H2 project_full must restore its declared annotation processor "
                "service resource before the full Maven test lifecycle"
            )

    missing = _dataset_project_roots() - configured_roots
    if missing:
        raise AssertionError(f"dataset projects missing from Java manifest: {sorted(missing)}")

    print(
        "Java project_full manifest self-check passed: "
        f"{len(configured_roots)} configured projects, no module or test filters"
    )


if __name__ == "__main__":
    main()
