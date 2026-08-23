"""Target-only relational Java guards for LPL and Data Clumps.

These functions evaluate a caller-supplied target and an explicit source
scope.  They never discover Java files, enumerate parameter combinations, or
invoke a project smell detector.  Selector scores and thresholds are ignored;
the rule boundaries in this module are the product contract.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping, Sequence

from tree_sitter import Node
from tree_sitter_language_pack import get_parser

from ..guard_scope import (
    MAX_GUARD_ANALYSIS_BYTES,
    GuardScopeError,
    read_current_bytes,
)
from ..lineage import (
    GUMTREE_LINEAGE_CONTRACT,
    DeclarationIdentity,
    DeclarationLineage,
    resolve_project_declaration_lineage,
)
from ..location import LocationTarget, parse_location_descriptor
from .detector_utils import (
    erase_java_type,
    normalize_erased_qualified_group as normalize_qualified_group,
    normalize_group,
)


LONG_PARAMETER_LIST_THRESHOLD = 6
LONG_PARAMETER_LIST_PROFILE_ID = "java-target-lpl-guard/v3"
DATA_CLUMPS_OCCURRENCE_THRESHOLD = 3
DATA_CLUMPS_CLASS_THRESHOLD = 3
DATA_CLUMPS_METHOD_NAME_THRESHOLD = 2

_CALLABLE_NODE_TYPES = frozenset(
    {"constructor_declaration", "method_declaration"}
)
_OWNER_NODE_TYPES = frozenset(
    {
        "annotation_type_declaration",
        "class_declaration",
        "enum_declaration",
        "interface_declaration",
        "record_declaration",
    }
)
_PARAMETER_NODE_TYPES = frozenset({"formal_parameter", "spread_parameter"})
_PRIMITIVES = frozenset(
    {"boolean", "byte", "char", "double", "float", "int", "long", "short"}
)
_JAVA_LANG_TYPES = frozenset(
    {
        "Boolean",
        "Byte",
        "Character",
        "CharSequence",
        "Class",
        "Comparable",
        "Double",
        "Enum",
        "Exception",
        "Float",
        "Integer",
        "Iterable",
        "Long",
        "Number",
        "Object",
        "RuntimeException",
        "Short",
        "String",
        "Throwable",
        "Void",
    }
)
_TYPE_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_$])"
    r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*"
)


@dataclass(frozen=True)
class _JavaCallable:
    file: str
    owner: str
    method: str
    signature: str
    parameter_types: tuple[str, ...]
    parameter_names: tuple[str, ...]
    begin_line: int
    end_line: int

    @property
    def descriptors(self) -> tuple[str, ...]:
        return tuple(
            f"{type_name}:{name.casefold()}"
            for type_name, name in zip(self.parameter_types, self.parameter_names)
        )

    def witness(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "class": self.owner,
            "method": self.method,
            "signature": self.signature,
            "parameter_types": list(self.parameter_types),
            "parameter_count": len(self.parameter_types),
            "begin_line": self.begin_line,
            "end_line": self.end_line,
        }


@dataclass(frozen=True)
class _ParsedScope:
    files: tuple[str, ...]
    callables: tuple[_JavaCallable, ...]
    parse_recoveries: tuple[dict[str, Any], ...]


class TargetRelationalGuardError(ValueError):
    """Fail-closed input or parse failure for a target relational Guard."""

    def __init__(self, code: str, message: str, **details: object) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def violation(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            **self.details,
        }


def evaluate_long_parameter_list_guard(
    project_root: str | Path,
    location: LocationTarget | str,
    selector: Mapping[str, Any] | None,
    *,
    analysis_files: Iterable[str | Path] | None = None,
    lineage_candidate_files: Iterable[str | Path] | None = None,
    baseline_commit: str = "",
) -> dict[str, Any]:
    """Evaluate the frozen long-signature target in an explicit file scope.

    At capture, the location selects one declaration and the returned
    ``entity_identity`` freezes its owner, name, and parameter types.  At
    verification, the exact declaration is measured first. A narrow identity
    correlation follows same-owner/name signature edits, plus a rename only
    in the same file when either exact parameter types or the frozen source
    span agrees. It measures only
    whether that correlated declaration is still long; successor design, API
    migration, and behavior belong to later gates.
    """

    try:
        root = _project_root(project_root)
        target = _coerce_location(root, location)
        explicit_analysis = _normalize_paths(root, analysis_files or ())
        explicit_lineage = _normalize_paths(root, lineage_candidate_files or ())
        target_file = _relative_path(root, target.file_path)
        scope_files = tuple(sorted({target_file, *explicit_analysis}))
        parsed = _parse_scope(root, scope_files)
        selected = _selector_mapping(selector)
        identity = _selector_identity(selected)

        method_hint = _method_name(
            identity.get("method")
            or identity.get("container_method")
            or selected.get("container_method")
            or target.method
            or ""
        )
        owner_hint = str(
            identity.get("class")
            or identity.get("owner")
            or identity.get("target_class")
            or selected.get("target_class")
            or target.class_name
            or ""
        ).strip()
        frozen_types = _type_tuple(identity.get("parameter_types"))
        signature_hint_types = (
            frozen_types
            or _signature_hint_types(str(target.method or ""))
        )

        if frozen_types:
            matches = [
                item
                for item in parsed.callables
                if _same_method(item.method, method_hint)
                and _same_frozen_owner(item.owner, owner_hint)
                and _same_frozen_types(item.parameter_types, frozen_types)
            ]
        else:
            matches = [
                item
                for item in parsed.callables
                if item.file == target_file
                and (not method_hint or _same_method(item.method, method_hint))
                and (not owner_hint or _same_owner(item.owner, owner_hint))
                and (
                    not signature_hint_types
                    or _same_types(item.parameter_types, signature_hint_types)
                )
            ]
            target_count_hint = selected.get("target_parameter_count")
            if (
                not isinstance(target_count_hint, bool)
                and str(target_count_hint or "").isdigit()
            ):
                matches = [
                    item
                    for item in matches
                    if len(item.parameter_types) == int(target_count_hint)
                ]
            if target.line is not None:
                matches = [
                    item
                    for item in matches
                    if item.begin_line <= int(target.line) <= item.end_line
                ]

        matches.sort(key=_callable_sort_key)
        violations: list[dict[str, Any]] = []
        witness: dict[str, Any] = {
            "scope_files": list(parsed.files),
            "parse_recoveries": list(parsed.parse_recoveries),
        }
        entity_identity = dict(identity)
        identity_complete = bool(
            _type_tuple(entity_identity.get("parameter_types"))
            and str(entity_identity.get("file") or "").strip()
            and str(entity_identity.get("class") or "").strip()
            and str(entity_identity.get("method") or "").strip()
            and _identity_line_span(entity_identity) is not None
        )
        baseline_siblings = _baseline_sibling_overloads(entity_identity)
        if identity_complete and (
            entity_identity.get("profile_id") != LONG_PARAMETER_LIST_PROFILE_ID
            or entity_identity.get("lineage_contract")
            != GUMTREE_LINEAGE_CONTRACT
        ):
            violations.append(
                _violation(
                    "BASELINE_LPL_PROFILE_MISMATCH",
                    "Long Parameter List GumTree lineage contract is unavailable",
                )
            )
            return _result(
                ok=False,
                target_match_count=0,
                target_smell_present=False,
                target_missing=False,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if len(matches) > 1:
            violations.append(
                _violation(
                    "TARGET_AMBIGUOUS",
                    "Long Parameter List target matched multiple declarations",
                    target_match_count=len(matches),
                )
            )
            return _result(
                ok=False,
                target_match_count=len(matches),
                target_smell_present=any(
                    len(item.parameter_types) >= LONG_PARAMETER_LIST_THRESHOLD
                    for item in matches
                ),
                target_missing=False,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if len(matches) == 1:
            match = matches[0]
            parameter_count = len(match.parameter_types)
            if not identity_complete:
                # ``target_context`` is only a selector.  Once it resolves a
                # unique declaration, freeze the canonical source identity;
                # otherwise a hint such as ``target_class`` would become the
                # whole checkpoint identity and a legal signature migration
                # could only be retried through the obsolete source line.
                entity_identity = {
                    **entity_identity,
                    "file": match.file,
                    "class": match.owner,
                    "method": match.method,
                    "signature": match.signature,
                    "parameter_types": list(match.parameter_types),
                    "begin_line": match.begin_line,
                    "end_line": match.end_line,
                    "profile_id": LONG_PARAMETER_LIST_PROFILE_ID,
                    "lineage_contract": GUMTREE_LINEAGE_CONTRACT,
                    # Retained as capture evidence for baseline audits. The
                    # verification path below is GumTree-authoritative and
                    # does not use peer scoring or quota consumption.
                    "baseline_sibling_overload_identities": [
                        item.witness()
                        for item in sorted(parsed.callables, key=_callable_sort_key)
                        if item != match
                        and item.file == match.file
                        and _same_frozen_owner(item.owner, match.owner)
                        and _same_method(item.method, match.method)
                    ],
                }
            witness["target"] = match.witness()
            return _result(
                ok=True,
                target_match_count=1,
                target_smell_present=(
                    parameter_count >= LONG_PARAMETER_LIST_THRESHOLD
                ),
                target_missing=False,
                objectives={"parameter_count": parameter_count},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if identity_complete and baseline_commit:
            lineage_scope = _parse_scope(
                root,
                tuple(sorted(set(parsed.files).union(explicit_lineage))),
            )
            lineage = _resolve_lpl_lineage(
                root,
                baseline_commit,
                entity_identity,
                lineage_scope,
            )
            witness["declaration_lineage"] = _lineage_witness(lineage)
            if lineage.status == "unresolved":
                violations.append(
                    _violation(
                        "TARGET_LINEAGE_UNRESOLVED",
                        "GumTree could not establish one verifiable declaration successor",
                        lineage_reason=lineage.reason,
                        lineage_error=lineage.error,
                    )
                )
                return _result(
                    ok=False,
                    target_match_count=0,
                    target_smell_present=False,
                    target_missing=False,
                    objectives={},
                    entity_identity=entity_identity,
                    witness=witness,
                    guard_violations=violations,
                )
            if lineage.status == "deleted":
                return _result(
                    ok=True,
                    target_match_count=0,
                    target_smell_present=False,
                    target_missing=True,
                    objectives={"parameter_count": 0},
                    entity_identity=entity_identity,
                    witness=witness,
                    guard_violations=violations,
                )
            successor = _callable_for_lineage(
                lineage_scope.callables,
                lineage,
            )
            if successor is None:
                violations.append(
                    _violation(
                        "TARGET_LINEAGE_UNRESOLVED",
                        "GumTree successor does not resolve to one parsed declaration",
                        lineage_reason="mapped_declaration_not_found",
                    )
                )
                return _result(
                    ok=False,
                    target_match_count=0,
                    target_smell_present=False,
                    target_missing=False,
                    objectives={},
                    entity_identity=entity_identity,
                    witness=witness,
                    guard_violations=violations,
                )
            parameter_count = len(successor.parameter_types)
            witness["target"] = successor.witness()
            return _result(
                ok=True,
                target_match_count=1,
                target_smell_present=(
                    parameter_count >= LONG_PARAMETER_LIST_THRESHOLD
                ),
                target_missing=False,
                objectives={"parameter_count": parameter_count},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        raw_correlations = (
            _lpl_correlations(
                parsed.callables,
                identity=entity_identity,
                owner=owner_hint,
                method=method_hint,
                parameter_types=frozen_types,
            )
            if frozen_types
            else []
        )
        correlations, sibling_filter, lineage_ambiguous = (
            _exclude_baseline_sibling_overloads(
                raw_correlations,
                identity=entity_identity,
                baseline_siblings=baseline_siblings or [],
            )
        )
        if baseline_siblings:
            witness["baseline_sibling_filter"] = sibling_filter
        if lineage_ambiguous:
            witness["identity_correlation"] = {
                "candidate_count": len(raw_correlations),
                "candidates": [
                    {
                        **item.witness(),
                        "correlation": correlation,
                    }
                    for item, correlation in raw_correlations[:8]
                ],
                "preview_truncated": len(raw_correlations) > 8,
            }
            violations.append(
                _violation(
                    "TARGET_LINEAGE_AMBIGUOUS",
                    "Long Parameter List target cannot be distinguished "
                    "from a changed baseline sibling overload",
                    correlation_candidate_count=len(raw_correlations),
                )
            )
            return _result(
                ok=False,
                target_match_count=len(raw_correlations),
                target_smell_present=False,
                target_missing=False,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )
        correlated_parameter_count = max(
            (len(item.parameter_types) for item, _ in correlations),
            default=0,
        )
        correlated_smell_present = (
            correlated_parameter_count >= LONG_PARAMETER_LIST_THRESHOLD
        )
        if correlations:
            witness["identity_correlation"] = {
                "candidate_count": len(correlations),
                "candidates": [
                    {
                        **item.witness(),
                        "correlation": correlation,
                    }
                    for item, correlation in correlations[:8]
                ],
                "preview_truncated": len(correlations) > 8,
            }
        correlation_states = {
            len(item.parameter_types) >= LONG_PARAMETER_LIST_THRESHOLD
            for item, _ in correlations
        }
        if len(correlation_states) > 1:
            violations.append(
                _violation(
                    "TARGET_AMBIGUOUS",
                    "Long Parameter List identity correlation has mixed long and short candidates",
                    correlation_candidate_count=len(correlations),
                )
            )
            return _result(
                ok=False,
                target_match_count=len(correlations),
                target_smell_present=False,
                target_missing=False,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )
        if correlated_smell_present:
            return _result(
                ok=True,
                target_match_count=1,
                target_smell_present=True,
                target_missing=False,
                objectives={
                    "parameter_count": correlated_parameter_count
                },
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if _parse_recovery_unresolved(parsed.parse_recoveries):
            violations.append(
                _violation(
                    "TARGET_PARSE_UNRESOLVED",
                    "The explicit source scope could not prove the frozen declaration absent",
                )
            )
            return _result(
                ok=False,
                target_match_count=0,
                target_smell_present=False,
                target_missing=True,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if not frozen_types:
            violations.append(
                _violation(
                    "TARGET_NOT_FOUND",
                    "Long Parameter List target declaration was not found",
                )
            )
            return _result(
                ok=False,
                target_match_count=0,
                target_smell_present=False,
                target_missing=True,
                objectives={},
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        if correlations:
            return _result(
                ok=True,
                target_match_count=1,
                target_smell_present=False,
                target_missing=False,
                objectives={
                    "parameter_count": correlated_parameter_count
                },
                entity_identity=entity_identity,
                witness=witness,
                guard_violations=violations,
            )

        return _result(
            ok=True,
            target_match_count=0,
            target_smell_present=False,
            target_missing=True,
            objectives={"parameter_count": 0},
            entity_identity=entity_identity,
            witness=witness,
            guard_violations=violations,
        )
    except (
        GuardScopeError,
        TargetRelationalGuardError,
        OSError,
        RuntimeError,
    ) as exc:
        return _error_result(exc)


def evaluate_data_clumps_guard(
    project_root: str | Path,
    location: LocationTarget | str,
    selector: Mapping[str, Any] | None,
    *,
    analysis_files: Iterable[str | Path] | None = None,
    source_files: Iterable[str | Path] | None = None,
) -> dict[str, Any]:
    """Measure exactly one selector-supplied parameter group.

    The target file first resolves the group identity. Candidate files are
    then parsed one at a time, so the active AST scope stays bounded even when
    a common parameter group occurs in many source files.
    """

    try:
        root = _project_root(project_root)
        target = _coerce_location(root, location)
        selected = _selector_mapping(selector)
        identity = _selector_identity(selected)
        raw_group = str(identity.get("group") or selected.get("group") or "")
        group = normalize_qualified_group(raw_group)
        members = tuple(item for item in group.split("|") if item)
        if len(members) < 3 or len(set(members)) != len(members):
            raise TargetRelationalGuardError(
                "DATA_CLUMPS_GROUP_INVALID",
                "Data Clumps selector.group must contain at least three distinct normalized members",
                group=group,
            )

        target_file = _relative_path(root, target.file_path)
        explicit_analysis = _normalize_paths(root, analysis_files or ())
        explicit_sources = _normalize_paths(root, source_files or ())
        scope_files = tuple(
            sorted({target_file, *explicit_analysis, *explicit_sources})
        )
        target_scope = _parse_scope(root, (target_file,))
        target_group_matches = [
            (item, matched)
            for item in target_scope.callables
            if _matches_data_clump_anchor(
                item,
                target=target,
                target_file=target_file,
                identity=identity,
            )
            for matched in [_match_exact_group(item, group)]
            if matched is not None
        ]
        anchor_group = group
        if not _has_anchor_identity(identity) and len(target_group_matches) == 1:
            anchor_group = target_group_matches[0][1][0]

        occurrence_count = 0
        owner_names: set[str] = set()
        method_names: set[str] = set()
        occurrence_files: set[str] = set()
        anchor_candidates: list[_JavaCallable] = []
        occurrence_preview: list[dict[str, Any]] = []
        parsed_files: list[str] = []
        parse_recoveries: list[dict[str, Any]] = []
        preview_limit = 32
        for relative in scope_files:
            parsed = (
                target_scope
                if relative == target_file
                else _parse_scope(root, (relative,))
            )
            parsed_files.extend(parsed.files)
            parse_recoveries.extend(parsed.parse_recoveries)
            for item in parsed.callables:
                matched = _match_anchored_group(item, anchor_group)
                if matched is None:
                    continue
                resolved_group, match_mode = matched
                occurrence_count += 1
                owner_names.add(item.owner)
                method_names.add(item.method)
                occurrence_files.add(item.file)
                if _matches_data_clump_anchor(
                    item,
                    target=target,
                    target_file=target_file,
                    identity=identity,
                ):
                    anchor_candidates.append(item)
                if len(occurrence_preview) < preview_limit:
                    occurrence_preview.append(
                        {
                            **item.witness(),
                            "group": resolved_group,
                            "match_mode": match_mode,
                        }
                    )

        violations: list[dict[str, Any]] = []
        class_count = len(owner_names)
        method_name_count = len(method_names)
        target_smell_present = (
            len(anchor_candidates) == 1
            and occurrence_count >= DATA_CLUMPS_OCCURRENCE_THRESHOLD
            and class_count >= DATA_CLUMPS_CLASS_THRESHOLD
            and method_name_count >= DATA_CLUMPS_METHOD_NAME_THRESHOLD
        )
        residual_group_present = (
            len(anchor_candidates) == 0
            and occurrence_count >= DATA_CLUMPS_OCCURRENCE_THRESHOLD
            and class_count >= DATA_CLUMPS_CLASS_THRESHOLD
            and method_name_count >= DATA_CLUMPS_METHOD_NAME_THRESHOLD
        )
        parse_unresolved = _parse_recovery_unresolved(parse_recoveries)
        if residual_group_present:
            violations.append(
                _violation(
                    "DATA_CLUMPS_RESIDUAL_GROUP_REMAINS",
                    "The frozen parameter group remains above every product threshold after the target declaration disappeared",
                    occurrence_count=occurrence_count,
                    class_count=class_count,
                    method_name_count=method_name_count,
                )
            )
        elif parse_unresolved and not target_smell_present:
            violations.append(
                _violation(
                    "TARGET_PARSE_UNRESOLVED",
                    "The explicit source scope could not prove the frozen parameter group resolved",
                )
            )

        entity_identity = dict(identity)
        if not _has_anchor_identity(entity_identity) and len(anchor_candidates) == 1:
            anchor = anchor_candidates[0]
            entity_identity = {
                "file": anchor.file,
                "class": anchor.owner,
                "method": anchor.method,
                "parameter_types": list(anchor.parameter_types),
                "group": anchor_group,
            }
        if len(anchor_candidates) > 1:
            violations.append(
                _violation(
                    "TARGET_AMBIGUOUS",
                    "Data Clumps target matched multiple scoped occurrences",
                    target_match_count=len(anchor_candidates),
                )
            )
            target_smell_present = False

        scope_preview_limit = 64
        class_preview = sorted(owner_names)[:scope_preview_limit]
        method_preview = sorted(method_names)[:scope_preview_limit]
        occurrence_file_preview = sorted(occurrence_files)[:scope_preview_limit]
        witness = {
            "group": anchor_group,
            "requested_group": group,
            "scope_file_count": len(parsed_files),
            "scope_files": parsed_files[:scope_preview_limit],
            "scope_files_truncated": len(parsed_files) > scope_preview_limit,
            "occurrence_file_count": len(occurrence_files),
            "occurrence_files": occurrence_file_preview,
            "occurrence_files_truncated": (
                len(occurrence_files) > scope_preview_limit
            ),
            "occurrences": occurrence_preview,
            "occurrence_preview_truncated": occurrence_count > preview_limit,
            "class_preview": class_preview,
            "classes_truncated": len(owner_names) > scope_preview_limit,
            "method_name_preview": method_preview,
            "method_names_truncated": len(method_names) > scope_preview_limit,
            "scan_mode": "target_anchor_then_stream",
            "parse_recoveries": parse_recoveries[:scope_preview_limit],
            "parse_recoveries_truncated": (
                len(parse_recoveries) > scope_preview_limit
            ),
        }
        return _result(
            ok=(
                len(anchor_candidates) <= 1
                and not (
                    parse_unresolved
                    and not target_smell_present
                    and not residual_group_present
                )
            ),
            target_match_count=len(anchor_candidates),
            target_smell_present=(
                target_smell_present or residual_group_present
            ),
            target_missing=len(anchor_candidates) == 0,
            objectives={
                "occurrence_count": occurrence_count,
                "class_count": class_count,
                "method_name_count": method_name_count,
            },
            entity_identity=entity_identity,
            witness=witness,
            guard_violations=violations,
        )
    except (
        GuardScopeError,
        TargetRelationalGuardError,
        OSError,
        RuntimeError,
    ) as exc:
        return _error_result(exc)


def _project_root(project_root: str | Path) -> Path:
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise TargetRelationalGuardError(
            "PROJECT_ROOT_UNREADABLE",
            "Target relational Guard project root is not a directory",
            project_root=str(root),
        )
    return root


def _coerce_location(
    project_root: Path,
    location: LocationTarget | str,
) -> LocationTarget:
    if isinstance(location, LocationTarget):
        _relative_path(project_root, location.file_path)
        return location
    try:
        return parse_location_descriptor(str(location), project_root)
    except (TypeError, ValueError) as exc:
        raise TargetRelationalGuardError(
            "TARGET_LOCATION_INVALID",
            f"Cannot parse target location: {exc}",
        ) from exc


def _normalize_paths(
    project_root: Path,
    values: Iterable[str | Path],
) -> tuple[str, ...]:
    return tuple(sorted({_relative_path(project_root, value) for value in values}))


def _relative_path(project_root: Path, value: str | Path) -> str:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = project_root / PurePosixPath(str(value).replace("\\", "/"))
    try:
        relative = candidate.resolve(strict=False).relative_to(project_root)
    except (OSError, ValueError) as exc:
        raise TargetRelationalGuardError(
            "SCOPED_SOURCE_OUTSIDE_PROJECT",
            "Explicit Guard source is outside the project root",
            path=str(value),
        ) from exc
    if relative.suffix.casefold() != ".java":
        raise TargetRelationalGuardError(
            "SCOPED_SOURCE_NOT_JAVA",
            "Explicit Guard source must be a Java file",
            path=relative.as_posix(),
        )
    return relative.as_posix()


def _parse_scope(project_root: Path, files: Sequence[str]) -> _ParsedScope:
    parser = get_parser("java")
    callables: list[_JavaCallable] = []
    existing_files: list[str] = []
    parse_recoveries: list[dict[str, Any]] = []
    for relative in files:
        source = read_current_bytes(project_root, relative)
        if source is None:
            continue
        if len(source) > MAX_GUARD_ANALYSIS_BYTES:
            raise TargetRelationalGuardError(
                "JAVA_SOURCE_TOO_LARGE",
                "One explicit Guard source exceeds the active AST byte limit",
                path=relative,
                source_bytes=len(source),
                max_bytes=MAX_GUARD_ANALYSIS_BYTES,
            )
        existing_files.append(relative)
        root = parser.parse(source).root_node
        parse_errors = tuple(_parse_error_nodes(root))
        namespace_nodes = tuple(
            child
            for child in root.named_children
            if child.type in {"import_declaration", "package_declaration"}
        )
        if any(
            _node_contains_error(item, parse_errors)
            for item in namespace_nodes
        ):
            raise TargetRelationalGuardError(
                "JAVA_NAMESPACE_PARSE_FAILED",
                "Explicit Guard source has an unsafe package/import parse error",
                path=relative,
            )
        package, imports, wildcard_imports = _source_namespace(root, source)
        local_types = _local_type_identities(root, source, package)
        skipped_callables = 0
        for node in _walk(root):
            if node.type not in _CALLABLE_NODE_TYPES:
                continue
            if _callable_signature_has_parse_error(node, parse_errors):
                skipped_callables += 1
                continue
            parsed = _callable_from_node(
                relative,
                node,
                source,
                package=package,
                imports=imports,
                wildcard_imports=wildcard_imports,
                local_types=local_types,
            )
            if parsed is not None:
                callables.append(parsed)
        if parse_errors:
            parse_recoveries.append(
                {
                    "file": relative,
                    "error_node_count": len(parse_errors),
                    "skipped_callable_count": skipped_callables,
                    "mode": "complete_signature_projection",
                }
            )
    callables.sort(key=_callable_sort_key)
    return _ParsedScope(
        files=tuple(existing_files),
        callables=tuple(callables),
        parse_recoveries=tuple(parse_recoveries),
    )


def _parse_error_nodes(root: Node):
    for node in _walk(root):
        if node.type == "ERROR" or node.is_missing:
            yield node


def _node_contains_error(node: Node, errors: Sequence[Node]) -> bool:
    return any(
        node.start_byte <= error.start_byte
        and error.end_byte <= node.end_byte
        for error in errors
    )


def _callable_signature_has_parse_error(
    callable_node: Node,
    errors: Sequence[Node],
) -> bool:
    declarations: list[Node] = [callable_node]
    current = callable_node.parent
    while current is not None:
        if current.type in _OWNER_NODE_TYPES:
            declarations.append(current)
        current = current.parent
    for declaration in declarations:
        body = declaration.child_by_field_name("body")
        header_end = body.start_byte if body is not None else declaration.end_byte
        if any(
            declaration.start_byte <= error.start_byte < header_end
            for error in errors
        ):
            return True
    return False


def _source_namespace(
    root: Node,
    source: bytes,
) -> tuple[str, dict[str, str], tuple[str, ...]]:
    package = ""
    imports: dict[str, str] = {}
    wildcard_imports: list[str] = []
    for child in root.named_children:
        text = _node_text(source, child).strip()
        if child.type == "package_declaration":
            match = re.search(r"\bpackage\s+([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)", text)
            package = match.group(1) if match else ""
        elif child.type == "import_declaration" and " static " not in f" {text} ":
            match = re.search(r"\bimport\s+([A-Za-z_$][\w$]*(?:\.[A-Za-z_$*][\w$*]*)*)", text)
            if match is None:
                continue
            imported = match.group(1)
            if imported.endswith(".*"):
                wildcard_imports.append(imported[:-2])
            else:
                imports[imported.rsplit(".", 1)[-1]] = imported
    return package, imports, tuple(sorted(set(wildcard_imports)))


def _local_type_identities(
    root: Node,
    source: bytes,
    package: str,
) -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    for node in _walk(root):
        if node.type not in _OWNER_NODE_TYPES:
            continue
        names: list[str] = []
        current: Node | None = node
        while current is not None:
            if current.type in _OWNER_NODE_TYPES:
                name_node = current.child_by_field_name("name")
                name = _node_text(source, name_node).strip() if name_node else ""
                if name:
                    names.append(name)
            current = current.parent
        names.reverse()
        if not names:
            continue
        local = ".".join(names)
        qualified = f"{package}.{local}" if package else local
        for key in {names[-1], local}:
            candidates.setdefault(key, set()).add(qualified)
    return {
        key: next(iter(values))
        for key, values in candidates.items()
        if len(values) == 1
    }


def _callable_from_node(
    relative: str,
    node: Node,
    source: bytes,
    *,
    package: str,
    imports: Mapping[str, str],
    wildcard_imports: Sequence[str],
    local_types: Mapping[str, str],
) -> _JavaCallable | None:
    name_node = node.child_by_field_name("name")
    parameters = node.child_by_field_name("parameters")
    if name_node is None or parameters is None:
        return None
    method = _node_text(source, name_node).strip()
    if not method:
        return None
    type_parameters = _type_parameter_erasures(
        node,
        source,
        package=package,
        imports=imports,
        wildcard_imports=wildcard_imports,
        local_types=local_types,
    )
    parameter_types: list[str] = []
    parameter_names: list[str] = []
    for parameter in parameters.named_children:
        if parameter.type not in _PARAMETER_NODE_TYPES:
            continue
        type_node = _parameter_type_node(parameter)
        parameter_name = _parameter_name_node(parameter)
        if type_node is None or parameter_name is None:
            continue
        type_name = _canonical_type(
            _node_text(source, type_node),
            package=package,
            imports=imports,
            wildcard_imports=wildcard_imports,
            local_types=local_types,
            type_parameters=type_parameters,
        )
        if parameter.type == "spread_parameter":
            type_name += "..."
        name = _node_text(source, parameter_name).strip()
        if type_name and name:
            parameter_types.append(type_name)
            parameter_names.append(name)
    owner = _owner_identity(node, source, package)
    signature = (
        f"{method}("
        + ", ".join(
            f"{type_name} {name}"
            for type_name, name in zip(parameter_types, parameter_names)
        )
        + ")"
    )
    return _JavaCallable(
        file=relative,
        owner=owner,
        method=method,
        signature=signature,
        parameter_types=tuple(parameter_types),
        parameter_names=tuple(parameter_names),
        begin_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
    )


def _parameter_type_node(parameter: Node) -> Node | None:
    direct = parameter.child_by_field_name("type")
    if direct is not None:
        return direct
    for child in parameter.named_children:
        if child.type in {
            "array_type",
            "boolean_type",
            "floating_point_type",
            "generic_type",
            "integral_type",
            "scoped_type_identifier",
            "type_identifier",
        }:
            return child
    return None


def _parameter_name_node(parameter: Node) -> Node | None:
    direct = parameter.child_by_field_name("name")
    if direct is not None:
        return direct
    declarator = parameter.child_by_field_name("declarator")
    if declarator is None:
        declarator = next(
            (
                child
                for child in parameter.named_children
                if child.type == "variable_declarator"
            ),
            None,
        )
    return (
        declarator.child_by_field_name("name")
        if declarator is not None
        else None
    )


def _canonical_type(
    raw: str,
    *,
    package: str = "",
    imports: Mapping[str, str] | None = None,
    wildcard_imports: Sequence[str] = (),
    local_types: Mapping[str, str] | None = None,
    type_parameters: Mapping[str, str] | None = None,
) -> str:
    text = re.sub(
        r"\s+",
        "",
        erase_java_type(str(raw or ""), varargs_as_array=False),
    )
    imports = imports or {}
    local_types = local_types or {}
    type_parameters = type_parameters or {}

    def resolve(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in _PRIMITIVES or token in {"extends", "super", "void"}:
            return token
        if token in type_parameters:
            return str(type_parameters[token])
        if token in imports:
            return str(imports[token])
        if token in local_types:
            return str(local_types[token])
        if token in _JAVA_LANG_TYPES:
            return f"java.lang.{token}"
        if "." in token:
            first, remainder = token.split(".", 1)
            if first in imports:
                return f"{imports[first]}.{remainder}"
            return token
        if len(token) == 1 and token.isupper():
            return token
        if wildcard_imports and token[:1].isupper():
            if len(wildcard_imports) == 1:
                return f"{wildcard_imports[0]}.{token}"
            # Without a project catalog there is no sound way to choose one
            # of several on-demand imports. Keep the simple type unresolved;
            # the target-anchored matcher will only compare compatible types.
            return token
        if package and token[:1].isupper():
            return f"{package}.{token}"
        return token

    return _TYPE_TOKEN.sub(resolve, text)


def _type_parameter_erasures(
    node: Node,
    source: bytes,
    *,
    package: str,
    imports: Mapping[str, str],
    wildcard_imports: Sequence[str],
    local_types: Mapping[str, str],
) -> dict[str, str]:
    """Resolve class and method type variables to their Java erasures."""
    owners: list[Node] = []
    current = node.parent
    while current is not None:
        if current.type in _OWNER_NODE_TYPES:
            owners.append(current)
        current = current.parent
    declarations = [*reversed(owners), node]
    resolved: dict[str, str] = {}
    for declaration in declarations:
        parameters = next(
            (
                child
                for child in declaration.named_children
                if child.type == "type_parameters"
            ),
            None,
        )
        if parameters is None:
            continue
        for parameter in parameters.named_children:
            if parameter.type != "type_parameter":
                continue
            name_node = next(
                (
                    child
                    for child in parameter.named_children
                    if child.type == "type_identifier"
                ),
                None,
            )
            if name_node is None:
                continue
            name = _node_text(source, name_node).strip()
            if not name:
                continue
            bound_text = "java.lang.Object"
            bound = next(
                (
                    child
                    for child in parameter.named_children
                    if child.type == "type_bound"
                ),
                None,
            )
            if bound is not None:
                first_bound = next(
                    (
                        child
                        for child in bound.named_children
                        if child.type
                        in {
                            "array_type",
                            "generic_type",
                            "scoped_type_identifier",
                            "type_identifier",
                        }
                    ),
                    None,
                )
                if first_bound is not None:
                    bound_text = _node_text(source, first_bound)
            resolved[name] = _canonical_type(
                bound_text,
                package=package,
                imports=imports,
                wildcard_imports=wildcard_imports,
                local_types=local_types,
                type_parameters=resolved,
            )
    return resolved


def _owner_identity(node: Node, source: bytes, package: str) -> str:
    names: list[str] = []
    current = node.parent
    while current is not None:
        if current.type in _OWNER_NODE_TYPES:
            name_node = current.child_by_field_name("name")
            name = _node_text(source, name_node).strip() if name_node else ""
            if name:
                names.append(name)
        current = current.parent
    names.reverse()
    local = ".".join(names)
    return f"{package}.{local}" if package and local else local or package


def _selector_identity(selector: Mapping[str, Any]) -> dict[str, Any]:
    nested = selector.get("entity_identity")
    if isinstance(nested, Mapping):
        return {str(key): value for key, value in nested.items()}
    identity_keys = {
        "class",
        "file",
        "group",
        "method",
        "owner",
        "parameter_types",
        "signature",
        "target_class",
    }
    return {
        str(key): value
        for key, value in selector.items()
        if str(key) in identity_keys
    }


def _selector_mapping(
    selector: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if selector is None:
        return {}
    if not isinstance(selector, Mapping):
        raise TargetRelationalGuardError(
            "TARGET_SELECTOR_INVALID",
            "Target relational Guard selector must be an object",
        )
    return {str(key): value for key, value in selector.items()}


def _signature_hint_types(signature: str) -> tuple[str, ...]:
    if "(" not in signature or ")" not in signature:
        return ()
    inside = signature.split("(", 1)[1].rsplit(")", 1)[0].strip()
    if not inside:
        return ()
    types: list[str] = []
    for raw in _split_top_level_commas(inside):
        part = re.sub(r"@\w+(?:\([^)]*\))?", " ", raw.strip())
        part = re.sub(r"\b(?:final|volatile|transient)\b", " ", part)
        chunks = re.sub(r"\s+", " ", part).strip().split(" ")
        type_text = part if len(chunks) == 1 else " ".join(chunks[:-1])
        types.append(_canonical_type(type_text))
    return tuple(types)


def _split_top_level_commas(value: str) -> list[str]:
    result: list[str] = []
    current: list[str] = []
    angle = paren = bracket = 0
    for char in value:
        if char == "<":
            angle += 1
        elif char == ">" and angle:
            angle -= 1
        elif char == "(":
            paren += 1
        elif char == ")" and paren:
            paren -= 1
        elif char == "[":
            bracket += 1
        elif char == "]" and bracket:
            bracket -= 1
        if char == "," and angle == paren == bracket == 0:
            result.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail:
        result.append(tail)
    return result


def _type_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(_canonical_type(str(item)) for item in value)


def _method_name(value: Any) -> str:
    text = str(value or "").strip()
    before = text.split("(", 1)[0].strip()
    return re.split(r"[.#\s]+", before)[-1] if before else ""


def _same_method(actual: str, expected: str) -> bool:
    return not expected or actual == expected


def _same_owner(actual: str, expected: str) -> bool:
    if not expected:
        return True
    return actual == expected or actual.rsplit(".", 1)[-1] == expected.rsplit(".", 1)[-1]


def _same_frozen_owner(actual: str, expected: str) -> bool:
    return bool(
        actual
        and expected
        and actual.replace("$", ".") == expected.replace("$", ".")
    )


def _identity_line_span(
    identity: Mapping[str, Any],
) -> tuple[int, int] | None:
    begin = identity.get("begin_line")
    end = identity.get("end_line")
    if (
        isinstance(begin, bool)
        or isinstance(end, bool)
        or not isinstance(begin, int)
        or not isinstance(end, int)
        or begin <= 0
        or end < begin
    ):
        return None
    return begin, end


def _resolve_lpl_lineage(
    project_root: Path,
    baseline_commit: str,
    identity: Mapping[str, Any],
    parsed: _ParsedScope,
) -> DeclarationLineage:
    span = _identity_line_span(identity)
    frozen_file = str(identity.get("file") or "").strip()
    if span is None or not frozen_file:
        return DeclarationLineage(
            status="unresolved",
            reason="baseline_identity_invalid",
        )
    frozen = DeclarationIdentity(
        language="java",
        path=frozen_file,
        name=str(identity.get("method") or ""),
        owner=str(identity.get("class") or ""),
        parameter_fingerprints=_type_tuple(identity.get("parameter_types")),
        begin_line=span[0],
        end_line=span[1],
    )
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=item.file,
            name=item.method,
            owner=item.owner,
            parameter_fingerprints=tuple(item.parameter_types),
            begin_line=item.begin_line,
            end_line=item.end_line,
        )
        for item in parsed.callables
    )
    return resolve_project_declaration_lineage(
        project_root,
        baseline_commit,
        frozen,
        candidate_paths=parsed.files,
        current_declarations=current,
    )


def _lineage_witness(lineage: DeclarationLineage) -> dict[str, Any]:
    declaration = lineage.declaration
    return {
        "contract": GUMTREE_LINEAGE_CONTRACT,
        "status": lineage.status,
        "reason": lineage.reason,
        "error": lineage.error,
        "declaration": (
            {
                "file": declaration.path,
                "class": declaration.owner,
                "method": declaration.name,
                "parameter_types": list(
                    declaration.parameter_fingerprints
                ),
                "begin_line": declaration.begin_line,
                "end_line": declaration.end_line,
            }
            if declaration is not None
            else None
        ),
    }


def _callable_for_lineage(
    callables: Sequence[_JavaCallable],
    lineage: DeclarationLineage,
) -> _JavaCallable | None:
    declaration = lineage.declaration
    if declaration is None:
        return None
    matches = [
        item
        for item in callables
        if item.file == declaration.path
        and item.begin_line == declaration.begin_line
        and item.end_line == declaration.end_line
    ]
    return matches[0] if len(matches) == 1 else None


def _baseline_sibling_overloads(
    identity: Mapping[str, Any],
) -> list[dict[str, Any]] | None:
    raw = identity.get("baseline_sibling_overload_identities")
    if not isinstance(raw, list):
        return None
    siblings: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None
        parameter_types = item.get("parameter_types")
        if (
            not isinstance(parameter_types, list)
            or not str(item.get("file") or "").strip()
            or not str(item.get("class") or "").strip()
            or not str(item.get("method") or "").strip()
            or _identity_line_span(item) is None
        ):
            return None
        siblings.append(dict(item))
    return siblings


def _exclude_baseline_sibling_overloads(
    correlations: Sequence[tuple[_JavaCallable, str]],
    *,
    identity: Mapping[str, Any],
    baseline_siblings: Sequence[Mapping[str, Any]],
) -> tuple[list[tuple[_JavaCallable, str]], dict[str, Any], bool]:
    """Remove c000 sibling overloads before following a target successor.

    Stable file/owner/name/type identity is consumed first. A peer that was
    edited in place or renamed/moved is then correlated by its frozen span or
    parameter identity. If only an equal-or-smaller number of unknown current
    candidates remains, lineage is ambiguous rather than consumed into PASS.
    Quota applies only when target evidence exists or unknown candidates exceed
    the remaining baseline peer count.
    """
    remaining = set(range(len(correlations)))
    unmatched_siblings: list[Mapping[str, Any]] = []
    target_span = _identity_line_span(identity)
    target_file = str(identity.get("file") or "").strip()
    target_owner = str(identity.get("class") or "").strip()
    target_method = str(identity.get("method") or "").strip()
    target_types = _type_tuple(identity.get("parameter_types"))

    def exact_peer_match(item: _JavaCallable, peer: Mapping[str, Any]) -> bool:
        return bool(
            item.file == str(peer.get("file") or "")
            and _same_frozen_owner(item.owner, str(peer.get("class") or ""))
            and item.method == str(peer.get("method") or "")
            and _same_frozen_types(
                item.parameter_types,
                _type_tuple(peer.get("parameter_types")),
            )
        )

    def peer_score(item: _JavaCallable, peer: Mapping[str, Any]) -> int:
        peer_span = _identity_line_span(peer)
        same_file = item.file == str(peer.get("file") or "")
        same_owner = _same_frozen_owner(
            item.owner,
            str(peer.get("class") or ""),
        )
        same_method = item.method == str(peer.get("method") or "")
        peer_types = _type_tuple(peer.get("parameter_types"))
        exact_types = _same_frozen_types(item.parameter_types, peer_types)
        span_overlap = bool(
            same_file
            and peer_span is not None
            and item.begin_line <= peer_span[1]
            and peer_span[0] <= item.end_line
        )
        return (
            8 * int(exact_types)
            + 6 * int(span_overlap)
            + 4 * int(same_file)
            + 4 * int(same_owner)
            + 2 * int(same_method)
            + int(len(item.parameter_types) == len(peer_types))
        )

    def strong_peer_candidate(
        item: _JavaCallable,
        peer: Mapping[str, Any],
    ) -> bool:
        peer_span = _identity_line_span(peer)
        same_file = item.file == str(peer.get("file") or "")
        same_owner = _same_frozen_owner(
            item.owner,
            str(peer.get("class") or ""),
        )
        exact_types = _same_frozen_types(
            item.parameter_types,
            _type_tuple(peer.get("parameter_types")),
        )
        span_overlap = bool(
            same_file
            and peer_span is not None
            and item.begin_line <= peer_span[1]
            and peer_span[0] <= item.end_line
        )
        return span_overlap or (exact_types and (same_file or same_owner))

    def target_score(item: _JavaCallable) -> int:
        span_overlap = bool(
            item.file == target_file
            and target_span is not None
            and item.begin_line <= target_span[1]
            and target_span[0] <= item.end_line
        )
        return (
            8 * int(_same_frozen_types(item.parameter_types, target_types))
            + 6 * int(span_overlap)
            + 4 * int(item.file == target_file)
            + 4 * int(_same_frozen_owner(item.owner, target_owner))
            + 2 * int(item.method == target_method)
            + int(len(item.parameter_types) == len(target_types))
        )

    def target_candidate(item: _JavaCallable) -> bool:
        if _same_frozen_types(item.parameter_types, target_types):
            return True
        if (
            target_span is not None
            and item.file == target_file
            and item.begin_line == target_span[0]
        ):
            return True
        strongest_peer = max(
            (peer_score(item, peer) for peer in baseline_siblings),
            default=0,
        )
        return target_score(item) > strongest_peer

    for peer in baseline_siblings:
        exact = [
            index
            for index in remaining
            if exact_peer_match(correlations[index][0], peer)
        ]
        if exact:
            remaining.remove(
                min(
                    exact,
                    key=lambda index: _callable_sort_key(
                        correlations[index][0]
                    ),
                )
            )
        else:
            unmatched_siblings.append(peer)

    still_unmatched: list[Mapping[str, Any]] = []
    for peer in unmatched_siblings:
        candidates = [
            index
            for index in remaining
            if not target_candidate(correlations[index][0])
            and strong_peer_candidate(correlations[index][0], peer)
        ]
        if candidates:
            selected = min(
                candidates,
                key=lambda index: (
                    -peer_score(correlations[index][0], peer),
                    _callable_sort_key(correlations[index][0]),
                ),
            )
            remaining.remove(selected)
        else:
            still_unmatched.append(peer)

    quota_candidates = sorted(
        (
            index
            for index in remaining
            if not target_candidate(correlations[index][0])
        ),
        key=lambda index: _callable_sort_key(correlations[index][0]),
    )
    known_target_candidates = [
        index
        for index in remaining
        if target_candidate(correlations[index][0])
    ]
    lineage_ambiguous = bool(
        still_unmatched
        and quota_candidates
        and not known_target_candidates
        and len(quota_candidates) <= len(still_unmatched)
    )
    if not lineage_ambiguous:
        for index in quota_candidates[: len(still_unmatched)]:
            remaining.remove(index)

    kept = [
        correlations[index]
        for index in sorted(
            remaining,
            key=lambda index: _callable_sort_key(correlations[index][0]),
        )
    ]
    return kept, {
        "baseline_sibling_count": len(baseline_siblings),
        "raw_candidate_count": len(correlations),
        "excluded_baseline_sibling_count": len(correlations) - len(kept),
        "remaining_candidate_count": len(kept),
        "unknown_candidate_count": len(quota_candidates),
        "lineage_ambiguous": lineage_ambiguous,
    }, lineage_ambiguous


def _lpl_correlations(
    callables: Sequence[_JavaCallable],
    *,
    identity: Mapping[str, Any],
    owner: str,
    method: str,
    parameter_types: Sequence[str],
) -> list[tuple[_JavaCallable, str]]:
    frozen_file = str(identity.get("file") or "").strip()
    frozen_span = _identity_line_span(identity)
    output: list[tuple[_JavaCallable, str, bool, bool]] = []
    for item in callables:
        if not _same_frozen_owner(item.owner, owner):
            continue
        same_file = bool(frozen_file and item.file == frozen_file)
        span_overlap = bool(
            same_file
            and frozen_span is not None
            and item.begin_line <= frozen_span[1]
            and frozen_span[0] <= item.end_line
        )
        exact_types = _same_frozen_types(
            item.parameter_types,
            parameter_types,
        )
        correlation = ""
        if _same_method(item.method, method):
            correlation = "same_owner_name"
        elif (
            same_file
            and (exact_types or span_overlap)
        ):
            correlation = (
                "renamed_exact_signature"
                if exact_types
                else "renamed_at_frozen_span"
            )
        if correlation:
            output.append(
                (item, correlation, span_overlap, exact_types)
            )
    overlapping = [item for item in output if item[2]]
    if len(overlapping) == 1:
        output = overlapping
    else:
        exact = [item for item in output if item[3]]
        if len(exact) == 1:
            output = exact
    return [
        (item, correlation)
        for item, correlation, _, _ in sorted(
            output,
            key=lambda pair: _callable_sort_key(pair[0]),
        )
    ]


def _same_types(actual: Sequence[str], expected: Sequence[str]) -> bool:
    if len(actual) != len(expected):
        return False
    for actual_type, expected_type in zip(actual, expected):
        if actual_type == expected_type:
            continue
        if _simple_type(actual_type) != _simple_type(expected_type):
            return False
    return True


def _same_frozen_types(
    actual: Sequence[str],
    expected: Sequence[str],
) -> bool:
    return tuple(item.replace("$", ".") for item in actual) == tuple(
        item.replace("$", ".") for item in expected
    )


def _simple_type(type_name: str) -> str:
    return re.sub(
        r"(?:[a-z_][a-z0-9_$]*\.)+([A-Za-z_$][A-Za-z0-9_$]*)",
        r"\1",
        str(type_name),
        flags=re.IGNORECASE,
    )


def _match_exact_group(
    item: _JavaCallable,
    group: str,
) -> tuple[str, str] | None:
    qualified_members = tuple(
        normalize_qualified_group(descriptor) for descriptor in item.descriptors
    )
    simple_members = tuple(normalize_group(descriptor) for descriptor in item.descriptors)
    requested_qualified = tuple(group.split("|"))
    requested_simple = tuple(normalize_group(group).split("|"))

    selected: list[str] = []
    unused = set(range(len(qualified_members)))
    match_mode = "qualified"
    for member in requested_qualified:
        index = next(
            (
                candidate
                for candidate in sorted(unused)
                if qualified_members[candidate] == member
            ),
            None,
        )
        if index is None:
            selected = []
            break
        unused.remove(index)
        selected.append(item.descriptors[index])
    if not selected:
        match_mode = "simple"
        unused = set(range(len(simple_members)))
        for member in requested_simple:
            index = next(
                (
                    candidate
                    for candidate in sorted(unused)
                    if simple_members[candidate] == member
                ),
                None,
            )
            if index is None:
                return None
            unused.remove(index)
            selected.append(item.descriptors[index])
    return normalize_qualified_group("|".join(selected)), match_mode


def _match_anchored_group(
    item: _JavaCallable,
    group: str,
) -> tuple[str, str] | None:
    """Match a callable against the target-resolved group identity.

    Fully qualified conflicts are rejected. A simple type is accepted only
    when its normalized descriptor agrees and at least one side is genuinely
    unresolved (for example, multiple wildcard imports). This prevents an
    unrelated same-simple-name type from invalidating or joining the target
    clump while keeping the Guard independent of a project type catalog.
    """
    exact = _match_exact_qualified_group(item, group)
    if exact is not None:
        return exact, "qualified"

    requested = tuple(group.split("|"))
    actual = tuple(item.descriptors)
    unused = set(range(len(actual)))
    selected: list[str] = []
    for member in requested:
        index = next(
            (
                candidate
                for candidate in sorted(unused)
                if _compatible_group_member(actual[candidate], member)
            ),
            None,
        )
        if index is None:
            return None
        unused.remove(index)
        selected.append(actual[index])
    return normalize_qualified_group("|".join(selected)), "compatible"


def _match_exact_qualified_group(
    item: _JavaCallable,
    group: str,
) -> str | None:
    qualified_members = tuple(
        normalize_qualified_group(descriptor) for descriptor in item.descriptors
    )
    unused = set(range(len(qualified_members)))
    selected: list[str] = []
    for member in group.split("|"):
        index = next(
            (
                candidate
                for candidate in sorted(unused)
                if qualified_members[candidate] == member
            ),
            None,
        )
        if index is None:
            return None
        unused.remove(index)
        selected.append(item.descriptors[index])
    return normalize_qualified_group("|".join(selected))


def _compatible_group_member(actual: str, expected: str) -> bool:
    if normalize_group(actual) != normalize_group(expected):
        return False
    actual_type = _descriptor_type(actual)
    expected_type = _descriptor_type(expected)
    if actual_type == expected_type:
        return True
    return not (
        _is_fully_qualified_type(actual_type)
        and _is_fully_qualified_type(expected_type)
    )


def _descriptor_type(descriptor: str) -> str:
    return str(descriptor).rsplit(":", 1)[0].strip()


def _is_fully_qualified_type(type_name: str) -> bool:
    erased = re.sub(r"<.*>", "", str(type_name)).removesuffix("...")
    erased = erased.removesuffix("[]")
    first = erased.split(".", 1)[0]
    return "." in erased and bool(first) and first[:1].islower()


def _matches_data_clump_anchor(
    item: _JavaCallable,
    *,
    target: LocationTarget,
    target_file: str,
    identity: Mapping[str, Any],
) -> bool:
    if _has_anchor_identity(identity):
        method = _method_name(identity.get("method") or "")
        owner = str(identity.get("class") or identity.get("owner") or "")
        types = _type_tuple(identity.get("parameter_types"))
        frozen_file = _frozen_file(identity.get("file")) or target_file
        owner_matches = not owner or (
            _same_frozen_owner(item.owner, owner)
            if identity.get("file")
            else _same_owner(item.owner, owner)
        )
        return (
            frozen_file == target_file
            and item.file == frozen_file
            and _same_method(item.method, method)
            and owner_matches
            and (not types or _same_types(item.parameter_types, types))
        )
    if item.file != target_file:
        return False
    if target.method and not _same_method(item.method, _method_name(target.method)):
        return False
    if target.class_name and not _same_owner(item.owner, target.class_name):
        return False
    if target.line is not None and not (
        item.begin_line <= int(target.line) <= item.end_line
    ):
        return False
    hint_types = _signature_hint_types(str(target.method or ""))
    return not hint_types or _same_types(item.parameter_types, hint_types)


def _has_anchor_identity(identity: Mapping[str, Any]) -> bool:
    return any(
        identity.get(key)
        for key in ("class", "file", "method", "owner", "parameter_types")
    )


def _frozen_file(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return ""
    return PurePosixPath(text).as_posix()


def _callable_sort_key(item: _JavaCallable) -> tuple[Any, ...]:
    return (
        item.file,
        item.begin_line,
        item.owner,
        item.method,
        item.parameter_types,
    )


def _walk(node: Node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _node_text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode(
        "utf-8", errors="replace"
    )


def _parse_recovery_unresolved(
    recoveries: Sequence[Mapping[str, Any]],
) -> bool:
    return any(
        int(item.get("skipped_callable_count") or 0) > 0
        for item in recoveries
    )


def _violation(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **details}


def _result(
    *,
    ok: bool,
    target_match_count: int,
    target_smell_present: bool,
    target_missing: bool,
    objectives: Mapping[str, Any],
    entity_identity: Mapping[str, Any],
    witness: Mapping[str, Any],
    guard_violations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "target_match_count": int(target_match_count),
        "target_smell_present": bool(target_smell_present),
        "target_missing": bool(target_missing),
        "objectives": dict(objectives),
        "entity_identity": dict(entity_identity),
        "witness": dict(witness),
        "guard_violations": [dict(item) for item in guard_violations],
    }


def _error_result(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, TargetRelationalGuardError):
        violation = exc.violation()
    elif isinstance(exc, GuardScopeError):
        violation = {
            "code": exc.status,
            "message": exc.message,
            **exc.details,
        }
    else:
        violation = {
            "code": "TARGET_GUARD_UNAVAILABLE",
            "message": str(exc),
        }
    return _result(
        ok=False,
        target_match_count=0,
        target_smell_present=False,
        target_missing=True,
        objectives={},
        entity_identity={},
        witness={},
        guard_violations=[violation],
    )


__all__ = [
    "DATA_CLUMPS_CLASS_THRESHOLD",
    "DATA_CLUMPS_METHOD_NAME_THRESHOLD",
    "DATA_CLUMPS_OCCURRENCE_THRESHOLD",
    "LONG_PARAMETER_LIST_THRESHOLD",
    "TargetRelationalGuardError",
    "evaluate_data_clumps_guard",
    "evaluate_long_parameter_list_guard",
]
