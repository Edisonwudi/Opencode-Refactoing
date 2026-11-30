#!/usr/bin/env python3
"""Adversarial checks for the non-Java Mysterious Name successor contract."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT_RUNTIME = Path(__file__).resolve().parents[1] / "runtime" / "python"
if str(ROOT_RUNTIME) not in sys.path:
    sys.path.insert(0, str(ROOT_RUNTIME))
from smell_core.checkpoint_contract import checkpoint_gate_result  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "runtime" / "python" / "bridge" / "smell_bridge.py"
CONFIG = ROOT / "runtime" / "python" / "smell_core" / "defaults" / "refactor.yaml"
OBJECTIVE = "target_suspicious_name_present"


def _bridge(
    project: Path,
    command: str,
    language: str,
    smell: str,
    location: str,
    evidence: str,
    selector_extra: dict[str, object] | None = None,
) -> dict[str, object]:
    kind = re.search(r"(?:^|;\s*)kind=([^;]+)", evidence)
    name = re.search(r"(?:^|;\s*)name=([^;]+)", evidence)
    assert smell == "mysterious_name" and kind and name, evidence
    selector = {
        "symbol_kind": kind.group(1).strip(),
        "symbol_name": name.group(1).strip(),
        **dict(selector_extra or {}),
    }
    args = [
        sys.executable,
        str(BRIDGE),
        command,
        "--output-detail",
        "audit",
        "--config",
        str(CONFIG),
        "--project-root",
        str(project),
        "--language",
        language,
        "--smell",
        smell,
        "--location",
        location,
        "--smell-evidence",
        evidence,
        "--target-context-json",
        json.dumps(selector, separators=(",", ":"), sort_keys=True),
    ]
    if command == "verify":
        args.append("--skip-build-test")
    result = subprocess.run(
        args,
        cwd=project,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode not in {0, 1}:
        raise AssertionError(
            f"{language}/{smell} {command}: {result.stderr}\n{result.stdout}"
        )
    return json.loads(result.stdout)


def _init_project(project: Path, filename: str, source: str) -> Path:
    target = project / filename
    target.write_text(source, encoding="utf-8")
    for command in (["git", "init", "-q"], ["git", "add", filename]):
        result = subprocess.run(command, cwd=project, text=True, capture_output=True)
        if result.returncode:
            raise AssertionError(result.stderr)
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=mysterious-name-self-check",
            "-c",
            "user.email=mysterious-name@example.invalid",
            "commit",
            "-qm",
            "baseline",
        ],
        cwd=project,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return target


def _exercise(
    language: str,
    filename: str,
    before: str,
    after: str,
    *,
    kind: str,
    name: str,
    reason: str = "too_short",
    location_line: int = 1,
) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix=f"mn-{language}-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(project, filename, before)
        location = f"{filename}:method=proc|line={location_line}"
        evidence = f"kind={kind}; name={name}; reason={reason}; len={len(name)}"
        baseline = _bridge(
            project,
            "capture-baseline",
            language,
            "mysterious_name",
            location,
            evidence,
        )
        if baseline.get("success") is not True:
            raise AssertionError(baseline)
        source.write_text(after, encoding="utf-8")
        return _bridge(
            project,
            "verify",
            language,
            "mysterious_name",
            location,
            evidence,
        )


def _assert_pass(result: dict[str, object], label: str) -> None:
    assert result.get("success") is True, (label, result)
    checkpoint = dict(result.get("checkpoint") or {})
    current = dict(checkpoint.get("current_metrics") or {})
    delta = dict(checkpoint.get("delta") or {})
    assert delta.get("reason") == "METRIC_PROGRESS", (label, delta)
    assert current.get("finding_present") is False, (label, current)
    assert "successor_contract" not in current, (label, current)
    guard_results = list(dict(result.get("smell_guard") or {}).get("results") or [])
    assert len(guard_results) == 1 and all(
        item.get("success") is True for item in guard_results
    ), (label, guard_results)
    assert guard_results[0]["details"]["guard"] == "checkpoint_contract", (
        label,
        guard_results,
    )


def _assert_parser_recovery_pass(
    result: dict[str, object],
    label: str,
) -> None:
    _assert_pass(result, label)
    checkpoint = dict(result.get("checkpoint") or {})
    current = dict(checkpoint.get("current_metrics") or {})
    assert current.get("target_file_parseable") is False, (label, current)
    assert current.get("target_container_boundary_complete") is True, (
        label,
        current,
    )
    assert current.get("parser_recovery_required") is True, (label, current)
    assert list(current.get("target_syntax_issue_witnesses") or []), (
        label,
        current,
    )


def _assert_fail(
    result: dict[str, object],
    label: str,
    *,
    reason: str | None = None,
    code: str | None = None,
) -> None:
    assert result.get("success") is False, (label, result)
    checkpoint = dict(result.get("checkpoint") or {})
    delta = dict(checkpoint.get("delta") or {})
    current = dict(checkpoint.get("current_metrics") or {})
    if reason:
        assert delta.get("reason") == reason, (label, delta)
    if code:
        codes = {
            str(item.get("code") or "")
            for item in list(current.get("guard_violations") or [])
            if isinstance(item, dict)
        }
        assert code in codes, (label, codes, current)


def _assert_syntax_fail(result: dict[str, object], label: str) -> None:
    assert result.get("success") is False, (label, result)
    checkpoint = dict(result.get("checkpoint") or {})
    delta = dict(checkpoint.get("delta") or {})
    current = dict(checkpoint.get("current_metrics") or {})
    if label.startswith("python/"):
        assert delta.get("reason") == "CURRENT_SOURCE_PARSE_UNRESOLVED", (
            label,
            delta,
        )
        assert current.get("ok") is False, (label, current)
        assert current.get("error") == "MN_TARGET_FILE_SYNTAX_INVALID", (
            label,
            current,
        )
        return
    assert delta.get("reason") == "SEMANTIC_CONTRACT_REGRESSION", (
        label,
        delta,
    )
    semantic = dict(delta.get("semantic_contract") or {})
    assert semantic.get("regressions") == [
        "TARGET_SYNTAX_RECOVERY_REGRESSION"
    ], (label, semantic)
    assert list(semantic.get("new_syntax_issue_witnesses") or []), (
        label,
        semantic,
    )


def _assert_gumtree_lineage_unresolved(
    result: dict[str, object],
    label: str,
) -> None:
    assert result.get("success") is False, (label, result)
    current = dict(
        dict(result.get("checkpoint") or {}).get("current_metrics") or {}
    )
    assert current.get("ok") is False, (label, current)
    assert current.get("error") == "GUMTREE_LINEAGE_ISOMORPHIC_BASELINE_PEER_MAPPING", (
        label,
        current,
    )


def _assert_target_container_syntax_invalid_baseline(
    language: str,
    filename: str,
    source_text: str,
) -> None:
    with tempfile.TemporaryDirectory(
        prefix=f"mn-target-syntax-{language}-"
    ) as temp_dir:
        project = Path(temp_dir)
        _init_project(project, filename, source_text)
        result = _bridge(
            project,
            "capture-baseline",
            language,
            "mysterious_name",
            f"{filename}:method=proc|line=1",
            "kind=param; name=n; reason=too_short; len=1",
        )
        assert result.get("success") is False, result
        assert "MN_TARGET_CONTAINER_SYNTAX_INVALID" in str(
            result.get("error") or ""
        ), result


def _assert_ambiguous_baseline(
    language: str,
    filename: str,
    source_text: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix=f"mn-ambiguous-{language}-") as temp_dir:
        project = Path(temp_dir)
        _init_project(project, filename, source_text)
        result = _bridge(
            project,
            "capture-baseline",
            language,
            "mysterious_name",
            f"{filename}:method=proc|line=1",
            "kind=local; name=n; reason=too_short; len=1",
        )
        assert result.get("success") is False, result
        assert "TARGET_AMBIGUOUS" in str(result.get("error") or ""), result


def _assert_duplicate_container_identity_baseline() -> None:
    source_text = (
        "def proc(n):\n    return n\n\n\n"
        "def proc(n):\n    return n\n"
    )
    with tempfile.TemporaryDirectory(prefix="mn-duplicate-container-") as temp_dir:
        project = Path(temp_dir)
        _init_project(project, "demo.py", source_text)
        result = _bridge(
            project,
            "capture-baseline",
            "python",
            "mysterious_name",
            "demo.py:method=proc|line=1",
            "kind=param; name=n; reason=too_short; len=1",
        )
        assert result.get("success") is False, result
        assert "MN_BASELINE_CONTAINER_IDENTITY_AMBIGUOUS" in str(
            result.get("error") or ""
        ), result


def _assert_macro_recovery_container_baseline() -> None:
    source_text = (
        "#define API_EXPORT\n"
        "API_EXPORT int proc(int n) {\n"
        "    return n + 1;\n"
        "}\n"
    )
    with tempfile.TemporaryDirectory(prefix="mn-macro-recovery-") as temp_dir:
        project = Path(temp_dir)
        _init_project(project, "demo.c", source_text)
        result = _bridge(
            project,
            "capture-baseline",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=2",
            "kind=param; name=n; reason=too_short; len=1",
        )
        assert result.get("success") is True, result
        metrics = dict(result.get("metrics") or {})
        assert metrics.get("parser_recovery_required") is True, metrics
        assert metrics.get("target_container_boundary_complete") is True, metrics


def _assert_unrelated_incomplete_container() -> None:
    # fmt's conversion operators yield incomplete signature records. They must
    # remain identity candidates without vetoing a different, complete method.
    before = (
        "class Widget {\n"
        "static int proc(int n) { return n + 1; }\n"
        "explicit operator bool() const noexcept { return true; }\n"
        "};\n"
    )
    result = _exercise(
        "cpp", "demo.cpp", before,
        before.replace("int n)", "int count)").replace("return n +", "return count +"),
        kind="param", name="n", location_line=2,
    )
    _assert_pass(result, "cpp/unrelated-conversion-operator")
    _assert_fail(
        _exercise("cpp", "demo.cpp", before, before,
                  kind="param", name="n", location_line=2),
        "cpp/unrelated-conversion-operator-target-unchanged",
    )

    import smell_core.mysterious_name as mn
    from smell_core.location import parse_location_descriptor

    with tempfile.TemporaryDirectory(prefix="mn-incomplete-target-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(project, "demo.cpp", before)
        target = parse_location_descriptor("demo.cpp:method=proc|line=2", project)
        selector = {"symbol_kind": "param", "symbol_name": "n"}
        baseline = mn.evaluate_mysterious_name_target(target, language="cpp", selector=selector)
        nodes = mn.parse_function_nodes(source, "cpp")
        # Simulate the signature/node mismatch on the target itself. Keeping its
        # signature prevents replacement by another function or false deletion.
        with patch.object(mn, "parse_function_nodes", return_value=[
            pair for pair in nodes if pair[0].start_point[0] + 1 != 2
        ]):
            captured = mn.evaluate_mysterious_name_target(target, language="cpp", selector=selector)
            assert "MN_TARGET_CONTAINER_BOUNDARY_UNAVAILABLE" in str(captured), captured
            identity = dict(baseline["finding_identity"])
            for gumtree in (True, False):
                if not gumtree:
                    identity.pop("lineage_contract", None)
                evaluated = mn.evaluate_mysterious_name_target(
                    target, language="cpp", selector=selector, frozen_identity=identity,
                    project_root=project,
                    baseline_commit=subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], cwd=project, text=True,
                    ).strip(),
                )
                assert "MN_TARGET_CONTAINER_BOUNDARY_UNAVAILABLE" in str(evaluated), evaluated


def _assert_python_rebinding_is_one_symbol() -> None:
    result = _exercise(
        "python",
        "demo.py",
        (
            "def proc(value):\n"
            "    m = value + 1\n"
            "    if value > 0:\n"
            "        m = value + 2\n"
            "    return m\n"
        ),
        (
            "def proc(value):\n"
            "    mode = value + 1\n"
            "    if value > 0:\n"
            "        mode = value + 2\n"
            "    return mode\n"
        ),
        kind="local",
        name="m",
    )
    _assert_pass(result, "python/rebinding-local")


def _assert_python_binding_scope_and_partial_rename() -> None:
    before = "def proc(value):\n    m = value + 1\n    if value:\n        m = value + 2\n    return m\n"
    partial = _exercise(
        "python", "demo.py", before, before.replace("m = value + 1", "mode = value + 1"),
        kind="local", name="m",
    )
    assert partial["success"] is False, partial
    assert partial["checkpoint"]["current_metrics"]["finding_present"] is True, partial

    from smell_core.mysterious_name import _functions_in_file, _matching_declarations
    with tempfile.TemporaryDirectory(prefix="mn-python-binding-scope-") as raw:
        source = Path(raw) / "demo.py"
        source.write_text(
            "def proc(value):\n"
            "    m = value\n"
            "    if value:\n        m = value + 1\n"
            "    def inner():\n        m = 8\n        return m\n"
            "    class Local:\n        m = 9\n"
            "    return m\n\n"
            "def external():\n    global m\n    m = 10\n\n"
            "def parameter(m):\n    m = 11\n    return m\n\n"
            "def outer():\n    m = 12\n"
            "    def inner():\n        nonlocal m\n        m = 13\n"
        )
        functions, error = _functions_in_file(source, "python")
        assert not error, error
        proc = next(f for f in functions if f.name == "proc")
        assert [d.line for d in _matching_declarations(proc, "local", "m")] == [2, 4]
        for f in functions:
            if f.name in {"external", "parameter"} or (f.name == "inner" and f.start_line > 20):
                assert not _matching_declarations(f, "local", "m"), f


def _assert_explicit_multi_declaration_cohort() -> None:
    before = (
        "int proc(int value) {\n"
        "#if USE_FIRST\n"
        "    int n = value + 1;\n"
        "#else\n"
        "    int n = value + 2;\n"
        "#endif\n"
        "    return n;\n"
        "}\n"
    )
    after = before.replace("int n =", "int count =").replace(
        "return n;", "return count;"
    )
    with tempfile.TemporaryDirectory(prefix="mn-partial-cohort-selector-") as temp_dir:
        project = Path(temp_dir)
        _init_project(project, "demo.c", before)
        partial_selector = _bridge(
            project,
            "capture-baseline",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=1",
            "kind=local; name=n; reason=too_short; len=1",
            {"declaration_lines": [3]},
        )
        assert partial_selector.get("success") is False, partial_selector
        assert "MN_TARGET_DECLARATION_NOT_UNIQUE" in str(
            partial_selector.get("error") or ""
        ), partial_selector
    with tempfile.TemporaryDirectory(prefix="mn-declaration-cohort-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(project, "demo.c", before)
        selector = {"declaration_lines": [3, 5]}
        baseline = _bridge(
            project,
            "capture-baseline",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=1",
            "kind=local; name=n; reason=too_short; len=1",
            selector,
        )
        assert baseline.get("success") is True, baseline
        baseline_metrics = dict(baseline.get("metrics") or {})
        identity = dict(baseline_metrics.get("finding_identity") or {})
        assert identity.get("declaration_lines") == [3, 5], identity
        assert len(identity.get("declaration_cohort") or []) == 2, identity
        assert baseline_metrics.get("candidate_count") == 1, baseline_metrics
        source.write_text(after, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=1",
            "kind=local; name=n; reason=too_short; len=1",
            selector,
        )
        _assert_pass(verified, "c/conditional-declaration-cohort")


def _assert_preprocessor_container_cohort_is_line_anchored() -> None:
    source_text = (
        "#if FIRST_CHECK\n"
        "int proc(int n) { return n; }\n"
        "#endif\n"
        "#if SECOND_CHECK\n"
        "int proc(int n) { return n + 1; }\n"
        "#endif\n"
    )
    with tempfile.TemporaryDirectory(prefix="mn-preprocessor-container-") as temp_dir:
        project = Path(temp_dir)
        _init_project(project, "demo.c", source_text)
        result = _bridge(
            project,
            "capture-baseline",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=2",
            "kind=param; name=n; reason=too_short; len=1",
        )
        assert result.get("success") is True, result
        metrics = dict(result.get("metrics") or {})
        identity = dict(metrics.get("finding_identity") or {})
        assert identity.get("container_name") == "proc", identity
        assert identity.get("container_begin_line") == 2, identity
        assert metrics.get("candidate_count") == 1, metrics
        assert "container_cohort" not in identity, identity
        source = project / "demo.c"
        source.write_text(
            source_text.replace(
                "int proc(int n) { return n; }",
                "int proc(int count) { return count; }",
                1,
            ),
            encoding="utf-8",
        )
        renamed = _bridge(
            project,
            "verify",
            "c",
            "mysterious_name",
            "demo.c:method=proc|line=2",
            "kind=param; name=n; reason=too_short; len=1",
        )
        _assert_pass(renamed, "c/preprocessor-same-signature-line-anchor")


def _dataset_cohort_source(
    *,
    begin_line: int,
    declaration_lines: tuple[int, int],
    signature: str,
    old_name: str,
    renamed_lines: frozenset[int] = frozenset(),
) -> str:
    lines = [f"/* dataset padding {line} */" for line in range(1, begin_line)]
    lines.append(f"{signature} {{")
    for declaration_line in declaration_lines:
        while len(lines) < declaration_line - 1:
            lines.append(f"    /* scope padding {len(lines) + 1} */")
        name = "descriptive_name" if declaration_line in renamed_lines else old_name
        lines.append(f"    {{ int {name} = {declaration_line}; }}")
    lines.extend(("    return 0;", "}"))
    return "\n".join(lines) + "\n"


def _assert_dataset_aligned_declaration_cohorts() -> None:
    fixtures = (
        (
            "c#24",
            "c",
            "ssh2_echo.c",
            "int main(int argc, char **argv)",
            "main(int argc, char *argv[])",
            84,
            (268, 294),
            "n",
        ),
        (
            "cpp#16",
            "cpp",
            "os.cc",
            "int fdopen(const char *mode)",
            "fdopen(const char* mode)",
            327,
            (330, 332),
            "f",
        ),
        (
            "cpp#19",
            "cpp",
            "benchmark.cc",
            "int BM_ArenaFuseBalanced(int state)",
            "BM_ArenaFuseBalanced(benchmark::State& state)",
            91,
            (93, 102),
            "n",
        ),
    )
    for (
        label,
        language,
        filename,
        signature,
        method,
        begin_line,
        declaration_lines,
        old_name,
    ) in fixtures:
        before = _dataset_cohort_source(
            begin_line=begin_line,
            declaration_lines=declaration_lines,
            signature=signature,
            old_name=old_name,
        )
        with tempfile.TemporaryDirectory(prefix=f"mn-dataset-{label}-") as temp_dir:
            project = Path(temp_dir)
            source = _init_project(project, filename, before)
            selector = {"declaration_lines": list(declaration_lines)}
            location = f"{filename}:method={method}|line={begin_line}"
            evidence = (
                f"kind=local; name={old_name}; reason=too_short; "
                f"len={len(old_name)}"
            )
            baseline = _bridge(
                project,
                "capture-baseline",
                language,
                "mysterious_name",
                location,
                evidence,
                selector,
            )
            assert baseline.get("success") is True, (label, baseline)
            metrics = dict(baseline.get("metrics") or {})
            identity = dict(metrics.get("finding_identity") or {})
            assert identity.get("declaration_lines") == list(declaration_lines), (
                label,
                identity,
            )
            assert len(identity.get("declaration_cohort") or []) == 2, (
                label,
                identity,
            )
            assert metrics.get("candidate_count") == 1, (label, metrics)

            source.write_text(
                _dataset_cohort_source(
                    begin_line=begin_line,
                    declaration_lines=declaration_lines,
                    signature=signature,
                    old_name=old_name,
                    renamed_lines=frozenset({declaration_lines[0]}),
                ),
                encoding="utf-8",
            )
            partial = _bridge(
                project,
                "verify",
                language,
                "mysterious_name",
                location,
                evidence,
                selector,
            )
            assert partial.get("success") is False, (label, partial)
            partial_current = dict(
                dict(partial.get("checkpoint") or {}).get("current_metrics") or {}
            )
            assert partial_current.get("finding_present") is True, (
                label,
                partial_current,
            )
            assert partial_current.get("candidate_count") == 1, (
                label,
                partial_current,
            )
            assert partial_current.get("remaining_cohort_declaration_count") == 1, (
                label,
                partial_current,
            )

            source.write_text(
                _dataset_cohort_source(
                    begin_line=begin_line,
                    declaration_lines=declaration_lines,
                    signature=signature,
                    old_name=old_name,
                    renamed_lines=frozenset(declaration_lines),
                ),
                encoding="utf-8",
            )
            eliminated = _bridge(
                project,
                "verify",
                language,
                "mysterious_name",
                location,
                evidence,
                selector,
            )
            _assert_pass(eliminated, f"{label}/all-cohort-declarations-renamed")


def _assert_baseline_exact_body_peer_is_not_relocation() -> None:
    before = (
        "def proc(n):\n"
        "    return n + 1\n\n\n"
        "def baseline_peer(n):\n"
        "    return n + 1\n"
    )
    after = (
        "RELOCATION_PADDING_0 = 0\n"
        "RELOCATION_PADDING_1 = 1\n\n\n"
        "def proc(count):\n"
        "    return count + 1\n\n\n"
        "def renamed_baseline_peer(n):\n"
        "    return n + 1\n"
    )
    with tempfile.TemporaryDirectory(prefix="mn-baseline-exact-peer-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(project, "demo.py", before)
        location = "demo.py:method=proc|line=1"
        evidence = "kind=param; name=n; reason=too_short; len=1"
        baseline = _bridge(
            project,
            "capture-baseline",
            "python",
            "mysterious_name",
            location,
            evidence,
        )
        assert baseline.get("success") is True, baseline
        source.write_text(after, encoding="utf-8")
        repaired = _bridge(
            project,
            "verify",
            "python",
            "mysterious_name",
            location,
            evidence,
        )
        _assert_pass(repaired, "python/renamed-moved-baseline-exact-body-peer")
        identity = dict(dict(baseline.get("metrics") or {}).get("finding_identity") or {})
        peers = list(identity.get("baseline_exact_body_peers") or [])
        assert (
            len(peers) == 1
            and peers[0].get("declared_name") == "baseline_peer"
            and peers[0].get("target_endpoint") is False
        ), identity

        source.write_text(
            "RELOCATION_PADDING_0 = 0\n\n\n"
            "def renamed_real_target(n):\n"
            "    return n + 1\n",
            encoding="utf-8",
        )
        ambiguous_target = _bridge(
            project,
            "verify",
            "python",
            "mysterious_name",
            location,
            evidence,
        )
        _assert_gumtree_lineage_unresolved(
            ambiguous_target,
            "python/deleted-decoy-real-target-relocation",
        )


def _assert_cpp_same_name_overload_is_not_target() -> None:
    target_source = "int proc(int n) { return n + 1; }\n"
    sibling_source = "int proc(int n, int mode) { return n + mode + 2; }\n"
    with tempfile.TemporaryDirectory(prefix="mn-cpp-overload-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(
            project,
            "demo.cpp",
            target_source + sibling_source,
        )
        location = "demo.cpp:method=proc|line=1"
        evidence = "kind=param; name=n; reason=too_short; len=1"
        baseline = _bridge(
            project,
            "capture-baseline",
            "cpp",
            "mysterious_name",
            location,
            evidence,
        )
        assert baseline.get("success") is True, baseline
        identity = dict(dict(baseline.get("metrics") or {}).get("finding_identity") or {})
        assert identity.get("container_parameter_fingerprints"), identity
        siblings = list(identity.get("baseline_same_name_sibling_identities") or [])
        assert len(siblings) == 1, identity

        source.write_text(sibling_source, encoding="utf-8")
        deleted = _bridge(
            project,
            "verify",
            "cpp",
            "mysterious_name",
            location,
            evidence,
        )
        _assert_pass(deleted, "cpp/same-name-overload-not-target")


def _assert_parameter_rename_keeps_unique_named_container() -> None:
    before = (
        "def retry(f):\n"
        "    def inner():\n"
        "        return f()\n"
        "    return inner()\n"
    )
    after = (
        "def retry(func):\n"
        "    def inner():\n"
        "        return func()\n"
        "    return inner()\n"
    )
    with tempfile.TemporaryDirectory(prefix="mn-python-retry-param-") as temp_dir:
        project = Path(temp_dir)
        source = _init_project(project, "copy_files.py", before)
        location = "copy_files.py:method=retry|line=1"
        evidence = "kind=param; name=f; reason=too_short; len=1"
        baseline = _bridge(
            project,
            "capture-baseline",
            "python",
            "mysterious_name",
            location,
            evidence,
        )
        assert baseline.get("success") is True, baseline
        source.write_text(after, encoding="utf-8")
        renamed = _bridge(
            project,
            "verify",
            "python",
            "mysterious_name",
            location,
            evidence,
        )
        _assert_pass(renamed, "python/unique-named-container-param-rename")


def main() -> int:
    _assert_python_rebinding_is_one_symbol()
    _assert_python_binding_scope_and_partial_rename()
    _assert_unrelated_incomplete_container()
    _assert_explicit_multi_declaration_cohort()
    _assert_preprocessor_container_cohort_is_line_anchored()
    _assert_dataset_aligned_declaration_cohorts()
    _assert_baseline_exact_body_peer_is_not_relocation()
    _assert_cpp_same_name_overload_is_not_target()
    _assert_parameter_rename_keeps_unique_named_container()
    cases = {
        "python": (
            "demo.py",
            "def proc(n, value):\n    return n + value\n",
            "def proc(count, value):\n    return count + value\n",
        ),
        "c": (
            "demo.c",
            "int proc(int n, int value) { return n + value; }\n",
            "int proc(int count, int value) { return count + value; }\n",
        ),
        "cpp": (
            "demo.cpp",
            "int proc(int n, int value) { return n + value; }\n",
            "int proc(int count, int value) { return count + value; }\n",
        ),
    }
    for language, (filename, before, after) in cases.items():
        renamed = _exercise(
            language,
            filename,
            before,
            after,
            kind="param",
            name="n",
        )
        assert renamed["success"] is True, (language, renamed)
        checkpoint = renamed["checkpoint"]
        current = checkpoint["current_metrics"]
        assert current["finding_present"] is False, current
        assert current["target_absence_allowed"] is True, current
        assert "successor_contract" not in current, current
        assert checkpoint_gate_result(
            "mysterious_name",
            checkpoint,
        ) is None, checkpoint

    relocated = _exercise(
        "python",
        "demo.py",
        "def proc(n):\n    return n\n",
        "MARKER = 1\n\n\ndef proc(n):\n    return n\n",
        kind="param",
        name="n",
    )
    assert relocated["success"] is False, relocated
    relocated_checkpoint = relocated["checkpoint"]
    relocated_current = relocated_checkpoint["current_metrics"]
    assert relocated_current["finding_present"] is True, relocated_current
    assert relocated_current["exact_relocation_detected"] is True, relocated_current
    assert checkpoint_gate_result(
        "mysterious_name",
        relocated_checkpoint,
    ) is not None, relocated_checkpoint

    deleted = _exercise(
        "python",
        "demo.py",
        "def proc(n):\n    return n\n",
        "def other(count):\n    return count\n",
        kind="param",
        name="n",
    )
    assert deleted["success"] is True, deleted

    placeholder = _exercise(
        "python",
        "demo.py",
        "def proc(n):\n    return n\n",
        (
            "def placeholder(n):\n"
            "    return n + 1\n\n"
            "def proc(count):\n"
            "    return count\n"
        ),
        kind="param",
        name="n",
    )
    assert placeholder["success"] is True, placeholder
    assert placeholder["checkpoint"]["current_metrics"]["finding_present"] is False, (
        placeholder
    )

    print(
        "non-Java Mysterious Name self-check passed: "
        "Python/C/C++ rename/deletion and placeholder-line accepted; "
        "baseline peer kept distinct; isomorphic single successor unresolved; "
        "mapped relocation rejected; "
        "C++ overload excluded; explicit cohorts=4 dataset-aligned=3"
    )
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
