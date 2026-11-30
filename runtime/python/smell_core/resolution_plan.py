"""Source-derived resolution plans for checkpoint-backed smell repairs.

The target Guard remains the sole authority for whether the supplied target
still has the requested smell. This module turns the Guard/checkpoint snapshot into an executable
worklist for the repair loop.  It never reads dataset evidence, oracle labels,
or tests, and it never provides a weaker fallback verdict.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence


RESOLUTION_PLAN_VERSION = 4
SOURCE_GUARD_FEEDBACK_SCHEMA = "smell.source-guard-feedback/v1"
_SOURCE_GUARD_FEEDBACK_TEXT_LIMIT = 512
_JAVA_FEATURE_ENVY_FEEDBACK_TEXT_LIMIT = 1400
_JAVA_FEATURE_ENVY_ACCESS_PREVIEW_LIMIT = 8
_JAVA_FEATURE_ENVY_EXPRESSION_LIMIT = 80
_SOURCE_GUARD_BLOCKER_CODE_LIMIT = 8


_SOURCE_GUARD_CONTRACT_ACTIONS: dict[str, str] = {
    "TARGET_SYNTAX_RECOVERY_REGRESSION": (
        "restore valid syntax and target parseability at the reported source "
        "locations before further metric work; do not continue structural "
        "extraction while the frozen target is syntactically invalid"
    ),
    "CLONE_TARGET_DECLARATION_IDENTITY_FAILED": (
        "restore every frozen clone target declaration at its original owner "
        "and signature as a thin wrapper over one shared implementation; do "
        "not delete, rename, or move a frozen declaration"
    ),
    "TARGET_NOT_LOCATED": (
        "restore or re-anchor the frozen target declaration at its original "
        "identity; target disappearance is not resolution; obtain one "
        "unambiguous current target match before continuing"
    ),
    "CURRENT_DETECTOR_UNAVAILABLE": (
        "restore source parseability and target Guard availability, then "
        "obtain one valid current snapshot before making further refactoring "
        "edits"
    ),
    "CURRENT_SOURCE_PARSE_UNRESOLVED": (
        "repair the syntax error introduced by the latest production edit, "
        "preserve the intended extraction, and call smell_verify again"
    ),
    "TARGET_LINEAGE_UNRESOLVED": (
        "preserve one unique GumTree successor with the frozen declaration's "
        "allowed identity transition, then call smell_verify again"
    ),
    "MN_REFERENCE_CLOSURE_MISMATCH": (
        "complete the rename across the frozen symbol's full production "
        "reference closure so no stale old-name reference remains; preserve "
        "declaration and container continuity"
    ),
    "MN_STALE_REFERENCE_REMAINS": (
        "complete the rename across the frozen symbol's full production "
        "reference closure so no stale old-name reference remains; preserve "
        "declaration and container continuity"
    ),
    "parameter_group_continuity_unavailable": (
        "restore or re-anchor every frozen parameter-group occurrence and "
        "provide verifiable same-owner and same-file successor lineage; do "
        "not treat an unlocatable group as removed"
    ),
    "CPP_PURE_VIRTUAL_ABI_CHANGED": (
        "restore the original pure-virtual declaration, signature, and vtable "
        "slot; keep any parameter-object API additive behind an ABI-compatible "
        "bridge and do not delete or replace the frozen virtual entry"
    ),
}


_PRIMARY_OBJECTIVES: dict[str, tuple[str, ...]] = {
    "long_method": ("ast_ncss",),
    "nested_complexity": ("cognitive_complexity",),
    "long_parameter_list": ("parameter_count",),
    # The product predicate is envy_access_diff > profile.finding_min_exclusive.
    # Raw receiver access is useful as a repair worklist, but it is not a
    # second acceptance objective: a method with foreign=8/self=7 is resolved.
    "feature_envy": ("envy_access_diff",),
    "data_clumps": ("occurrence_count",),
    "code_clone_type1": ("clone_token_count",),
    "god_class": ("nom", "nof", "wmc", "loc", "atfd", "class_loc"),
    "refused_bequest": (
        "refusal_finding_present",
        "rejection_signals",
        "refusal_score",
    ),
    "switch_statements": ("switch_count",),
    "mysterious_name": ("target_suspicious_name_present",),
    "dead_code": ("unused_private_finding_present",),
}


_ROUTE_FAMILIES: dict[str, str] = {
    "long_method": "extract-cohesive-blocks-to-ncss-target",
    "nested_complexity": "reduce-ranked-complexity-hotspots",
    "long_parameter_list": "migrate-signature-closure-without-legacy-delegate",
    "feature_envy": "close-one-receiver-collaboration",
    "data_clumps": "migrate-semantic-occurrence-component",
    "code_clone_type1": "redirect-frozen-pair-to-one-shared-implementation",
    "god_class": "extract-ranked-cohesive-responsibility-clusters",
    "refused_bequest": "migrate-complete-rejection-capability-closure",
    "switch_statements": "remove-all-switches-from-frozen-method",
    "mysterious_name": "rename-frozen-symbol-reference-closure",
    "dead_code": "remove-unused-private-declaration-closure",
}


_FORBIDDEN: dict[str, tuple[str, ...]] = {
    "long_method": ("move or rename unrelated code", "extract a trivial block that leaves AST-NCSS above the product boundary"),
    "nested_complexity": ("cosmetic condition rewrites", "move the same nesting into a new helper without reducing the frozen finding"),
    "long_parameter_list": ("retain the original long signature as a delegate", "construct a holder inside the unchanged long signature"),
    "feature_envy": ("move the finding to another method in the same source owner", "add one getter wrapper per foreign access"),
    "data_clumps": ("retain the old parameter group in a wrapper", "replace typed parameters with Object, map, array, or varargs"),
    "code_clone_type1": ("perturb tokens without deduplicating behavior", "copy or relocate both clone bodies"),
    "god_class": ("rename or replace the reported class", "leave the extracted responsibility duplicated behind wrappers"),
    "refused_bequest": ("move a rejecting stub to an ancestor or sibling", "replace rejection with another placeholder value"),
    "switch_statements": ("hide the switch in a helper", "replace it with an equally large conditional chain"),
    "mysterious_name": ("rename an unrelated symbol", "leave stale production references to the frozen symbol"),
    "dead_code": ("comment out the declaration", "move the unused declaration to another owner"),
}


def build_resolution_plan(
    smell: str,
    *,
    finding_contract: Mapping[str, Any] | None,
    baseline_metrics: Mapping[str, Any] | None,
    current_metrics: Mapping[str, Any] | None = None,
    delta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create one deterministic repair plan from target-Guard snapshots."""
    frozen = dict(finding_contract or {})
    baseline = dict(baseline_metrics or {})
    current = dict(current_metrics or baseline)
    objective_delta = dict((delta or {}).get("objectives") or {})
    objectives = _objective_deficits(
        smell,
        baseline=baseline,
        current=current,
        objective_delta=objective_delta,
    )
    metric_budget = _metric_budget(
        smell,
        current=current,
        objectives=objectives,
    )
    profile = current.get("guard_profile") or current.get("detector_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    language = str(profile.get("language") or "").lower()
    targeted_nonjava_plan = (
        smell in {
            "data_clumps",
            "feature_envy",
            "god_class",
            "long_method",
            "long_parameter_list",
            "nested_complexity",
        }
        and language in {"python", "c", "cpp"}
    )
    targeted_java_feature_envy_plan = (
        smell == "feature_envy" and language == "java"
    )
    minimum_metric_budget = (
        smell == "feature_envy"
        and language in {"python", "c", "cpp"}
    )
    worklist, worklist_total = _worklist(smell, frozen=frozen, current=current)
    next_action = _next_action(smell, current=current, objectives=objectives, worklist=worklist)
    regressions = _semantic_regressions(delta)
    finding_present = current.get(
        "target_smell_present", current.get("finding_present")
    ) is True
    detector_blocker = _current_detector_blocker(current)
    target_unlocated = (
        current.get("target_missing") is True
        and current.get("target_absence_allowed") is not True
        and not (smell == "data_clumps" and finding_present)
    )
    return {
        "version": RESOLUTION_PLAN_VERSION,
        "smell": smell,
        "finding_id": str(frozen.get("target_id") or frozen.get("finding_id") or ""),
        "entity_identity": dict(
            frozen.get("entity_identity")
            if isinstance(frozen.get("entity_identity"), Mapping)
            else current.get("entity_identity")
            if isinstance(current.get("entity_identity"), Mapping)
            else current.get("finding_identity")
            if isinstance(current.get("finding_identity"), Mapping)
            else {}
        ),
        "finding_present": finding_present,
        "resolved": bool(
            not detector_blocker
            and not finding_present
            and not target_unlocated
            and not regressions
        ),
        "route_family": _ROUTE_FAMILIES.get(smell, "close-frozen-finding"),
        "objective_deficits": objectives,
        "metric_budget": metric_budget,
        **(
            {"language": language}
            if targeted_nonjava_plan or targeted_java_feature_envy_plan
            else {}
        ),
        **(
            {"metric_budget_aggregation": "minimum"}
            if minimum_metric_budget
            else {}
        ),
        "worklist": worklist,
        # The prompt receives only a bounded priority batch, while this count
        # is computed from the complete target-Guard snapshot.  Large LPL/RB/DC
        # closures therefore never masquerade as a 16/24/31-item problem.
        "remaining_work_count": (
            (worklist_total or 1)
            if detector_blocker or finding_present or target_unlocated
            else 0
        ),
        "worklist_complete": (
            not detector_blocker
            and (
                not finding_present
                or worklist_total <= sum(
                    1 for item in worklist if item.get("kind") != "frozen_finding"
                )
            )
        ),
        "worklist_artifact": "checkpoint_manifest.current_metrics",
        "semantic_regressions": regressions,
        "target_unlocated": target_unlocated,
        "detector_blocker": detector_blocker,
        "next_action": next_action,
        "forbidden": [
            item.replace("AST-NCSS", "meaningful-line count")
            if smell == "long_method" and language == "c" else item
            for item in _FORBIDDEN.get(smell, ())
        ],
        "authority": "target_guard_and_frozen_checkpoint",
    }


def resolution_plan_next_action(value: Mapping[str, Any] | None) -> str:
    if not isinstance(value, Mapping):
        return ""
    return " ".join(str(value.get("next_action") or "").split())


def build_source_guard_feedback(
    *,
    guard_results: Iterable[Mapping[str, Any]] | None,
    resolution_plan: Mapping[str, Any] | None,
    source_guard_passed: bool | None,
) -> dict[str, Any]:
    """Project one typed, bounded source-Guard decision for every caller.

    Scalar budgets are editing aids, not the Guard verdict.  Once every
    scalar route is below its product boundary, an authoritative structural
    failure must replace the old "reduce the metric" prompt.  Both cheap
    progress checks and full verification use this projection.
    """
    plan = resolution_plan if isinstance(resolution_plan, Mapping) else {}
    metric_budget = _source_guard_metric_budget(plan.get("metric_budget"))
    metric_budget_aggregation = str(
        plan.get("metric_budget_aggregation") or "sum"
    )
    if source_guard_passed is None:
        return {
            "schema_version": SOURCE_GUARD_FEEDBACK_SCHEMA,
            "passed": None,
            "blocker": None,
            "metric_budget": metric_budget,
            "next_action": "",
            "progress_observation": _source_guard_progress_observation(
                metric_budget,
                aggregation=metric_budget_aggregation,
            ),
        }
    if source_guard_passed:
        return {
            "schema_version": SOURCE_GUARD_FEEDBACK_SCHEMA,
            "passed": True,
            "blocker": None,
            "metric_budget": metric_budget,
            "next_action": "",
            "progress_observation": _source_guard_progress_observation(
                metric_budget,
                aggregation=metric_budget_aggregation,
            ),
        }

    failures = [
        item
        for item in (guard_results or ())
        if isinstance(item, Mapping) and item.get("success") is not True
    ]
    first_failure = failures[0] if failures else {}
    guard_type = _source_guard_text(first_failure.get("type"), limit=128)
    message = _source_guard_text(first_failure.get("message"))
    details = (
        first_failure.get("details")
        if isinstance(first_failure.get("details"), Mapping)
        else {}
    )
    reason = _source_guard_text(details.get("reason"), limit=128)
    regression_count, regression_codes = _source_guard_regression_summary(
        plan.get("semantic_regressions")
    )
    detector_blocker = _source_guard_text(
        plan.get("detector_blocker"), limit=128
    )
    target_unlocated = plan.get("target_unlocated") is True
    typed_structural_blocker = bool(
        regression_count
        or detector_blocker
        or target_unlocated
        or reason not in {"", "FINDING_REMAINS", "NO_STRUCTURAL_PROGRESS"}
    )
    pending_budget = bool(
        plan.get("finding_present") is not False
        and any(
            (_source_guard_number(item.get("required_reduction")) or 0.0) > 0
            for item in metric_budget
        )
    )
    if pending_budget and not typed_structural_blocker:
        java_feature_envy = (
            str(plan.get("language") or "") == "java"
            and str(plan.get("smell") or "") == "feature_envy"
        )
        planned_action = _source_guard_text(
            plan.get("next_action"),
            limit=(
                _JAVA_FEATURE_ENVY_FEEDBACK_TEXT_LIMIT
                if java_feature_envy
                else _SOURCE_GUARD_FEEDBACK_TEXT_LIMIT
            ),
        )
        return {
            "schema_version": SOURCE_GUARD_FEEDBACK_SCHEMA,
            "passed": False,
            "blocker": {
                "kind": "metric_budget",
                "code": "SCALAR_GUARD_THRESHOLD_NOT_MET",
                "guard_type": guard_type,
                "message": message,
            },
            "metric_budget": metric_budget,
            "next_action": (
                planned_action
                if (
                    str(plan.get("smell") or "") in {"data_clumps", "god_class"}
                    or (
                        str(plan.get("language") or "") == "java"
                        and str(plan.get("smell") or "") == "feature_envy"
                    )
                    or (
                        str(plan.get("language") or "")
                        in {"python", "c", "cpp"}
                        and str(plan.get("smell") or "")
                        in {
                            "feature_envy",
                            "long_method",
                            "long_parameter_list",
                            "nested_complexity",
                        }
                    )
                )
                and planned_action
                else _source_guard_scalar_next_action(metric_budget)
            ),
            "progress_observation": _source_guard_progress_observation(
                metric_budget,
                aggregation=metric_budget_aggregation,
                blocker_codes=["SCALAR_GUARD_THRESHOLD_NOT_MET"],
            ),
        }

    if regression_codes:
        kind = "semantic_contract"
        code = regression_codes[0]
    elif detector_blocker:
        kind = "detector"
        code = detector_blocker
    elif target_unlocated or reason == "TARGET_NOT_LOCATED":
        kind = "target_identity"
        code = reason or "TARGET_NOT_LOCATED"
    elif reason:
        kind = (
            "semantic_contract"
            if reason == "SEMANTIC_CONTRACT_REGRESSION"
            else "source_guard"
        )
        code = reason
    else:
        kind = "source_guard"
        code = "SOURCE_GUARD_FAILED"

    planned_action = _source_guard_text(plan.get("next_action"))
    contract_action = _source_guard_contract_action(code)
    if metric_budget or typed_structural_blocker:
        next_action = _source_guard_text(
            f"repair source Guard blocker {code}: "
            f"{contract_action or planned_action or 'restore the frozen source contract and verify again'}"
        )
    else:
        # Preserve the historical, safe response for an incomplete Guard
        # result that contains neither a scalar route nor a typed blocker.
        next_action = "restore frozen source Guard"
    return {
        "schema_version": SOURCE_GUARD_FEEDBACK_SCHEMA,
        "passed": False,
        "blocker": {
            "kind": kind,
            "code": code,
            "guard_type": guard_type,
            "message": message,
        },
        "metric_budget": metric_budget,
        "next_action": next_action,
        "progress_observation": _source_guard_progress_observation(
            metric_budget,
            aggregation=metric_budget_aggregation,
            structural_failure_count=(
                regression_count if regression_count else 1
            ),
            blocker_codes=(regression_codes or [code]),
        ),
    }


def _source_guard_scalar_next_action(
    metric_budget: list[dict[str, Any]],
) -> str:
    routes: list[str] = []
    for item in metric_budget:
        boundary_key = (
            "passing_max"
            if "passing_max" in item
            else "passing_exclusive_max"
        )
        routes.append(
            f"metric={item['metric']}, current={item['current']}, "
            f"{boundary_key}={item[boundary_key]}, "
            f"required_reduction={item['required_reduction']}"
        )
    if not routes:
        return "restore frozen source Guard"
    return _source_guard_text(
        "make one narrow production edit that crosses at least one frozen "
        "scalar Guard route: " + "; ".join(routes)
    )


def _source_guard_progress_observation(
    metric_budget: list[dict[str, Any]],
    *,
    aggregation: str = "sum",
    structural_failure_count: int = 0,
    blocker_codes: Iterable[str] = (),
) -> dict[str, Any]:
    reductions = [
        _source_guard_number(item.get("required_reduction")) or 0.0
        for item in metric_budget
    ]
    metric_deficit = (
        min(reductions)
        if aggregation == "minimum" and reductions
        else sum(reductions)
    )
    return {
        "metric_deficit": _compact_number(metric_deficit),
        "structural_failure_count": max(0, structural_failure_count),
        "blocker_codes": _source_guard_code_preview(blocker_codes),
    }


def _source_guard_regression_summary(value: Any) -> tuple[int, list[str]]:
    if not isinstance(value, (list, tuple)):
        return 0, []
    unique_codes: set[str] = set()
    preview: list[str] = []
    for item in value:
        code = " ".join(str(item or "").split())
        if not code or code in unique_codes:
            continue
        unique_codes.add(code)
        if len(preview) >= _SOURCE_GUARD_BLOCKER_CODE_LIMIT:
            continue
        bounded = _source_guard_text(code, limit=128)
        if bounded and bounded not in preview:
            preview.append(bounded)
    return len(unique_codes), preview


def _source_guard_code_preview(values: Iterable[str]) -> list[str]:
    preview: list[str] = []
    for value in values:
        code = _source_guard_text(value, limit=128)
        if code and code not in preview:
            preview.append(code)
        if len(preview) >= _SOURCE_GUARD_BLOCKER_CODE_LIMIT:
            break
    return preview


def _source_guard_contract_action(code: str) -> str:
    base_code = code.split(":", 1)[0]
    return _SOURCE_GUARD_CONTRACT_ACTIONS.get(base_code, "")


def _source_guard_metric_budget(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for raw in value:
        if not isinstance(raw, Mapping):
            continue
        boundary_key = (
            "passing_max"
            if raw.get("passing_max") is not None
            else "passing_exclusive_max"
        )
        metric = _source_guard_text(raw.get("metric"), limit=96)
        unit = _source_guard_text(raw.get("unit"), limit=48)
        current = _source_guard_number(raw.get("current"))
        boundary = _source_guard_number(raw.get(boundary_key))
        reduction = _source_guard_number(raw.get("required_reduction"))
        if (
            not metric
            or not unit
            or current is None
            or boundary is None
            or reduction is None
        ):
            continue
        result.append({
            "metric": metric,
            "current": _compact_number(current),
            boundary_key: _compact_number(boundary),
            "required_reduction": _compact_number(reduction),
            "unit": unit,
        })
        if len(result) >= 12:
            break
    return result


def _source_guard_text(value: Any, *, limit: int = _SOURCE_GUARD_FEEDBACK_TEXT_LIMIT) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    head = max(1, int((limit - 5) * 0.7))
    tail = max(1, limit - head - 5)
    return f"{text[:head]} ... {text[-tail:]}"


def _source_guard_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _objective_deficits(
    smell: str,
    *,
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
    objective_delta: Mapping[str, Any],
) -> list[dict[str, Any]]:
    before = _numeric_objectives(baseline.get("objectives"))
    after = _numeric_objectives(current.get("objectives"))
    profile = current.get("guard_profile") or current.get("detector_profile")
    if not isinstance(profile, Mapping):
        profile = baseline.get("guard_profile") or baseline.get("detector_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    preferred = _PRIMARY_OBJECTIVES.get(smell, tuple(after))
    names = [name for name in preferred if name in after]
    if not names:
        names = sorted(after)
    result: list[dict[str, Any]] = []
    for name in names:
        target_max = _passing_max(smell, name, current=current, profile=profile)
        value = after[name]
        remaining = max(0.0, value - target_max) if target_max is not None else None
        recorded = objective_delta.get(name)
        reduction = (
            float(recorded.get("absolute_reduction") or 0.0)
            if isinstance(recorded, Mapping)
            else before.get(name, value) - value
        )
        item: dict[str, Any] = {
            "name": name,
            "baseline": _compact_number(before.get(name, value)),
            "current": _compact_number(value),
            "reduction": _compact_number(reduction),
        }
        if target_max is None:
            item.update({
                "passing_condition": "product profile no longer reports the frozen finding",
                "remaining": None,
            })
        else:
            item.update({
                "passing_max": _compact_number(target_max),
                "remaining": _compact_number(remaining or 0.0),
            })
        result.append(item)
    return result


def _passing_max(
    smell: str,
    name: str,
    *,
    current: Mapping[str, Any],
    profile: Mapping[str, Any],
) -> float | None:
    if smell == "data_clumps" and name == "occurrence_count":
        minimum = _number(profile.get("min_occurrences"))
        return max(0.0, minimum - 1.0) if minimum is not None else None
    if smell == "feature_envy" and name == "envy_access_diff":
        return _number(profile.get("finding_min_exclusive"))
    if smell == "code_clone_type1" and name == "clone_token_count":
        minimum = _number(profile.get("finding_min_tokens"))
        return max(0.0, minimum - 1.0) if minimum is not None else None
    if smell in {"refused_bequest", "switch_statements", "mysterious_name", "dead_code"}:
        return 0.0
    minimum = _number(profile.get("finding_min"))
    if minimum is not None:
        return max(0.0, minimum - 1.0)
    # God Class is a multi-signal predicate. Each scalar target is deliberately
    # left profile-owned rather than reimplemented here.
    return None


def _metric_budget(
    smell: str,
    *,
    current: Mapping[str, Any],
    objectives: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return prompt-safe scalar planning budgets, never dependency closure.

    These values help size the first coherent edit. They are not an alternate
    verdict: target identity, semantic contracts and project verification
    remain authoritative.
    """
    if smell == "feature_envy":
        profile = current.get("guard_profile") or current.get("detector_profile")
        language = (
            str(profile.get("language") or "").lower()
            if isinstance(profile, Mapping)
            else ""
        )
        if language != "java":
            return _feature_envy_metric_budget(current)
    if smell == "god_class":
        return _god_class_metric_budget(current)

    profile = current.get("guard_profile") or current.get("detector_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    display_override = {
        "long_method": str(profile.get("metric") or "meaningful_line_count"),
        "nested_complexity": str(profile.get("metric") or "max_nesting_depth"),
    }.get(smell)
    result: list[dict[str, Any]] = []
    for item in objectives:
        current_value = _number(item.get("current"))
        passing_max = _number(item.get("passing_max"))
        required = _number(item.get("remaining"))
        if current_value is None or passing_max is None or required is None:
            continue
        metric = display_override or str(item.get("name") or "")
        if not metric:
            continue
        result.append({
            "metric": metric,
            "current": _compact_number(current_value),
            "passing_max": _compact_number(passing_max),
            "required_reduction": _compact_number(required),
            "unit": metric,
        })
    return result[:8]


def _feature_envy_metric_budget(
    current: Mapping[str, Any],
) -> list[dict[str, Any]]:
    access = _number(current.get("guard_receiver_access"))
    access_max = _number(current.get("guard_receiver_access_passing_max"))
    access_required = _number(
        current.get("guard_receiver_access_required_reduction")
    )
    ratio = _number(current.get("guard_receiver_ratio"))
    ratio_boundary = _number(current.get("guard_receiver_ratio_finding_min"))
    ratio_required = _number(
        current.get("guard_receiver_ratio_required_access_reduction")
    )
    result: list[dict[str, Any]] = []
    if None not in (access, access_max, access_required):
        result.append({
            "metric": "receiver_access",
            "current": _compact_number(access),
            "passing_max": _compact_number(access_max),
            "required_reduction": _compact_number(access_required),
            "unit": "receiver_access",
        })
    if None not in (access, ratio, ratio_boundary, ratio_required):
        ratio_route_passing_max = max(0.0, access - ratio_required)
        result.append({
            # Keep every row arithmetically executable: current, boundary and
            # reduction use the same receiver-access unit.  The metric name
            # retains the exact ratio route whose boundary produced this
            # access budget.
            "metric": (
                "receiver_access_for_ratio_lt_"
                f"{_compact_number(ratio_boundary)}"
            ),
            "current": _compact_number(access),
            "passing_max": _compact_number(ratio_route_passing_max),
            "required_reduction": _compact_number(ratio_required),
            "unit": "receiver_access",
        })
    return result


def _god_class_metric_budget(
    current: Mapping[str, Any],
) -> list[dict[str, Any]]:
    profile = current.get("god_class_profile")
    if not isinstance(profile, Mapping):
        return []
    result: list[dict[str, Any]] = []
    mandatory = profile.get("mandatory")
    if not isinstance(mandatory, list):
        return []
    for value in mandatory:
        if not isinstance(value, Mapping) or value.get("matched") is not True:
            continue
        name = str(value.get("name") or "")
        if name not in {"nom", "wmc"}:
            continue
        current_value = _number(value.get("value"))
        boundary = _number(value.get("boundary"))
        if current_value is None or boundary is None:
            continue
        result.append({
            # The finding predicate requires every mandatory condition.  Each
            # row below is therefore a complete scalar OR route by itself.
            # Individual signal thresholds are deliberately omitted because
            # crossing one may still leave the required signal count matched.
            "metric": f"god_class_mandatory_{name}",
            "current": _compact_number(current_value),
            "passing_max": _compact_number(max(0.0, boundary - 1.0)),
            "required_reduction": _compact_number(
                max(0.0, current_value - boundary + 1.0)
            ),
            "unit": name,
        })
    return result


def _worklist(
    smell: str,
    *,
    frozen: Mapping[str, Any],
    current: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    items: list[dict[str, Any]] = []
    actionable_total: int | None = None
    identity = frozen.get("entity_identity")
    if not isinstance(identity, Mapping):
        identity = current.get("finding_identity")
    if isinstance(identity, Mapping) and identity:
        items.append({"kind": "frozen_finding", **_compact_mapping(identity)})

    if smell == "feature_envy":
        receiver = str(current.get("expected_receiver_type") or current.get("envied_type") or "")
        field = str(current.get("envied_field") or "")
        if _guard_language(current) == "java":
            witness = _java_feature_envy_target_witness(current)
            receiver = receiver or str(witness.get("envied_type") or "")
            field = field or str(witness.get("envied_field") or "")
        accesses = current.get("receiver_access_worklist")
        if isinstance(accesses, list):
            items.extend(
                _feature_envy_access_items(
                    accesses,
                    include_cluster_size=_guard_language(current) == "c",
                )
            )
        elif receiver or field:
            items.append({"kind": "receiver_cluster", "receiver_type": receiver, "field": field})
    elif smell == "long_method":
        extraction_candidates = current.get("extraction_worklist")
        if isinstance(extraction_candidates, list):
            for candidate in extraction_candidates:
                if not isinstance(candidate, Mapping):
                    continue
                item = {"kind": "extraction_candidate", **_compact_mapping(candidate)}
                # C's legacy ast_ncss field holds meaningful lines. Expose the
                # existing estimate with its actual unit; never change scoring.
                count = candidate.get("ast_ncss")
                if _guard_language(current) == "c" and isinstance(count, int) and count > 0:
                    item["meaningful_line_count"] = count
                items.append(item)
    elif smell == "nested_complexity":
        branches = current.get("complexity_worklist")
        if isinstance(branches, list):
            for branch in branches:
                if not isinstance(branch, Mapping):
                    continue
                kind = (
                    "else_if_ladder"
                    if branch.get("kind") == "else_if_ladder"
                    else "complexity_branch"
                )
                items.extend(_mapping_items(kind, [branch]))
    elif smell == "long_parameter_list":
        closure = current.get("migration_closure")
        if isinstance(closure, Mapping):
            for key, kind in (
                ("declarations", "declaration"),
                ("constructor_chain", "constructor_chain"),
                ("production_call_sites", "production_call_site"),
                ("method_references", "method_reference"),
                ("unresolved_sites", "unresolved_site"),
            ):
                values = closure.get(key)
                if isinstance(values, list):
                    items.extend(_mapping_items(kind, values))
    elif smell == "data_clumps":
        witness = current.get("witness")
        occurrences = (
            witness.get("occurrences")
            if isinstance(witness, Mapping)
            else None
        )
        if isinstance(occurrences, list):
            items.extend(
                _mapping_items("remaining_occurrence", occurrences)
            )
        occurrence_count = _number(
            (current.get("objectives") or {}).get("occurrence_count")
            if isinstance(current.get("objectives"), Mapping)
            else None
        )
        if occurrence_count is not None:
            actionable_total = max(0, math.ceil(occurrence_count))
    elif smell == "code_clone_type1":
        structure = current.get("clone_structure")
        endpoints = structure.get("endpoints") if isinstance(structure, Mapping) else None
        if isinstance(endpoints, list):
            items.extend(_mapping_items("clone_endpoint", endpoints))
    elif smell == "god_class":
        profile = current.get("god_class_profile")
        clusters = current.get("responsibility_clusters")
        if not isinstance(clusters, list) and isinstance(profile, Mapping):
            clusters = profile.get("responsibility_clusters")
        if isinstance(clusters, list):
            items.extend(
                _god_class_cluster_item(value)
                for value in clusters
                if isinstance(value, Mapping)
            )
        if isinstance(profile, Mapping):
            for section, kind in (("mandatory", "mandatory_signal"), ("signals", "profile_signal")):
                values = profile.get(section)
                if not isinstance(values, list):
                    continue
                for value in values:
                    if not isinstance(value, Mapping) or value.get("matched") is not True:
                        continue
                    items.append({
                        "kind": kind,
                        "name": str(value.get("name") or ""),
                        "operator": str(value.get("operator") or ""),
                        "boundary": value.get("boundary", value.get("boundaries")),
                        "value": value.get("value", value.get("values")),
                    })
    deduped = _dedupe(items)
    frozen_items = [item for item in deduped if item.get("kind") == "frozen_finding"]
    actionable = [item for item in deduped if item.get("kind") != "frozen_finding"]
    # Full closure data remains in current_metrics.  Duplicate only the first
    # deterministic batch in the plan to keep bridge/plugin payloads bounded.
    return (
        [*frozen_items[:1], *actionable[:32]],
        max(len(actionable), actionable_total or 0),
    )


def _next_action(
    smell: str,
    *,
    current: Mapping[str, Any],
    objectives: list[dict[str, Any]],
    worklist: list[dict[str, Any]],
) -> str:
    detector_blocker = _current_detector_blocker(current)
    if detector_blocker == "CURRENT_SOURCE_PARSE_UNRESOLVED":
        return _SOURCE_GUARD_CONTRACT_ACTIONS[detector_blocker]
    if detector_blocker == "TARGET_LINEAGE_UNRESOLVED":
        return _SOURCE_GUARD_CONTRACT_ACTIONS[detector_blocker]
    if detector_blocker == "CURRENT_DETECTOR_UNAVAILABLE":
        return "restore target Guard availability and obtain one valid current snapshot before making further source edits"
    if detector_blocker == "TARGET_AMBIGUOUS":
        return "restore an unambiguous identity for the frozen target; do not treat multiple Guard matches as resolution"
    if detector_blocker:
        return "repair the invalid target Guard result before evaluating structural progress"
    remaining = _largest_remaining(objectives)
    if (
        current.get("target_missing") is True
        and current.get("target_absence_allowed") is not True
        and smell != "data_clumps"
    ):
        return "restore or re-anchor the frozen source entity; target disappearance is not a resolved finding"
    if current.get("target_smell_present", current.get("finding_present")) is not True:
        profile = current.get("guard_profile") or current.get("detector_profile")
        language = (
            str(profile.get("language") or "").lower()
            if isinstance(profile, Mapping)
            else ""
        )
        if smell == "data_clumps" and language == "cpp":
            return (
                "preserve the resolved parameter-object declarations and "
                "migrate every compiler-reported old-argument caller, mock, "
                "generated test, and amalgamated copy. Follow the first error's "
                "candidate-signature notes across all diagnostics for that signature family. "
                "Distinguish concrete holder construction from typed per-field test matchers; "
                "preserve wildcard and exact constraints. Check defaults, conversions "
                "and template deduction. Keep assertions "
                "and fix the generator when it owns the failing calls; do not restore "
                "the frozen old parameter group"
            )
        if smell == "long_method" and language == "c":
            return (
                "preserve the resolved extraction. Read the linked full build log because its "
                "shortened summary may hide the first compiler error. Check helper prototype, "
                "definition and call together for linkage, types and moved locals. An unused caller "
                "local plus an undeclared helper local signals one incomplete data-flow move: keep "
                "the value in its real owner and pass or return it explicitly. Repair the "
                "declaration-definition-call family in one edit; preserve error/cleanup behavior "
                "and avoid global state"
            )
        if smell == "feature_envy" and language == "c":
            return (
                "preserve the resolved receiver operation. For every compiler-named helper, "
                "find its declarations, definition and call sites, then fix that whole symbol "
                "family in one edit. Update the existing definition instead of adding a duplicate; "
                "match static linkage, return type and parameters before retrying verification. "
                "Read the linked full build log instead of relying on its shortened summary; when "
                "the summary ends at the linker, use the preceding undefined-reference diagnostics "
                "to repair the complete missing-symbol family. "
                "After a test failure, treat the candidate as the cause unless the controller "
                "explicitly reports inconclusive same-candidate confirmation. Read the linked test "
                "source and log, map the first failed behavior to the changed operation, and compare "
                "its return, callback, output write, state mutation, storage lifetime and cleanup "
                "order with the original. Do not run a manual build/test, use git stash, dismiss a "
                "same-subsystem test as environmental, or repeat project verification without a "
                "production edit. Do not add persistent fields to another struct to cache receiver "
                "state; restore its original storage owner and move behavior instead. If that "
                "behavior repair reopens a small Guard gap, keep the behavior repair and close the "
                "gap with a different coherent receiver operation"
            )
        if smell == "feature_envy" and language == "cpp":
            return (
                "preserve the resolved receiver operation. At the first compiler error, check "
                "the moved code's original field/local bindings, helper scope, visible "
                "declarations, actual enum members, dependent types and const-qualified calls. "
                "Fix that dependency across declaration, definition and caller before retrying"
            )
        if smell == "long_parameter_list" and language in {"c", "cpp"}:
            return (
                "preserve the resolved parameter-object signature and migrate "
                "every compiler-reported old-argument caller, override, mock, "
                "generated test, and method reference; do not restore the "
                "frozen old long signature"
            )
        return "preserve the resolved source structure and repair only the reported semantic or build/test regression"
    if smell == "long_method":
        if _guard_language(current) == "c":
            boundary = next(
                (item["passing_max"] for item in objectives if "passing_max" in item),
                "the supplied passing_max",
            )
            batch = (
                "When the deficit spans more than one independent top-level phase, implement a "
                "bounded batch of at most three preselected non-overlapping extractions, inspect "
                "each helper/call boundary, then call smell_verify once. "
            )
            return _with_priority_item(
                f"reduce the frozen C function by at least {remaining} net meaningful lines to <= {boundary}; "
                "count nonblank lines excluding comments, not AST statements. "
                "plan complete slices whose combined net removal covers that budget, including "
                "replacement calls and cleanup, and leave several meaningful lines of margin "
                "instead of aiming exactly at the boundary. "
                + batch
                + "Start with a substantial complete loop or branch. Anchor each cohesive extraction to the "
                "current declaration; inspect the diff and function boundaries, keeping one "
                "original declaration and passing moved locals explicitly. Preserve error returns "
                "and cleanup order. Formatting is not reduction",
                worklist,
                {"extraction_candidate"},
            )
        return _with_priority_item(
            f"extract cohesive blocks totaling at least {remaining} AST-NCSS from the frozen method, then remove obsolete wrappers",
            worklist,
            {"extraction_candidate"},
        )
    if smell == "nested_complexity":
        ladder = next(
            (
                item
                for item in worklist
                if str(item.get("kind") or "") == "else_if_ladder"
            ),
            None,
        )
        if isinstance(ladder, Mapping):
            branch_count = int(ladder.get("branch_count") or 0)
            return _with_priority_item(
                f"flatten the {branch_count}-branch else-if ladder into early-return handlers or one explicit dispatch so it no longer contributes nested if depth; do not merely extract branch bodies while leaving the ladder intact",
                worklist,
                {"else_if_ladder"},
            )
        if _guard_language(current) == "c":
            current_depth = next(
                (item["current"] for item in objectives if "current" in item),
                "the current maximum",
            )
            boundary = next(
                (item["passing_max"] for item in objectives if "passing_max" in item),
                "the supplied passing_max",
            )
            cut_depth = int(boundary) + 1 if isinstance(boundary, (int, float)) else None
            boundary_items = sorted(
                (
                    item for item in worklist
                    if str(item.get("kind") or "") in {"complexity_branch", "else_if_ladder"}
                    and cut_depth is not None
                    and item.get("nesting_depth") == cut_depth
                ),
                key=lambda item: -(
                    int(item.get("end_line") or 0) - int(item.get("begin_line") or 0)
                ),
            )
            prioritized = [*boundary_items, *worklist]
            cut = f" at control depth {cut_depth}" if cut_depth is not None else " at the first control beyond the passing boundary"
            return _with_priority_item(
                f"reduce the frozen C function's maximum nesting from {current_depth} to <= {boundary}. "
                f"For every path tied at the current maximum, cut the path{cut}: use a guard exit "
                "when cleanup permits, otherwise extract that complete control subtree with explicit "
                "inputs, outputs, error propagation and cleanup. Changing only one tied path cannot "
                "lower the Guard, and extracting only the deepest leaf usually leaves the same maximum. "
                "Re-read all changed exits, then call smell_verify once after the coherent edit",
                prioritized,
                {"complexity_branch", "else_if_ladder"},
            )
        return _with_priority_item(
            f"remove at least {remaining} complexity points from the highest-contributing nested branches using guard clauses or cohesive extraction",
            worklist,
            {"complexity_branch"},
        )
    if smell == "long_parameter_list":
        unresolved = _work_count(worklist, {"unresolved_site"})
        count = _work_count(worklist, {
            "declaration",
            "constructor_chain",
            "production_call_site",
            "method_reference",
            "unresolved_site",
        })
        suffix = f" across the {count} listed closure entities" if count else " across every declaration, caller, override, constructor call, and method reference"
        review = f"; resolve the {unresolved} ambiguous site(s) before editing" if unresolved else ""
        action = "migrate the frozen long signature to one typed parameter object" + suffix + review + "; delete the old long signature instead of retaining a delegate"
        preferred = {"unresolved_site"} if unresolved else {
            "declaration", "constructor_chain", "production_call_site", "method_reference"
        }
        return _with_priority_item(action, worklist, preferred)
    if smell == "feature_envy":
        receiver = str(current.get("expected_receiver_type") or current.get("envied_type") or "frozen receiver")
        language = _guard_language(current)
        field = str(current.get("envied_field") or "")
        if language == "java":
            witness = _java_feature_envy_target_witness(current)
            receiver = str(witness.get("envied_type") or receiver)
            field = str(witness.get("envied_field") or field)
        diff = _objective_current(objectives, "envy_access_diff")
        boundary = next(
            (
                item.get("passing_max")
                for item in objectives
                if item.get("name") == "envy_access_diff"
            ),
            "the product boundary",
        )
        if language == "java":
            accesses = [
                item
                for item in worklist
                if str(item.get("kind") or "") == "receiver_access"
            ]
            if not field and accesses:
                field = str(accesses[0].get("field") or "")
            access_summary = _java_feature_envy_access_summary(accesses)
            receiver_label = f"`{receiver}`" if receiver else "the frozen receiver type"
            field_label = f"`{field}`" if field else "the frozen receiver field"
            action = (
                f"Java Feature Envy receiver: field {field_label}, type {receiver_label}. "
                "The Guard counts direct member accesses to this field in the frozen method, not nested-collaborator accesses. "
                "Reduce envy_access_diff "
                f"{_compact_number(diff) if diff is not None else 'from its current value'} -> <= {boundary}: "
                "replace the whole cluster with one cohesive receiver/workflow call, leaving at most one direct member access in the frozen method. "
                "Per-access wrappers, nested-receiver moves, and uninvoked dispatchers do not reduce this metric. "
                "Do not manufacture self-accesses or force raw receiver access to zero"
                f"{access_summary}"
            )
            return action
        if language in {"c", "cpp"}:
            budgets = _feature_envy_metric_budget(current)
            routes = "; OR ".join(
                f"{item['metric']}: {item['current']} -> <= {item['passing_max']} "
                f"(reduce {item['required_reduction']} receiver accesses)"
                for item in budgets
            )
            action = (
                f"close one cohesive operation on the frozen receiver {receiver}. "
                "Preserve field object bindings, branch-specific returns and effect order. "
                "Avoid per-access wrappers or copied state. Verify before expanding the migration. "
            )
            if language == "c":
                smallest_gap = min(
                    (item["required_reduction"] for item in budgets),
                    default=None,
                )
                gap_text = (
                    f" Cover at least {_compact_number(smallest_gap)} residual accesses;"
                    if smallest_gap is not None
                    else ""
                )
                action = (
                    f"Move one substantial complete operation on receiver {receiver} into one helper, "
                    "call it once, and remove the old body."
                    f"{gap_text} combine clusters only within the same operation. Preserve aliases, "
                    "returns, error/state writes and effect order; keep unrelated dispatch, loops and cleanup "
                    "in the caller. Move behavior, not receiver storage; use no copied state, output redirection, "
                    "per-access wrappers, or one helper per branch or case. "
                )
                action += (
                    "Continue until the finding is absent. The ratio route is a current-snapshot estimate; "
                    "verify after each operation. "
                )
                if smallest_gap is not None and smallest_gap <= 16:
                    action += (
                        "This is an endgame-sized residual gap: preserve the current passing behavior "
                        "and existing helpers, enumerate the remaining receiver expressions, and move "
                        "one complete residual access family. Do not add persistent state, redesign "
                        "earlier operations, or keep an edit that increases the smallest gap; undo only "
                        "that worsening edit and finish from the prior best structure. "
                    )
                if current.get("exact_relocation_detected") is True:
                    action = (
                        "Use the Guard-reported current region because it follows the moved body. "
                        + action
                    )
            if language == "cpp":
                action += (
                    "Check dependent typename/template syntax and const-qualified APIs at the first call. "
                )
            if language == "c" and routes:
                action += f"Meet one Guard route: {routes}. "
            elif language != "c":
                action += f"Meet one Guard route: {routes}" if routes else "Use reported residual accesses"
            return _with_priority_item(action, worklist, {"receiver_access", "receiver_cluster"})
        action = (
            f"reduce the frozen envy_access_diff from {_compact_number(diff) if diff is not None else 'its current value'} "
            f"to <= {boundary} by closing the {receiver} collaboration as one receiver-owned operation or one independent workflow; "
            "do not manufacture self-accesses and do not force raw receiver access to zero"
        )
        return _with_priority_item(action, worklist, {"receiver_access", "receiver_cluster"})
    if smell == "data_clumps":
        remaining = _objective_remaining(objectives, "occurrence_count")
        budget = (
            f"at least {max(1, math.ceil(remaining))} occurrence(s)"
            if remaining is not None and remaining > 0
            else "the next complete occurrence family"
        )
        action = f"migrate {budget} from the frozen group, one complete semantic family at a time, to one cohesive typed holder; update its production callers and method references, then remove old-group wrappers"
        if _guard_language(current) == "cpp":
            action = (
                f"migrate {budget} to one typed holder, one complete signature family at a time. "
                "Map declarations, overrides, concrete callers, mock expectations and maintained "
                "generated copies before editing; search by function name as well as old arity. "
                "Migrate these together, using concrete values for holders and typed field matchers "
                "for test expectations. Preserve ownership, conversions and assertions; "
                "read-only input does not require an rvalue reference. Remove old-group wrappers "
                "and verify before starting another family"
            )
        return _with_data_clumps_candidates(action, worklist)
    if smell == "code_clone_type1":
        return _with_priority_item(
            "redirect both frozen clone endpoints to one shared implementation and remove both duplicate bodies; do not perturb or relocate tokens",
            worklist,
            {"clone_endpoint"},
        )
    if smell == "god_class":
        cluster = next(
            (
                item
                for item in worklist
                if item.get("kind") == "responsibility_cluster"
            ),
            None,
        )
        triggered = [
            str(item.get("name") or "")
            for item in worklist
            if str(item.get("kind") or "") == "profile_signal"
            and str(item.get("name") or "")
        ]
        suffix = f"; currently triggered profile signals: {', '.join(triggered)}" if triggered else ""
        if isinstance(cluster, Mapping):
            fields = ", ".join(str(value) for value in cluster.get("field_names", [])[:6]) or "no owner fields"
            shared_context = ", ".join(
                str(value)
                for value in cluster.get("shared_context_field_names", [])[:6]
            )
            methods = ", ".join(str(value) for value in cluster.get("method_signatures", [])[:6])
            retained = ", ".join(
                str(value)
                for value in cluster.get("retained_method_signatures", [])[:6]
            )
            retention = (
                f"; keep these original declarations as thin delegates: {retained}; "
                "do not rewrite their callers or remove their public/protected/override surface"
                if retained
                else ""
            )
            context_constraint = (
                f"; keep shared owner context on the original class for this slice: {shared_context}; "
                "expose only the narrow capability the extracted component needs"
                if shared_context
                else ""
            )
            reductions = (
                f"NOM -{cluster.get('nom_reduction', 0)}, "
                f"NOF -{cluster.get('nof_reduction', 0)}, "
                f"WMC -{cluster.get('wmc_reduction', 0)}, "
                f"LOC -{cluster.get('loc_reduction', 0)}"
            )
            return (
                f"extract source-derived rank-{cluster.get('rank', 1)} responsibility "
                f"{cluster.get('cluster_id', '')} as one cohesive component"
                + retention
                + context_constraint
                + " "
                f"(fields: {fields}; methods: {methods}; projected {reductions}); "
                "remove the superseded members from the original class until the complete product profile becomes false"
                + suffix
            )
        return (
            "no source-derived field/method responsibility cluster is available; "
            "reduce the highest-complexity behavior directly and remove superseded members "
            "until the complete product profile becomes false"
            + suffix
        )
    if smell == "refused_bequest":
        return _with_priority_item(
            "complete the listed inheritance capability migration and remove the rejecting override without creating a rejecting implementation elsewhere in the affected hierarchy",
            worklist,
            {"contract_declaration", "implementer", "production_call_site"},
        )
    if smell == "switch_statements":
        count = int(
            _number(current.get("switch_count"))
            or _objective_current(objectives, "switch_count")
            or 0
        )
        return f"remove all {count} remaining switch statement(s) from the frozen method through one coherent dispatch strategy"
    if smell == "mysterious_name":
        name = str(current.get("target_name") or "the frozen symbol")
        return f"rename {name} meaningfully across its complete production symbol-reference closure and migrate test API references only when the controller authorizes test changes"
    if smell == "dead_code":
        name = str(current.get("target_name") or "the frozen declaration")
        return f"remove {name} and any private declarations reachable only from it, then run fresh project tests"
    return "complete the remaining frozen-finding worklist and call smell_verify again"


def _guard_language(current: Mapping[str, Any]) -> str:
    profile = current.get("guard_profile") or current.get("detector_profile")
    return (
        str(profile.get("language") or "").lower()
        if isinstance(profile, Mapping)
        else ""
    )


def _java_feature_envy_target_witness(
    current: Mapping[str, Any],
) -> Mapping[str, Any]:
    witnesses = current.get("witness")
    if not isinstance(witnesses, list):
        return {}
    return next(
        (
            witness
            for witness in witnesses
            if isinstance(witness, Mapping)
            and str(witness.get("role") or "") == "target"
        ),
        {},
    )


def _java_feature_envy_access_summary(
    accesses: Sequence[Mapping[str, Any]],
) -> str:
    if not accesses:
        return ""
    rendered: list[str] = []
    for item in accesses[:_JAVA_FEATURE_ENVY_ACCESS_PREVIEW_LIMIT]:
        expression = " ".join(
            str(item.get("expression") or item.get("member") or "").split()
        )
        if len(expression) > _JAVA_FEATURE_ENVY_EXPRESSION_LIMIT:
            expression = expression[: _JAVA_FEATURE_ENVY_EXPRESSION_LIMIT - 3] + "..."
        line = item.get("line")
        location = f"L{line} " if isinstance(line, int) else ""
        rendered.append(f"{location}`{expression}`" if expression else location.strip())
    rendered = [item for item in rendered if item]
    omitted = len(accesses) - len(rendered)
    suffix = f", plus {omitted} more" if omitted > 0 else ""
    return (
        f"; residual counted accesses ({len(accesses)}): "
        + ", ".join(rendered)
        + suffix
    )


def _semantic_regressions(delta: Mapping[str, Any] | None) -> list[str]:
    semantic = (delta or {}).get("semantic_contract")
    regressions = semantic.get("regressions") if isinstance(semantic, Mapping) else None
    if not isinstance(regressions, list):
        return []
    return [str(item) for item in regressions if str(item).strip()]


def _mapping_items(kind: str, values: Iterable[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, Mapping):
            continue
        result.append({"kind": kind, **_compact_mapping(value)})
    return result


def _feature_envy_access_items(
    values: Iterable[Any],
    *,
    include_cluster_size: bool,
) -> list[dict[str, Any]]:
    """Keep C edit-size evidence without changing other language plans."""
    source_values = [value for value in values if isinstance(value, Mapping)]
    result = _mapping_items("receiver_access", source_values)
    if not include_cluster_size:
        return result
    for item, source in zip(result, source_values):
        access_count = source.get("access_count")
        if isinstance(access_count, int) and access_count > 0:
            item["access_count"] = access_count
        members = source.get("members")
        if isinstance(members, list):
            item["members"] = [str(value) for value in members[:8] if str(value)]
    return result


def _god_class_cluster_item(value: Mapping[str, Any]) -> dict[str, Any]:
    fields = value.get("fields")
    shared_context_fields = value.get("shared_context_fields")
    methods = value.get("methods")
    return {
        "kind": "responsibility_cluster",
        "rank": int(value.get("rank") or 0),
        "cluster_id": str(value.get("cluster_id") or ""),
        "cluster_kind": str(value.get("kind") or ""),
        "method_count": int(value.get("method_count") or 0),
        "field_count": int(value.get("field_count") or 0),
        "nom_reduction": int(value.get("nom_reduction") or 0),
        "nof_reduction": int(value.get("nof_reduction") or 0),
        "wmc_reduction": int(value.get("wmc_reduction") or 0),
        "loc_reduction": int(value.get("loc_reduction") or 0),
        "cohesion": value.get("cohesion"),
        "retained_declaration_count": int(
            value.get("retained_declaration_count") or 0
        ),
        "field_names": [
            str(item.get("name") or "")
            for item in fields or []
            if isinstance(item, Mapping) and str(item.get("name") or "")
        ],
        "shared_context_field_names": [
            str(item.get("name") or "")
            for item in shared_context_fields or []
            if isinstance(item, Mapping) and str(item.get("name") or "")
        ],
        "method_signatures": [
            str(item.get("signature") or "")
            for item in methods or []
            if isinstance(item, Mapping) and str(item.get("signature") or "")
        ],
        "retained_method_signatures": [
            str(item.get("signature") or "")
            for item in value.get("retained_declarations") or []
            if isinstance(item, Mapping) and str(item.get("signature") or "")
        ],
        "omitted_field_count": int(value.get("omitted_field_count") or 0),
        "omitted_shared_context_field_count": int(
            value.get("omitted_shared_context_field_count") or 0
        ),
        "omitted_method_count": int(value.get("omitted_method_count") or 0),
        "omitted_retained_declaration_count": int(
            value.get("omitted_retained_declaration_count") or 0
        ),
    }


def _compact_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    allowed = (
        "file", "class", "class_name", "owner", "method", "signature", "line",
        "begin_line", "end_line", "nesting_depth", "branch_count",
        "parameter_types", "group", "field", "envied_field", "envied_type",
        "receiver", "static_receiver_type", "expression", "role",
        "receiver_type", "member", "access_kind", "reason",
        "declared_method", "effective_method", "implementation_kind",
        "relationship", "body_kind", "resolved_owner", "resolved_signature",
        "receiver_resolution", "target_owner", "target_signature",
    )
    result: dict[str, Any] = {}
    for key in allowed:
        raw = value.get(key)
        if isinstance(raw, (str, int, float, bool)) and raw not in {"", None}:
            result[key] = raw
        elif isinstance(raw, list) and raw:
            result[key] = [str(item) for item in raw[:12]]
        elif isinstance(raw, Mapping) and raw:
            result[key] = _compact_mapping(raw)
    return result


def _dedupe(values: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for value in values:
        key = repr(sorted((name, repr(raw)) for name, raw in value.items()))
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def _work_count(worklist: Iterable[Mapping[str, Any]], kinds: set[str]) -> int:
    return sum(1 for item in worklist if str(item.get("kind") or "") in kinds)


def _with_priority_item(
    action: str,
    worklist: Iterable[Mapping[str, Any]],
    preferred_kinds: set[str],
) -> str:
    item = next(
        (
            value
            for value in worklist
            if str(value.get("kind") or "") in preferred_kinds
        ),
        None,
    )
    if not isinstance(item, Mapping):
        return action
    parts: list[str] = []
    file_name = str(item.get("file") or "")
    line = item.get("begin_line")
    if not isinstance(line, int):
        line = item.get("line")
    if file_name:
        parts.append(f"{file_name}:{line}" if isinstance(line, int) else file_name)
    signature = str(
        item.get("signature")
        or item.get("resolved_signature")
        or item.get("target_signature")
        or item.get("method")
        or ""
    )
    if signature:
        parts.append(signature)
    expression = str(item.get("expression") or item.get("member") or "")
    if expression:
        parts.append(expression)
    access_count = item.get("access_count")
    if isinstance(access_count, int) and access_count > 0:
        members = [
            str(value)
            for value in list(item.get("members") or ())[:4]
            if str(value)
        ]
        detail = f"{access_count} receiver access(es)"
        if members:
            detail += f" via {', '.join(members)}"
        parts.append(detail)
    ast_ncss = item.get("ast_ncss")
    if isinstance(ast_ncss, int) and ast_ncss > 0:
        parts.append(f"candidate AST-NCSS {ast_ncss}")
    meaningful_lines = item.get("meaningful_line_count")
    if isinstance(meaningful_lines, int) and meaningful_lines > 0:
        parts.append(f"candidate meaningful lines {meaningful_lines}")
    nesting_depth = item.get("nesting_depth")
    if isinstance(nesting_depth, int) and nesting_depth > 0:
        parts.append(f"nesting depth {nesting_depth}")
    return action + (f"; start with {' | '.join(parts)}" if parts else "")


def _with_data_clumps_candidates(
    action: str,
    worklist: Iterable[Mapping[str, Any]],
) -> str:
    locations: list[str] = []
    for item in worklist:
        if str(item.get("kind") or "") != "remaining_occurrence":
            continue
        file_name = str(item.get("file") or "")
        if not file_name:
            continue
        line = item.get("begin_line")
        if not isinstance(line, int):
            line = item.get("line")
        locations.append(
            f"{file_name}:{line}" if isinstance(line, int) else file_name
        )
        if len(locations) == 4:
            break
    candidates = (
        "; candidates: "
        + "; ".join(
            f"[{index}] {location}"
            for index, location in enumerate(locations, start=1)
        )
        if locations
        else ""
    )
    return (
        action
        + candidates
        + "; call smell_verify immediately after completing the next family"
    )


def _objective_current(
    objectives: Iterable[Mapping[str, Any]],
    name: str,
) -> float | None:
    for item in objectives:
        if str(item.get("name") or "") != name:
            continue
        return _number(item.get("current"))
    return None


def _objective_remaining(
    objectives: Iterable[Mapping[str, Any]],
    name: str,
) -> float | None:
    for item in objectives:
        if str(item.get("name") or "") != name:
            continue
        return _number(item.get("remaining"))
    return None


def _largest_remaining(objectives: Iterable[Mapping[str, Any]]) -> str:
    values = [
        float(item.get("remaining"))
        for item in objectives
        if isinstance(item.get("remaining"), (int, float))
        and not isinstance(item.get("remaining"), bool)
    ]
    value = max(values) if values else 1.0
    return str(int(value)) if value.is_integer() else f"{value:.6g}"


def _numeric_objectives(value: Any) -> dict[str, float]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(name): float(raw)
        for name, raw in value.items()
        if isinstance(raw, (int, float)) and not isinstance(raw, bool)
    }


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _current_detector_blocker(current: Mapping[str, Any]) -> str:
    if current.get("ok") is not True:
        explicit_reason = str(current.get("guard_failure_reason") or "").strip()
        if explicit_reason in {
            "CURRENT_SOURCE_PARSE_UNRESOLVED",
            "TARGET_LINEAGE_UNRESOLVED",
            "TARGET_AMBIGUOUS",
        }:
            return explicit_reason
        witness = current.get("witness")
        items = witness if isinstance(witness, list) else [witness]
        if any(
            isinstance(item, Mapping)
            and item.get("role") == "analysis_error"
            and str(item.get("message") or "").strip()
            == "SCOPED_SOURCE_PARSE_UNRESOLVED"
            for item in items
        ):
            return "CURRENT_SOURCE_PARSE_UNRESOLVED"
        return "CURRENT_DETECTOR_UNAVAILABLE"
    raw_count = current.get("target_match_count", current.get("candidate_count"))
    if raw_count is None:
        return ""
    if (
        isinstance(raw_count, bool)
        or not isinstance(raw_count, (int, float))
        or not float(raw_count).is_integer()
        or float(raw_count) < 0
    ):
        return "CURRENT_DETECTOR_RESULT_INVALID"
    if int(raw_count) > 1:
        return "TARGET_AMBIGUOUS"
    return ""


def _compact_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(float(value), 6)
