#!/usr/bin/env python3
"""Verification-mode selection priority: explicit CLI > dataset declaration > legacy default.

Guards against a runner default silently shrinking or growing the verification
coverage that each dataset row declares (e.g. flipping Java dead_code's
declared project_full rows to sample_optimized).
"""

from __future__ import annotations

import csv
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_java_sample_matrix as matrix  # noqa: E402
from sample_matrix_routes import dataset_path, projects_manifest  # noqa: E402


def _first_row(path: Path, mode: str | None = None) -> dict[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if mode is None:
        return rows[0]
    return next(row for row in rows if row.get("verification_mode") == mode)


def _selection(args: SimpleNamespace) -> list[dict[str, str]]:
    return matrix.select_samples(args)


def _args(**overrides) -> SimpleNamespace:
    base = {
        "language": "java",
        "repo_root": ROOT,
        "smell": ["dead_code"],
        "sample_ids": None,
        "samples_per_smell": 3,
        "verification_mode": None,
        "seed": "verification-mode-selection-check",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def check_cli_default_is_undeclared() -> None:
    manifest = projects_manifest(ROOT, "java")
    argv = [
        "run_java_sample_matrix.py",
        "--repo-root", str(ROOT),
        "--run-root", "/tmp/unused-run-root",
        "--image", "fixture:image",
        "--projects-manifest", str(manifest),
    ]
    with patch.object(sys, "argv", argv):
        args = matrix.parse_args()
    assert args.verification_mode is None, (
        "CLI default must stay undeclared so dataset modes are preserved; "
        f"got {args.verification_mode!r}"
    )
    print("  ok   CLI --verification-mode default is undeclared (dataset modes preserved)")


def check_dataset_project_full_preserved() -> None:
    # Java dead_code declares project_full on every row; the historical
    # sample_optimized default must not shrink that coverage.
    row = _first_row(dataset_path(ROOT, "java", "dead_code"))
    assert row["verification_mode"] == "project_full", row["verification_mode"]
    selected = _selection(_args(sample_ids=[row["sample_id"]], samples_per_smell=1))
    assert selected[0]["dataset_verification_mode"] == "project_full"
    assert selected[0]["run_verification_mode"] == "project_full"
    print("  ok   declared project_full preserved without an explicit override")


def check_dataset_sample_optimized_preserved() -> None:
    row = _first_row(dataset_path(ROOT, "java", "long_method"), "sample_optimized")
    selected = _selection(
        _args(smell=["long_method"], sample_ids=[row["sample_id"]], samples_per_smell=1)
    )
    assert selected[0]["dataset_verification_mode"] == "sample_optimized"
    assert selected[0]["run_verification_mode"] == "sample_optimized"
    print("  ok   declared sample_optimized preserved without an explicit override")


def check_explicit_override_wins() -> None:
    sample_row = _first_row(dataset_path(ROOT, "java", "long_method"), "sample_optimized")
    full_row = _first_row(dataset_path(ROOT, "java", "dead_code"), "project_full")
    forced_full = _selection(
        _args(smell=["long_method"], sample_ids=[sample_row["sample_id"]],
              samples_per_smell=1, verification_mode="project_full")
    )
    assert forced_full[0]["run_verification_mode"] == "project_full"
    assert forced_full[0]["dataset_verification_mode"] == "sample_optimized"
    forced_sample = _selection(
        _args(sample_ids=[full_row["sample_id"]], samples_per_smell=1,
              verification_mode="sample_optimized")
    )
    assert forced_sample[0]["run_verification_mode"] == "sample_optimized"
    assert forced_sample[0]["dataset_verification_mode"] == "project_full"
    print("  ok   explicit --verification-mode overrides both dataset declarations")


def check_legacy_empty_mode_defaults_to_project_full() -> None:
    # Historical non-Java datasets declare no verification mode; the compat
    # default keeps them on the strict project_full path.
    row = _first_row(dataset_path(ROOT, "python", "long_method"))
    assert (row.get("verification_mode") or "") == "", row
    selected = _selection(
        _args(language="python", smell=["long_method"],
              sample_ids=[row["sample_id"]], samples_per_smell=1)
    )
    assert selected[0]["dataset_verification_mode"] == ""
    assert selected[0]["run_verification_mode"] == "project_full"
    print("  ok   legacy rows without a declared mode run project_full")


def check_batch_selection_uses_declared_modes() -> None:
    # Without sample_ids, the batch path keeps each chosen row's declared mode.
    selected = _selection(_args(smell=["long_method"]))
    assert selected, "long_method batch selection returned no rows"
    assert all(s["run_verification_mode"] == "sample_optimized" for s in selected)
    selected = _selection(_args(smell=["dead_code"]))
    assert selected
    assert all(s["run_verification_mode"] == "project_full" for s in selected)
    print("  ok   batch selection preserves each dataset row's declared mode")



def main() -> int:
    check_cli_default_is_undeclared()
    check_dataset_project_full_preserved()
    check_dataset_sample_optimized_preserved()
    check_explicit_override_wins()
    check_legacy_empty_mode_defaults_to_project_full()
    check_batch_selection_uses_declared_modes()
    print("Verification mode selection checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
