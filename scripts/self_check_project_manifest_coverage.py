#!/usr/bin/env python3
"""Require every dataset project to expose build/test commands in Git."""

from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
JAVA_MANIFEST = (
    ROOT / "docker" / "java-refactor-delivery" / "projects.java.docker.yaml"
)
NONJAVA_MANIFEST = (
    ROOT
    / "runtime"
    / "python"
    / "smell_core"
    / "defaults"
    / "projects.runtime-overrides.yaml"
)


def _csv_roots(directory: Path) -> set[str]:
    roots: set[str] = set()
    for csv_path in sorted(directory.glob("*.csv")):
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            roots.update(row["project_path"] for row in csv.DictReader(handle))
    return roots


def _projects(path: Path) -> list[dict[str, object]]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    projects = payload.get("projects") if isinstance(payload, dict) else None
    if not isinstance(projects, list) or not projects:
        raise AssertionError(f"project manifest is empty: {path}")
    return projects


def _command_script(project: dict[str, object], stage: str) -> str:
    command = project.get(stage)
    if not isinstance(command, dict):
        raise AssertionError(f"{project.get('root')} is missing {stage}")
    script = command.get("script")
    if not isinstance(script, str) or not script.strip():
        raise AssertionError(f"{project.get('root')} is missing {stage}.script")
    if command.get("command") not in (None, ""):
        raise AssertionError(
            f"{project.get('root')} must keep the canonical {stage} command in script"
        )
    return script


def _check_roots(
    *,
    path: Path,
    projects: list[dict[str, object]],
    required: set[str],
    exact: bool,
    reject_weak_tests: bool,
) -> None:
    roots = [str(project.get("root") or "") for project in projects]
    duplicates = sorted(root for root, count in Counter(roots).items() if count > 1)
    if duplicates:
        raise AssertionError(f"duplicate project roots in {path}: {duplicates}")
    configured = set(roots)
    missing = sorted(required - configured)
    extra = sorted(configured - required) if exact else []
    if missing or extra:
        raise AssertionError(
            f"project coverage mismatch in {path}: missing={missing}, extra={extra}"
        )
    for project in projects:
        _command_script(project, "build")
        test_script = _command_script(project, "test")
        if reject_weak_tests and re.search(
            r"(?:^|\s)(?:--version|-V|-h)(?:\s|$)", test_script
        ):
            raise AssertionError(f"{project.get('root')} uses a version/help smoke as test")
        if reject_weak_tests and re.search(
            r"(?:^|\s)(?:test\s+-f|\[\s+-x\s+)", test_script
        ):
            raise AssertionError(f"{project.get('root')} uses a file smoke as test")


def main() -> None:
    java_required = _csv_roots(ROOT / "dataset" / "java" / "delivery_schema")
    java_projects = _projects(JAVA_MANIFEST)
    _check_roots(
        path=JAVA_MANIFEST,
        projects=java_projects,
        required=java_required,
        exact=False,
        reject_weak_tests=False,
    )

    nonjava_required: set[str] = set()
    expected_by_language: dict[str, int] = {}
    for language in ("python", "c", "cpp"):
        roots = _csv_roots(ROOT / "dataset" / "nonjava" / language)
        nonjava_required.update(roots)
        expected_by_language[language] = len(roots)
    runtime_overrides = _projects(NONJAVA_MANIFEST)
    nonjava_projects = [
        project
        for project in runtime_overrides
        if str(project.get("root") or "") in nonjava_required
    ]
    java_overlay_roots = {
        str(project.get("root") or "") for project in runtime_overrides
    } - nonjava_required
    unknown_java_roots = java_overlay_roots - {
        str(project["root"]) for project in java_projects
    }
    if unknown_java_roots:
        raise AssertionError(
            f"runtime overlay has unknown Java roots: {sorted(unknown_java_roots)}"
        )
    _check_roots(
        path=NONJAVA_MANIFEST,
        projects=nonjava_projects,
        required=nonjava_required,
        exact=True,
        reject_weak_tests=True,
    )

    print(
        "Project manifest coverage self-check passed: "
        f"java={len(java_required)}, "
        + ", ".join(
            f"{language}={expected_by_language[language]}"
            for language in ("python", "c", "cpp")
        )
    )


if __name__ == "__main__":
    main()
