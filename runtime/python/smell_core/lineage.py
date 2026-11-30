"""Deterministic declaration lineage on top of GumTree mappings.

GumTree supplies syntax-aware node mappings.  This module owns the smaller
Guard contract: a frozen declaration either has one verifiable successor, was
deleted, or is unresolved.  It deliberately has no score threshold and no
secondary heuristic resolver.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from typing import Callable, Mapping

from .guard_scope import GuardScopeError, read_baseline_bytes, read_current_bytes


GUMTREE_LINEAGE_CONTRACT = "gumtree-declaration-lineage/v1"


@dataclass(frozen=True)
class DeclarationIdentity:
    language: str
    path: str
    name: str
    owner: str
    parameter_fingerprints: tuple[str, ...]
    begin_line: int
    end_line: int


@dataclass(frozen=True)
class MappedDeclaration:
    path: str
    name: str
    owner: str
    parameter_fingerprints: tuple[str, ...]
    begin_line: int
    end_line: int
    descendant_declarations: tuple[str, ...] = ()
    identical_inserted_declarations: tuple[str, ...] = ()

    def identity(self, language: str) -> DeclarationIdentity:
        return DeclarationIdentity(
            language=language,
            path=self.path,
            name=self.name,
            owner=self.owner,
            parameter_fingerprints=self.parameter_fingerprints,
            begin_line=self.begin_line,
            end_line=self.end_line,
        )


@dataclass(frozen=True)
class GumTreeReport:
    valid: bool
    mappings: tuple[MappedDeclaration, ...]
    error: str = ""
    unresolved_reason: str = ""


@dataclass(frozen=True)
class DeclarationLineage:
    status: str
    reason: str
    declaration: DeclarationIdentity | None = None
    error: str = ""


SuccessorPredicate = Callable[[DeclarationIdentity, DeclarationIdentity], bool]
SuccessorSelector = Callable[
    [
        DeclarationIdentity,
        MappedDeclaration,
        tuple[DeclarationIdentity, ...],
    ],
    tuple[DeclarationIdentity, ...],
]


def resolve_declaration_lineage(
    frozen: DeclarationIdentity,
    *,
    current_declarations: tuple[DeclarationIdentity, ...],
    report: GumTreeReport,
    successor_predicate: SuccessorPredicate | None = None,
    successor_selector: SuccessorSelector | None = None,
) -> DeclarationLineage:
    """Resolve one frozen declaration without heuristic fallbacks.

    Stable declaration identity is checked before GumTree because Extract
    Method may map the source declaration node to the extracted helper even
    while the original declaration survives.  All other migrations require a
    unique, parse-valid GumTree mapping.
    """

    exact = tuple(
        declaration
        for declaration in current_declarations
        if _same_frozen_declaration(declaration, frozen)
    )
    if len(exact) == 1:
        return DeclarationLineage(
            status="mapped",
            reason="exact_frozen_declaration",
            declaration=exact[0],
        )
    # A shared owner can legally contain multiple declarations with the same
    # stable signature (notably enum-constant overrides). In that case the
    # frozen source span must be disambiguated by GumTree instead of rejecting
    # before the mapper runs.
    if not report.valid:
        return DeclarationLineage(
            status="unresolved",
            reason="parse_invalid",
            error=report.error,
        )
    if report.unresolved_reason:
        return DeclarationLineage(
            status="unresolved",
            reason=report.unresolved_reason,
        )
    if len(report.mappings) > 1:
        return DeclarationLineage(
            status="unresolved",
            reason="multiple_gumtree_mappings",
        )
    if not report.mappings:
        if len(exact) > 1:
            return DeclarationLineage(
                status="unresolved",
                reason="duplicate_frozen_declaration",
            )
        return DeclarationLineage(
            status="deleted",
            reason="gumtree_unmapped",
        )

    mapping = report.mappings[0]
    if mapping.identical_inserted_declarations:
        return DeclarationLineage(
            status="unresolved",
            reason="duplicate_successor",
        )
    if successor_selector is not None:
        selected = tuple(
            declaration
            for declaration in successor_selector(
                frozen,
                mapping,
                current_declarations,
            )
            if declaration in current_declarations
        )
        selected = tuple(dict.fromkeys(selected))
        if len(selected) == 1:
            return DeclarationLineage(
                status="mapped",
                reason="gumtree_identity_transition",
                declaration=selected[0],
            )
        return DeclarationLineage(
            status="unresolved",
            reason=(
                "multiple_eligible_successors"
                if selected
                else "identity_transition_no_successor"
            ),
        )
    if successor_predicate is not None:
        mapped_spans = {
            (mapping.path.replace("\\", "/"), mapping.begin_line, mapping.end_line),
            *(
                span
                for raw in mapping.descendant_declarations
                for span in [_declaration_span(raw)]
                if span is not None
            ),
        }
        eligible = tuple(
            declaration
            for declaration in current_declarations
            if successor_predicate(frozen, declaration)
            and (
                declaration.path.replace("\\", "/"),
                declaration.begin_line,
                declaration.end_line,
            )
            in mapped_spans
        )
        if len(eligible) == 1:
            return DeclarationLineage(
                status="mapped",
                reason="gumtree_identity_transition",
                declaration=eligible[0],
            )
        if len(eligible) > 1:
            return DeclarationLineage(
                status="unresolved",
                reason="multiple_eligible_successors",
            )
    if len(set(mapping.descendant_declarations)) > 1:
        return DeclarationLineage(
            status="unresolved",
            reason=(
                "identity_transition_split_unresolved"
                if successor_predicate is not None
                else "split_successor"
            ),
        )
    return DeclarationLineage(
        status="mapped",
        reason="gumtree_mapping",
        declaration=mapping.identity(frozen.language),
    )


def resolve_declaration_lineage_from_sources(
    frozen: DeclarationIdentity,
    *,
    baseline_source: str,
    current_sources: Mapping[str, str],
    current_declarations: tuple[DeclarationIdentity, ...],
    baseline_sources: Mapping[str, str] | None = None,
    jar_path: str | Path | None = None,
    timeout_seconds: float = 30.0,
    successor_predicate: SuccessorPredicate | None = None,
    successor_selector: SuccessorSelector | None = None,
) -> DeclarationLineage:
    """Run the pinned GumTree adapter and resolve one declaration lineage."""

    exact = tuple(
        declaration
        for declaration in current_declarations
        if _same_frozen_declaration(declaration, frozen)
    )
    if len(exact) == 1:
        return DeclarationLineage(
            status="mapped",
            reason="exact_frozen_declaration",
            declaration=exact[0],
        )
    report = _invoke_gumtree(
        frozen,
        baseline_source=baseline_source,
        current_sources=current_sources,
        current_declarations=current_declarations,
        baseline_sources=baseline_sources,
        jar_path=jar_path,
        timeout_seconds=timeout_seconds,
    )
    return resolve_declaration_lineage(
        frozen,
        current_declarations=current_declarations,
        report=report,
        successor_predicate=successor_predicate,
        successor_selector=successor_selector,
    )


def resolve_project_declaration_lineage(
    project_root: str | Path,
    baseline_commit: str,
    frozen: DeclarationIdentity,
    *,
    candidate_paths: tuple[str, ...],
    paired_scope: bool = False,
    current_declarations: tuple[DeclarationIdentity, ...],
    successor_predicate: SuccessorPredicate | None = None,
    successor_selector: SuccessorSelector | None = None,
) -> DeclarationLineage:
    """Read one baseline blob and an explicit current scope, then resolve."""

    if not baseline_commit:
        return DeclarationLineage("unresolved", "baseline_commit_missing")
    try:
        baseline_bytes = read_baseline_bytes(
            project_root,
            baseline_commit,
            frozen.path,
        )
        if baseline_bytes is None:
            return DeclarationLineage("unresolved", "baseline_source_missing")
        # GumTree consumes text, while the Guard source contract remains
        # byte-preserving. Invalid UTF-8 commonly occurs in legacy comments;
        # one replacement character per invalid byte preserves line spans and
        # lets the parser decide whether the declaration itself is valid.
        baseline_source = baseline_bytes.decode("utf-8", errors="replace")
        current_sources = {
            relative: source.decode("utf-8", errors="replace")
            for relative in sorted(set(candidate_paths))
            for source in [read_current_bytes(project_root, relative)]
            if source is not None
        }
        baseline_sources = None
        if paired_scope:
            baseline_sources = {
                relative: source.decode("utf-8", errors="replace")
                for relative in sorted(set(candidate_paths))
                for source in [read_baseline_bytes(project_root, baseline_commit, relative)]
                if source is not None
            }
    except (GuardScopeError, OSError) as exc:
        return DeclarationLineage(
            "unresolved",
            "source_read_failed",
            error=str(exc),
        )
    return resolve_declaration_lineage_from_sources(
        frozen,
        baseline_sources=baseline_sources,
        baseline_source=baseline_source,
        current_sources=current_sources,
        current_declarations=current_declarations,
        successor_predicate=successor_predicate,
        successor_selector=successor_selector,
    )


def _declaration_span(raw: str) -> tuple[str, int, int] | None:
    path, separator, tail = str(raw).rpartition(":")
    if not separator:
        return None
    path, separator, begin = path.rpartition(":")
    if not separator:
        return None
    try:
        return path.replace("\\", "/"), int(begin), int(tail)
    except ValueError:
        return None


def _invoke_gumtree(
    frozen: DeclarationIdentity,
    *,
    baseline_source: str,
    current_sources: Mapping[str, str],
    current_declarations: tuple[DeclarationIdentity, ...],
    baseline_sources: Mapping[str, str] | None = None,
    jar_path: str | Path | None,
    timeout_seconds: float,
) -> GumTreeReport:
    resolved_jar = _gumtree_jar(jar_path)
    if resolved_jar is None:
        return GumTreeReport(False, (), "gumtree_runtime_unavailable")
    if baseline_sources is not None:
        return _invoke_gumtree_request(
            frozen, baseline_source=baseline_source, current_sources=current_sources,
            current_declarations=current_declarations, baseline_sources=baseline_sources,
            resolved_jar=resolved_jar, timeout_seconds=timeout_seconds,
        )
    same_path = {
        path: source
        for path, source in current_sources.items()
        if path.replace("\\", "/") == frozen.path.replace("\\", "/")
    }
    if same_path:
        same_path_report = _invoke_gumtree_request(
            frozen,
            baseline_source=baseline_source,
            current_sources=same_path,
            current_declarations=current_declarations,
            resolved_jar=resolved_jar,
            timeout_seconds=timeout_seconds,
        )
        if (
            not same_path_report.valid
            or same_path_report.mappings
            or same_path_report.unresolved_reason
        ):
            return same_path_report
    remaining_sources = {
        path: source
        for path, source in current_sources.items()
        if path.replace("\\", "/") != frozen.path.replace("\\", "/")
    }
    if not remaining_sources:
        return same_path_report if same_path else GumTreeReport(True, ())
    return _invoke_gumtree_request(
        frozen,
        baseline_source=baseline_source,
        current_sources=remaining_sources,
        current_declarations=current_declarations,
        resolved_jar=resolved_jar,
        timeout_seconds=timeout_seconds,
    )


def _invoke_gumtree_request(
    frozen: DeclarationIdentity,
    *,
    baseline_source: str,
    current_sources: Mapping[str, str],
    current_declarations: tuple[DeclarationIdentity, ...],
    baseline_sources: Mapping[str, str] | None = None,
    resolved_jar: Path,
    timeout_seconds: float,
) -> GumTreeReport:
    request = {
        "schema": "smell-gumtree-lineage-request/v1",
        "language": frozen.language,
        "baseline": {"path": frozen.path, "source": baseline_source},
        "baselinePeers": [
            {"path": path, "source": source}
            for path, source in sorted((baseline_sources or {}).items())
            if path != frozen.path
        ],
        "target": {
            "beginLine": frozen.begin_line,
            "endLine": frozen.end_line,
        },
        "current": [
            {"path": path, "source": source}
            for path, source in sorted(current_sources.items())
        ],
    }
    try:
        completed = subprocess.run(
            ("java", "-jar", str(resolved_jar)),
            input=json.dumps(request, ensure_ascii=False),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GumTreeReport(False, (), f"gumtree_process_failed:{type(exc).__name__}")
    if completed.returncode != 0:
        return GumTreeReport(False, (), "gumtree_process_failed")
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return GumTreeReport(False, (), "gumtree_response_invalid")
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != "smell-gumtree-lineage-report/v1"
    ):
        return GumTreeReport(False, (), "gumtree_response_schema_invalid")
    if payload.get("valid") is not True:
        error = str(payload.get("error") or "gumtree_report_invalid")
        path = str(payload.get("errorPath") or "")
        return GumTreeReport(False, (), f"{error}:{path}" if path else error)
    if request["baselinePeers"] and not payload.get("unresolvedReason") and payload.get("matchingScope") != "paired-scope":
        return GumTreeReport(False, (), "gumtree_paired_scope_runtime_required")
    unresolved_reason = str(payload.get("unresolvedReason") or "")
    raw_mappings = payload.get("mappings")
    if not isinstance(raw_mappings, list):
        return GumTreeReport(False, (), "gumtree_mappings_invalid")

    mapped: list[MappedDeclaration] = []
    for item in raw_mappings:
        if not isinstance(item, dict):
            return GumTreeReport(False, (), "gumtree_mapping_invalid")
        path = str(item.get("path") or "").replace("\\", "/")
        begin = item.get("beginLine")
        end = item.get("endLine")
        matches = [
            declaration
            for declaration in current_declarations
            if declaration.path.replace("\\", "/") == path
            and declaration.begin_line == begin
            and declaration.end_line == end
        ]
        if len(matches) != 1:
            return GumTreeReport(False, (), "mapped_declaration_not_found")
        declaration = matches[0]
        descendants = item.get("descendantDeclarations")
        identical = item.get("identicalInsertedDeclarations")
        if not isinstance(descendants, list) or not isinstance(identical, list):
            return GumTreeReport(False, (), "gumtree_mapping_evidence_invalid")
        mapped.append(
            MappedDeclaration(
                path=declaration.path,
                name=declaration.name,
                owner=declaration.owner,
                parameter_fingerprints=declaration.parameter_fingerprints,
                begin_line=declaration.begin_line,
                end_line=declaration.end_line,
                descendant_declarations=tuple(str(value) for value in descendants),
                identical_inserted_declarations=tuple(str(value) for value in identical),
            )
        )
    return GumTreeReport(
        True,
        tuple(mapped),
        unresolved_reason=unresolved_reason,
    )


def _gumtree_jar(explicit: str | Path | None) -> Path | None:
    configured = explicit or os.environ.get("SMELL_GUMTREE_LINEAGE_JAR")
    if configured:
        candidate = Path(configured).expanduser()
        return candidate.resolve() if candidate.is_file() else None
    image_jar = Path("/opt/opencode-runtime/gumtree-lineage/gumtree-lineage.jar")
    if image_jar.is_file():
        return image_jar
    local_jar = (
        Path(__file__).resolve().parents[2]
        / "gumtree-lineage"
        / "target"
        / "gumtree-lineage.jar"
    )
    return local_jar if local_jar.is_file() else None


def _same_frozen_declaration(
    current: DeclarationIdentity,
    frozen: DeclarationIdentity,
) -> bool:
    return (
        current.language == frozen.language
        and current.path.replace("\\", "/") == frozen.path.replace("\\", "/")
        and current.name == frozen.name
        and current.owner == frozen.owner
        and current.parameter_fingerprints == frozen.parameter_fingerprints
    )


__all__ = [
    "DeclarationIdentity",
    "DeclarationLineage",
    "GUMTREE_LINEAGE_CONTRACT",
    "GumTreeReport",
    "MappedDeclaration",
    "resolve_declaration_lineage",
    "resolve_declaration_lineage_from_sources",
    "resolve_project_declaration_lineage",
]
