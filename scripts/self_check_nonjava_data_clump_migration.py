#!/usr/bin/env python3
"""Self-check for the narrowed non-Java Data Clumps contract."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.analysis import FunctionSignature
from smell_core.checkpoints import capture_checkpoint_baseline, prepare_checkpoint
from smell_core.checkpoint_contract import checkpoint_gate_result
from smell_core.config import load_refactor_config, resolve_run_config
from smell_core.data_clumps import (
    _resolve_target_candidate,
    evaluate_data_clump_checkpoint_contract,
    signature_contains_group,
)


GROUP = "int:end|int:retry|int:start"
CPP_GROUP = "casesensitive:casesensitivity|std::stringconst&:str"


def _check_candidate_resolution_fail_closed() -> None:
    unrelated = SimpleNamespace(
        declared_name="send",
        owner_qualified_name="Unrelated",
        signature_text="void send(int value)",
        start_line=1,
        end_line=2,
    )
    selected, frozen_absent = _resolve_target_candidate(
        [(unrelated, True)],
        1,
        frozen_target={
            "method": "send",
            "declared_owner": "FrozenOwner",
            "parameter_fingerprints": ["int:value"],
        },
        frozen_group="int:value",
        language="cpp",
    )
    assert selected is None and frozen_absent is True, (
        selected,
        frozen_absent,
    )

    malformed = [
        (
            SimpleNamespace(
                declared_name="send",
                owner_qualified_name="FrozenOwner",
                signature_text=f"void send(int value{suffix})",
                start_line=index,
                end_line=index + 1,
            ),
            False,
        )
        for index, suffix in ((3, ""), (7, ", int other"))
    ]
    selected, frozen_absent = _resolve_target_candidate(
        malformed,
        3,
        frozen_target={
            "method": "send",
            "declared_owner": "FrozenOwner",
            "parameter_fingerprints": ["int:old"],
        },
        frozen_group="int:old",
        language="cpp",
    )
    assert selected is not None and selected[1] is False, selected
    assert frozen_absent is False, frozen_absent

    analysis = {
        "success": True,
        "group": "int:old",
        "occurrences": [],
        "absent_targets": [],
        "target_snapshots": [{"frozen_group_absence_proven": True}],
        "unresolved_targets": [],
    }
    baseline_contract = [{"group": "int:old"}]
    for missing_patch in (None, "", "   "):
        closure = evaluate_data_clump_checkpoint_contract(
            analysis,
            language="cpp",
            baseline_occurrence_contract=baseline_contract,
            changed_patch=missing_patch,
        )
        assert closure["continuity_ok"] is False, closure
        assert closure["checkpoint_contract_error"] == (
            "changed_target_hunks_unavailable"
        ), closure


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


def _run_same_name_owner_shift() -> dict[str, object]:
    before = (
        "class First:\n"
        "    def send(self, start: int, end: int, retry: int):\n"
        "        return start + end + retry\n\n"
        "class Second:\n"
        "    def send(self, start: int, end: int, retry: int):\n"
        "        return start + end + retry\n\n"
        "class Third:\n"
        "    def send(self, start: int, end: int, retry: int):\n"
        "        return start + end + retry\n"
    )
    after = (
        "class Request:\n"
        "    def __init__(self, start: int, end: int, retry: int):\n"
        "        self.start = start\n"
        "        self.end = end\n"
        "        self.retry = retry\n\n\n"
        "class First:\n"
        "    def send(self, request):\n"
        "        return request\n\n"
        "class Second:\n"
        "    def send(self, request):\n"
        "        return request\n\n"
        "class Third:\n"
        "    def send(self, request):\n"
        "        return request\n"
    )
    with tempfile.TemporaryDirectory(prefix="data-clump-owner-shift-") as raw:
        project = Path(raw)
        target = _init(project, before)
        config = resolve_run_config(
            refactor_config=load_refactor_config(None),
            project_overrides=[],
            project_root=str(project),
            cli_language="python",
            smell="data_clumps",
            location=(
                "targets.py:method=send|line=2;"
                "targets.py:method=send|line=6;"
                "targets.py:method=send|line=10"
            ),
            verification_mode="local",
            target_context={"group": GROUP},
        )
        baseline = capture_checkpoint_baseline(config)
        contract = baseline["metrics"]["occurrence_contract"]
        assert [item.get("declared_owner") for item in contract] == [
            "First",
            "Second",
            "Third",
        ], contract
        target.write_text(after, encoding="utf-8")
        return prepare_checkpoint(config, "same-name owner shift")


def _cpp_matcher_source(*, retained_wrapper: bool) -> str:
    methods = []
    for name, value in (("Equals", 1), ("StartsWith", 2), ("EndsWith", 3)):
        overloads = [
            f"  bool {name}(int literal) const {{ return literal == {value}; }}\n",
            f"  bool {name}(double literal) const {{ return literal == {value}.0; }}\n",
        ]
        if retained_wrapper:
            overloads.append(
                f"  bool {name}(std::string const& str, "
                "CaseSensitive casesensitivity) const {\n"
                "    return !str.empty() && casesensitivity.enabled;\n"
                "  }\n"
            )
        methods.extend(overloads)
    return (
        "#include <string>\n"
        "struct CaseSensitive { bool enabled; };\n"
        "struct Matchers {\n"
        + "".join(methods)
        + "};\n"
    )


def _cpp_matcher_baseline() -> str:
    return (
        "#include <string>\n"
        "struct CaseSensitive { bool enabled; };\n"
        "struct Matchers {\n"
        "  bool Equals(std::string const& str, CaseSensitive casesensitivity) const {\n"
        "    return !str.empty() && casesensitivity.enabled;\n"
        "  }\n"
        "  bool StartsWith(std::string const& str, CaseSensitive casesensitivity) const {\n"
        "    return !str.empty() && casesensitivity.enabled;\n"
        "  }\n"
        "  bool EndsWith(std::string const& str, CaseSensitive casesensitivity) const {\n"
        "    return !str.empty() && casesensitivity.enabled;\n"
        "  }\n"
        "};\n"
    )


def _run_cpp_same_owner_overloads(*, retained_wrapper: bool) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="data-clump-cpp-overloads-") as raw:
        project = Path(raw)
        target = project / "targets.cpp"
        baseline_source = _cpp_matcher_baseline()
        target.write_text(baseline_source, encoding="utf-8")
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
        subprocess.run(["git", "add", "targets.cpp"], cwd=project, check=True)
        subprocess.run(["git", "commit", "-qm", "baseline"], cwd=project, check=True)
        locations = []
        for name in ("Equals", "StartsWith", "EndsWith"):
            line = next(
                index
                for index, text in enumerate(baseline_source.splitlines(), start=1)
                if f"bool {name}(" in text
            )
            locations.append(f"targets.cpp:method={name}|line={line}")
        config = resolve_run_config(
            refactor_config=load_refactor_config(None),
            project_overrides=[],
            project_root=str(project),
            cli_language="cpp",
            smell="data_clumps",
            location=";".join(locations),
            verification_mode="local",
            target_context={"group": CPP_GROUP},
        )
        baseline = capture_checkpoint_baseline(config)
        assert baseline["metrics"]["objectives"]["occurrence_count"] == 3, baseline
        target.write_text(
            _cpp_matcher_source(retained_wrapper=retained_wrapper),
            encoding="utf-8",
        )
        return prepare_checkpoint(config, "same-owner overloads")


def _run_cpp_functions_replaced_by_functor(
    *,
    new_syntax_damage: bool = False,
) -> dict[str, object]:
    baseline = (
        "bool first(double lhs, double rhs, double margin) {\n"
        "  return lhs + margin >= rhs && rhs + margin >= lhs;\n"
        "}\n"
        "bool second(double lhs, double rhs, double margin) {\n"
        "  return lhs + margin >= rhs && rhs + margin >= lhs;\n"
        "}\n"
        "bool third(double lhs, double rhs, double margin) {\n"
        "  return lhs + margin >= rhs && rhs + margin >= lhs;\n"
        "}\n"
    )
    migrated = (
        "struct MarginComparison {\n"
        "  bool operator()(double lhs, double rhs, double margin) const {\n"
        "    return lhs + margin >= rhs && rhs + margin >= lhs;\n"
        "  }\n"
        "};\n"
    )
    with tempfile.TemporaryDirectory(prefix="data-clump-cpp-functor-") as raw:
        project = Path(raw)
        target = project / "targets.cpp"
        target.write_text(baseline, encoding="utf-8")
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
        subprocess.run(["git", "add", "targets.cpp"], cwd=project, check=True)
        subprocess.run(["git", "commit", "-qm", "baseline"], cwd=project, check=True)
        locations = []
        for name in ("first", "second", "third"):
            line = next(
                index
                for index, text in enumerate(baseline.splitlines(), start=1)
                if f"bool {name}(" in text
            )
            locations.append(f"targets.cpp:method={name}|line={line}")
        config = resolve_run_config(
            refactor_config=load_refactor_config(None),
            project_overrides=[],
            project_root=str(project),
            cli_language="cpp",
            smell="data_clumps",
            location=";".join(locations),
            verification_mode="local",
            target_context={"group": "double:lhs|double:margin|double:rhs"},
        )
        preexisting_recovery = [{
            "node_type": "ERROR",
            "is_missing": False,
            "node_text_sha256": "unchanged-amalgamated-recovery",
            "source_line_sha256": "unchanged-preprocessor-line",
            "ancestor_types": ["translation_unit"],
        }]
        introduced_recovery = {
            "node_type": "ERROR",
            "is_missing": False,
            "node_text_sha256": "new-candidate-syntax-damage",
            "source_line_sha256": "new-candidate-line",
            "ancestor_types": ["function_definition", "translation_unit"],
        }
        recovered_after_edit = [{
            **preexisting_recovery[0],
            "node_text_sha256": "changed-amalgamated-recovery",
        }]

        def syntax_witnesses(*_args: object, **_kwargs: object) -> list[dict[str, object]]:
            if "MarginComparison" in target.read_text(encoding="utf-8"):
                if new_syntax_damage:
                    return [*recovered_after_edit, introduced_recovery]
                return recovered_after_edit
            return preexisting_recovery

        with patch(
            "smell_core.data_clumps.source_syntax_issue_witnesses",
            side_effect=syntax_witnesses,
        ):
            baseline_checkpoint = capture_checkpoint_baseline(config)
            assert baseline_checkpoint["metrics"]["objectives"]["occurrence_count"] == 3, (
                baseline_checkpoint
            )
            target.write_text(migrated, encoding="utf-8")
            return prepare_checkpoint(config, "functions replaced by functor")


def main() -> int:
    _check_source_fingerprints_share_group_normalization()
    _check_candidate_resolution_fail_closed()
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

    owner_shift = _run_same_name_owner_shift()
    owner_shift_current = owner_shift["current_metrics"]
    assert owner_shift_current["finding_present"] is False, owner_shift_current
    assert checkpoint_gate_result("data_clumps", owner_shift) is None, owner_shift

    retained_wrapper = _run_cpp_same_owner_overloads(retained_wrapper=True)
    retained_current = retained_wrapper["current_metrics"]
    assert retained_current["ok"] is True, retained_current
    assert retained_current["finding_present"] is True, retained_current
    assert checkpoint_gate_result("data_clumps", retained_wrapper) is not None, retained_wrapper

    eliminated_overloads = _run_cpp_same_owner_overloads(retained_wrapper=False)
    eliminated_current = eliminated_overloads["current_metrics"]
    assert eliminated_current["ok"] is True, eliminated_current
    assert eliminated_current["finding_present"] is False, eliminated_current
    assert checkpoint_gate_result("data_clumps", eliminated_overloads) is None, eliminated_overloads

    functor = _run_cpp_functions_replaced_by_functor()
    functor_current = functor["current_metrics"]
    assert functor_current["ok"] is True, functor_current
    assert functor_current["finding_present"] is False, functor_current
    assert functor_current["continuity_occurrence_count"] == 1, functor_current
    assert checkpoint_gate_result("data_clumps", functor) is None, functor

    damaged_functor = _run_cpp_functions_replaced_by_functor(
        new_syntax_damage=True,
    )
    damaged_current = damaged_functor["current_metrics"]
    assert damaged_current["ok"] is False, damaged_current
    assert damaged_functor["delta"]["reason"] == "CURRENT_SOURCE_PARSE_UNRESOLVED", (
        damaged_functor
    )

    print(
        "non-Java Data Clumps self-check passed: "
        "parameter-object migration accepted without successor/project_full; "
        "same-name owner identities survive line shifts; "
        "same-owner overloads are decided by the frozen group; "
        "function-to-functor migrations keep only the new occurrence; "
        "same-file and explicit cross-file exact old-group moves rejected"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
