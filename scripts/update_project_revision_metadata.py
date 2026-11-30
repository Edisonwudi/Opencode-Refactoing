#!/usr/bin/env python3
"""Refresh project commit/tree metadata after deterministic fixture commits."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), *args], text=True
    ).strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-image-tag", required=True)
    parser.add_argument("projects", nargs="+")
    args = parser.parse_args()

    payload = json.loads(args.manifest.read_text(encoding="utf-8"))
    records = payload["projects"]
    for project_name in args.projects:
        record = records[project_name]
        root = Path(record["repository_path"])
        record["project_commit"] = _git(root, "rev-parse", "HEAD")
        record["tree_hash"] = _git(root, "rev-parse", "HEAD^{tree}")
        record["source_image_tag"] = args.source_image_tag
        if _git(root, "status", "--porcelain"):
            raise SystemExit(f"fixture project is dirty after commit: {root}")

    payload["source_image_tag"] = args.source_image_tag
    args.manifest.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
