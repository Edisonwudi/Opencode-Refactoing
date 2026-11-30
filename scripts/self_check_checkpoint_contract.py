#!/usr/bin/env python3
"""Contract-level regression checks shared by all migrated smell adapters."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))
sys.path.insert(0, str(ROOT / "runtime" / "python" / "bridge"))

from smell_core.checkpoint_adapters import (  # noqa: E402
    CHECKPOINT_SMELLS,
    _java_guard_implementation_profile,
)
from smell_core.checkpoint_contract import (  # noqa: E402
    CHECKPOINT_CONTRACT_VERSION,
    checkpoint_feedback_highlights,
    checkpoint_gate_result,
    evaluate_checkpoint_contract,
)
from smell_core.checkpoints import (  # noqa: E402
    _checkpoint_profile_mismatch,
    checkpoint_task_root,
    finalize_checkpoint,
)
from smell_core.resolution_plan import build_resolution_plan  # noqa: E402
from smell_bridge import (  # noqa: E402
    VERIFY_DECISION_SCHEMA,
    _build_failure_pack,
    _candidate_edit_guard,
    _verify_decision_payload,
    _verify_status,
)


EXPECTED = {
    "long_method",
    "nested_complexity",
    "long_parameter_list",
    "feature_envy",
    "data_clumps",
    "code_clone_type1",
    "god_class",
    "refused_bequest",
    "switch_statements",
    "mysterious_name",
    "dead_code",
}


_LARGE_PAYLOAD_SENTINEL = "HEAVY_CLONE_EVIDENCE_MUST_STAY_IN_FULL_ARTIFACT"
_MAX_DECISION_BYTES = 64 * 1024
_MAX_FAILURE_HIGHLIGHTS = 3
_MAX_FAILURE_HIGHLIGHT_CHARS = 512


def _check_unavailable_current_guard_precedes_profile_comparison() -> None:
    frozen = {
        "guard_rule_id": "java-target/long-method/ast-ncss-v1",
        "guard_profile_hash": "frozen-profile",
    }
    unavailable = {
        "ok": False,
        "guard_rule_id": "java-target-guard/long_method/v5",
        "guard_profile": {"rule_id": "java-target-guard/long_method/v5"},
        "error": "TARGET_LINEAGE_UNRESOLVED",
    }
    assert _checkpoint_profile_mismatch(frozen, unavailable) is False
    assert _checkpoint_profile_mismatch({}, unavailable) is True


def _large_clone_failure_payload() -> dict[str, object]:
    """Build detector evidence large enough to expose accidental full-payload reuse."""
    clone_catalog = [
        {
            "fingerprint": f"clone-{index:04d}",
            "methods": [
                f"src/main/java/example/Owner{index:04d}.java#left()",
                f"src/main/java/example/Owner{index:04d}.java#right()",
            ],
            "token_count": 96,
            "normalized_tokens": (
                [_LARGE_PAYLOAD_SENTINEL, *("token" for _ in range(127))]
                if index == 0
                else ["token" for _ in range(128)]
            ),
        }
        for index in range(1_024)
    ]
    worklist = [
        {
            "kind": "clone_endpoint",
            "file": f"src/main/java/example/Owner{index:04d}.java",
            "method": "left()" if index % 2 == 0 else "right()",
        }
        for index in range(1_024)
    ]
    return {
        "success": False,
        "accepted": False,
        "progress": False,
        "status": "SMELL_GUARD_FAILED",
        "resolution": "unresolved",
        "smell_guard": {
            "success": False,
            "outcome": "remains",
            "failure_count": 1,
            "results": [{
                "type": "code_clone_type1",
                "success": False,
                "outcome": "remains",
                "message": "The frozen exact-clone finding remains present.",
                "details": {
                    "detector": "checkpoint_contract",
                    "reason": "FINDING_REMAINS",
                    "outcome": "remains",
                    "current_metrics": {"clone_catalog": clone_catalog},
                },
            }],
        },
        "checkpoint": {
            "required": True,
            "checkpoint_id": "c001",
            "adapter": "code_clone_type1",
            "baseline_metrics": {"clone_catalog": clone_catalog},
            "current_metrics": {"clone_catalog": clone_catalog},
            "delta": {
                "reason": "NO_STRUCTURAL_PROGRESS",
                "has_production_diff": True,
                "metric_progress": False,
                "objectives": {
                    "clone_token_count": {
                        "before": 96,
                        "after": 96,
                        "absolute_reduction": 0,
                    },
                },
            },
            "resolution_plan": {
                "route_family": "consolidate-frozen-clone-pair",
                "next_action": "Consolidate the frozen clone endpoints through one shared implementation.",
                "worklist": worklist,
            },
        },
    }


def _nested_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return {
            *(str(key) for key in value),
            *(nested for item in value.values() for nested in _nested_keys(item)),
        }
    if isinstance(value, (list, tuple)):
        return {nested for item in value for nested in _nested_keys(item)}
    return set()


def _check_large_clone_failure_pack_is_bounded() -> None:
    with tempfile.TemporaryDirectory(prefix="large-clone-decision-") as temp_dir:
        verify_full = Path(temp_dir) / "verify.full.json"
        build_log = Path(temp_dir) / "build.log"
        build_log.write_text("build passed\n", encoding="utf-8")
        artifact_paths = {
            "verify_full": str(verify_full),
            "build_log": str(build_log),
        }
        payload = _large_clone_failure_payload()
        payload_bytes = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=True))
        assert payload_bytes > 1_000_000, payload_bytes

        failure_pack = _build_failure_pack(
            payload,
            artifact_paths,
            smell="code_clone_type1",
        )
        rendered = json.dumps(failure_pack, separators=(",", ":"), ensure_ascii=True)
        highlights = failure_pack.get("highlights") or []

        assert len(rendered.encode("utf-8")) < _MAX_DECISION_BYTES, (
            f"large clone failure_pack exceeded {_MAX_DECISION_BYTES} bytes"
        )
        assert isinstance(highlights, list), type(highlights)
        assert len(highlights) <= _MAX_FAILURE_HIGHLIGHTS, len(highlights)
        assert all(
            isinstance(item, str) and len(item) <= _MAX_FAILURE_HIGHLIGHT_CHARS
            for item in highlights
        ), [len(item) if isinstance(item, str) else type(item).__name__ for item in highlights]
        assert _LARGE_PAYLOAD_SENTINEL not in rendered
        assert failure_pack.get("artifact_paths") == artifact_paths, failure_pack.get("artifact_paths")

        # The complete detector evidence remains readable in the durable
        # artifact; only the stdout decision is projected.
        payload["failure_pack"] = failure_pack
        verify_full.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        decision = _verify_decision_payload(payload, artifact_paths)
        decision_json = json.dumps(decision, separators=(",", ":"), ensure_ascii=True)
        decision_keys = _nested_keys(decision)
        forbidden_heavy_keys = {
            "clone_catalog",
            "implementation_catalog",
            "normalized_tokens",
            "occurrence_catalog",
            "project_finding_catalog",
            "receiver_access_worklist",
            "semantic_audit",
            "verification_config_files",
            "worklist",
        }

        assert decision["schema_version"] == VERIFY_DECISION_SCHEMA, decision["schema_version"]
        assert len(decision_json.encode("utf-8")) < _MAX_DECISION_BYTES
        assert _LARGE_PAYLOAD_SENTINEL not in decision_json
        assert forbidden_heavy_keys.isdisjoint(decision_keys), (
            forbidden_heavy_keys & decision_keys
        )
        assert decision["artifacts"] == artifact_paths, decision["artifacts"]
        assert decision["artifact_index"]["verify_full"]["path"] == str(verify_full)
        assert decision["artifact_index"]["verify_full"]["bytes"] == verify_full.stat().st_size
        assert decision["failure_fingerprint"], decision
        assert (
            decision["success"],
            decision["accepted"],
            decision["progress"],
            decision["status"],
            decision["resolution"],
        ) == (False, False, False, "SMELL_GUARD_FAILED", "unresolved")

        persisted = json.loads(verify_full.read_text(encoding="utf-8"))
        assert _LARGE_PAYLOAD_SENTINEL in verify_full.read_text(encoding="utf-8")
        assert len(persisted["checkpoint"]["current_metrics"]["clone_catalog"]) == 1_024
        assert len(persisted["checkpoint"]["resolution_plan"]["worklist"]) == 1_024

        # The projector is shared by every smell.  A non-Clone PASS and
        # IMPROVED outcome must keep the same atomic status semantics without
        # exposing an arbitrary detector worklist.
        for status, success, accepted, progress, resolution in (
            ("PASS", True, True, True, "resolved"),
            ("IMPROVED", False, False, True, "improved"),
        ):
            non_clone = {
                "success": success,
                "accepted": accepted,
                "progress": progress,
                "status": status,
                "resolution": resolution,
                "smell_guard": {
                    "success": success,
                    "failure_count": 0 if success else 1,
                    "results": [{
                        "type": "long_method",
                        "success": success,
                        "message": "long-method decision fixture",
                    }],
                },
                "checkpoint": {
                    "required": True,
                    "checkpoint_id": "c002",
                    "adapter": "long_method",
                    "current_metrics": {
                        "finding_present": not success,
                        "objectives": {"ast_ncss": 3 if success else 61},
                        "receiver_access_worklist": [_LARGE_PAYLOAD_SENTINEL],
                    },
                    "delta": {
                        "reason": "RESOLVED" if success else "FINDING_REMAINS",
                        "has_production_diff": True,
                        "metric_progress": True,
                        "objectives": {
                            "ast_ncss": {
                                "before": 66,
                                "after": 3 if success else 61,
                                "absolute_reduction": 63 if success else 5,
                            },
                        },
                    },
                    "resolution_plan": {
                        "next_action": "finish the remaining method extraction",
                        "worklist": [_LARGE_PAYLOAD_SENTINEL],
                    },
                },
            }
            projected = _verify_decision_payload(non_clone, artifact_paths)
            projected_json = json.dumps(projected, separators=(",", ":"), ensure_ascii=True)
            assert len(projected_json.encode("utf-8")) < _MAX_DECISION_BYTES
            assert _LARGE_PAYLOAD_SENTINEL not in projected_json
            assert forbidden_heavy_keys.isdisjoint(_nested_keys(projected))
            assert (
                projected["success"],
                projected["accepted"],
                projected["progress"],
                projected["status"],
                projected["resolution"],
            ) == (success, accepted, progress, status, resolution)


def main() -> int:
    _check_unavailable_current_guard_precedes_profile_comparison()
    assert CHECKPOINT_SMELLS == EXPECTED, CHECKPOINT_SMELLS
    clone_implementation = {
        item["path"]
        for item in _java_guard_implementation_profile("code_clone_type1")["files"]
    }
    assert "java/target_clone_guard.py" in clone_implementation
    assert "java/clone_closure.py" not in clone_implementation
    clump_implementation = {
        item["path"]
        for item in _java_guard_implementation_profile("data_clumps")["files"]
    }
    assert "java/target_relational_guards.py" in clump_implementation
    assert "java/data_clumps.py" not in clump_implementation

    objective_fixtures = {
        "long_method": {"ast_ncss": 74},
        "nested_complexity": {"cognitive_complexity": 25},
        "long_parameter_list": {"parameter_count": 8},
        "feature_envy": {"envy_access_diff": 7, "expected_receiver_access": 9},
        "data_clumps": {"occurrence_count": 5},
        "code_clone_type1": {"clone_token_count": 42},
        "god_class": {"nom": 30, "nof": 25, "wmc": 80, "loc": 700, "atfd": 8},
        "refused_bequest": {"refusal_finding_present": 1, "rejection_signals": 1},
        "switch_statements": {"switch_count": 2},
        "mysterious_name": {"target_suspicious_name_present": 1},
        "dead_code": {"unused_private_finding_present": 1},
    }
    for smell, objectives in objective_fixtures.items():
        metrics = {
            "ok": True,
            "finding_present": True,
            "objectives": objectives,
            "detector_profile": {"finding_min": 1},
        }
        if smell == "data_clumps":
            metrics["guard_profile"] = {
                "min_occurrences": 3,
                "min_classes": 3,
                "min_method_names": 2,
            }
        plan = build_resolution_plan(
            smell,
            finding_contract={"finding_id": f"finding-{smell}", "entity_identity": {"method": "target"}},
            baseline_metrics=metrics,
        )
        assert plan["route_family"] != "close-frozen-finding", plan
        assert plan["next_action"], plan
        assert plan["authority"] == "target_guard_and_frozen_checkpoint", plan

    long_method_budget = build_resolution_plan(
        "long_method",
        finding_contract={"finding_id": "long-method-budget"},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"ast_ncss": 70},
            "guard_profile": {
                "metric": "meaningful_line_count",
                "finding_min": 50,
            },
        },
    )["metric_budget"]
    assert long_method_budget == [{
        "metric": "meaningful_line_count",
        "current": 70,
        "passing_max": 49,
        "required_reduction": 21,
        "unit": "meaningful_line_count",
    }], long_method_budget
    # Native Feature Envy uses receiver count/ratio OR routes, not Java's
    # envy_access_diff. Keep feedback executable at the strict boundary.
    for language in ("c", "cpp"):
        plan = build_resolution_plan(
            "feature_envy",
            finding_contract={},
            baseline_metrics={
                "ok": True,
                "finding_present": True,
                "expected_receiver_type": "base",
                "objectives": {"expected_receiver_access": 15},
                "detector_profile": {"language": language},
                "guard_receiver_access": 15,
                "guard_receiver_access_passing_max": 3,
                "guard_receiver_access_required_reduction": 12,
                "guard_receiver_ratio": 1.0,
                "guard_receiver_ratio_finding_min": 0.6,
                "guard_receiver_ratio_required_access_reduction": 15,
            },
        )
        assert "envy_access_diff" not in plan["next_action"], plan
        assert "receiver_access: 15 -> <= 3" in plan["next_action"], plan
        assert "; OR receiver_access_for_ratio_lt_0.6" in plan["next_action"], plan
        assert plan["metric_budget_aggregation"] == "minimum", plan
        assert not plan["resolved"], plan
    for count, reduction in ((136, 77), (61, 2), (60, 1), (59, 0)):
        plan = build_resolution_plan(
            "long_method",
            finding_contract={},
            baseline_metrics={
                "ok": True,
                "finding_present": count >= 60,
                "objectives": {"ast_ncss": count},
                "detector_profile": {"language": "c", "finding_min": 60},
            },
        )
        assert plan["metric_budget"][0]["required_reduction"] == reduction, plan
        assert plan["resolved"] == (count == 59), plan
        if count >= 60:
            assert f"{reduction} net meaningful lines to <= 59" in plan["next_action"], plan
            assert "replacement calls" in plan["next_action"], plan
            assert "not AST statements" in plan["next_action"], plan
            assert "bounded batch of at most three" in plan["next_action"], plan
            assert "leave several meaningful lines of margin" in plan["next_action"], plan

    resolved_c_long_method = build_resolution_plan(
        "long_method",
        finding_contract={},
        baseline_metrics={
            "ok": True,
            "finding_present": False,
            "objectives": {"ast_ncss": 58},
            "detector_profile": {"language": "c", "finding_min": 60},
        },
    )
    assert "linked full build log" in resolved_c_long_method["next_action"], resolved_c_long_method
    assert "incomplete data-flow move" in resolved_c_long_method["next_action"], resolved_c_long_method

    c_nested_plan = build_resolution_plan(
        "nested_complexity",
        finding_contract={},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"cognitive_complexity": 7},
            "detector_profile": {
                "language": "c",
                "metric": "max_nesting_depth",
                "finding_min": 5,
            },
            "complexity_worklist": [
                {"file": "src/example.c", "begin_line": 10, "end_line": 30, "nesting_depth": 7},
                {"file": "src/example.c", "begin_line": 12, "end_line": 28, "nesting_depth": 5},
            ],
        },
    )
    assert "maximum nesting from 7 to <= 4" in c_nested_plan["next_action"], c_nested_plan
    assert "at control depth 5" in c_nested_plan["next_action"], c_nested_plan
    assert "every path tied at the current maximum" in c_nested_plan["next_action"], c_nested_plan
    assert "start with src/example.c:12 | nesting depth 5" in c_nested_plan["next_action"], c_nested_plan

    cpp_nested_plan = build_resolution_plan(
        "nested_complexity",
        finding_contract={},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"cognitive_complexity": 7},
            "detector_profile": {
                "language": "cpp",
                "metric": "max_nesting_depth",
                "finding_min": 5,
            },
            "complexity_worklist": [
                {"file": "src/example.cpp", "begin_line": 10, "end_line": 30, "nesting_depth": 7},
            ],
        },
    )
    assert "every path tied at the current maximum" not in cpp_nested_plan["next_action"], cpp_nested_plan

    for language in ("c", "cpp", "java", "python"):
        metrics = {
            "ok": True, "finding_present": True, "objectives": {"ast_ncss": 90},
            "detector_profile": {"language": language, "finding_min": 60},
            "extraction_worklist": [{"file": "src/example.c", "begin_line": 10, "ast_ncss": 40}],
        }
        plan = build_resolution_plan("long_method", finding_contract={}, baseline_metrics=metrics)
        if language == "c":
            assert "candidate meaningful lines 40" in plan["next_action"], plan
            assert plan["worklist"][0]["meaningful_line_count"] == 40, plan
            assert all("AST-NCSS" not in item for item in plan["forbidden"]), plan
        else:
            assert "meaningful_line_count" not in plan["worklist"][0], plan
        assert plan["objective_deficits"][0]["current"] == 90, plan
        assert plan["resolved"] is False, plan

    clone_budget = build_resolution_plan(
        "code_clone_type1",
        finding_contract={"finding_id": "clone-budget"},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"clone_token_count": 42},
            "guard_profile": {"finding_min_tokens": 24},
        },
    )["metric_budget"]
    assert clone_budget == [{
        "metric": "clone_token_count",
        "current": 42,
        "passing_max": 23,
        "required_reduction": 19,
        "unit": "clone_token_count",
    }], clone_budget
    scalar_budget_cases = {
        "nested_complexity": (
            {"cognitive_complexity": 8},
            {"metric": "max_nesting_depth", "finding_min": 5},
            ("max_nesting_depth", 8, 4, 4),
        ),
        "long_parameter_list": (
            {"parameter_count": 8},
            {"finding_min": 6},
            ("parameter_count", 8, 5, 3),
        ),
        "data_clumps": (
            {"occurrence_count": 5},
            {"min_occurrences": 3},
            ("occurrence_count", 5, 2, 3),
        ),
        "switch_statements": (
            {"switch_count": 2},
            {},
            ("switch_count", 2, 0, 2),
        ),
        "mysterious_name": (
            {"target_suspicious_name_present": 1},
            {},
            ("target_suspicious_name_present", 1, 0, 1),
        ),
        "dead_code": (
            {"unused_private_finding_present": 1},
            {},
            ("unused_private_finding_present", 1, 0, 1),
        ),
    }
    scalar_budgets = []
    for smell, (objectives, profile, expected) in scalar_budget_cases.items():
        budget = build_resolution_plan(
            smell,
            finding_contract={"finding_id": f"{smell}-budget"},
            baseline_metrics={
                "ok": True,
                "finding_present": True,
                "objectives": objectives,
                "guard_profile": profile,
            },
        )["metric_budget"]
        metric, current, passing_max, required_reduction = expected
        assert budget == [{
            "metric": metric,
            "current": current,
            "passing_max": passing_max,
            "required_reduction": required_reduction,
            "unit": metric,
        }], (smell, budget)
        scalar_budgets.append(budget)
    for budget in (long_method_budget, clone_budget, *scalar_budgets):
        assert all(
            not ({"worklist", "files", "callers", "next_action"} & set(item))
            for item in budget
        ), budget

    resolved_envy = build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "envy", "entity_identity": {"method": "target"}},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"envy_access_diff": 4, "expected_receiver_access": 8},
            "detector_profile": {"finding_min_exclusive": 1},
        },
        current_metrics={
            "ok": True,
            "finding_present": False,
            "objectives": {"envy_access_diff": 1, "expected_receiver_access": 8},
            "detector_profile": {"finding_min_exclusive": 1},
            "guard_receiver_access": 3,
            "guard_receiver_access_passing_max": 3,
            "guard_receiver_access_required_reduction": 0,
            "guard_receiver_ratio": 0.5,
            "guard_receiver_ratio_finding_min": 0.6,
            "guard_receiver_ratio_required_access_reduction": 0,
        },
    )
    assert resolved_envy["resolved"] is True, resolved_envy
    assert resolved_envy["remaining_work_count"] == 0, resolved_envy
    assert [item["name"] for item in resolved_envy["objective_deficits"]] == [
        "envy_access_diff"
    ], resolved_envy
    assert resolved_envy["metric_budget"] == [
        {
            "metric": "receiver_access",
            "current": 3,
            "passing_max": 3,
            "required_reduction": 0,
            "unit": "receiver_access",
        },
        {
            "metric": "receiver_access_for_ratio_lt_0.6",
            "current": 3,
            "passing_max": 3,
            "required_reduction": 0,
            "unit": "receiver_access",
        },
    ], resolved_envy
    for item in resolved_envy["metric_budget"]:
        assert item["current"] - item["required_reduction"] == item["passing_max"], item

    unresolved_envy = build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "envy-budget"},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"expected_receiver_access": 8},
            "guard_receiver_access": 8,
            "guard_receiver_access_passing_max": 3,
            "guard_receiver_access_required_reduction": 5,
            "guard_receiver_ratio": 0.8,
            "guard_receiver_ratio_finding_min": 0.6,
            "guard_receiver_ratio_required_access_reduction": 3,
        },
    )
    assert unresolved_envy["metric_budget"] == [
        {
            "metric": "receiver_access",
            "current": 8,
            "passing_max": 3,
            "required_reduction": 5,
            "unit": "receiver_access",
        },
        {
            "metric": "receiver_access_for_ratio_lt_0.6",
            "current": 8,
            "passing_max": 5,
            "required_reduction": 3,
            "unit": "receiver_access",
        },
    ], unresolved_envy["metric_budget"]
    assert all(
        item["current"] - item["required_reduction"] == item["passing_max"]
        for item in unresolved_envy["metric_budget"]
    ), unresolved_envy["metric_budget"]

    large_lpl = build_resolution_plan(
        "long_parameter_list",
        finding_contract={"finding_id": "lpl", "entity_identity": {"method": "target"}},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"parameter_count": 8},
            "detector_profile": {"finding_min": 6},
            "migration_closure": {
                "declarations": [{"file": "src/Api.java", "line": 5, "signature": "target(A,B,C,D,E,F,G,H)"}],
                "production_call_sites": [
                    {"file": f"src/Caller{index}.java", "line": index + 10, "signature": "target(A,B,C,D,E,F,G,H)"}
                    for index in range(100)
                ],
            },
        },
    )
    assert large_lpl["remaining_work_count"] == 101, large_lpl
    assert large_lpl["worklist_complete"] is False, large_lpl
    assert len(large_lpl["worklist"]) == 33, large_lpl
    assert "src/Api.java:5" in large_lpl["next_action"], large_lpl

    large_clump = build_resolution_plan(
        "data_clumps",
        finding_contract={
            "finding_id": "large-clump",
            "entity_identity": {"group": "int:x|int:y|int:z"},
        },
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {
                "occurrence_count": 40,
                "class_count": 40,
                "method_name_count": 2,
            },
            "guard_profile": {
                "min_occurrences": 3,
                "min_classes": 3,
                "min_method_names": 2,
            },
            "witness": {
                "occurrences": [
                    {
                        "file": f"src/Owner{index}.java",
                        "method": "apply",
                        "signature": "apply(int, int, int)",
                        "begin_line": index + 1,
                    }
                    for index in range(32)
                ],
                "occurrence_preview_truncated": True,
            },
        },
    )
    assert large_clump["remaining_work_count"] == 40, large_clump
    assert large_clump["worklist_complete"] is False, large_clump
    assert len(large_clump["worklist"]) == 33, large_clump
    assert "at least 38 occurrence(s)" in large_clump["next_action"], large_clump

    god_plan = build_resolution_plan(
        "god_class",
        finding_contract={"finding_id": "god", "entity_identity": {"class": "LedgerService"}},
        baseline_metrics={
            "ok": True,
            "finding_present": True,
            "objectives": {"nom": 20, "nof": 12, "wmc": 70, "loc": 500, "atfd": 5},
            "responsibility_clusters": [{
                "rank": 1,
                "cluster_id": "god-responsibility-orders",
                "kind": "state_and_behavior",
                "method_count": 3,
                "field_count": 2,
                "nom_reduction": 3,
                "nof_reduction": 2,
                "wmc_reduction": 18,
                "loc_reduction": 120,
                "cohesion": 0.75,
                "fields": [{"name": "orders"}, {"name": "ledger"}],
                "methods": [
                    {"signature": "post(Order)", "retain_declaration": True},
                    {"signature": "settle()", "retain_declaration": False},
                ],
                "retained_declaration_count": 1,
                "retained_declarations": [{"signature": "post(Order)"}],
            }],
            "god_class_profile": {
                "mandatory": [
                    {"name": "nom", "value": 20, "boundary": 5, "matched": True},
                    {"name": "wmc", "value": 70, "boundary": 20, "matched": True},
                ],
                "signals": [
                    {"name": "nom", "value": 20, "boundary": 10, "matched": True},
                    {"name": "wmc", "value": 70, "boundary": 30, "matched": True},
                    {"name": "loc", "value": 500, "boundary": 100, "matched": True},
                ],
                "triggered_signals": ["nom", "wmc", "loc", "strong_nom_wmc"],
                "min_signals": 2,
            },
        },
    )
    assert "god-responsibility-orders" in god_plan["next_action"], god_plan
    assert "post(Order)" in god_plan["next_action"], god_plan
    assert "keep these original declarations as thin delegates: post(Order)" in (
        god_plan["next_action"]
    ), god_plan
    assert "do not rewrite their callers" in god_plan["next_action"], god_plan
    assert god_plan["worklist"][1]["field_names"] == ["orders", "ledger"], god_plan
    assert god_plan["worklist"][1]["retained_method_signatures"] == [
        "post(Order)"
    ], god_plan
    assert god_plan["metric_budget"] == [
        {
            "metric": "god_class_mandatory_nom",
            "current": 20,
            "passing_max": 4,
            "required_reduction": 16,
            "unit": "nom",
        },
        {
            "metric": "god_class_mandatory_wmc",
            "current": 70,
            "passing_max": 19,
            "required_reduction": 51,
            "unit": "wmc",
        },
    ], god_plan["metric_budget"]
    assert all(
        "signal" not in item["metric"] and item["unit"] != "signals"
        for item in god_plan["metric_budget"]
    ), god_plan["metric_budget"]

    evidence_missing_build_test = {
        "success": False,
        "verification_mode": "sample_optimized",
        "details": {
            "build": {"success": True, "returncode": 0},
            "test": {
                "success": False,
                "status": "test_not_executed",
                "returncode": 0,
            },
        },
    }
    production_edit = _candidate_edit_guard({
        "success": True,
        "categories": {
            "production": [{"path": "src/main/java/Subject.java"}],
        },
    })
    unchanged_candidate = _candidate_edit_guard({
        "success": True,
        "categories": {"production": []},
    })
    assert production_edit == {
        "success": True,
        "status": "PRODUCTION_EDIT_PRESENT",
        "has_production_diff": True,
        "changed_production_source_file_count": 1,
    }, production_edit
    assert unchanged_candidate == {
        "success": False,
        "status": "EDIT_REQUIRED",
        "has_production_diff": False,
        "changed_production_source_file_count": 0,
    }, unchanged_candidate
    assert _verify_status(
        False,
        {"success": True},
        evidence_missing_build_test,
        production_edit,
    ) == "SAMPLE_TEST_EVIDENCE_MISSING"
    assert _verify_status(
        False,
        {"success": True},
        {
            **evidence_missing_build_test,
            "details": {
                **evidence_missing_build_test["details"],
                "test": {
                    "success": False,
                    "status": "failed",
                    "returncode": 1,
                },
            },
        },
        production_edit,
    ) == "SAMPLE_TEST_FAILED"
    assert _verify_status(
        False,
        {"success": False, "outcome": "remains"},
        {"success": True, "verification_mode": "sample_optimized"},
        unchanged_candidate,
    ) == "SMELL_GUARD_FAILED"
    assert _verify_status(
        False,
        {
            "success": False,
            "outcome": "unresolved",
            "results": [{
                "outcome": "unresolved",
                "details": {"reason": "CURRENT_DETECTOR_UNAVAILABLE"},
            }],
        },
        {"success": True},
        unchanged_candidate,
    ) == "CURRENT_DETECTOR_UNAVAILABLE"
    assert _verify_status(
        False,
        {"success": True, "outcome": "passed"},
        {"success": True},
        unchanged_candidate,
    ) == "EDIT_REQUIRED"
    edit_required_pack = _build_failure_pack({
        "status": "EDIT_REQUIRED",
        "smell_guard": {"success": True, "outcome": "passed", "results": []},
        "candidate_edit_guard": unchanged_candidate,
        "build_test_guard": {"success": True},
    }, {})
    assert edit_required_pack["failure_category"] == "EDIT_REQUIRED", edit_required_pack
    assert edit_required_pack["failure_group"] == "", edit_required_pack
    assert edit_required_pack["retryable"] is False, edit_required_pack
    baseline = {"ok": True, "objectives": {"primary": 10, "secondary": 3}}

    unchanged = evaluate_checkpoint_contract(baseline, baseline, has_production_diff=False)
    assert unchanged.reason == "EDIT_REQUIRED" and not unchanged.metric_progress
    assert CHECKPOINT_CONTRACT_VERSION == 8
    assert unchanged.to_dict()["contract_version"] == 8

    cosmetic = evaluate_checkpoint_contract(baseline, baseline, has_production_diff=True)
    assert cosmetic.reason == "NO_STRUCTURAL_PROGRESS" and not cosmetic.metric_progress

    zero = evaluate_checkpoint_contract(
        {"ok": True, "objectives": {"primary": 0}},
        {"ok": True, "objectives": {"primary": 0}},
        has_production_diff=True,
    )
    assert zero.reason == "BASELINE_METRIC_UNAVAILABLE" and not zero.metric_available

    improved = evaluate_checkpoint_contract(
        baseline,
        {"ok": True, "objectives": {"primary": 9, "secondary": 4}},
        has_production_diff=True,
    )
    assert improved.reason == "METRIC_PROGRESS" and improved.metric_progress

    data_clumps_mode_independent = {
        "required": True,
        "smell": "data_clumps",
        "checkpoint_id": "c-data-clumps-mode",
        "production_diff": True,
        "current_metrics": {
            "ok": True,
            "candidate_count": 0,
            "finding_present": False,
        },
        "delta": {"metric_progress": True, "reason": "METRIC_PROGRESS"},
    }
    sample_optimized_gate = checkpoint_gate_result(
        "data_clumps",
        {**data_clumps_mode_independent, "verification_mode": "sample_optimized"},
    )
    assert sample_optimized_gate is None, sample_optimized_gate
    assert checkpoint_gate_result(
        "data_clumps",
        {**data_clumps_mode_independent, "verification_mode": "project_full"},
    ) is None

    missing_gate = checkpoint_gate_result(
        "long_method",
        {"required": False, "reason": "baseline_checkpoint_missing"},
    )
    assert missing_gate is not None, missing_gate
    assert missing_gate["details"]["reason"] == "BASELINE_CHECKPOINT_MISSING", missing_gate
    assert missing_gate["outcome"] == "unresolved", missing_gate

    finding_remains_gate = checkpoint_gate_result(
        "long_method",
        {
            "required": True,
            "current_metrics": {
                "ok": True,
                "candidate_count": 1,
                "finding_present": True,
            },
            "delta": {"metric_progress": True, "reason": "METRIC_PROGRESS"},
        },
    )
    assert finding_remains_gate is not None, finding_remains_gate
    assert finding_remains_gate["details"]["reason"] == "FINDING_REMAINS", finding_remains_gate
    assert finding_remains_gate["outcome"] == "remains", finding_remains_gate

    resolved_current = {
        "ok": True,
        "candidate_count": 0,
        "finding_present": False,
    }
    assert checkpoint_gate_result(
        "long_method",
        {
            "required": True,
            "current_metrics": resolved_current,
            "delta": {"metric_progress": True, "reason": "METRIC_PROGRESS"},
        },
    ) is None

    violation_current = {
        **resolved_current,
        "objectives": {"primary": 9},
        "guard_violations": [{"code": "SYNTHETIC_CONTRACT_VIOLATION"}],
    }
    violation_delta = evaluate_checkpoint_contract(
        {"ok": True, "objectives": {"primary": 10}},
        violation_current,
        has_production_diff=True,
        smell="code_clone_type1",
    ).to_dict()
    assert violation_delta["reason"] == "SEMANTIC_CONTRACT_REGRESSION", violation_delta
    violation_gate = checkpoint_gate_result(
        "code_clone_type1",
        {
            "required": True,
            "current_metrics": violation_current,
            "delta": violation_delta,
        },
    )
    assert violation_gate is None, violation_gate

    detector_unavailable_current = {
        "ok": False,
        "candidate_count": 0,
        "finding_present": False,
        "objectives": {"primary": 0, "secondary": 0},
    }
    detector_unavailable = evaluate_checkpoint_contract(
        baseline,
        detector_unavailable_current,
        has_production_diff=True,
    )
    assert (
        detector_unavailable.reason == "CURRENT_DETECTOR_UNAVAILABLE"
        and not detector_unavailable.metric_progress
    ), detector_unavailable
    unavailable_plan = build_resolution_plan(
        "long_method",
        finding_contract={"finding_id": "unavailable", "entity_identity": {"method": "target"}},
        baseline_metrics=baseline,
        current_metrics=detector_unavailable_current,
        delta=detector_unavailable.to_dict(),
    )
    assert unavailable_plan["resolved"] is False, unavailable_plan
    assert unavailable_plan["detector_blocker"] == "CURRENT_DETECTOR_UNAVAILABLE", unavailable_plan
    assert "restore target Guard availability" in unavailable_plan["next_action"], unavailable_plan
    unavailable_gate = checkpoint_gate_result(
        "long_method",
        {
            "required": True,
            "checkpoint_id": "c-unavailable",
            "adapter": "long_method",
            "production_diff": True,
            "baseline_metrics": baseline,
            "current_metrics": detector_unavailable_current,
            "delta": detector_unavailable.to_dict(),
        },
    )
    assert unavailable_gate is not None, unavailable_gate
    assert (
        unavailable_gate["details"]["reason"]
        == "CURRENT_DETECTOR_UNAVAILABLE"
    ), unavailable_gate
    assert unavailable_gate["outcome"] == "unresolved", unavailable_gate

    parse_unresolved_current = {
        **detector_unavailable_current,
        "witness": [{
            "role": "analysis_error",
            "message": "SCOPED_SOURCE_PARSE_UNRESOLVED",
        }],
    }
    parse_unresolved = evaluate_checkpoint_contract(
        baseline,
        parse_unresolved_current,
        has_production_diff=True,
    )
    assert parse_unresolved.reason == "CURRENT_SOURCE_PARSE_UNRESOLVED", (
        parse_unresolved
    )
    parse_plan = build_resolution_plan(
        "long_method",
        finding_contract={
            "finding_id": "parse-unresolved",
            "entity_identity": {"method": "target"},
        },
        baseline_metrics=baseline,
        current_metrics=parse_unresolved_current,
        delta=parse_unresolved.to_dict(),
    )
    assert parse_plan["detector_blocker"] == "CURRENT_SOURCE_PARSE_UNRESOLVED", (
        parse_plan
    )
    assert "syntax error introduced by the latest production edit" in parse_plan[
        "next_action"
    ], parse_plan
    parse_gate = checkpoint_gate_result(
        "long_method",
        {
            "required": True,
            "current_metrics": parse_unresolved_current,
            "delta": parse_unresolved.to_dict(),
        },
    )
    assert parse_gate is not None, parse_gate
    assert parse_gate["details"]["reason"] == "CURRENT_SOURCE_PARSE_UNRESOLVED", (
        parse_gate
    )

    lineage_unresolved_current = {
        **detector_unavailable_current,
        "guard_failure_reason": "TARGET_LINEAGE_UNRESOLVED",
    }
    lineage_unresolved = evaluate_checkpoint_contract(
        baseline,
        lineage_unresolved_current,
        has_production_diff=True,
    )
    assert lineage_unresolved.reason == "TARGET_LINEAGE_UNRESOLVED", (
        lineage_unresolved
    )
    lineage_plan = build_resolution_plan(
        "long_parameter_list",
        finding_contract={
            "finding_id": "lineage-unresolved",
            "entity_identity": {"method": "target"},
        },
        baseline_metrics=baseline,
        current_metrics=lineage_unresolved_current,
        delta=lineage_unresolved.to_dict(),
    )
    assert lineage_plan["detector_blocker"] == "TARGET_LINEAGE_UNRESOLVED", (
        lineage_plan
    )
    assert "unique GumTree successor" in lineage_plan["next_action"], lineage_plan
    lineage_gate = checkpoint_gate_result(
        "long_parameter_list",
        {
            "required": True,
            "current_metrics": lineage_unresolved_current,
            "delta": lineage_unresolved.to_dict(),
        },
    )
    assert lineage_gate is not None, lineage_gate
    assert lineage_gate["details"]["reason"] == "TARGET_LINEAGE_UNRESOLVED", (
        lineage_gate
    )

    ambiguous_current = {
        "ok": True,
        "candidate_count": 2,
        "finding_present": False,
        "objectives": {"primary": 0, "secondary": 0},
    }
    ambiguous = evaluate_checkpoint_contract(
        baseline,
        ambiguous_current,
        has_production_diff=True,
    )
    assert ambiguous.reason == "TARGET_AMBIGUOUS" and not ambiguous.metric_progress, ambiguous
    ambiguous_gate = checkpoint_gate_result(
        "long_method",
        {
            "required": True,
            "checkpoint_id": "c-ambiguous",
            "adapter": "long_method",
            "production_diff": True,
            "baseline_metrics": baseline,
            "current_metrics": ambiguous_current,
            "delta": ambiguous.to_dict(),
        },
    )
    assert ambiguous_gate is not None, ambiguous_gate
    assert ambiguous_gate["details"]["reason"] == "TARGET_AMBIGUOUS", ambiguous_gate
    assert ambiguous_gate["outcome"] == "unresolved", ambiguous_gate
    ambiguous_plan = build_resolution_plan(
        "long_method",
        finding_contract={"finding_id": "ambiguous", "entity_identity": {"method": "target"}},
        baseline_metrics=baseline,
        current_metrics=ambiguous_current,
        delta=ambiguous.to_dict(),
    )
    assert ambiguous_plan["resolved"] is False, ambiguous_plan
    assert ambiguous_plan["detector_blocker"] == "TARGET_AMBIGUOUS", ambiguous_plan

    # target_missing is a measurement failure, not a reduction: for every
    # smell except the absence-goal pair it must fail closed.
    missing = {"ok": True, "target_missing": True, "objectives": {"primary": 0, "secondary": 0}}
    for smell in sorted(EXPECTED):
        verdict = evaluate_checkpoint_contract(baseline, missing, has_production_diff=True, smell=smell)
        assert verdict.reason == "TARGET_NOT_LOCATED" and not verdict.metric_progress, (smell, verdict.reason)
    for smell in ("dead_code", "mysterious_name"):
        verdict = evaluate_checkpoint_contract(
            baseline,
            {**missing, "target_absence_allowed": True},
            has_production_diff=True,
            smell=smell,
        )
        assert verdict.reason == "METRIC_PROGRESS" and verdict.metric_progress, (smell, verdict.reason)
    gate = checkpoint_gate_result(
        "long_parameter_list",
        {
            "required": True,
            "checkpoint_id": "c002",
            "adapter": "long_parameter_list",
            "current_metrics": {
                **missing,
                "candidate_count": 0,
                "finding_present": False,
            },
            "delta": evaluate_checkpoint_contract(
                baseline, missing, has_production_diff=True, smell="long_parameter_list"
            ).to_dict(),
        },
    )
    # Target continuity remains diagnostic once the authoritative detector has
    # explicitly reported that the frozen finding is absent.
    assert gate is None, gate

    for smell in sorted(EXPECTED):
        checkpoint = {
            "required": True,
            "checkpoint_id": "c001",
            "adapter": smell,
            "production_diff": False,
            "baseline_metrics": baseline,
            "current_metrics": {
                **baseline,
                "candidate_count": 0,
                "finding_present": False,
            },
            "delta": unchanged.to_dict(),
        }
        assert checkpoint_gate_result(smell, checkpoint) is None, checkpoint

    feedback = checkpoint_feedback_highlights({
        "required": True,
        "delta": evaluate_checkpoint_contract(
            baseline,
            {"ok": True, "objectives": {"primary": 9, "secondary": 3}},
            has_production_diff=True,
        ).to_dict() | {"has_production_diff": True},
    })
    assert feedback == [
        "CHECKPOINT reason=METRIC_PROGRESS production_diff=true metric_progress=true",
        "CHECKPOINT_OBJECTIVES primary:10->9(reduction=1); secondary:3->3(reduction=0)",
    ], feedback

    assert checkpoint_feedback_highlights(None) == []

    feature_current = {
        "ok": True,
        "finding_present": True,
        "objectives": {"envy_access_diff": 7, "expected_receiver_access": 9},
        "detector_profile": {"finding_min_exclusive": 1},
        "expected_receiver_type": "CanalParameter",
        "expected_receiver_access": 9,
        "receiver_access_worklist": [{
            "file": "src/CanalService.java",
            "line": 42,
            "member": "flowRate",
        }],
    }
    feature_feedback = checkpoint_feedback_highlights({
        "required": True,
        "adapter": "feature_envy",
        "current_metrics": feature_current,
        "resolution_plan": build_resolution_plan(
            "feature_envy",
            finding_contract={"finding_id": "feature", "entity_identity": {"method": "target"}},
            baseline_metrics=feature_current,
        ),
        "delta": evaluate_checkpoint_contract(
            {"ok": True, "objectives": {"envy_access_diff": 7, "expected_receiver_access": 9}},
            {"ok": True, "objectives": {"envy_access_diff": 7, "expected_receiver_access": 9}},
            has_production_diff=True,
        ).to_dict() | {"has_production_diff": True},
    })
    assert "envy_access_diff from 7 to <= 1" in feature_feedback[-1], feature_feedback
    assert "do not force raw receiver access to zero" in feature_feedback[-1], feature_feedback
    assert "src/CanalService.java:42" in feature_feedback[-1], feature_feedback

    java_feature_baseline = {
        "ok": True,
        "objectives": {
            "envy_access_diff": 6,
            "envy_access": 8,
            "self_access": 2,
        },
        "guard_profile": {"language": "java", "smell": "feature_envy"},
    }
    java_feature_component_only = {
        "ok": True,
        "objectives": {
            "envy_access_diff": 6,
            "envy_access": 7,
            "self_access": 1,
        },
        "guard_profile": {"language": "java", "smell": "feature_envy"},
    }
    component_only = evaluate_checkpoint_contract(
        java_feature_baseline,
        java_feature_component_only,
        has_production_diff=True,
        smell="feature_envy",
    )
    assert component_only.metric_progress is False, component_only
    assert component_only.reason == "NO_STRUCTURAL_PROGRESS", component_only

    nonjava_feature_component_only = evaluate_checkpoint_contract(
        {
            **java_feature_baseline,
            "guard_profile": {"language": "cpp", "smell": "feature_envy"},
        },
        {
            **java_feature_component_only,
            "guard_profile": {"language": "cpp", "smell": "feature_envy"},
        },
        has_production_diff=True,
        smell="feature_envy",
    )
    assert nonjava_feature_component_only.metric_progress is True, (
        nonjava_feature_component_only
    )

    clump_current = {
        "ok": True,
        "finding_present": True,
        "objectives": {
            "occurrence_count": 5,
            "class_count": 5,
            "method_name_count": 3,
        },
        "guard_profile": {
            "min_occurrences": 3,
            "min_classes": 3,
            "min_method_names": 2,
        },
        "witness": {
            "occurrences": [
                {
                    "file": f"src/Tile{index}.java",
                    "method": "setTile",
                    "signature": "setTile(Tile, Block, Team)",
                    "begin_line": 40 + index,
                }
                for index in range(1, 6)
            ],
        },
    }
    clump_plan = build_resolution_plan(
        "data_clumps",
        finding_contract={
            "finding_id": "clump",
            "entity_identity": {"group": "int:x|string:y|boolean:z"},
        },
        baseline_metrics=clump_current,
    )
    assert clump_plan["remaining_work_count"] == 5, clump_plan
    assert clump_plan["worklist_complete"] is True, clump_plan
    assert len([
        item
        for item in clump_plan["worklist"]
        if item.get("kind") == "remaining_occurrence"
    ]) == 5, clump_plan
    assert "at least 3 occurrence(s)" in clump_plan["next_action"], clump_plan
    assert "method reference" in clump_plan["next_action"], clump_plan
    for index in range(1, 5):
        assert f"src/Tile{index}.java:{40 + index}" in (
            clump_plan["next_action"]
        ), clump_plan
    assert "src/Tile5.java" not in clump_plan["next_action"], clump_plan
    assert "call smell_verify immediately after completing the next family" in (
        clump_plan["next_action"]
    ), clump_plan
    clump_feedback = checkpoint_feedback_highlights({
        "required": True,
        "adapter": "data_clumps",
        "current_metrics": clump_current,
        "resolution_plan": clump_plan,
        "delta": evaluate_checkpoint_contract(
            {"ok": True, "objectives": {"occurrence_count": 5}},
            {"ok": True, "objectives": {"occurrence_count": 5}},
            has_production_diff=True,
        ).to_dict() | {"has_production_diff": True},
    })
    assert "migrate at least 3 occurrence(s) from the frozen group" in (
        clump_feedback[-1]
    ), clump_feedback
    assert "src/Tile4.java:44" in clump_feedback[-1], clump_feedback
    assert "src/Tile5.java" not in clump_feedback[-1], clump_feedback
    assert any(
        "CHECKPOINT_RESIDUAL " in item
        and "remaining=5" in item
        and "src/Tile1.java:41" in item
        for item in clump_feedback
    ), clump_feedback

    # Data Clumps residual diagnostics no longer form a second generic
    # semantic gate after the frozen detector reports the finding absent.
    empty_violation_clump = evaluate_checkpoint_contract(
        {
            "ok": True,
            "finding_present": True,
            "objectives": {"occurrence_count": 5},
        },
        {
            "ok": True,
            "finding_present": False,
            "objectives": {"occurrence_count": 2},
            "guard_violations": [],
            "continuity_ok": True,
            "continuity_occurrence_count": 4,
            "passing_max": 2,
            "continuity_occurrences": [
                {"file": "src/Residual.c", "method": "apply"},
            ],
        },
        has_production_diff=True,
        smell="data_clumps",
    )
    assert empty_violation_clump.reason == "METRIC_PROGRESS", (
        empty_violation_clump
    )
    assert empty_violation_clump.semantic_contract_delta == {
        "applicable": False,
        "regressions": [],
    }, empty_violation_clump

    # A Guard provider that declares an authoritative semantic closure must
    # not be forced through a second smell-specific evidence contract owned by
    # the generic checkpoint layer.  Java Guard v5 deliberately emits bounded
    # target/impact-cone evidence instead of project-wide finding catalogs.
    java_feature_envy_closure = evaluate_checkpoint_contract(
        {
            "ok": True,
            "finding_present": True,
            "objectives": {"envy_access_diff": 8},
            "detector_profile": {
                "language": "java",
                "reject_finding_relocation_in_impact_cone": True,
            },
            "semantic_closure": {
                "contract_id": "java-target-guard/feature_envy/closure-v1",
                "status": "passed",
                "violations": [],
            },
        },
        {
            "ok": True,
            "finding_present": False,
            "objectives": {"envy_access_diff": 0},
            "detector_profile": {
                "language": "java",
                "reject_finding_relocation_in_impact_cone": True,
            },
            "semantic_closure": {
                "contract_id": "java-target-guard/feature_envy/closure-v1",
                "status": "passed",
                "violations": [],
            },
        },
        has_production_diff=True,
        smell="feature_envy",
    )
    assert java_feature_envy_closure.reason == "METRIC_PROGRESS", (
        java_feature_envy_closure
    )
    assert java_feature_envy_closure.semantic_contract_preserved is True, (
        java_feature_envy_closure
    )

    unavailable_java_closure = evaluate_checkpoint_contract(
        {
            "ok": True,
            "finding_present": True,
            "objectives": {"envy_access_diff": 8},
            "detector_profile": {
                "language": "java",
                "reject_finding_relocation_in_impact_cone": True,
            },
            "semantic_closure": {
                "contract_id": "java-target-guard/feature_envy/closure-v1",
                "status": "passed",
                "violations": [],
            },
        },
        {
            "ok": True,
            "finding_present": False,
            "objectives": {"envy_access_diff": 0},
            "detector_profile": {
                "language": "java",
                "reject_finding_relocation_in_impact_cone": True,
            },
            "semantic_closure": {
                "contract_id": "java-target-guard/feature_envy/closure-v1",
                "status": "unavailable",
                "violations": [],
            },
        },
        has_production_diff=True,
        smell="feature_envy",
    )
    assert unavailable_java_closure.reason == "GUARD_CONTRACT_UNAVAILABLE", (
        unavailable_java_closure
    )

    legacy_partial_feedback = checkpoint_feedback_highlights({
        "required": True,
        "adapter": "data_clumps",
        "current_is_best_partial": True,
        "best_partial": {
            "checkpoint_id": "c003",
            "smell_guard_success": False,
            "build_test_success": True,
            "production_patch": ".smell-artifacts/checkpoints/task/c003-verify/production.patch",
        },
        "current_metrics": {"objectives": {"occurrence_count": 3}},
        "delta": evaluate_checkpoint_contract(
            {"ok": True, "objectives": {"occurrence_count": 6}},
            {"ok": True, "objectives": {"occurrence_count": 3}},
            has_production_diff=True,
        ).to_dict() | {"has_production_diff": True},
    })
    assert not any("BEST_PARTIAL" in line for line in legacy_partial_feedback), (
        legacy_partial_feedback
    )

    legacy_regressed_feedback = checkpoint_feedback_highlights({
        "required": True,
        "adapter": "data_clumps",
        "regressed_from_best_partial": True,
        "best_partial": {
            "checkpoint_id": "c003",
            "smell_guard_success": True,
            "build_test_success": False,
            "production_patch": ".smell-artifacts/checkpoints/task/c003-verify/production.patch",
        },
        "current_metrics": {"objectives": {"occurrence_count": 4}},
        "delta": evaluate_checkpoint_contract(
            {"ok": True, "objectives": {"occurrence_count": 6}},
            {"ok": True, "objectives": {"occurrence_count": 4}},
            has_production_diff=True,
        ).to_dict() | {"has_production_diff": True},
    })
    assert not any("BEST_PARTIAL" in line for line in legacy_regressed_feedback), (
        legacy_regressed_feedback
    )

    # Historical IMPROVED payloads must not reactivate metric-ranked recovery
    # state in a current checkpoint manifest or task-state file.
    with tempfile.TemporaryDirectory(prefix="checkpoint-legacy-improved-") as temp_dir:
        project = Path(temp_dir)
        location = "Fixture.java:method=target|line=1"
        task_root = checkpoint_task_root(project, "long_method", location)
        verify_dir = task_root / "c001-verify"
        verify_dir.mkdir(parents=True)
        (verify_dir / "manifest.json").write_text(
            json.dumps({
                "checkpoint_id": "c001",
                "production_diff": True,
                "current_metrics": {"objectives": {"primary": 5}},
                "delta": {
                    "metric_progress": True,
                    "target_missing": False,
                    "objectives": {"primary": {"relative_reduction": 0.5}},
                },
            }),
            encoding="utf-8",
        )
        (task_root / "task-state.json").write_text(
            json.dumps({"latest": "c001", "next_sequence": 2}),
            encoding="utf-8",
        )
        legacy_improved = finalize_checkpoint(
            project,
            "long_method",
            location,
            "c001",
            {
                "success": False,
                "accepted": False,
                "progress": True,
                "resolution": "improved",
                "status": "IMPROVED",
                "smell_guard": {"success": False},
                "build_test_guard": {"success": True},
            },
        )
        assert legacy_improved is not None, legacy_improved
        assert legacy_improved["accepted"] is False, legacy_improved
        assert legacy_improved["restorable"] is False, legacy_improved
        for legacy_key in (
            "best_partial",
            "best_partial_eligible",
            "current_is_best_partial",
            "regressed_from_best_partial",
        ):
            assert legacy_key not in legacy_improved, legacy_improved
        legacy_state = json.loads(
            (task_root / "task-state.json").read_text(encoding="utf-8")
        )
        assert "best_partial" not in legacy_state, legacy_state

        accepted_checkpoint = finalize_checkpoint(
            project,
            "long_method",
            location,
            "c001",
            {
                "success": True,
                "accepted": True,
                "progress": True,
                "resolution": "resolved",
                "status": "PASS",
                "smell_guard": {"success": True},
                "build_test_guard": {"success": True},
            },
        )
        assert accepted_checkpoint is not None, accepted_checkpoint
        assert accepted_checkpoint["best_checkpoint"] is True, accepted_checkpoint
        assert accepted_checkpoint["restorable"] is True, accepted_checkpoint
        accepted_state = json.loads(
            (task_root / "task-state.json").read_text(encoding="utf-8")
        )
        assert accepted_state["best"] == "c001", accepted_state

    # A legacy caller cannot turn success/smell_guard into an implicit resolved
    # checkpoint. finalize must retain the audit record but make it neither best
    # nor restorable when the explicit resolution state is absent.
    with tempfile.TemporaryDirectory(prefix="checkpoint-resolution-") as temp_dir:
        project = Path(temp_dir)
        location = "Fixture.java:method=target|line=1"
        task_root = checkpoint_task_root(project, "long_method", location)
        verify_dir = task_root / "c001-verify"
        verify_dir.mkdir(parents=True)
        (verify_dir / "manifest.json").write_text(
            json.dumps({
                "checkpoint_id": "c001",
                "production_diff": True,
                "current_metrics": {"objectives": {"primary": 1}},
                "delta": {
                    "metric_progress": True,
                    "target_missing": False,
                    "objectives": {
                        "primary": {"relative_reduction": 0.9},
                    },
                },
            }),
            encoding="utf-8",
        )
        (task_root / "task-state.json").write_text(
            json.dumps({"latest": "c001", "next_sequence": 2}),
            encoding="utf-8",
        )
        finalized = finalize_checkpoint(
            project,
            "long_method",
            location,
            "c001",
            {
                "success": True,
                "progress": True,
                "status": "PASS",
                "smell_guard": {"success": True},
                "build_test_guard": {"success": True},
            },
        )
        assert finalized is not None, finalized
        assert finalized["resolution"] == "", finalized
        assert finalized["accepted"] is False, finalized
        assert finalized["best_checkpoint"] is False, finalized
        assert "best_partial_eligible" not in finalized, finalized
        assert finalized["restorable"] is False, finalized

        # A Java checkpoint cannot become accepted from a superficially
        # resolved payload that omitted its mandatory behavior gate.
        (verify_dir / "manifest.json").write_text(
            json.dumps({
                "checkpoint_id": "c001",
                "production_diff": True,
                "finding_contract": {
                    "detector_profile": {"language": "java"},
                },
                "current_metrics": {"objectives": {"primary": 0}},
                "delta": {
                    "metric_progress": True,
                    "target_missing": False,
                    "objectives": {"primary": {"relative_reduction": 1.0}},
                },
            }),
            encoding="utf-8",
        )
        no_behavior_gate = finalize_checkpoint(
            project,
            "long_method",
            location,
            "c001",
            {
                "success": True,
                "accepted": True,
                "progress": True,
                "resolution": "resolved",
                "status": "PASS",
                "smell_guard": {"success": True},
                "build_test_guard": None,
            },
        )
        assert no_behavior_gate is not None, no_behavior_gate
        assert no_behavior_gate["accepted"] is False, no_behavior_gate
        assert no_behavior_gate["restorable"] is False, no_behavior_gate

    _check_large_clone_failure_pack_is_bounded()

    failure_pack = _build_failure_pack({
        "status": "SMELL_GUARD_FAILED",
        "smell_guard": {
            "success": False,
            "outcome": "remains",
            "results": [{
                "type": "long_method",
                "success": False,
                "outcome": "remains",
                "message": (
                    "long_method guard: Java AST still reports a/very/long/path/to/Example.java#get "
                    "with enough explanatory context to require compacting while preserving the "
                    "actionable suffix AST-NCSS 61 (threshold 60)."
                ),
            }],
        },
        "checkpoint": {
            "required": True,
            "delta": evaluate_checkpoint_contract(
                baseline,
                {"ok": True, "objectives": {"primary": 9, "secondary": 3}},
                has_production_diff=True,
            ).to_dict() | {"has_production_diff": True},
        },
    }, {})
    highlights = failure_pack["highlights"]
    assert highlights[0].startswith("GUARD_TARGET long_method guard:"), highlights
    assert highlights[0].endswith("AST-NCSS 61 (threshold 60)."), highlights
    assert len(highlights[0]) <= 190, highlights
    assert highlights[1:3] == feedback, failure_pack

    structural_pack = _build_failure_pack({
        "status": "SMELL_GUARD_FAILED",
        "smell_guard": {
            "success": False,
            "outcome": "remains",
            "results": [{
                "type": "refused_bequest",
                "success": False,
                "outcome": "remains",
                "message": (
                    "refused_bequest guard: the reported parent capability is still "
                    "inherited and still exposes the target method."
                ),
                "details": {
                    "structural_expectation": "capability_split",
                    "capability_profile": {
                        "ok": True,
                        "target_class": "example.ReadOnlyPacket",
                        "method": "toBytes",
                        "reported_parent": "Packet",
                        "inherits_reported_parent": True,
                        "child_declares_target": True,
                        "parent_declares_target": True,
                        "capability_split_satisfied": False,
                    },
                },
            }],
        },
    }, {})
    assert structural_pack["failure_category"] == "SMELL_GUARD_FAILED", structural_pack
    assert structural_pack["failure_group"] == "smell", structural_pack
    assert structural_pack["retryable"] is True, structural_pack
    assert structural_pack["failure_owner"] == "model", structural_pack
    assert structural_pack["retryable_by_model"] is True, structural_pack
    assert structural_pack["highlights"][0].startswith(
        "GUARD_TARGET refused_bequest guard:"
    ), structural_pack
    assert "continue the refactoring" in structural_pack["recommendations"][0], structural_pack

    cpp_data_clumps_build_pack = _build_failure_pack({
        "status": "BUILD_FAILED",
        "smell_guard": {
            "success": True,
            "outcome": "passed",
            "results": [{
                "type": "data_clumps",
                "success": True,
                "outcome": "passed",
                "message": "the frozen data-clumps finding is absent",
            }],
        },
        "build_test_guard": {
            "success": False,
            "details": {
                "build": {
                    "success": False,
                    "status": "fail",
                    "summary_text": "too many arguments to migrated callable",
                },
            },
        },
        "checkpoint": {
            "required": True,
            "resolution_plan": {
                "smell": "data_clumps",
                "language": "cpp",
                "finding_present": False,
                "metric_budget": [],
                "next_action": (
                    "preserve the resolved parameter-object declarations and "
                    "migrate every compiler-reported old-argument caller"
                ),
            },
        },
    }, {}, smell="data_clumps")
    assert cpp_data_clumps_build_pack["failure_category"] == (
        "BUILD_COMPILE_ERROR"
    ), cpp_data_clumps_build_pack
    assert "old-argument caller" in cpp_data_clumps_build_pack["next_action"], (
        cpp_data_clumps_build_pack
    )
    assert cpp_data_clumps_build_pack["repair_contract"][
        "prefer_narrow_fix"
    ] is False, cpp_data_clumps_build_pack

    with tempfile.TemporaryDirectory(prefix="cpp-data-clumps-gmock-") as temp_dir:
        # Compiler guidance is scoped; a real test failure must not be told to
        # change declarations, and unrelated language routes retain their policy.
        for language in ("java", "python", "c", "cpp"):
            for smell in ("long_method", "feature_envy"):
                metrics = {
                    "ok": True, "finding_present": False,
                    "detector_profile": {"language": language},
                }
                plan = build_resolution_plan(smell, finding_contract={}, baseline_metrics=metrics)
                for stage in ("build", "test"):
                    scoped = (language, smell) in {("c", "long_method"), ("cpp", "feature_envy")}
                    payload = {
                        "status": "BUILD_FAILED" if stage == "build" else "TEST_FAILED",
                        "smell_guard": {"success": True, "outcome": "passed", "results": []},
                        "build_test_guard": {"success": False, "details": {
                            "build": {"success": stage != "build", "status": "fail" if stage == "build" else "ok"},
                            "test": {"success": False, "status": "fail"} if stage == "test" else None,
                        }},
                        "checkpoint": {"required": True, "resolution_plan": plan},
                    }
                    pack = _build_failure_pack(payload, {}, smell=smell)
                    assert pack["failure_group"] == ("compile" if stage == "build" else "test"), pack
                    assert pack["retryable"] is True, pack
                    assert pack["repair_contract"]["prefer_narrow_fix"] is True, pack
                    assert pack["next_action"] == (plan["next_action"] if scoped and stage == "build" else ""), pack
                    if scoped and stage == "build":
                        assert "first compiler error" in pack["next_action"], pack

        test_log = Path(temp_dir) / "test.log"
        gmock_block = """unknown file: Failure
Unexpected mock function call - returning directly.
    Function call: OnSequenceStart(NodeInfo{\"?\", 0, EmitterStyle::Block})
Google Mock tried the following 1 expectation, but it didn't match:
src/singledocparser_test.cpp:39: EXPECT_CALL(handler, OnSequenceStart(_, NodeInfo{\"?\", 0, EmitterStyle::Block}))
  Expected arg #1: is equal to NodeInfo{\"?\", 0, EmitterStyle::Block}
           Actual: NodeInfo{\"?\", 0, EmitterStyle::Flow}
"""
        test_log.write_text(
            "runner prelude\n"
            + gmock_block
            + ("unrelated trailing test output\n" * 2000),
            encoding="utf-8",
        )

        def gmock_failure_pack(language: str, smell: str) -> dict[str, object]:
            return _build_failure_pack({
                "status": "TEST_FAILED",
                "smell_guard": {
                    "success": True,
                    "outcome": "passed",
                    "results": [],
                },
                "build_test_guard": {
                    "success": False,
                    "details": {
                        "build": {"success": True, "status": "passed"},
                        "test": {
                            "success": False,
                            "status": "fail",
                            "returncode": 1,
                            "summary_text": "test suite failed",
                        },
                    },
                },
                "checkpoint": {
                    "required": True,
                    "resolution_plan": {
                        "smell": smell,
                        "language": language,
                        "finding_present": False,
                        "metric_budget": [],
                    },
                },
            }, {"test_log": str(test_log)}, smell=smell)

        cpp_data_clumps_gmock_pack = gmock_failure_pack("cpp", "data_clumps")
        gmock_highlights = [
            item
            for item in cpp_data_clumps_gmock_pack["highlights"]
            if item.startswith("GTEST_GMOCK ")
        ]
        assert len(gmock_highlights) == 1, cpp_data_clumps_gmock_pack
        assert "Unexpected mock function call" in gmock_highlights[0], gmock_highlights
        assert "EXPECT_CALL" in gmock_highlights[0], gmock_highlights
        assert "Expected arg #1" in gmock_highlights[0], gmock_highlights
        assert "Actual:" in gmock_highlights[0], gmock_highlights
        assert "Keep wildcards unconstrained" in cpp_data_clumps_gmock_pack["next_action"], cpp_data_clumps_gmock_pack
        assert "repair production behavior" in cpp_data_clumps_gmock_pack["next_action"], cpp_data_clumps_gmock_pack
        assert cpp_data_clumps_gmock_pack["failure_category"] == "TEST_BEHAVIOR_REGRESSION", cpp_data_clumps_gmock_pack
        assert len(cpp_data_clumps_gmock_pack["highlights"]) <= _MAX_FAILURE_HIGHLIGHTS
        assert all(
            len(item) <= _MAX_FAILURE_HIGHLIGHT_CHARS
            for item in cpp_data_clumps_gmock_pack["highlights"]
        ), cpp_data_clumps_gmock_pack
        for control_language, control_smell in (
            ("cpp", "feature_envy"),
            ("c", "data_clumps"),
            ("java", "data_clumps"),
        ):
            control_pack = gmock_failure_pack(control_language, control_smell)
            assert control_pack["next_action"] == "", control_pack
            assert not any(
                item.startswith("GTEST_GMOCK ")
                for item in control_pack["highlights"]
            ), (control_language, control_smell, control_pack)

        # No mock expectation in the diagnostic: retain normal behavior repair,
        # rather than suggesting a test signature/matcher edit for any failure.
        test_log.write_text("process terminated with Segmentation fault\n", encoding="utf-8")
        assert gmock_failure_pack("cpp", "data_clumps")["next_action"] == ""

    java_data_clumps_build_pack = _build_failure_pack({
        "status": "BUILD_FAILED",
        "smell_guard": {
            "success": True,
            "outcome": "passed",
            "results": [],
        },
        "build_test_guard": {
            "success": False,
            "details": {
                "build": {
                    "success": False,
                    "status": "fail",
                    "summary_text": "cannot find symbol",
                },
            },
        },
        "checkpoint": {
            "required": True,
            "resolution_plan": {
                "smell": "data_clumps",
                "finding_present": False,
                "metric_budget": [],
                "next_action": "java control action",
            },
            "finding_contract": {
                "detector_profile": {"language": "java"},
            },
        },
    }, {}, smell="data_clumps")
    assert java_data_clumps_build_pack["next_action"] == "", (
        java_data_clumps_build_pack
    )
    assert java_data_clumps_build_pack["repair_contract"][
        "prefer_narrow_fix"
    ] is True, java_data_clumps_build_pack

    c_lpl_build_pack = _build_failure_pack({
        "status": "BUILD_FAILED",
        "smell_guard": {
            "success": True,
            "outcome": "passed",
            "results": [],
        },
        "build_test_guard": {
            "success": False,
            "details": {
                "build": {
                    "success": False,
                    "status": "fail",
                    "summary_text": "too many arguments to migrated function",
                },
            },
        },
        "checkpoint": {
            "required": True,
            "resolution_plan": {
                "smell": "long_parameter_list",
                "language": "c",
                "finding_present": False,
                "metric_budget": [],
                "next_action": (
                    "preserve the parameter object and migrate every "
                    "compiler-reported old-argument caller"
                ),
            },
        },
    }, {}, smell="long_parameter_list")
    assert c_lpl_build_pack["failure_category"] == "BUILD_COMPILE_ERROR", (
        c_lpl_build_pack
    )
    assert "old-argument caller" in c_lpl_build_pack["next_action"], (
        c_lpl_build_pack
    )
    assert c_lpl_build_pack["repair_contract"]["prefer_narrow_fix"] is False, (
        c_lpl_build_pack
    )

    java_lpl_build_pack = _build_failure_pack({
        "status": "BUILD_FAILED",
        "smell_guard": {
            "success": True,
            "outcome": "passed",
            "results": [],
        },
        "build_test_guard": {
            "success": False,
            "details": {
                "build": {
                    "success": False,
                    "status": "fail",
                    "summary_text": "cannot find symbol",
                },
            },
        },
        "checkpoint": {
            "required": True,
            "resolution_plan": {
                "smell": "long_parameter_list",
                "finding_present": False,
                "metric_budget": [],
                "next_action": "java control action",
            },
            "finding_contract": {
                "detector_profile": {"language": "java"},
            },
        },
    }, {}, smell="long_parameter_list")
    assert java_lpl_build_pack["next_action"] == "", java_lpl_build_pack
    assert java_lpl_build_pack["repair_contract"][
        "prefer_narrow_fix"
    ] is True, java_lpl_build_pack

    unavailable_contract_pack = _build_failure_pack({
        "status": "GUARD_CONTRACT_UNAVAILABLE",
        "smell_guard": {
            "success": False,
            "outcome": "unresolved",
            "results": [{
                "type": "feature_envy",
                "success": False,
                "outcome": "unresolved",
                "message": "the Guard provider could not produce its semantic closure",
                "details": {
                    "detector": "checkpoint_contract",
                    "reason": "GUARD_CONTRACT_UNAVAILABLE",
                    "outcome": "unresolved",
                },
            }],
        },
        "checkpoint": {
            "required": True,
            "delta": {
                "reason": "GUARD_CONTRACT_UNAVAILABLE",
                "metric_progress": False,
                "semantic_contract_preserved": False,
            },
        },
    }, {})
    assert unavailable_contract_pack["failure_category"] == (
        "GUARD_CONTRACT_UNAVAILABLE"
    ), unavailable_contract_pack
    assert unavailable_contract_pack["failure_owner"] == "controller", (
        unavailable_contract_pack
    )
    assert unavailable_contract_pack["retryable"] is False, (
        unavailable_contract_pack
    )
    assert unavailable_contract_pack["retryable_by_model"] is False, (
        unavailable_contract_pack
    )

    java_config_pack = _build_failure_pack({
        "status": "JAVA_VERIFICATION_CONTRACT_INVALID",
        "smell_guard": {
            "success": True,
            "outcome": "passed",
            "failure_count": 0,
            "unresolved_count": 0,
            "results": [],
        },
        "build_test_guard": {
            "success": False,
            "reason": "JAVA_VERIFICATION_CONTRACT_INVALID",
            "details": {"build": None, "test": None, "sample_test": None},
        },
    }, {})
    assert java_config_pack["failure_category"] == (
        "JAVA_VERIFICATION_CONTRACT_INVALID"
    ), java_config_pack
    assert java_config_pack["failure_group"] == "", java_config_pack
    assert java_config_pack["failure_owner"] == "controller", java_config_pack
    assert java_config_pack["retryable_by_model"] is False, java_config_pack

    invalid_test_evidence_pack = _build_failure_pack({
        "status": "SAMPLE_TEST_FAILED",
        "build_test_guard": {
            "success": False,
            "details": {
                "test": {
                    "success": False,
                    "status": "test_not_executed",
                    "returncode": 0,
                    "failure_highlights": [
                        "Pinned sample test location does not identify a test class.",
                    ],
                },
            },
        },
    }, {})
    assert invalid_test_evidence_pack["failure_category"] == "SAMPLE_TEST_EVIDENCE_INVALID", (
        invalid_test_evidence_pack
    )
    assert invalid_test_evidence_pack["failure_group"] == "", invalid_test_evidence_pack
    assert invalid_test_evidence_pack["retryable"] is False, invalid_test_evidence_pack

    smell_before_invalid_test_pack = _build_failure_pack({
        "status": "SAMPLE_TEST_FAILED",
        "smell_guard": {
            "success": False,
            "outcome": "remains",
            "results": [{
                "type": "code_clone_type1",
                "success": False,
                "outcome": "remains",
                "message": "code clone helpers are still duplicated.",
            }],
        },
        "build_test_guard": {
            "success": False,
            "details": {
                "test": {
                    "success": False,
                    "status": "test_not_executed",
                    "returncode": 0,
                    "failure_highlights": [
                        "Pinned sample test location does not identify a test class.",
                    ],
                },
            },
        },
    }, {})
    assert smell_before_invalid_test_pack["failure_category"] == "SMELL_GUARD_FAILED", (
        smell_before_invalid_test_pack
    )
    assert smell_before_invalid_test_pack["retryable"] is True, smell_before_invalid_test_pack

    checkpoint_only_structural_pack = _build_failure_pack({
        "status": "CURRENT_DETECTOR_UNAVAILABLE",
        "smell_guard": {
            "success": False,
            "outcome": "unresolved",
            "results": [{
                "type": "refused_bequest",
                "success": False,
                "outcome": "unresolved",
                "message": (
                    "refused_bequest checkpoint contract: the current detector "
                    "could not evaluate the frozen finding."
                ),
                "details": {
                    "detector": "checkpoint_contract",
                    "reason": "CURRENT_DETECTOR_UNAVAILABLE",
                    "outcome": "unresolved",
                },
            }],
        },
    }, {}, smell="refused_bequest", evidence=(
        "parents=IPacket; structural_expectation=capability_split; "
        "refactor_path=split_readable_packets_from_writable_packets"
    ))
    assert checkpoint_only_structural_pack["failure_category"] == "CURRENT_DETECTOR_UNAVAILABLE", (
        checkpoint_only_structural_pack
    )
    assert checkpoint_only_structural_pack["failure_group"] == "", (
        checkpoint_only_structural_pack
    )

    print(
        f"checkpoint-contract-self-check PASS smells={len(EXPECTED)} "
        "finding_absent=PASS finding_remains=FAIL unavailable=UNRESOLVED feedback=PASS"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
