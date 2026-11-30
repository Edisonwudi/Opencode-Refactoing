"""Target-local Feature Envy detector contract for Python, C, and C++."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from .analysis import (
    clone_normalized_tokens,
    extract_snippet,
    function_signatures_in_file,
    function_snippets_in_file,
    source_snippet_boundary_complete,
    source_syntax_issue_witnesses,
    syntax_issue_witness_additions,
)
from .feature_envy import (
    analyze_feature_envy_target,
)
from .exact_body_peers import (
    classify_exact_body_lineage,
    classify_frozen_function_lineage,
    function_peer_identity,
)
from .lineage import (
    GUMTREE_LINEAGE_CONTRACT,
    DeclarationIdentity,
    resolve_project_declaration_lineage,
)


FEATURE_ENVY_TARGET_CONTRACT = "frozen-target-detector-elimination-v1"
_NONJAVA_LANGUAGES = frozenset({"python", "c", "cpp"})
_RECEIVER_NAME_RE = re.compile(r"[A-Za-z_]\w*\Z")


class FeatureEnvyTargetContractError(ValueError):
    """A caller-supplied target cannot be evaluated within frozen scope."""


def _exact_body_candidates(
    config: Any,
    *,
    target: Any,
    relative_file: str,
    frozen_body_tokens: tuple[str, ...],
) -> list[tuple[Any, Any, dict[str, Any]]]:
    candidates: list[tuple[Any, Any, dict[str, Any]]] = []
    language = str(config.language)
    if language == "cpp":
        pairs = function_snippets_in_file(target.file_path, language)
    else:
        pairs = (
            (signature, extract_snippet(
                replace(target, method=signature.name, line=signature.start_line),
                language,
            ))
            for signature in function_signatures_in_file(target.file_path, language)
        )
    for signature, snippet in pairs:
        if snippet is None or clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        ) != frozen_body_tokens:
            continue
        candidates.append((
            signature,
            snippet,
            function_peer_identity(
                signature,
                file_name=relative_file,
                begin_line=snippet.start_line,
                end_line=snippet.end_line,
            ),
        ))
    return candidates


def explicit_receiver_name(target_context: Mapping[str, Any] | None) -> str:
    context = target_context if isinstance(target_context, Mapping) else {}
    receiver = str(context.get("receiver_type") or "").strip()
    if not receiver:
        raise FeatureEnvyTargetContractError("missing_explicit_receiver_selector")
    if _RECEIVER_NAME_RE.fullmatch(receiver) is None:
        raise FeatureEnvyTargetContractError("invalid_explicit_receiver_selector")
    return receiver


def feature_envy_target_snapshot(
    config: Any,
    *,
    changed_patch: str | None = None,
) -> dict[str, Any]:
    """Evaluate the frozen declaration after exact or GumTree lineage tracking."""
    del changed_patch
    language = str(getattr(config, "language", "") or "").lower()
    if language not in _NONJAVA_LANGUAGES:
        return _failure("unsupported_nonjava_language")
    locations = list(getattr(config, "locations", ()) or ())
    if len(locations) != 1:
        return _failure("feature_envy_requires_one_explicit_target")
    target = locations[0]
    root = Path(getattr(config, "project_root")).expanduser().resolve()
    try:
        relative_file = target.file_path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return _failure("target_outside_project_root")
    try:
        receiver = explicit_receiver_name(getattr(config, "target_context", None))
    except FeatureEnvyTargetContractError as exc:
        return _failure(str(exc), file=relative_file)

    frozen_identity = _contract_identity(config)
    if not frozen_identity:
        return _capture_baseline_target(
            config,
            target=target,
            relative_file=relative_file,
            receiver=receiver,
        )
    if str(frozen_identity.get("file") or "") != relative_file:
        return _failure(
            "frozen_target_file_mismatch",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    if str(frozen_identity.get("receiver_name") or "") != receiver:
        return _failure(
            "frozen_receiver_selector_mismatch",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    return _evaluate_frozen_target(
        config,
        target=target,
        relative_file=relative_file,
        receiver=receiver,
        frozen_identity=frozen_identity,
    )


def _capture_baseline_target(
    config: Any,
    *,
    target: Any,
    relative_file: str,
    receiver: str,
) -> dict[str, Any]:
    if not target.file_path.is_file():
        return _failure("target_file_missing", file=relative_file)
    try:
        selected = extract_snippet(target, str(config.language))
    except Exception as exc:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            detail=f"{type(exc).__name__}: {exc}",
        )
    if selected is None:
        return _failure("target_declaration_missing", file=relative_file)
    boundary_complete = source_snippet_boundary_complete(
        selected,
        str(config.language),
    )
    if not boundary_complete:
        return _failure("target_declaration_parse_failed", file=relative_file)
    baseline_body_tokens = tuple(
        clone_normalized_tokens(selected.body_text, str(config.language))
    )
    try:
        signatures = function_signatures_in_file(
            target.file_path,
            str(config.language),
        )
        exact_candidates = _exact_body_candidates(
            config,
            target=target,
            relative_file=relative_file,
            frozen_body_tokens=baseline_body_tokens,
        )
    except Exception as exc:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            detail=f"{type(exc).__name__}: {exc}",
        )
    selected_signatures = [
        signature
        for signature in signatures
        if (
            int(signature.start_line),
            int(signature.end_line),
        ) == (
            int(selected.start_line),
            int(selected.end_line),
        )
    ]
    if len(selected_signatures) != 1:
        return _failure("target_identity_ambiguous", file=relative_file)
    selected_signature = selected_signatures[0]
    selected_record = function_peer_identity(
        selected_signature,
        file_name=relative_file,
        begin_line=selected.start_line,
        end_line=selected.end_line,
        target_endpoint=True,
    )
    identity = {
        "smell": "feature_envy",
        "file": relative_file,
        "receiver_name": receiver,
        "declared_name": str(selected.declared_name or ""),
        "declared_owner": str(selected.owner_qualified_name or ""),
        "begin_line": int(selected.start_line),
        "end_line": int(selected.end_line),
        "lineage_contract": GUMTREE_LINEAGE_CONTRACT,
        "parameter_fingerprints": list(
            selected_record["parameter_fingerprints"]
        ),
        "baseline_same_name_sibling_identities": [
            function_peer_identity(signature, file_name=relative_file)
            for signature in signatures
            if signature is not selected_signature
            and str(signature.name or "") == str(selected_signature.name or "")
            and str(signature.owner_qualified_name or "")
            == str(selected_signature.owner_qualified_name or "")
        ],
        "baseline_body_tokens": list(baseline_body_tokens),
        "baseline_exact_body_peers": [
            record
            for _signature, snippet, record in exact_candidates
            if (
                int(snippet.start_line),
                int(snippet.end_line),
            ) != (
                int(selected.start_line),
                int(selected.end_line),
            )
        ],
        "baseline_syntax_issue_witnesses": source_syntax_issue_witnesses(
            target.file_path,
            str(config.language),
        ),
    }
    return _with_source_parseability(
        _profile_snapshot(
            config,
            target=replace(
                target,
                method=selected.declared_name,
                line=selected.start_line,
            ),
            relative_file=relative_file,
            receiver=receiver,
            identity=identity,
        ),
        target.file_path,
        str(config.language),
        boundary_complete=boundary_complete,
    )


def _evaluate_frozen_target(
    config: Any,
    *,
    target: Any,
    relative_file: str,
    receiver: str,
    frozen_identity: dict[str, Any],
) -> dict[str, Any]:
    if frozen_identity.get("lineage_contract") == GUMTREE_LINEAGE_CONTRACT:
        return _evaluate_gumtree_target(
            config,
            target=target,
            relative_file=relative_file,
            receiver=receiver,
            frozen_identity=frozen_identity,
        )
    if not target.file_path.is_file():
        return _target_absent(relative_file, receiver, frozen_identity, file_exists=False)
    syntax_witnesses = source_syntax_issue_witnesses(
        target.file_path,
        str(config.language),
    )
    additions = syntax_issue_witness_additions(
        frozen_identity.get("baseline_syntax_issue_witnesses"),
        syntax_witnesses,
    )
    if additions:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            finding_identity=frozen_identity,
            target_syntax_issue_witnesses=syntax_witnesses,
            new_syntax_issue_witnesses=additions,
        )
    try:
        signatures = function_signatures_in_file(
            target.file_path,
            str(config.language),
        )
    except Exception as exc:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            finding_identity=frozen_identity,
            detail=f"{type(exc).__name__}: {exc}",
        )

    frozen_name = str(frozen_identity.get("declared_name") or "")
    frozen_owner = str(frozen_identity.get("declared_owner") or "")
    owner_frozen = "declared_owner" in frozen_identity
    named = [
        signature
        for signature in signatures
        if frozen_name
        and str(signature.name or "") == frozen_name
        and (
            not owner_frozen
            or str(signature.owner_qualified_name or "") == frozen_owner
        )
    ]
    lineage = classify_frozen_function_lineage(
        [
            function_peer_identity(signature, file_name=relative_file)
            for signature in named
        ],
        frozen_identity,
        [
            dict(sibling)
            for sibling in list(
                frozen_identity.get("baseline_same_name_sibling_identities") or ()
            )
            if isinstance(sibling, Mapping)
        ],
    )
    if lineage.ambiguous:
        return _failure(
            "TARGET_LINEAGE_AMBIGUOUS",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    current_signature = (
        named[lineage.selected_index]
        if lineage.selected_index is not None
        else None
    )
    current_identity_snapshot: dict[str, Any] | None = None
    if current_signature is not None:
        current_identity_snapshot = _snapshot_for_signature(
            config,
            target=target,
            signature=current_signature,
            relative_file=relative_file,
            receiver=receiver,
            identity=frozen_identity,
        )
        if (
            current_identity_snapshot.get("ok") is True
            and current_identity_snapshot.get("finding_present") is True
            and int(current_signature.start_line)
            != int(frozen_identity.get("begin_line") or 0)
        ):
            candidate_target = replace(
                target,
                method=current_signature.name,
                line=current_signature.start_line,
            )
            candidate_snippet = extract_snippet(
                candidate_target,
                str(config.language),
            )
            if (
                candidate_snippet is not None
                and clone_normalized_tokens(
                    candidate_snippet.body_text,
                    str(config.language),
                )
                == tuple(frozen_identity.get("baseline_body_tokens") or ())
            ):
                current_identity_snapshot["exact_relocation_detected"] = True
        if (
            current_identity_snapshot.get("ok") is not True
            or current_identity_snapshot.get("finding_present") is True
        ):
            return current_identity_snapshot

    frozen_body_tokens = tuple(frozen_identity.get("baseline_body_tokens") or ())
    try:
        exact_candidates = (
            _exact_body_candidates(
                config,
                target=target,
                relative_file=relative_file,
                frozen_body_tokens=frozen_body_tokens,
            )
            if frozen_body_tokens
            else []
        )
    except Exception as exc:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            finding_identity=frozen_identity,
            detail=f"{type(exc).__name__}: {exc}",
        )
    exact_candidates = [
        candidate
        for candidate in exact_candidates
        if current_signature is None
        or (
            int(candidate[0].start_line),
            int(candidate[0].end_line),
        ) != (
            int(current_signature.start_line),
            int(current_signature.end_line),
        )
    ]
    exact_lineage = classify_exact_body_lineage(
        [record for _signature, _snippet, record in exact_candidates],
        [
            dict(peer)
            for peer in list(frozen_identity.get("baseline_exact_body_peers") or ())
            if isinstance(peer, Mapping)
        ],
        peer_policy="unresolved",
    )
    if exact_lineage.ambiguous:
        return _failure(
            "EXACT_BODY_LINEAGE_AMBIGUOUS",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    for index in exact_lineage.new_indexes:
        signature = exact_candidates[index][0]
        snapshot = _snapshot_for_signature(
            config,
            target=target,
            signature=signature,
            relative_file=relative_file,
            receiver=receiver,
            identity=frozen_identity,
        )
        if snapshot.get("ok") is not True:
            return snapshot
        if snapshot.get("finding_present") is True:
            snapshot["exact_relocation_detected"] = True
            return snapshot
    if current_identity_snapshot is not None:
        return current_identity_snapshot
    return _target_absent(relative_file, receiver, frozen_identity, file_exists=True)


def _evaluate_gumtree_target(
    config: Any,
    *,
    target: Any,
    relative_file: str,
    receiver: str,
    frozen_identity: dict[str, Any],
) -> dict[str, Any]:
    baseline_commit = str(getattr(config, "baseline_commit", "") or "")
    begin = frozen_identity.get("begin_line")
    end = frozen_identity.get("end_line")
    if (
        not baseline_commit
        or not isinstance(begin, int)
        or not isinstance(end, int)
    ):
        return _failure(
            "GUMTREE_LINEAGE_BASELINE_UNAVAILABLE",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    candidate_paths = tuple(
        sorted(
            {
                relative_file,
                *(
                    str(value).replace("\\", "/")
                    for value in tuple(
                        getattr(config, "lineage_candidate_files", ()) or ()
                    )
                ),
            }
        )
    )
    signatures: list[tuple[str, Any]] = []
    try:
        for path in candidate_paths:
            source = Path(config.project_root) / path
            if not source.is_file():
                continue
            signatures.extend(
                (path, signature)
                for signature in function_signatures_in_file(
                    source,
                    str(config.language),
                )
            )
    except Exception as exc:
        return _failure(
            "target_file_parse_failed",
            file=relative_file,
            finding_identity=frozen_identity,
            detail=f"{type(exc).__name__}: {exc}",
        )
    frozen = DeclarationIdentity(
        language=str(config.language),
        path=relative_file,
        name=str(frozen_identity.get("declared_name") or ""),
        owner=str(frozen_identity.get("declared_owner") or ""),
        parameter_fingerprints=tuple(
            str(value)
            for value in list(
                frozen_identity.get("parameter_fingerprints") or ()
            )
        ),
        begin_line=begin,
        end_line=end,
    )
    declarations = tuple(
        DeclarationIdentity(
            language=str(config.language),
            path=path,
            name=str(signature.name or ""),
            owner=str(signature.owner_qualified_name or ""),
            parameter_fingerprints=tuple(
                str(value) for value in signature.parameter_fingerprints
            ),
            begin_line=int(signature.start_line),
            end_line=int(signature.end_line),
        )
        for path, signature in signatures
    )
    lineage = resolve_project_declaration_lineage(
        config.project_root,
        baseline_commit,
        frozen,
        candidate_paths=candidate_paths,
        current_declarations=declarations,
    )
    if lineage.status == "unresolved":
        reason = re.sub(r"[^A-Za-z0-9]+", "_", lineage.reason).strip("_").upper()
        return _failure(
            f"GUMTREE_LINEAGE_{reason or 'UNRESOLVED'}",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    if lineage.status == "deleted":
        return _target_absent(
            relative_file,
            receiver,
            frozen_identity,
            file_exists=target.file_path.is_file(),
        )
    declaration = lineage.declaration
    matches = [
        (path, signature)
        for path, signature in signatures
        if declaration is not None
        and path == declaration.path
        and int(signature.start_line) == declaration.begin_line
        and int(signature.end_line) == declaration.end_line
    ]
    if len(matches) != 1:
        return _failure(
            "GUMTREE_LINEAGE_MAPPED_DECLARATION_MISSING",
            file=relative_file,
            finding_identity=frozen_identity,
        )
    path, signature = matches[0]
    current_target = replace(
        target,
        project_path=Path(path),
        file_path=Path(config.project_root) / path,
        method=signature.name,
        line=signature.start_line,
    )
    snapshot = _snapshot_for_signature(
        config,
        target=current_target,
        signature=signature,
        relative_file=path,
        receiver=receiver,
        identity=frozen_identity,
    )
    if snapshot.get("ok") is True:
        snapshot["exact_relocation_detected"] = bool(
            snapshot.get("finding_present")
        ) and any(
            (
                declaration.path != relative_file,
                declaration.name != frozen.name,
                declaration.owner != frozen.owner,
                declaration.parameter_fingerprints
                != frozen.parameter_fingerprints,
                declaration.begin_line != frozen.begin_line,
                declaration.end_line != frozen.end_line,
            )
        )
    return snapshot


def _snapshot_for_signature(
    config: Any,
    *,
    target: Any,
    signature: Any,
    relative_file: str,
    receiver: str,
    identity: dict[str, Any],
) -> dict[str, Any]:
    current_target = replace(
        target,
        method=signature.name,
        line=signature.start_line,
    )
    snippet = extract_snippet(current_target, str(config.language))
    if snippet is None:
        return _failure(
            "target_analysis_failed",
            file=relative_file,
            finding_identity=identity,
        )
    boundary_complete = source_snippet_boundary_complete(
        snippet,
        str(config.language),
    )
    if not boundary_complete:
        return _failure(
            "target_declaration_parse_failed",
            file=relative_file,
            finding_identity=identity,
        )
    return _with_source_parseability(
        _profile_snapshot(
            config,
            target=current_target,
            relative_file=relative_file,
            receiver=receiver,
            identity=identity,
        ),
        target.file_path,
        str(config.language),
        boundary_complete=boundary_complete,
    )


def _profile_snapshot(
    config: Any,
    *,
    target: Any,
    relative_file: str,
    receiver: str,
    identity: dict[str, Any],
) -> dict[str, Any]:
    try:
        profile = analyze_feature_envy_target(
            Path(config.project_root),
            language=str(config.language),
            target_file=target.file_path,
            method=target.method,
            line=target.line,
            expected_receiver=receiver,
            exact_receiver_selector=True,
        )
    except Exception as exc:
        return _failure(
            "target_analysis_failed",
            file=relative_file,
            detail=f"{type(exc).__name__}: {exc}",
            finding_identity=identity,
        )
    if not profile.get("ok"):
        return _failure(
            str(profile.get("error") or "target_analysis_failed"),
            file=relative_file,
            finding_identity=identity,
        )
    finding_identity = dict(identity)
    budget = dict(profile.get("feature_envy_budget") or {})
    expected_receiver_finding = bool(profile.get("expected_receiver_strict_hit"))
    finding_present = expected_receiver_finding
    return {
        **profile,
        "adapter": "feature_envy",
        "detector": "tree_sitter_generic",
        "contract": FEATURE_ENVY_TARGET_CONTRACT,
        "scope_mode": "explicit_target_file",
        "scope_files": [relative_file],
        "objectives": {
            "expected_receiver_access": int(profile.get("expected_receiver_access") or 0)
        },
        "guard_receiver_name": str(budget.get("receiver_name") or ""),
        "guard_receiver_access": int(budget.get("receiver_access") or 0),
        "guard_receiver_access_finding_min": int(
            budget.get("receiver_access_finding_min") or 0
        ),
        "guard_receiver_access_passing_max": int(
            budget.get("receiver_access_passing_max") or 0
        ),
        "guard_receiver_access_required_reduction": int(
            budget.get("receiver_access_required_reduction") or 0
        ),
        "guard_receiver_ratio": float(budget.get("receiver_ratio") or 0.0),
        "guard_receiver_ratio_finding_min": float(
            budget.get("receiver_ratio_finding_min") or 0.0
        ),
        "guard_receiver_ratio_required_access_reduction": int(
            budget.get("receiver_ratio_required_access_reduction") or 0
        ),
        "guard_required_receiver_access_reduction": int(
            budget.get("required_receiver_access_reduction") or 0
        ),
        "guard_receiver_pass_when": str(budget.get("receiver_pass_when") or ""),
        "guard_finding_when": str(budget.get("finding_when") or ""),
        "guard_pass_when": str(budget.get("pass_when") or ""),
        "selector_receiver_finding_present": expected_receiver_finding,
        "finding_present": finding_present,
        "candidate_count": 1 if finding_present else 0,
        "target_match_count": 1,
        "target_missing": False,
        "target_identity_collision": False,
        "finding_identity": finding_identity,
    }


def _with_source_parseability(
    snapshot: Mapping[str, Any],
    file_path: Path,
    language: str,
    *,
    boundary_complete: bool,
) -> dict[str, Any]:
    syntax_witnesses = source_syntax_issue_witnesses(file_path, language)
    return {
        **dict(snapshot),
        "target_file_parseable": not syntax_witnesses,
        "parser_recovery_required": bool(syntax_witnesses),
        "target_syntax_issue_witnesses": syntax_witnesses,
        "target_declaration_boundary_complete": bool(boundary_complete),
    }


def _contract_identity(config: Any) -> dict[str, Any]:
    contract = getattr(config, "finding_contract", None)
    identity = contract.get("entity_identity") if isinstance(contract, Mapping) else None
    return dict(identity) if isinstance(identity, Mapping) else {}


def _target_absent(
    relative_file: str,
    receiver: str,
    identity: Mapping[str, Any],
    *,
    file_exists: bool,
) -> dict[str, Any]:
    return {
        "ok": True,
        "adapter": "feature_envy",
        "detector": "tree_sitter_generic",
        "contract": FEATURE_ENVY_TARGET_CONTRACT,
        "scope_mode": "explicit_target_file",
        "scope_files": [relative_file],
        "expected_receiver_name": receiver,
        "expected_receiver_access": 0,
        "objectives": {"expected_receiver_access": 0},
        "finding_present": False,
        "candidate_count": 0,
        "target_match_count": 0,
        "target_missing": True,
        "target_absence_allowed": True,
        "target_file_exists": file_exists,
        "target_identity_collision": False,
        "finding_identity": dict(identity),
        "error": "",
    }


def _failure(error: str, **details: Any) -> dict[str, Any]:
    identity = details.pop("finding_identity", {})
    result = {
        "ok": False,
        "adapter": "feature_envy",
        "detector": "tree_sitter_generic",
        "contract": FEATURE_ENVY_TARGET_CONTRACT,
        "objectives": {},
        "finding_present": False,
        "candidate_count": 0,
        "target_match_count": 0,
        "target_missing": True,
        "target_absence_allowed": False,
        "target_identity_collision": False,
        "finding_identity": dict(identity) if isinstance(identity, Mapping) else {},
        "error": error,
    }
    result.update(details)
    return result


__all__ = [
    "FEATURE_ENVY_TARGET_CONTRACT",
    "FeatureEnvyTargetContractError",
    "explicit_receiver_name",
    "feature_envy_target_snapshot",
]
