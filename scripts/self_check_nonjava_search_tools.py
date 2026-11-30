#!/usr/bin/env python3
"""Check that every non-Java delivery image provides OpenCode's search dependency."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOCKERFILES = (
    ROOT / "docker/python-refactor-delivery/Dockerfile.gumtree-lineage",
    ROOT / "docker/c-refactor-delivery/Dockerfile.project-test-dependencies",
    ROOT / "docker/cpp-refactor-delivery/Dockerfile.project-test-dependencies",
)


def main() -> None:
    failures: list[str] = []
    for dockerfile in DOCKERFILES:
        text = dockerfile.read_text(encoding="utf-8")
        normalized = re.sub(r"\\\s*\n", " ", text)
        if not re.search(r"\bapt-get\s+install\b[^&]*\bripgrep(?:=[^\s]+)?\b", normalized):
            failures.append(f"{dockerfile.relative_to(ROOT)} does not install ripgrep")
        if "rg --version" not in normalized:
            failures.append(f"{dockerfile.relative_to(ROOT)} does not verify rg")

    if failures:
        raise SystemExit("\n".join(failures))

    print(
        "non-Java image search dependency contract: PASS "
        f"images={len(DOCKERFILES)} dependency=ripgrep"
    )


if __name__ == "__main__":
    main()
