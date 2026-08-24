#!/usr/bin/env python3
"""Regression checks for target-scoped semantic Guard evaluation."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.checkpoint_contract import checkpoint_gate_result  # noqa: E402
from smell_core.java import semantic_detector as semantic  # noqa: E402
from smell_core.java import target_guard  # noqa: E402
from smell_core.resolution_plan import (  # noqa: E402
    build_resolution_plan,
    build_source_guard_feedback,
)
from smell_core.java.target_semantic_guards import (  # noqa: E402
    capture_target_semantic_guard,
    evaluate_target_semantic_guard,
)


DECISION_KEYS = {
    "ok",
    "target_match_count",
    "target_smell_present",
    "target_missing",
    "objectives",
    "entity_identity",
    "witness",
    "guard_violations",
}
OPTIONAL_DECISION_KEYS = {"god_class_profile", "responsibility_clusters"}

EVALUATORS = {
    "feature_envy": "_detect_feature_envy",
    "god_class": "_detect_god_class",
    "refused_bequest": "_detect_refused_bequest",
    "dead_code": "_detect_dead_code",
}

FEATURE_ENVY_BEFORE = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
}
class Subject {
  static final Collaborator RECEIVER = new Collaborator();
  void target(String value) {
    RECEIVER.a();
    RECEIVER.b();
    RECEIVER.c();
    RECEIVER.d();
  }
}
"""

FEATURE_ENVY_AFTER = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
  void doWork() { a(); b(); c(); d(); }
}
class Subject {
  static final Collaborator RECEIVER = new Collaborator();
  void target(String value) { RECEIVER.doWork(); }
}
"""

FEATURE_ENVY_RELOCATED = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
}
class Subject {
  static final Collaborator RECEIVER = new Collaborator();
  void target(String value) { relocatedWork(value); }
  void relocatedWork(String value) {
    RECEIVER.a();
    RECEIVER.b();
    RECEIVER.c();
    RECEIVER.d();
  }
}
"""

FEATURE_ENVY_CHANGED_DIFF = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
}
class AlternativeCollaborator {
  void w() {}
  void x() {}
  void y() {}
  void z() {}
}
class Subject {
  static final Collaborator RECEIVER = new Collaborator();
  static final AlternativeCollaborator ALTERNATE = new AlternativeCollaborator();
  void target(String value) { RECEIVER.a(); }
  void unrelatedFlow(long sequence) {
    ALTERNATE.w();
    ALTERNATE.x();
    ALTERNATE.y();
    ALTERNATE.z();
  }
}
"""

FEATURE_ENVY_PEER_BEFORE = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
}
class SubjectWithPeer {
  static final Collaborator RECEIVER = new Collaborator();
  void target(String value) {
    RECEIVER.a();
    RECEIVER.b();
    RECEIVER.c();
    RECEIVER.d();
  }
  void existingPeer(int value) {
    RECEIVER.a();
    RECEIVER.b();
    RECEIVER.c();
    RECEIVER.d();
  }
}
"""

FEATURE_ENVY_PEER_AFTER = """\
class Collaborator {
  void a() {}
  void b() {}
  void c() {}
  void d() {}
}
class SubjectWithPeer {
  static final Collaborator RECEIVER = new Collaborator();
  void target(String value) { RECEIVER.a(); }
  void existingPeer(int value) {
    RECEIVER.a();
    RECEIVER.b();
    RECEIVER.c();
    RECEIVER.d();
  }
}
"""

REFUSED_BEQUEST_BEFORE = """\
class Parent {
  void first() {}
  void second() {}
  void third() {}
}
class Child extends Parent {
  @Override void first() { throw new UnsupportedOperationException(); }
  @Override void second() { throw new UnsupportedOperationException(); }
}
"""

REFUSED_BEQUEST_AFTER = """\
class Parent {
  void first() {}
  void second() {}
  void third() {}
}
class Child extends Parent {
  @Override void first() { super.first(); }
  @Override void second() { throw new UnsupportedOperationException(); }
}
"""

REFUSED_BEQUEST_RELOCATED = """\
class Parent {
  void first() {}
  void second() {}
  void third() {}
}
class Child extends Parent {
  @Override void first() { super.first(); }
  @Override void second() { throw new UnsupportedOperationException(); }
}
class OtherChild extends Parent {
  @Override void first() { throw new UnsupportedOperationException(); }
}
"""

REFUSED_BEQUEST_NEW = """\
class Parent {
  void first() {}
  void second() {}
  void third() {}
}
class Child extends Parent {
  @Override void first() { super.first(); }
  @Override void second() { throw new UnsupportedOperationException(); }
  @Override void third() { throw new UnsupportedOperationException(); }
}
"""

DEAD_CODE_BEFORE = """\
class DeadFixture {
  private void unusedHelper() { int marker = 1; }
  void live() { System.out.println("live"); }
}
"""

DEAD_CODE_AFTER = """\
class DeadFixture {
  void live() { System.out.println("live"); }
}
"""

DEAD_CODE_RELOCATED = """\
class MovedDeadFixture {
  private void unusedHelper() { int marker = 1; }
}
"""


def _god_class(name: str) -> str:
    methods: list[str] = []
    for index in range(10):
        field_name = "cacheState" if index < 5 else "reportState"
        methods.append(
            f"  void method{index}(int value) {{\n"
            "    if (value > 0) value--;\n"
            "    if (value > 1) value--;\n"
            f"    value += this.{field_name};\n"
            "  }"
        )
    padding = "\n".join("  // calibration padding" for _ in range(80))
    return (
        f"class {name} {{\n"
        "  int cacheState;\n"
        "  int reportState;\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


def _god_class_with_four_clusters(name: str) -> str:
    fields = ["alphaState", "betaState", "gammaState", "deltaState"]
    methods: list[str] = []
    for group_index, field_name in enumerate(fields):
        for method_index in range(3):
            suffix = group_index * 3 + method_index
            methods.append(
                f"  void grouped{suffix}(int value) {{\n"
                "    if (value > 0) value--;\n"
                "    if (value > 1) value--;\n"
                f"    value += this.{field_name};\n"
                "  }"
            )
    padding = "\n".join("  // cluster calibration" for _ in range(80))
    return (
        f"class {name} {{\n"
        + "\n".join(f"  int {field_name};" for field_name in fields)
        + "\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


def _god_class_with_api_contract(name: str) -> str:
    methods = [
        "  public void setHudText(int value) { if (value > 0) value--; if (value > 1) value--; value += this.uiState; }",
        "  protected void updateVisibility(int value) { if (value > 0) value--; if (value > 1) value--; value += this.uiState; }",
    ]
    for index in range(3):
        methods.append(
            f"  private void uiHelper{index}(int value) {{ if (value > 0) value--; if (value > 1) value--; value += this.uiState; }}"
        )
    for index in range(5):
        methods.append(
            f"  public void internalHelper{index}(int value) {{ if (value > 0) value--; if (value > 1) value--; value += this.internalState; }}"
        )
    padding = "\n".join("  // API contract calibration" for _ in range(90))
    return (
        f"class {name} {{\n"
        "  int uiState;\n"
        "  int internalState;\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


def _god_class_with_shared_context(name: str) -> str:
    methods: list[str] = []
    for index in range(10):
        responsibility = "renderState" if index < 5 else "physicsState"
        methods.append(
            f"  void responsibility{index}(int value) {{\n"
            "    if (value > 0) value--;\n"
            "    if (value > 1) value--;\n"
            f"    value += this.{responsibility};\n"
            "    value += this.sharedContext;\n"
            "  }"
        )
    padding = "\n".join("  // shared-context calibration" for _ in range(80))
    return (
        f"class {name} {{\n"
        "  int renderState;\n"
        "  int physicsState;\n"
        "  int sharedContext;\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


def _god_class_with_exposed_owner_state(name: str) -> str:
    methods: list[str] = []
    for index in range(10):
        field = "exposedState" if index < 5 else "internalState"
        extra_branch = "    if (value > 2) value--;\n" if index < 5 else ""
        methods.append(
            f"  void responsibility{index}(int value) {{\n"
            "    if (value > 0) value--;\n"
            "    if (value > 1) value--;\n"
            + extra_branch
            + f"    value += this.{field};\n"
            "  }"
        )
    padding = "\n".join("  // exposed-state calibration" for _ in range(80))
    return (
        f"class {name} {{\n"
        "  public int exposedState;\n"
        "  int internalState;\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


def _god_class_with_coordinator_hub(
    name: str,
    *,
    called_indexes: tuple[int, ...] = tuple(range(10)),
    control_count: int = 5,
) -> str:
    methods: list[str] = []
    for index in range(10):
        responsibility = "renderState" if index < 5 else "physicsState"
        methods.append(
            f"  void coordinated{index}(int value) {{\n"
            "    if (value > 0) value--;\n"
            "    if (value > 1) value--;\n"
            f"    value += this.{responsibility};\n"
            "  }"
        )
    controls = [
        f"    if (value > {index}) value--;"
        for index in range(control_count)
    ]
    calls = [
        f"    coordinated{index}(value);" for index in called_indexes
    ]
    padding = "\n".join("  // coordinator calibration" for _ in range(80))
    return (
        f"class {name} {{\n"
        "  int renderState;\n"
        "  int physicsState;\n"
        "  public void coordinate(int value) {\n"
        + "\n".join(controls)
        + "\n"
        + "\n".join(calls)
        + "\n  }\n"
        + "\n".join(methods)
        + "\n"
        + padding
        + "\n}\n"
    )


GOD_CLASS_BEFORE = _god_class("Candidate")
GOD_CLASS_AFTER = "class Replacement { void work() {} }\n"
GOD_CLASS_RELOCATED = GOD_CLASS_AFTER + _god_class("Recipient")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _line_number(source: str, marker: str) -> int:
    for index, line in enumerate(source.splitlines(), start=1):
        if marker in line:
            return index
    raise AssertionError(f"missing source marker: {marker}")


def _assert_decision(decision: dict[str, Any]) -> None:
    assert DECISION_KEYS.issubset(decision), decision
    assert set(decision).issubset(DECISION_KEYS | OPTIONAL_DECISION_KEYS), decision
    assert isinstance(decision["ok"], bool), decision
    assert isinstance(decision["target_match_count"], int), decision
    assert isinstance(decision["target_smell_present"], bool), decision
    assert isinstance(decision["target_missing"], bool), decision
    assert len(decision["witness"]) <= 6, decision
    assert len(decision["guard_violations"]) <= 8, decision
    assert len(json.dumps(decision, sort_keys=True)) < 8192, decision


def _assert_capture(decision: dict[str, Any]) -> None:
    _assert_decision(decision)
    assert decision["ok"] is True, decision
    assert decision["target_match_count"] == 1, decision
    assert decision["target_smell_present"] is True, decision
    assert decision["target_missing"] is False, decision
    assert decision["entity_identity"], decision
    assert decision["guard_violations"] == [], decision


def _assert_resolved(decision: dict[str, Any], *, target_missing: bool) -> None:
    _assert_decision(decision)
    assert decision["ok"] is True, decision
    assert decision["target_match_count"] == 0, decision
    assert decision["target_smell_present"] is False, decision
    assert decision["target_missing"] is target_missing, decision
    assert decision["guard_violations"] == [], decision


def _call_scoped(
    smell: str,
    operation: Callable[..., dict[str, Any]],
    *args: Any,
    expected_files: Iterable[Path],
    **kwargs: Any,
) -> dict[str, Any]:
    """Run one Guard while every unrelated evaluator/discovery path is fatal."""
    expected = {path.resolve() for path in expected_files}
    original_read_bytes = Path.read_bytes
    java_reads: list[Path] = []
    patched_names = [
        "run_java_semantic_detector",
        "_list_java_files",
        *(
            evaluator
            for candidate, evaluator in EVALUATORS.items()
            if candidate != smell
        ),
    ]
    originals = {name: getattr(semantic, name) for name in patched_names}

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("target Guard invoked full discovery or another smell evaluator")

    def tracked_read_bytes(path: Path) -> bytes:
        if path.suffix.casefold() == ".java":
            java_reads.append(path.resolve())
        return original_read_bytes(path)

    try:
        for name in patched_names:
            setattr(semantic, name, forbidden)
        Path.read_bytes = tracked_read_bytes
        decision = operation(smell, *args, **kwargs)
    finally:
        Path.read_bytes = original_read_bytes
        for name, original in originals.items():
            setattr(semantic, name, original)

    assert java_reads, "the target scope was not parsed"
    assert set(java_reads).issubset(expected), (java_reads, expected)
    _assert_decision(decision)
    return decision


def _exercise(
    project: Path,
    *,
    smell: str,
    source: Path,
    before: str,
    after: str,
    relocated: str,
    location: str,
    selector: dict[str, Any],
    relocation_files: list[Path] | None = None,
    relocation_code: str | None,
    target_missing: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    _write(source, before)
    relative_source = source.relative_to(project)
    baseline = _call_scoped(
        smell,
        capture_target_semantic_guard,
        project,
        location,
        selector,
        [relative_source],
        expected_files=[source],
    )
    _assert_capture(baseline)

    _write(source, after)
    resolved = _call_scoped(
        smell,
        evaluate_target_semantic_guard,
        project,
        location,
        selector,
        [relative_source],
        baseline,
        expected_files=[source],
    )
    _assert_resolved(resolved, target_missing=target_missing)

    _write(source, relocated)
    scoped_files = relocation_files or [source]
    relocated_decision = _call_scoped(
        smell,
        evaluate_target_semantic_guard,
        project,
        location,
        selector,
        [item.relative_to(project) for item in scoped_files],
        baseline,
        expected_files=scoped_files,
    )
    assert relocated_decision["target_smell_present"] is (
        relocation_code is not None
    ), relocated_decision
    if relocation_code is None:
        assert relocated_decision["guard_violations"] == [], relocated_decision
    else:
        assert any(
            item.startswith(relocation_code)
            for item in relocated_decision["guard_violations"]
        ), relocated_decision
    return baseline, relocated_decision


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="target-semantic-guards-") as temp_dir:
        project = Path(temp_dir) / "project"
        _write(
            project / "pom.xml",
            "<project><modelVersion>4.0.0</modelVersion></project>\n",
        )
        unrelated_count = 256
        for index in range(unrelated_count):
            _write(
                project / f"src/main/java/unrelated/Noise{index:04d}.java",
                f"package unrelated; class Noise{index:04d} "
                f"{{ int value() {{ return {index}; }} }}\n",
            )

        feature_baseline, feature_relocated = _exercise(
            project,
            smell="feature_envy",
            source=project / "src/main/java/FeatureFixture.java",
            before=FEATURE_ENVY_BEFORE,
            after=FEATURE_ENVY_AFTER,
            relocated=FEATURE_ENVY_RELOCATED,
            location="src/main/java/FeatureFixture.java:method=target(String)",
            selector={"target_class": "Subject"},
            relocation_code="FEATURE_ENVY_RELOCATED:",
            target_missing=False,
        )
        normalized_feature_relocated = target_guard._normalize(
            "feature_envy",
            feature_relocated,
        )
        feature_relocated_gate = checkpoint_gate_result(
            "feature_envy",
            {
                "required": True,
                "current_metrics": normalized_feature_relocated,
                "delta": {},
            },
        )
        assert feature_relocated_gate is not None, normalized_feature_relocated
        assert feature_relocated_gate["outcome"] == "remains", (
            feature_relocated_gate
        )

        feature_source = project / "src/main/java/FeatureFixture.java"
        _write(
            feature_source,
            "class Subject { void target(int broken { }\n",
        )
        parse_unresolved = _call_scoped(
            "feature_envy",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/FeatureFixture.java:method=target(String)",
            {"target_class": "Subject"},
            [feature_source.relative_to(project)],
            feature_baseline,
            expected_files=[feature_source],
        )
        assert parse_unresolved["ok"] is False, parse_unresolved
        assert parse_unresolved["guard_violations"] == [
            "ANALYSIS_FAILED"
        ], parse_unresolved

        _write(feature_source, FEATURE_ENVY_CHANGED_DIFF)
        unrelated_line = _line_number(
            FEATURE_ENVY_CHANGED_DIFF,
            "void unrelatedFlow(long sequence)",
        )
        changed_diff = _call_scoped(
            "feature_envy",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/FeatureFixture.java:method=target(String)",
            {"target_class": "Subject"},
            [feature_source.relative_to(project)],
            feature_baseline,
            expected_files=[feature_source],
            changed_line_ranges={
                feature_source.relative_to(project).as_posix(): [
                    (unrelated_line, unrelated_line + 5)
                ]
            },
        )
        assert changed_diff["guard_violations"] == [], changed_diff

        peer_source = project / "src/main/java/FeaturePeerFixture.java"
        _write(peer_source, FEATURE_ENVY_PEER_BEFORE)
        peer_baseline = _call_scoped(
            "feature_envy",
            capture_target_semantic_guard,
            project,
            "src/main/java/FeaturePeerFixture.java:method=target(String)",
            {"target_class": "SubjectWithPeer"},
            [peer_source.relative_to(project)],
            expected_files=[peer_source],
        )
        _assert_capture(peer_baseline)
        assert any(
            item.get("role") == "baseline_peer"
            and item.get("method") == "existingPeer(int)"
            for item in peer_baseline["witness"]
        ), peer_baseline

        _write(peer_source, FEATURE_ENVY_PEER_AFTER)
        target_line = _line_number(
            FEATURE_ENVY_PEER_AFTER,
            "void target(String value)",
        )
        peer_unchanged = _call_scoped(
            "feature_envy",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/FeaturePeerFixture.java:method=target(String)",
            {"target_class": "SubjectWithPeer"},
            [peer_source.relative_to(project)],
            peer_baseline,
            expected_files=[peer_source],
            changed_line_ranges={
                peer_source.relative_to(project).as_posix(): [
                    {"start": target_line, "end": target_line}
                ]
            },
        )
        _assert_resolved(peer_unchanged, target_missing=False)

        peer_line = _line_number(
            FEATURE_ENVY_PEER_AFTER,
            "void existingPeer(int value)",
        )
        peer_changed = _call_scoped(
            "feature_envy",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/FeaturePeerFixture.java:method=target(String)",
            {"target_class": "SubjectWithPeer"},
            [peer_source.relative_to(project)],
            peer_baseline,
            expected_files=[peer_source],
            changed_line_ranges={
                peer_source.relative_to(project).as_posix(): [
                    (peer_line, peer_line + 5)
                ]
            },
        )
        assert peer_changed["guard_violations"] == [], peer_changed

        god_baseline, _god_relocated = _exercise(
            project,
            smell="god_class",
            source=project / "src/main/java/GodFixture.java",
            before=GOD_CLASS_BEFORE,
            after=GOD_CLASS_AFTER,
            relocated=GOD_CLASS_RELOCATED,
            location="src/main/java/GodFixture.java:class=Candidate",
            selector={"target_class": "Candidate"},
            relocation_code=None,
            target_missing=True,
        )
        god_profile = god_baseline["god_class_profile"]
        assert god_profile["id"] == semantic.GOD_CLASS_PROFILE_ID, god_baseline
        assert god_profile["finding_present"] is True, god_baseline
        god_clusters = god_baseline["responsibility_clusters"]
        assert god_profile["responsibility_clusters"] == god_clusters, god_baseline
        assert 1 <= len(god_clusters) <= 3, god_baseline
        assert {
            item["fields"][0]["name"] for item in god_clusters
        } == {"cacheState", "reportState"}, god_baseline
        assert all(item["method_count"] == 5 for item in god_clusters), god_baseline
        assert all(item["nom_reduction"] == 5 for item in god_clusters), god_baseline
        assert [item["rank"] for item in god_clusters] == [1, 2], god_baseline
        for item in god_profile["mandatory"]:
            assert item["value"] == god_baseline["objectives"][item["name"]], (
                god_baseline
            )
        normalized_god = target_guard._normalize("god_class", god_baseline)
        god_plan = build_resolution_plan(
            "god_class",
            finding_contract={
                "finding_id": "god-class-profile-feedback",
                "entity_identity": god_baseline["entity_identity"],
            },
            baseline_metrics=normalized_god,
        )
        assert [item["unit"] for item in god_plan["metric_budget"]] == [
            "nom",
            "wmc",
        ], god_plan
        god_feedback = build_source_guard_feedback(
            guard_results=[{
                "success": False,
                "type": "smell_guard",
                "message": "God Class finding remains",
                "details": {"reason": "FINDING_REMAINS"},
            }],
            resolution_plan=god_plan,
            source_guard_passed=False,
        )
        assert god_feedback["blocker"]["code"] == (
            "SCALAR_GUARD_THRESHOLD_NOT_MET"
        ), god_feedback
        assert "extract source-derived rank-1 responsibility" in (
            god_feedback["next_action"]
        ), god_feedback
        assert god_clusters[0]["cluster_id"] in god_feedback["next_action"], (
            god_feedback
        )
        assert god_clusters[0]["methods"][0]["signature"] in (
            god_feedback["next_action"]
        ), god_feedback
        assert "restore frozen source Guard" not in god_feedback["next_action"], (
            god_feedback
        )

        four_cluster_source = project / "src/main/java/FourCluster.java"
        _write(
            four_cluster_source,
            _god_class_with_four_clusters("FourCluster"),
        )
        four_cluster_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/FourCluster.java:class=FourCluster",
            {"target_class": "FourCluster"},
            [four_cluster_source.relative_to(project)],
            expected_files=[four_cluster_source],
        )
        _assert_capture(four_cluster_baseline)
        assert len(four_cluster_baseline["responsibility_clusters"]) == 3, (
            four_cluster_baseline
        )
        assert [
            item["rank"]
            for item in four_cluster_baseline["responsibility_clusters"]
        ] == [1, 2, 3], four_cluster_baseline

        api_contract_source = project / "src/main/java/ApiContractGodClass.java"
        _write(
            api_contract_source,
            _god_class_with_api_contract("ApiContractGodClass"),
        )
        api_contract_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/ApiContractGodClass.java:class=ApiContractGodClass",
            {"target_class": "ApiContractGodClass"},
            [api_contract_source.relative_to(project)],
            expected_files=[api_contract_source],
        )
        _assert_capture(api_contract_baseline)
        api_cluster = next(
            item
            for item in api_contract_baseline["responsibility_clusters"]
            if item["fields"][0]["name"] == "uiState"
        )
        assert api_cluster["retained_declaration_count"] == 2, api_cluster
        assert api_cluster["nom_reduction"] == 3, api_cluster
        assert api_cluster["wmc_reduction"] == 8, api_cluster
        assert {
            item["signature"] for item in api_cluster["retained_declarations"]
        } == {"setHudText(int value)", "updateVisibility(int value)"}, api_cluster
        assert all(
            item["retain_declaration"] is (
                item["signature"] in {
                    "setHudText(int value)",
                    "updateVisibility(int value)",
                }
            )
            for item in api_cluster["methods"]
        ), api_cluster
        api_contract_plan = build_resolution_plan(
            "god_class",
            finding_contract={
                "finding_id": "god-class-api-contract-feedback",
                "entity_identity": api_contract_baseline["entity_identity"],
            },
            baseline_metrics=target_guard._normalize(
                "god_class", api_contract_baseline
            ),
        )
        api_contract_feedback = build_source_guard_feedback(
            guard_results=[{
                "success": False,
                "type": "smell_guard",
                "message": "God Class finding remains",
                "details": {"reason": "FINDING_REMAINS"},
            }],
            resolution_plan=api_contract_plan,
            source_guard_passed=False,
        )
        assert "move their complete remaining implementation in this edit" in (
            api_contract_feedback["next_action"]
        ), api_contract_feedback
        assert "exactly one delegate call" in api_contract_feedback["next_action"], (
            api_contract_feedback
        )

        shared_context_source = project / "src/main/java/SharedContextGodClass.java"
        _write(
            shared_context_source,
            _god_class_with_shared_context("SharedContextGodClass"),
        )
        shared_context_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/SharedContextGodClass.java:class=SharedContextGodClass",
            {"target_class": "SharedContextGodClass"},
            [shared_context_source.relative_to(project)],
            expected_files=[shared_context_source],
        )
        _assert_capture(shared_context_baseline)
        shared_clusters = shared_context_baseline["responsibility_clusters"]
        assert len(shared_clusters) == 2, shared_context_baseline
        assert {
            item["fields"][0]["name"] for item in shared_clusters
        } == {"renderState", "physicsState"}, shared_context_baseline
        assert all(
            item["shared_context_fields"] == [{
                "name": "sharedContext",
                "type": "int",
            }]
            for item in shared_clusters
        ), shared_context_baseline
        assert all(item["nof_reduction"] == 1 for item in shared_clusters), (
            shared_context_baseline
        )
        shared_context_plan = build_resolution_plan(
            "god_class",
            finding_contract={
                "finding_id": "god-class-shared-context-feedback",
                "entity_identity": shared_context_baseline["entity_identity"],
            },
            baseline_metrics=target_guard._normalize(
                "god_class", shared_context_baseline
            ),
        )
        shared_context_feedback = build_source_guard_feedback(
            guard_results=[{
                "success": False,
                "type": "smell_guard",
                "message": "God Class finding remains",
                "details": {"reason": "FINDING_REMAINS"},
            }],
            resolution_plan=shared_context_plan,
            source_guard_passed=False,
        )
        assert "keep shared owner context on the original class" in (
            shared_context_feedback["next_action"]
        ), shared_context_feedback
        assert "sharedContext" in shared_context_feedback["next_action"], (
            shared_context_feedback
        )

        exposed_state_source = (
            project / "src/main/java/ExposedOwnerStateGodClass.java"
        )
        _write(
            exposed_state_source,
            _god_class_with_exposed_owner_state("ExposedOwnerStateGodClass"),
        )
        exposed_state_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/ExposedOwnerStateGodClass.java:class=ExposedOwnerStateGodClass",
            {"target_class": "ExposedOwnerStateGodClass"},
            [exposed_state_source.relative_to(project)],
            expected_files=[exposed_state_source],
        )
        _assert_capture(exposed_state_baseline)
        exposed_state_cluster = next(
            item
            for item in exposed_state_baseline["responsibility_clusters"]
            if item["retained_owner_fields"]
        )
        assert exposed_state_cluster["fields"] == [], exposed_state_cluster
        assert exposed_state_cluster["retained_owner_fields"] == [{
            "name": "exposedState",
            "type": "int",
            "reason": "public_api",
        }], exposed_state_cluster
        assert exposed_state_cluster["nof_reduction"] == 0, exposed_state_cluster
        exposed_state_plan = build_resolution_plan(
            "god_class",
            finding_contract={
                "finding_id": "god-class-exposed-owner-state-feedback",
                "entity_identity": exposed_state_baseline["entity_identity"],
            },
            baseline_metrics=target_guard._normalize(
                "god_class", exposed_state_baseline
            ),
        )
        exposed_state_feedback = build_source_guard_feedback(
            guard_results=[{
                "success": False,
                "type": "smell_guard",
                "message": "God Class finding remains",
                "details": {"reason": "FINDING_REMAINS"},
            }],
            resolution_plan=exposed_state_plan,
            source_guard_passed=False,
        )
        assert "keep these public/protected owner fields" in (
            exposed_state_feedback["next_action"]
        ), exposed_state_feedback
        assert "exposedState" in exposed_state_feedback["next_action"], (
            exposed_state_feedback
        )

        coordinator_source = project / "src/main/java/CoordinatorGodClass.java"
        _write(
            coordinator_source,
            _god_class_with_coordinator_hub("CoordinatorGodClass"),
        )
        coordinator_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/CoordinatorGodClass.java:class=CoordinatorGodClass",
            {"target_class": "CoordinatorGodClass"},
            [coordinator_source.relative_to(project)],
            expected_files=[coordinator_source],
        )
        _assert_capture(coordinator_baseline)
        coordinator_clusters = coordinator_baseline["responsibility_clusters"]
        assert len(coordinator_clusters) == 3, coordinator_baseline
        assert sorted(
            item["method_count"] for item in coordinator_clusters
        ) == [1, 5, 5], coordinator_baseline
        assert {
            item["fields"][0]["name"] for item in coordinator_clusters
            if item["fields"]
        } == {"renderState", "physicsState"}, coordinator_baseline
        coordinator_cluster = next(
            item
            for item in coordinator_clusters
            if item["method_count"] == 1
        )
        assert coordinator_cluster["retained_declarations"] == [{
            "signature": "coordinate(int value)",
            "reason": "public_api",
        }], coordinator_baseline
        assert coordinator_cluster["wmc_reduction"] == 4, coordinator_baseline

        complex_coordinator_source = (
            project / "src/main/java/ComplexCoordinatorGodClass.java"
        )
        _write(
            complex_coordinator_source,
            _god_class_with_coordinator_hub(
                "ComplexCoordinatorGodClass",
                called_indexes=(0, 5),
                control_count=10,
            ),
        )
        complex_coordinator_baseline = _call_scoped(
            "god_class",
            capture_target_semantic_guard,
            project,
            "src/main/java/ComplexCoordinatorGodClass.java:class=ComplexCoordinatorGodClass",
            {"target_class": "ComplexCoordinatorGodClass"},
            [complex_coordinator_source.relative_to(project)],
            expected_files=[complex_coordinator_source],
        )
        _assert_capture(complex_coordinator_baseline)
        complex_coordinator_clusters = complex_coordinator_baseline[
            "responsibility_clusters"
        ]
        assert sorted(
            item["method_count"] for item in complex_coordinator_clusters
        ) == [1, 5, 5], complex_coordinator_baseline
        assert next(
            item
            for item in complex_coordinator_clusters
            if item["method_count"] == 1
        )["wmc_reduction"] == 9, complex_coordinator_baseline

        refused_baseline, refused_relocated = _exercise(
            project,
            smell="refused_bequest",
            source=project / "src/main/java/RefusedFixture.java",
            before=REFUSED_BEQUEST_BEFORE,
            after=REFUSED_BEQUEST_AFTER,
            relocated=REFUSED_BEQUEST_RELOCATED,
            location="src/main/java/RefusedFixture.java:method=first()",
            selector={"target_class": "Child", "parent": "Parent"},
            relocation_code=None,
            target_missing=False,
        )
        assert any(
            item.get("role") == "baseline_peer"
            and item.get("method") == "second()"
            for item in refused_baseline["witness"]
        ), refused_baseline
        assert not any(
            "#Child#second()" in item
            for item in refused_relocated["guard_violations"]
        ), refused_relocated
        assert refused_relocated["guard_violations"] == [], refused_relocated

        refused_source = project / "src/main/java/RefusedFixture.java"
        _write(refused_source, REFUSED_BEQUEST_NEW)
        refused_new = _call_scoped(
            "refused_bequest",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/RefusedFixture.java:method=first()",
            {"target_class": "Child", "parent": "Parent"},
            [refused_source.relative_to(project)],
            refused_baseline,
            expected_files=[refused_source],
        )
        assert not any(
            "#Child#second()" in item
            for item in refused_new["guard_violations"]
        ), refused_new
        assert refused_new["guard_violations"] == [], refused_new

        dead_source = project / "src/main/java/DeadFixture.java"
        moved_dead = project / "src/main/java/MovedDead.java"
        _write(dead_source, DEAD_CODE_BEFORE)
        baseline = _call_scoped(
            "dead_code",
            capture_target_semantic_guard,
            project,
            "src/main/java/DeadFixture.java:method=unusedHelper()",
            {"target_class": "DeadFixture"},
            [dead_source.relative_to(project)],
            expected_files=[dead_source],
        )
        _assert_capture(baseline)

        _write(dead_source, DEAD_CODE_AFTER)
        resolved = _call_scoped(
            "dead_code",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/DeadFixture.java:method=unusedHelper()",
            {"target_class": "DeadFixture"},
            [dead_source.relative_to(project)],
            baseline,
            expected_files=[dead_source],
        )
        _assert_resolved(resolved, target_missing=True)

        _write(moved_dead, DEAD_CODE_RELOCATED)
        relocated = _call_scoped(
            "dead_code",
            evaluate_target_semantic_guard,
            project,
            "src/main/java/DeadFixture.java:method=unusedHelper()",
            {"target_class": "DeadFixture"},
            [dead_source.relative_to(project), moved_dead.relative_to(project)],
            baseline,
            expected_files=[dead_source, moved_dead],
        )
        assert relocated["target_smell_present"] is False, relocated
        assert relocated["guard_violations"] == [], relocated

    print(
        "target-semantic-guards self-check PASS "
        f"smells=4 unrelated_java_not_read={unrelated_count} "
        "full_detector=blocked other_evaluators=blocked decisions=bounded"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
