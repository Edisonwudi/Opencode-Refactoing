#!/usr/bin/env python3
"""Self-check for the narrowed non-Java Data Clumps contract."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.analysis import FunctionSignature
from smell_core.checkpoints import capture_checkpoint_baseline, prepare_checkpoint
from smell_core.checkpoint_contract import checkpoint_gate_result
from smell_core.config import load_refactor_config, resolve_run_config
from smell_core.data_clumps import signature_contains_group


GROUP = "int:end|int:retry|int:start"


def _check_source_fingerprints_share_group_normalization() -> None:
    cases = (
        (
            "python",
            [":self", "NormalizedName:name", "Version:version"],
            ":self|normalizedname:name|version:version",
        ),
        (
            "c",
            ["lua_State:L", "void:block", "size_t:osize"],
            "lua_state:l|size_t:osize|void:block",
        ),
        (
            "cpp",
            [
                "std::string const&:alias",
                "std::string const&:tag",
                "SourceLineInfo const&:lineInfo",
            ],
            (
                "sourcelineinfoconst&:lineinfo|"
                "std::stringconst&:alias|std::stringconst&:tag"
            ),
        ),
    )
    for language, fingerprints, group in cases:
        signature = FunctionSignature(
            file_path=Path(f"target.{language}"),
            start_line=1,
            end_line=2,
            name="target",
            signature_text="",
            parameter_fingerprints=fingerprints,
        )
        assert signature_contains_group(signature, group), (
            language,
            fingerprints,
            group,
        )


def _source(names: tuple[str, ...], *, parameter_object: bool) -> str:
    functions = []
    for name in names:
        parameters = (
            "request"
            if parameter_object
            else "start: int, end: int, retry: int"
        )
        functions.append(
            f"def {name}({parameters}):\n"
            + ("    return request\n" if parameter_object else "    return start + end + retry\n")
        )
    return "\n".join(functions)


def _init(project: Path, source: str) -> Path:
    target = project / "targets.py"
    target.write_text(source, encoding="utf-8")
    (project / "other.py").write_text(
        "def helper(value):\n    return value\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    subprocess.run(
        ["git", "config", "user.email", "self-check@example.invalid"],
        cwd=project,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Self Check"],
        cwd=project,
        check=True,
    )
    subprocess.run(["git", "add", "targets.py", "other.py"], cwd=project, check=True)
    subprocess.run(["git", "commit", "-qm", "baseline"], cwd=project, check=True)
    return target


def _config(project: Path):
    return resolve_run_config(
        refactor_config=load_refactor_config(None),
        project_overrides=[],
        project_root=str(project),
        cli_language="python",
        smell="data_clumps",
        location=(
            "targets.py:method=alpha|line=1;"
            "targets.py:method=beta|line=5;"
            "targets.py:method=gamma|line=9"
        ),
        verification_mode="local",
        target_context={"group": GROUP},
    )


def _run(after: str) -> dict[str, object]:
    before = _source(("alpha", "beta", "gamma"), parameter_object=False)
    with tempfile.TemporaryDirectory(prefix="data-clump-elimination-") as raw:
        project = Path(raw)
        target = _init(project, before)
        config = _config(project)
        baseline = capture_checkpoint_baseline(config)
        assert baseline["metrics"]["objectives"]["occurrence_count"] == 3, baseline
        assert "migration_closure" not in baseline["metrics"], baseline
        target.write_text(after, encoding="utf-8")
        return prepare_checkpoint(config, "self-check")


def _run_cross_file_move() -> dict[str, object]:
    before = _source(("alpha", "beta", "gamma"), parameter_object=False)
    with tempfile.TemporaryDirectory(prefix="data-clump-cross-file-") as raw:
        project = Path(raw)
        target = _init(project, before)
        config = _config(project)
        baseline = capture_checkpoint_baseline(config)
        assert "migration_closure" not in baseline["metrics"], baseline
        target.write_text(
            _source(("alpha", "beta", "gamma"), parameter_object=True),
            encoding="utf-8",
        )
        (project / "other.py").write_text(
            _source(
                ("moved_alpha", "moved_beta", "moved_gamma"),
                parameter_object=False,
            ),
            encoding="utf-8",
        )
        return prepare_checkpoint(config, "cross-file move")


def main() -> int:
    _check_source_fingerprints_share_group_normalization()
    migrated = _run(
        _source(("alpha", "beta", "gamma"), parameter_object=True)
    )
    current = migrated["current_metrics"]
    assert current["finding_present"] is False, current
    assert "project_full_required" not in current, current
    assert "inline_copy_analysis_ok" not in current, current
    assert migrated["delta"]["metric_progress"] is True, migrated
    assert checkpoint_gate_result("data_clumps", migrated) is None, migrated

    moved = _run(
        _source(("renamed_alpha", "renamed_beta", "renamed_gamma"), parameter_object=False)
    )
    moved_current = moved["current_metrics"]
    assert moved_current["finding_present"] is True, moved_current
    assert moved_current["continuity_occurrence_count"] >= 3, moved_current
    assert checkpoint_gate_result("data_clumps", moved) is not None, moved

    cross_file = _run_cross_file_move()
    cross_current = cross_file["current_metrics"]
    assert cross_current["finding_present"] is True, cross_current
    assert cross_current["continuity_occurrence_count"] >= 3, cross_current
    assert checkpoint_gate_result("data_clumps", cross_file) is not None, cross_file

    print(
        "non-Java Data Clumps self-check passed: "
        "parameter-object migration accepted without successor/project_full; "
        "same-file and explicit cross-file exact old-group moves rejected"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
