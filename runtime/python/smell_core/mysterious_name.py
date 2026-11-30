"""Generic Mysterious Name detection for Python, C, and C++."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Optional

from .analysis import (
    clone_normalized_tokens,
    function_declaration_boundary_complete,
    function_signatures_in_file,
    iter_local_variable_names,
    method_basename,
    parse_function_nodes,
    source_syntax_issue_witnesses,
    syntax_issue_witness_additions,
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


DEFAULT_MYSTERIOUS_NAME_MIN_LEN = 2
DEFAULT_LOW_INFO_NAMES = frozenset({
    "tmp",
    "temp",
    "data",
    "foo",
    "bar",
    "aaa",
    "bbb",
    "ccc",
    "obj",
    "var",
    "misc",
    "util",
})
TOO_SHORT_ALLOWLIST = frozenset({"i", "j", "k", "x", "y", "z", "id", "ok"})

# Retained for the Java profile schema.  The non-Java profile does not expose
# or enforce these retired successor contracts.
MYSTERIOUS_NAME_SUCCESSOR_CONTRACT = (
    "frozen-container-symbol-slot-cohort-same-hunk-successor-v3"
)
MYSTERIOUS_NAME_SOURCE_PARSEABILITY_CONTRACT = (
    "selected-container-complete-boundary-with-frozen-file-recovery-v3"
)
MYSTERIOUS_NAME_CONTAINER_CONTINUITY_CONTRACT = (
    "complete-container-cohort-old-current-target-patch-bijection-v1"
)
MYSTERIOUS_NAME_CONTAINER_IDENTITY_CONTRACT = (
    "complete-parser-declaration-boundaries-conditional-anchor-and-sha256-v2"
)
MYSTERIOUS_NAME_ELIMINATION_CONTRACT = "frozen-symbol-detector-elimination-v1"


@dataclass(frozen=True)
class MysteriousNameFinding:
    file_path: Path
    line: int
    kind: str
    name: str
    reason: str
    evidence: str
    func_start_line: int = 0
    func_end_line: int = 0


@dataclass(frozen=True)
class _Declaration:
    kind: str
    name: str
    line: int


@dataclass(frozen=True)
class _Function:
    name: str
    owner: str
    start_line: int
    end_line: int
    parameter_fingerprints: tuple[str, ...]
    declarations: tuple[_Declaration, ...]
    body_tokens: tuple[str, ...]
    complete_tokens: tuple[str, ...]
    boundary_complete: bool


def suspicious_name_reason(
    name: str,
    *,
    min_len: int = DEFAULT_MYSTERIOUS_NAME_MIN_LEN,
    allow_too_short: bool = True,
    low_info_names: frozenset = DEFAULT_LOW_INFO_NAMES,
) -> Optional[str]:
    lowered = name.lower()
    if lowered in low_info_names:
        return "low_info_name"
    if allow_too_short and len(name) <= min_len and lowered not in TOO_SHORT_ALLOWLIST:
        return "too_short"
    if re.fullmatch(r"[a-zA-Z]\d+", name):
        return "letter_digit"
    if re.fullmatch(r"([a-zA-Z])\1{2,}", name):
        return "repeated_char"
    return None


def detect_mysterious_names(
    file_path: Path,
    *,
    language: str,
    min_len: int = DEFAULT_MYSTERIOUS_NAME_MIN_LEN,
) -> list[MysteriousNameFinding]:
    source_path = Path(file_path).expanduser().resolve()
    functions, error = _functions_in_file(source_path, language)
    if error:
        return []
    findings: list[MysteriousNameFinding] = []
    for function in functions:
        if not function.boundary_complete:
            continue
        reason = suspicious_name_reason(
            function.name,
            min_len=min_len,
            allow_too_short=True,
        )
        if reason:
            findings.append(_finding(
                source_path,
                function.start_line,
                "method",
                function.name,
                reason,
                func_start_line=function.start_line,
                func_end_line=function.end_line,
            ))
        for declaration in function.declarations:
            reason = suspicious_name_reason(
                declaration.name,
                min_len=min_len,
                allow_too_short=True,
            )
            if reason:
                findings.append(_finding(
                    source_path,
                    declaration.line,
                    declaration.kind,
                    declaration.name,
                    reason,
                    func_start_line=function.start_line,
                    func_end_line=function.end_line,
                ))
    return findings


def evaluate_mysterious_name_target(
    target: Any,
    *,
    language: str,
    selector: Mapping[str, Any],
    frozen_identity: Mapping[str, Any] | None = None,
    changed_patch: str | None = None,
    project_root: str | Path | None = None,
    baseline_commit: str = "",
    lineage_candidate_files: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Return FAIL only while the frozen suspicious declaration remains.

    Renaming, deleting, moving, inlining, or changing other declarations is
    accepted.  The only relocation guard is an exact normalized copy of the
    frozen function in the same explicit target file.
    """
    del changed_patch
    kind = str(selector.get("symbol_kind") or "").strip().lower()
    name = str(selector.get("symbol_name") or "").strip()
    if kind not in {"param", "local"} or not name:
        return _snapshot_error(
            "MYSTERIOUS_NAME_SELECTOR_INVALID",
            target=target,
            kind=kind,
            name=name,
        )
    source_path = Path(target.file_path).expanduser().resolve()
    identity = dict(frozen_identity or {})
    if identity.get("lineage_contract") == GUMTREE_LINEAGE_CONTRACT:
        return _evaluate_gumtree_container(
            target,
            language=language,
            kind=kind,
            name=name,
            identity=identity,
            project_root=project_root,
            baseline_commit=baseline_commit,
            lineage_candidate_files=lineage_candidate_files,
        )
    if not source_path.is_file():
        if identity:
            return _absent_snapshot(
                target,
                kind=kind,
                name=name,
                identity=identity,
                file_exists=False,
            )
        return _snapshot_error(
            "MN_TARGET_FILE_MISSING",
            target=target,
            kind=kind,
            name=name,
        )

    current_witnesses = source_syntax_issue_witnesses(source_path, language)
    baseline_witnesses = identity.get("baseline_syntax_issue_witnesses") if identity else []
    if identity:
        additions = syntax_issue_witness_additions(
            baseline_witnesses,
            current_witnesses,
        )
        if additions:
            return _snapshot_error(
                "MN_TARGET_FILE_SYNTAX_INVALID",
                target=target,
                kind=kind,
                name=name,
                identity=identity,
                target_syntax_issue_witnesses=current_witnesses,
                new_syntax_issue_witnesses=additions,
            )
    elif language == "python" and current_witnesses:
        return _snapshot_error(
            "MN_TARGET_FILE_SYNTAX_INVALID",
            target=target,
            kind=kind,
            name=name,
            target_syntax_issue_witnesses=current_witnesses,
        )

    functions, error = _functions_in_file(source_path, language)
    if error:
        return _snapshot_error(
            error,
            target=target,
            kind=kind,
            name=name,
            identity=identity,
            target_syntax_issue_witnesses=current_witnesses,
        )
    if not identity:
        selected = _baseline_function(target, functions)
        if selected is None:
            return _snapshot_error(
                "MN_TARGET_CONTAINER_UNRESOLVED",
                target=target,
                kind=kind,
                name=name,
            )
        if not selected.boundary_complete:
            return _snapshot_error(
                "MN_TARGET_CONTAINER_BOUNDARY_UNAVAILABLE",
                target=target, kind=kind, name=name,
            )
        declarations = _matching_declarations(selected, kind, name)
        requested_lines = tuple(sorted({
            int(line)
            for line in list(selector.get("declaration_lines") or ())
        }))
        declaration_lines = tuple(sorted(
            declaration.line for declaration in declarations
        ))
        cohort_selected = bool(requested_lines)
        # Python assignments in one function scope rebind one local symbol.
        # Keep every assignment in its cohort so a partial rename still fails.
        python_local_binding = language == "python" and kind == "local" and bool(declarations)
        if (
            (cohort_selected and declaration_lines != requested_lines)
            or (not cohort_selected and not python_local_binding and len(declarations) != 1)
        ):
            return _snapshot_error(
                "MN_TARGET_DECLARATION_NOT_UNIQUE",
                target=target,
                kind=kind,
                name=name,
            )
        identity = {
            **_base_identity(target, kind=kind, name=name),
            "container_name": selected.name,
            "container_owner": selected.owner,
            "container_begin_line": selected.start_line,
            "container_end_line": selected.end_line,
            "lineage_contract": GUMTREE_LINEAGE_CONTRACT,
            "container_parameter_fingerprints": list(
                selected.parameter_fingerprints
            ),
            "baseline_same_name_sibling_identities": [
                function_peer_identity(
                    function,
                    file_name=str(target.project_path),
                    begin_line=function.start_line,
                    end_line=function.end_line,
                )
                for function in functions
                if function is not selected
                and method_basename(function.name)
                == method_basename(selected.name)
                and function.owner == selected.owner
            ],
            "container_body_tokens": list(selected.body_tokens),
            "container_complete_tokens": list(selected.complete_tokens),
            "baseline_exact_body_peers": [
                function_peer_identity(
                    function,
                    file_name=str(target.project_path),
                    begin_line=function.start_line,
                    end_line=function.end_line,
                )
                for function in functions
                if (
                    function.start_line,
                    function.end_line,
                ) != (
                    selected.start_line,
                    selected.end_line,
                )
                and (
                    function.body_tokens
                    if selected.body_tokens
                    else function.complete_tokens
                ) == (
                    selected.body_tokens
                    if selected.body_tokens
                    else selected.complete_tokens
                )
            ],
            "baseline_syntax_issue_witnesses": current_witnesses,
            "declaration_lines": list(declaration_lines),
            "declaration_cohort": [
                {
                    "kind": declaration.kind,
                    "name": declaration.name,
                    "line": declaration.line,
                }
                for declaration in declarations
            ],
        }
        return _present_snapshot(
            target,
            kind=kind,
            name=name,
            identity=identity,
            declaration_count=1,
            source_witnesses=current_witnesses,
        )

    frozen_name = method_basename(str(identity.get("container_name") or "")) or ""
    frozen_owner = str(identity.get("container_owner") or "")
    owner_frozen = "container_owner" in identity
    named = [
        function
        for function in functions
        if frozen_name
        and method_basename(function.name) == frozen_name
        and (not owner_frozen or function.owner == frozen_owner)
    ]
    frozen_container_identity = {
        "file": str(identity.get("file") or target.project_path).replace("\\", "/"),
        "declared_name": str(identity.get("container_name") or ""),
        "declared_owner": str(identity.get("container_owner") or ""),
        "parameter_fingerprints": list(
            identity.get("container_parameter_fingerprints") or ()
        ),
    }
    lineage = classify_frozen_function_lineage(
        [
            function_peer_identity(
                function,
                file_name=str(target.project_path),
                begin_line=function.start_line,
                end_line=function.end_line,
            )
            for function in named
        ],
        frozen_container_identity,
        [
            dict(sibling)
            for sibling in list(
                identity.get("baseline_same_name_sibling_identities") or ()
            )
            if isinstance(sibling, Mapping)
        ],
    )
    if lineage.ambiguous:
        return _snapshot_error(
            "MN_TARGET_CONTAINER_LINEAGE_AMBIGUOUS",
            target=target,
            kind=kind,
            name=name,
            identity=identity,
        )
    current_container = (
        named[lineage.selected_index]
        if lineage.selected_index is not None
        else None
    )
    if current_container is not None and not current_container.boundary_complete:
        return _snapshot_error(
            "MN_TARGET_CONTAINER_BOUNDARY_UNAVAILABLE",
            target=target, kind=kind, name=name, identity=identity,
        )
    declaration_count = (
        len(_matching_declarations(current_container, kind, name))
        if current_container is not None
        else 0
    )
    exact_tokens = tuple(
        identity.get("container_body_tokens")
        or identity.get("container_complete_tokens")
        or ()
    )
    moved_identity = bool(
        current_container is not None
        and int(current_container.start_line)
        != int(identity.get("container_begin_line") or 0)
    )
    moved_current_exact = bool(
        moved_identity
        and exact_tokens
        and current_container is not None
        and (
            current_container.body_tokens
            if identity.get("container_body_tokens")
            else current_container.complete_tokens
        ) == exact_tokens
    )
    exact_candidates = [
        function
        for function in functions
        if exact_tokens
        and function is not current_container
        and (
            function.body_tokens
            if identity.get("container_body_tokens")
            else function.complete_tokens
        ) == exact_tokens
    ]
    exact_lineage = classify_exact_body_lineage(
        [
            function_peer_identity(
                function,
                file_name=str(target.project_path),
                begin_line=function.start_line,
                end_line=function.end_line,
            )
            for function in exact_candidates
        ],
        [
            dict(peer)
            for peer in list(identity.get("baseline_exact_body_peers") or ())
            if isinstance(peer, Mapping)
        ],
        peer_policy="unresolved",
    )
    if exact_lineage.ambiguous:
        return _snapshot_error(
            "EXACT_BODY_LINEAGE_AMBIGUOUS",
            target=target,
            kind=kind,
            name=name,
            identity=identity,
        )
    exact_relocation = moved_current_exact or bool(exact_lineage.new_indexes)
    finding_present = declaration_count > 0 or exact_relocation
    if finding_present:
        return _present_snapshot(
            target,
            kind=kind,
            name=name,
            identity=identity,
            declaration_count=declaration_count,
            source_witnesses=current_witnesses,
            exact_relocation=exact_relocation
            and (declaration_count == 0 or moved_identity),
        )
    return _absent_snapshot(
        target,
        kind=kind,
        name=name,
        identity=identity,
        file_exists=True,
        source_witnesses=current_witnesses,
    )


def _evaluate_gumtree_container(
    target: Any,
    *,
    language: str,
    kind: str,
    name: str,
    identity: dict[str, Any],
    project_root: str | Path | None,
    baseline_commit: str,
    lineage_candidate_files: tuple[str, ...],
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve() if project_root else None
    begin = identity.get("container_begin_line")
    end = identity.get("container_end_line")
    frozen_file = str(identity.get("file") or "").replace("\\", "/")
    if (
        root is None
        or not baseline_commit
        or not frozen_file
        or not isinstance(begin, int)
        or not isinstance(end, int)
    ):
        return _snapshot_error(
            "GUMTREE_LINEAGE_BASELINE_UNAVAILABLE",
            target=target,
            kind=kind,
            name=name,
            identity=identity,
        )
    candidate_paths = tuple(
        sorted(
            {
                frozen_file,
                *(str(value).replace("\\", "/") for value in lineage_candidate_files),
            }
        )
    )
    functions: list[tuple[str, _Function]] = []
    for path in candidate_paths:
        source = root / path
        if not source.is_file():
            continue
        current, error = _functions_in_file(source, language)
        if error:
            return _snapshot_error(
                error,
                target=target,
                kind=kind,
                name=name,
                identity=identity,
            )
        functions.extend((path, function) for function in current)
    frozen = DeclarationIdentity(
        language=language,
        path=frozen_file,
        name=str(identity.get("container_name") or ""),
        owner=str(identity.get("container_owner") or ""),
        parameter_fingerprints=tuple(
            str(value)
            for value in list(
                identity.get("container_parameter_fingerprints") or ()
            )
        ),
        begin_line=begin,
        end_line=end,
    )
    frozen_siblings = {
        (
            str(item.get("file") or "").replace("\\", "/"),
            str(item.get("declared_name") or ""),
            str(item.get("declared_owner") or ""),
            tuple(
                str(value)
                for value in list(item.get("parameter_fingerprints") or ())
            ),
        )
        for item in list(identity.get("baseline_same_name_sibling_identities") or ())
        if isinstance(item, Mapping)
    }
    exact_span_matches = [
        (path, function)
        for path, function in functions
        if path == frozen.path
        and function.name == frozen.name
        and function.owner == frozen.owner
        and function.parameter_fingerprints == frozen.parameter_fingerprints
        and function.start_line == frozen.begin_line
        and function.end_line == frozen.end_line
    ]
    stable_matches = exact_span_matches or [
        (path, function)
        for path, function in functions
        if path == frozen.path
        and function.name == frozen.name
        and function.owner == frozen.owner
        and (
            path,
            function.name,
            function.owner,
            tuple(function.parameter_fingerprints),
        ) not in frozen_siblings
    ]
    if len(stable_matches) == 1:
        path, container = stable_matches[0]
        declaration = DeclarationIdentity(
            language=language,
            path=path,
            name=container.name,
            owner=container.owner,
            parameter_fingerprints=container.parameter_fingerprints,
            begin_line=container.start_line,
            end_line=container.end_line,
        )
    else:
        declarations = tuple(
            DeclarationIdentity(
                language=language,
                path=path,
                name=function.name,
                owner=function.owner,
                parameter_fingerprints=function.parameter_fingerprints,
                begin_line=function.start_line,
                end_line=function.end_line,
            )
            for path, function in functions
        )
        lineage = resolve_project_declaration_lineage(
            root,
            baseline_commit,
            frozen,
            candidate_paths=candidate_paths,
            current_declarations=declarations,
        )
        if lineage.status == "unresolved":
            reason = re.sub(r"[^A-Za-z0-9]+", "_", lineage.reason).strip("_").upper()
            return _snapshot_error(
                f"GUMTREE_LINEAGE_{reason or 'UNRESOLVED'}",
                target=target,
                kind=kind,
                name=name,
                identity=identity,
            )
        if lineage.status == "deleted":
            return _absent_snapshot(
                target,
                kind=kind,
                name=name,
                identity=identity,
                file_exists=(root / frozen_file).is_file(),
            )
        declaration = lineage.declaration
        matches = [
            (path, function)
            for path, function in functions
            if declaration is not None
            and path == declaration.path
            and function.start_line == declaration.begin_line
            and function.end_line == declaration.end_line
        ]
        if len(matches) != 1:
            return _snapshot_error(
                "GUMTREE_LINEAGE_MAPPED_DECLARATION_MISSING",
                target=target,
                kind=kind,
                name=name,
                identity=identity,
            )
        path, container = matches[0]
    assert declaration is not None
    if not container.boundary_complete:
        return _snapshot_error(
            "MN_TARGET_CONTAINER_BOUNDARY_UNAVAILABLE",
            target=target, kind=kind, name=name, identity=identity,
        )
    declaration_count = len(_matching_declarations(container, kind, name))
    current_target = replace(
        target,
        project_path=Path(path),
        file_path=root / path,
        method=container.name,
        line=container.start_line,
    )
    relocated = any(
        (
            declaration.path != frozen.path,
            declaration.name != frozen.name,
            declaration.owner != frozen.owner,
            declaration.parameter_fingerprints != frozen.parameter_fingerprints,
            declaration.begin_line != frozen.begin_line,
            declaration.end_line != frozen.end_line,
        )
    )
    if declaration_count:
        return _present_snapshot(
            current_target,
            kind=kind,
            name=name,
            identity=identity,
            declaration_count=declaration_count,
            source_witnesses=source_syntax_issue_witnesses(root / path, language),
            exact_relocation=relocated,
        )
    return _absent_snapshot(
        current_target,
        kind=kind,
        name=name,
        identity=identity,
        file_exists=True,
        source_witnesses=source_syntax_issue_witnesses(root / path, language),
    )


def _functions_in_file(
    file_path: Path,
    language: str,
) -> tuple[list[_Function], str]:
    try:
        signatures = function_signatures_in_file(file_path, language)
        parsed_nodes = parse_function_nodes(file_path, language)
    except Exception:
        return [], "MN_TARGET_FILE_PARSE_FAILED"
    nodes_by_span = {
        (node.start_point[0] + 1, node.end_point[0] + 1): (node, source_bytes)
        for node, source_bytes in parsed_nodes
    }
    functions: list[_Function] = []
    for signature in signatures:
        node_record = nodes_by_span.get((signature.start_line, signature.end_line))
        node, source_bytes = node_record if node_record is not None else (None, b"")
        # Keep incomplete declarations in identity matching. Dropping them could
        # select a different overload or mistake an unparseable target for deletion.
        boundary_complete = node is not None and function_declaration_boundary_complete(
            node, source_bytes, language
        )
        declarations: list[_Declaration] = []
        for fingerprint in signature.parameter_fingerprints:
            param_name = fingerprint.rsplit(":", 1)[-1].strip()
            if param_name:
                declarations.append(_Declaration(
                    "param",
                    param_name,
                    signature.start_line,
                ))
        body = node.child_by_field_name("body") if node is not None else None
        if body is not None:
            declarations.extend(
                _Declaration("local", local_name, line)
                for local_name, line in iter_local_variable_names(
                    body,
                    source_bytes,
                    language,
                )
                if language != "python" or local_name not in {
                    declaration.name for declaration in declarations
                    if declaration.kind == "param"
                }
            )
        functions.append(_Function(
            name=signature.name,
            owner=str(signature.owner_qualified_name or ""),
            start_line=signature.start_line,
            end_line=signature.end_line,
            parameter_fingerprints=tuple(signature.parameter_fingerprints),
            declarations=tuple(declarations),
            body_tokens=clone_normalized_tokens(
                source_bytes[body.start_byte:body.end_byte].decode(
                    "utf-8", errors="replace"
                ) if body is not None else "",
                language,
            ),
            complete_tokens=clone_normalized_tokens(
                signature.declaration_text,
                language,
            ),
            boundary_complete=boundary_complete,
        ))
    return functions, ""


def _baseline_function(
    target: Any,
    functions: list[_Function],
) -> _Function | None:
    method = method_basename(str(target.method or "")) or ""
    named = [function for function in functions if function.name == method] if method else []
    candidates = named or functions
    line = int(target.line or 0)
    containing = [
        function
        for function in candidates
        if line and function.start_line <= line <= function.end_line
    ]
    if len(containing) == 1:
        return containing[0]
    if len(candidates) == 1:
        return candidates[0]
    exact = [function for function in candidates if function.start_line == line]
    return exact[0] if len(exact) == 1 else None


def _matching_declarations(
    function: _Function | None,
    kind: str,
    name: str,
) -> list[_Declaration]:
    if function is None:
        return []
    return [
        declaration
        for declaration in function.declarations
        if declaration.kind == kind and declaration.name == name
    ]


def _base_identity(target: Any, *, kind: str, name: str) -> dict[str, Any]:
    return {
        "smell": "mysterious_name",
        "file": str(target.project_path).replace("\\", "/"),
        "method": str(target.method or ""),
        "symbol_kind": kind,
        "symbol_name": name,
    }


def _present_snapshot(
    target: Any,
    *,
    kind: str,
    name: str,
    identity: Mapping[str, Any],
    declaration_count: int,
    source_witnesses: list[dict[str, Any]],
    exact_relocation: bool = False,
) -> dict[str, Any]:
    return {
        "ok": True,
        "detector": "tree_sitter_generic",
        "mysterious_name_contract": MYSTERIOUS_NAME_ELIMINATION_CONTRACT,
        "objectives": {"target_suspicious_name_present": 1},
        "finding_present": True,
        "candidate_count": 1,
        "target_missing": False,
        "target_absence_allowed": False,
        "target_symbol_present": declaration_count > 0,
        "remaining_cohort_declaration_count": declaration_count,
        "exact_relocation_detected": exact_relocation,
        "target_file_parseable": not source_witnesses,
        "parser_recovery_required": bool(source_witnesses),
        "target_syntax_issue_witnesses": source_witnesses,
        "finding_identity": dict(identity),
        "symbol_kind": kind,
        "symbol_name": name,
    }


def _absent_snapshot(
    target: Any,
    *,
    kind: str,
    name: str,
    identity: Mapping[str, Any],
    file_exists: bool,
    source_witnesses: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    witnesses = list(source_witnesses or [])
    return {
        "ok": True,
        "detector": "tree_sitter_generic",
        "mysterious_name_contract": MYSTERIOUS_NAME_ELIMINATION_CONTRACT,
        "objectives": {"target_suspicious_name_present": 0},
        "finding_present": False,
        "candidate_count": 0,
        "exact_relocation_detected": False,
        "target_missing": True,
        "target_absence_allowed": True,
        "target_symbol_present": False,
        "target_file_exists": file_exists,
        "target_file_parseable": file_exists and not witnesses,
        "parser_recovery_required": bool(witnesses),
        "target_syntax_issue_witnesses": witnesses,
        "finding_identity": dict(identity),
        "symbol_kind": kind,
        "symbol_name": name,
    }


def _snapshot_error(
    code: str,
    *,
    target: Any,
    kind: str,
    name: str,
    identity: Mapping[str, Any] | None = None,
    **details: Any,
) -> dict[str, Any]:
    result = {
        "ok": False,
        "detector": "tree_sitter_generic",
        "mysterious_name_contract": MYSTERIOUS_NAME_ELIMINATION_CONTRACT,
        "objectives": {},
        "finding_present": False,
        "candidate_count": 0,
        "target_missing": True,
        "target_absence_allowed": False,
        "finding_identity": dict(identity or _base_identity(
            target,
            kind=kind,
            name=name,
        )),
        "error": code,
    }
    result.update(details)
    return result


def _finding(
    file_path: Path,
    line: int,
    kind: str,
    name: str,
    reason: str,
    *,
    func_start_line: int,
    func_end_line: int,
) -> MysteriousNameFinding:
    evidence = f"kind={kind}; name={name}; reason={reason}; len={len(name)}"
    return MysteriousNameFinding(
        file_path=file_path,
        line=line,
        kind=kind,
        name=name,
        reason=reason,
        evidence=evidence,
        func_start_line=func_start_line,
        func_end_line=func_end_line,
    )
