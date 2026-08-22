from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

from .analysis import (
    FunctionSignature,
    extract_snippet_candidates,
    function_signatures_in_text,
    signature_parameter_fingerprints,
    source_syntax_issue_witnesses,
)
from .detector_utils import normalize_group, parse_group_from_evidence
from .location import LocationTarget
from .target_patch_identity import (
    added_blocks_from_target_hunk_units,
    current_target_hunk_units,
)


DEFAULT_DATA_CLUMPS_OCCURRENCES = 3


def data_clump_group_from_evidence(evidence: str) -> str:
    return normalize_group(parse_group_from_evidence(evidence))


def data_clump_occurrence_threshold() -> int:
    return DEFAULT_DATA_CLUMPS_OCCURRENCES


def evaluate_data_clump_targets(
    project_root: Path,
    *,
    language: str,
    group: str,
    targets: Iterable[LocationTarget],
    baseline_occurrence_contract: Any = None,
    changed_patch: str | None = None,
) -> dict[str, Any]:
    """Evaluate the frozen group only at caller-selected declarations."""
    del baseline_occurrence_contract, changed_patch
    normalized_group = normalize_group(group)
    if not normalized_group:
        return _analysis_failure("missing target_context.group", normalized_group)

    root = project_root.expanduser().resolve()
    occurrences: list[dict[str, Any]] = []
    target_snapshots: list[dict[str, Any]] = []
    scope_files: set[str] = set()
    for target_index, target in enumerate(targets):
        try:
            relative = target.file_path.resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            return _analysis_failure(
                "explicit data-clumps target is outside project root",
                normalized_group,
                scope_files=scope_files,
            )
        scope_files.add(relative)
        base_snapshot = {
            "target_index": target_index,
            "file": relative,
            "method": str(target.method or ""),
        }
        if not target.file_path.is_file():
            target_snapshots.append({
                **base_snapshot,
                "resolved": False,
                "absence_proven": True,
                "parameter_fingerprints": [],
            })
            continue
        try:
            candidates = extract_snippet_candidates(target, language)
        except Exception as exc:
            return _analysis_failure(
                "explicit data-clumps target parse failed: "
                f"{type(exc).__name__}: {exc}",
                normalized_group,
                scope_files=scope_files,
                unresolved_targets=[base_snapshot],
            )
        if not candidates:
            syntax_witnesses = source_syntax_issue_witnesses(
                target.file_path,
                language,
            )
            if syntax_witnesses:
                return _analysis_failure(
                    "explicit data-clumps target parse failed",
                    normalized_group,
                    scope_files=scope_files,
                    unresolved_targets=[{
                        **base_snapshot,
                        "reason": "target_source_not_parseable",
                    }],
                )
            target_snapshots.append({
                **base_snapshot,
                "resolved": False,
                "absence_proven": True,
                "parameter_fingerprints": [],
            })
            continue
        selected = _select_target_candidate(candidates, target.line)
        if selected is None:
            return _analysis_failure(
                "explicit data-clumps target is ambiguous",
                normalized_group,
                scope_files=scope_files,
                unresolved_targets=[{
                    **base_snapshot,
                    "reason": "target_declaration_ambiguous",
                }],
            )
        snippet, target_parseable = selected
        if target_parseable is not True:
            return _analysis_failure(
                "explicit data-clumps target parse failed",
                normalized_group,
                scope_files=scope_files,
                unresolved_targets=[{
                    **base_snapshot,
                    "reason": "target_declaration_not_parseable",
                }],
            )
        parameter_fingerprints = signature_parameter_fingerprints(
            snippet.signature_text,
            language,
        )
        signature = FunctionSignature(
            file_path=target.file_path,
            start_line=snippet.start_line,
            end_line=snippet.end_line,
            name=snippet.declared_name or str(target.method or ""),
            signature_text=snippet.signature_text,
            parameter_fingerprints=parameter_fingerprints,
        )
        occurrence = (
            _occurrence_payload(root, signature, normalized_group)
            if signature_contains_group(signature, normalized_group)
            else None
        )
        if occurrence:
            occurrences.append(occurrence)
        target_snapshots.append({
            **base_snapshot,
            "method": signature.name,
            "resolved": True,
            "absence_proven": False,
            "begin_line": snippet.start_line,
            "end_line": snippet.end_line,
            "signature_text": snippet.signature_text,
            "parameter_fingerprints": parameter_fingerprints,
            "occurrence": occurrence,
        })

    occurrences.sort(key=_occurrence_key)
    return {
        "success": True,
        "group": normalized_group,
        "occurrence_count": len(occurrences),
        "occurrences": occurrences,
        "scope_files": sorted(scope_files),
        "scope_mode": "explicit_target_locations",
        "target_snapshots": target_snapshots,
        "absent_targets": [
            {
                "target_index": item["target_index"],
                "file": item["file"],
                "method": item["method"],
            }
            for item in target_snapshots
            if item.get("absence_proven") is True
        ],
        "unresolved_targets": [],
        "occurrence_contract": _build_occurrence_contract(
            normalized_group,
            target_snapshots,
        ),
    }


def evaluate_data_clump_checkpoint_contract(
    analysis: Mapping[str, Any],
    *,
    language: str,
    baseline_occurrence_contract: Any,
    changed_patch: str | None,
    production_patch: str | None = None,
) -> dict[str, Any]:
    """Count old-group occurrences at targets and in changed source hunks.

    No successor shape, declaration identity, body window, or test mode is an
    acceptance condition.  Added-hunk scanning exists only to catch a precise
    move of the frozen parameter group within the already supplied diff.
    """
    relocation_patch = (
        production_patch
        if production_patch is not None
        else changed_patch
    )
    current_occurrences = [
        dict(item)
        for item in list(analysis.get("occurrences") or [])
        if isinstance(item, Mapping)
    ]
    if not isinstance(baseline_occurrence_contract, list) or not baseline_occurrence_contract:
        return _checkpoint_failure(
            current_occurrences,
            "baseline_occurrence_contract_unavailable",
        )
    if analysis.get("success") is not True or list(analysis.get("unresolved_targets") or []):
        return _checkpoint_failure(
            current_occurrences,
            str(analysis.get("error") or "target_analysis_unavailable"),
        )

    group = normalize_group(
        str(
            next(
                (
                    item.get("group")
                    for item in baseline_occurrence_contract
                    if isinstance(item, Mapping) and item.get("group")
                ),
                analysis.get("group") or "",
            )
        )
    )
    continuity = {_occurrence_key(item): item for item in current_occurrences}
    absent_targets = list(analysis.get("absent_targets") or [])
    patch_error = ""
    if relocation_patch is not None and relocation_patch.strip():
        changed_units, patch_error = current_target_hunk_units(relocation_patch)
        if not patch_error:
            added, patch_error = _added_group_occurrences(
                added_blocks_from_target_hunk_units(changed_units),
                group=group,
                language=language,
            )
            for occurrence in added:
                continuity[_occurrence_key(occurrence)] = occurrence
    elif absent_targets and relocation_patch is None:
        patch_error = "changed_target_hunks_unavailable"

    continuity_occurrences = [continuity[key] for key in sorted(continuity)]
    continuity_ok = not patch_error
    result = {
        "continuity_ok": continuity_ok,
        "continuity_occurrence_count": len(continuity_occurrences),
        "continuity_occurrences": continuity_occurrences,
    }
    if patch_error:
        result["checkpoint_contract_error"] = patch_error
    return result


def signature_contains_group(signature: FunctionSignature, group: str) -> bool:
    required = set(normalize_group(group).split("|"))
    actual = {
        normalized
        for fingerprint in signature.parameter_fingerprints
        if (normalized := normalize_group(fingerprint))
    }
    return bool(required) and required.issubset(actual)


def _select_target_candidate(
    candidates: list[tuple[Any, bool]],
    line: int | None,
) -> tuple[Any, bool] | None:
    if len(candidates) == 1:
        return candidates[0]
    if line is None:
        return None
    containing = [
        item
        for item in candidates
        if item[0].start_line <= int(line) <= item[0].end_line
    ]
    if len(containing) == 1:
        return containing[0]
    exact = [item for item in candidates if item[0].start_line == int(line)]
    return exact[0] if len(exact) == 1 else None


def _build_occurrence_contract(
    group: str,
    target_snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "target_index": int(snapshot["target_index"]),
            "file": str(snapshot.get("file") or ""),
            "method": str(snapshot.get("method") or ""),
            "begin_line": int(snapshot.get("begin_line") or 0),
            "group": group,
        }
        for snapshot in target_snapshots
        if snapshot.get("resolved") is True
    ]


def _added_group_occurrences(
    added_blocks: list[dict[str, Any]],
    *,
    group: str,
    language: str,
) -> tuple[list[dict[str, Any]], str]:
    occurrences: dict[tuple[str, str, int], dict[str, Any]] = {}
    for block in added_blocks:
        file_name = str(block.get("file") or "")
        body_text = str(block.get("body_text") or "")
        start_line = int(block.get("start_line") or 0)
        if not file_name or not body_text.strip() or start_line < 1:
            continue
        try:
            signatures = function_signatures_in_text(
                body_text,
                language,
                file_path=Path(file_name),
                start_line=start_line,
            )
        except Exception as exc:
            return [], f"added_target_hunk_parse_failed:{type(exc).__name__}:{exc}"
        for signature in signatures:
            if not signature_contains_group(signature, group):
                continue
            payload = {
                "file": file_name,
                "location": (
                    f"{file_name}:method={signature.name}|line={signature.start_line}"
                ),
                "class": signature.owner_qualified_name,
                "method": signature.name,
                "begin_line": signature.start_line,
                "end_line": signature.end_line,
                "signature_text": signature.signature_text,
                "match_mode": "exact_frozen_group_in_changed_hunk",
            }
            occurrences[_occurrence_key(payload)] = payload
    return [occurrences[key] for key in sorted(occurrences)], ""


def _occurrence_payload(
    project_root: Path,
    signature: FunctionSignature,
    group: str,
) -> dict[str, Any]:
    relative = signature.file_path.resolve().relative_to(project_root).as_posix()
    return {
        "file": relative,
        "location": f"{relative}:method={signature.name}|line={signature.start_line}",
        "class": signature.owner_qualified_name,
        "method": signature.name,
        "begin_line": signature.start_line,
        "end_line": signature.end_line,
        "signature_text": signature.signature_text,
        "group": group,
        "match_mode": "exact_frozen_group",
    }


def _occurrence_key(item: Mapping[str, Any]) -> tuple[str, str, int]:
    return (
        str(item.get("file") or ""),
        str(item.get("method") or ""),
        int(item.get("begin_line") or 0),
    )


def _analysis_failure(
    error: str,
    group: str,
    *,
    scope_files: Iterable[str] = (),
    unresolved_targets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "success": False,
        "group": group,
        "occurrence_count": 0,
        "occurrences": [],
        "scope_files": sorted(scope_files),
        "scope_mode": "explicit_target_locations",
        "target_snapshots": [],
        "absent_targets": [],
        "unresolved_targets": list(unresolved_targets or []),
        "occurrence_contract": [],
        "error": error,
    }


def _checkpoint_failure(
    occurrences: list[dict[str, Any]],
    error: str,
) -> dict[str, Any]:
    return {
        "continuity_ok": False,
        "continuity_occurrence_count": len(occurrences),
        "continuity_occurrences": occurrences,
        "checkpoint_contract_error": error,
    }
