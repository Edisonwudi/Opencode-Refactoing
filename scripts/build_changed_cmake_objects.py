#!/usr/bin/env python3
"""Compile changed translation units using an existing CMake/Ninja build graph.

This is diagnostic preflight, not test selection or acceptance. Header-only
changes without a mapped translation unit remain covered by the full build.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess


def changed_objects(project: Path, build: Path) -> list[str]:
    project, build = project.resolve(), build.resolve()
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", "-z", "HEAD"], cwd=project,
    ).decode().split("\0")
    changed += subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=project,
    ).decode().split("\0")
    paths = {(project / name).resolve() for name in changed if name}
    paths = {path for path in paths if not path.is_relative_to(build)}
    entries = json.loads(subprocess.check_output(
        ["ninja", "-C", str(build), "-t", "compdb"], text=True,
    ))
    targets: set[str] = set()
    for entry in entries:
        output = entry["output"]
        if Path(output).suffix not in {".o", ".obj"}:
            continue
        source = (Path(entry["directory"]) / entry["file"]).resolve()
        inputs = {source}
        # CMake and project-generated unity units include the real source files.
        # Read these explicit inputs, without guessing from project/file names.
        if source.is_relative_to(build) and source.is_file():
            for name in re.findall(r'^\s*#\s*include\s*["<]([^">]+)[">]', source.read_text(), re.M):
                inputs.add((source.parent / name).resolve())
        if inputs & paths:
            targets.add(output)
    return sorted(targets)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    args = parser.parse_args()
    targets = changed_objects(args.project_root.resolve(), args.build_dir.resolve())
    if not targets:
        print("No changed translation unit mapped; the configured full build is still required.")
        return 0
    return subprocess.call([
        "cmake", "--build", str(args.build_dir), "--target", *targets,
        "--parallel", os.environ.get("SMELL_BUILD_JOBS", "1"),
    ])


if __name__ == "__main__":
    raise SystemExit(main())
