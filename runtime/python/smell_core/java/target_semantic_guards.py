"""Target-scoped semantic Guard capture and verification.

This module deliberately is not a project detector.  It builds one semantic
model from caller-supplied production files, runs exactly one requested smell
evaluator, and returns a bounded target decision.  Build/test and checkpoint
status remain the responsibility of the outer Guard contract.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..analysis import method_basename
from ..lineage import (
    GUMTREE_LINEAGE_CONTRACT,
    DeclarationIdentity,
    DeclarationLineage,
    resolve_project_declaration_lineage,
)
from ..location import LocationTarget, parse_location_descriptor
from ..target_context import validate_target_context
from . import semantic_detector as semantic
from .catalog_identity import stable_java_method_signature
from .detector_utils import normalize_path


SUPPORTED_TARGET_SEMANTIC_GUARDS = frozenset(
    {"feature_envy", "god_class", "refused_bequest", "dead_code"}
)
WITNESS_LIMIT = 6
VIOLATION_LIMIT = 8
TEXT_LIMIT = 180
RECEIVER_ACCESS_WORKLIST_LIMIT = 32

_EVALUATOR_NAMES = {
    "feature_envy": "_detect_feature_envy",
    "god_class": "_detect_god_class",
    "refused_bequest": "_detect_refused_bequest",
    "dead_code": "_detect_dead_code",
}


def capture_target_semantic_guard(
    smell: str,
    project_root: str | Path,
    location: str,
    selector: Mapping[str, Any] | None,
    analysis_files: Iterable[str | Path],
    classpath: str = "",
) -> dict[str, Any]:
    """Capture exactly one target finding from an explicit analysis scope."""
    normalized_smell = _supported_smell(smell)
    root = Path(project_root).expanduser().resolve()
    normalized_selector = validate_target_context(selector)
    try:
        target = parse_location_descriptor(location, root)
        model = semantic.build_scoped_project_model(
            root,
            tuple(analysis_files),
            classpath,
        )
        if semantic.scoped_model_has_parse_errors(model):
            raise ValueError("SCOPED_SOURCE_PARSE_UNRESOLVED")
        findings = _run_evaluator(normalized_smell, model)
        matches = _capture_matches(
            normalized_smell,
            findings,
            model,
            target,
            normalized_selector,
        )
        declarations = _capture_declarations(
            normalized_smell,
            model,
            target,
            normalized_selector,
        )
    except Exception as exc:
        return _analysis_failed(exc)

    target_missing = len(declarations) == 0
    if len(matches) != 1:
        violation = "TARGET_FINDING_NOT_FOUND" if not matches else "TARGET_AMBIGUOUS"
        objectives = _objectives(
            normalized_smell,
            model,
            None,
            declarations,
        )
        return _snapshot(
            smell=normalized_smell,
            ok=False,
            target_match_count=len(matches),
            target_smell_present=bool(matches),
            target_missing=target_missing,
            objectives=objectives,
            responsibility_clusters=_responsibility_clusters(
                normalized_smell,
                declarations,
                objectives,
            ),
            entity_identity={},
            witness=[
                _finding_witness(normalized_smell, item, model, role="candidate")
                for item in matches[:WITNESS_LIMIT]
            ],
            guard_violations=[violation],
        )

    match = matches[0]
    identity = _finding_identity(normalized_smell, match, model)
    peers = [
        item
        for item in sorted(findings, key=_finding_sort_key)
        if id(item) != id(match)
    ]
    target_witness = _finding_witness(
        normalized_smell,
        match,
        model,
        role="target",
    )
    target_witness["baseline_peer_count"] = len(peers)
    target_witness["baseline_peer_witness_truncated"] = (
        len(peers) > WITNESS_LIMIT - 1
    )
    objectives = _objectives(normalized_smell, model, match, declarations)
    return _snapshot(
        smell=normalized_smell,
        ok=True,
        target_match_count=1,
        target_smell_present=True,
        target_missing=False,
        objectives=objectives,
        responsibility_clusters=_responsibility_clusters(
            normalized_smell,
            declarations,
            objectives,
        ),
        entity_identity=identity,
        receiver_access_worklist=_receiver_access_worklist(
            normalized_smell,
            model,
            match,
            declarations,
        ),
        witness=[target_witness]
        + [
            _finding_witness(
                normalized_smell,
                item,
                model,
                role="baseline_peer",
            )
            for item in peers[: WITNESS_LIMIT - 1]
        ],
        guard_violations=[],
    )


def evaluate_target_semantic_guard(
    smell: str,
    project_root: str | Path,
    location: str,
    selector: Mapping[str, Any] | None,
    analysis_files: Iterable[str | Path],
    baseline: Mapping[str, Any],
    classpath: str = "",
    changed_line_ranges: Mapping[
        str | Path,
        Sequence[Sequence[int] | Mapping[str, int]],
    ]
    | None = None,
    baseline_commit: str = "",
) -> dict[str, Any]:
    """Re-evaluate one frozen target inside its target-plus-change scope.

    Changed-line ranges remain accepted for caller compatibility, but do not
    define target identity.  An unrelated finding in edited code is not proof
    that the frozen finding moved there.
    """
    del changed_line_ranges
    normalized_smell = _supported_smell(smell)
    root = Path(project_root).expanduser().resolve()
    validate_target_context(selector)
    baseline_identity = baseline.get("entity_identity")
    if (
        baseline.get("ok") is not True
        or not isinstance(baseline_identity, Mapping)
        or baseline_identity.get("smell") != normalized_smell
    ):
        return _snapshot(
            ok=False,
            guard_violations=["BASELINE_TARGET_INVALID"],
        )

    try:
        # Parse the current location as an admission check, but frozen identity
        # is authoritative after capture and is intentionally line-independent.
        parse_location_descriptor(location, root)
        model = semantic.build_scoped_project_model(
            root,
            tuple(analysis_files),
            classpath,
        )
        if semantic.scoped_model_has_parse_errors(model):
            raise ValueError("SCOPED_SOURCE_PARSE_UNRESOLVED")
        findings = _run_evaluator(normalized_smell, model)
        current_identity: Mapping[str, Any] = baseline_identity
        lineage: DeclarationLineage | None = None
        if normalized_smell == "feature_envy" and baseline_commit:
            if baseline_identity.get("lineage_contract") != GUMTREE_LINEAGE_CONTRACT:
                raise ValueError("BASELINE_TARGET_LINEAGE_CONTRACT_MISSING")
            lineage = _resolve_semantic_method_lineage(
                root,
                baseline_commit,
                baseline_identity,
                model,
            )
            if lineage.status == "unresolved":
                raise ValueError(
                    f"TARGET_LINEAGE_UNRESOLVED:{lineage.reason}:{lineage.error}"
                )
            if lineage.status == "mapped":
                current_identity = _mapped_semantic_identity(
                    baseline_identity,
                    lineage,
                    model,
                )
        declarations = (
            []
            if lineage is not None and lineage.status == "deleted"
            else _identity_declarations(
                normalized_smell,
                model,
                current_identity,
            )
        )
        matches = [
            item
            for item in findings
            if _same_identity(
                normalized_smell,
                current_identity,
                _finding_identity(normalized_smell, item, model),
            )
        ] if not (lineage is not None and lineage.status == "deleted") else []
    except Exception as exc:
        return _analysis_failed(exc, entity_identity=dict(baseline_identity))

    violations: list[str] = []
    if matches:
        violations.append("TARGET_SMELL_REMAINS")
    if len(matches) > 1:
        violations.append("TARGET_AMBIGUOUS")
    relocations = (
        []
        if normalized_smell == "feature_envy"
        and baseline_commit
        and baseline_identity.get("lineage_contract") == GUMTREE_LINEAGE_CONTRACT
        else _relocations(
            normalized_smell,
            findings,
            matches,
            model,
            baseline,
        )
    )
    violations.extend(
        f"FEATURE_ENVY_RELOCATED:{_finding_label(item)}"
        for item in relocations
    )

    target_match = matches[0] if len(matches) == 1 else None
    witness = [
        _finding_witness(normalized_smell, item, model, role="target")
        for item in matches[:1]
    ]
    if lineage is not None:
        declaration = lineage.declaration
        witness.insert(
            0,
            {
                "role": "declaration_lineage",
                "contract": GUMTREE_LINEAGE_CONTRACT,
                "status": lineage.status,
                "reason": lineage.reason,
                "file": declaration.path if declaration is not None else "",
                "begin_line": (
                    declaration.begin_line if declaration is not None else 0
                ),
                "end_line": declaration.end_line if declaration is not None else 0,
            },
        )
    if not matches and declarations:
        witness.append(
            _declaration_witness(
                normalized_smell,
                declarations[0],
                model,
                role="target_declaration",
            )
        )
    witness.extend(
        _finding_witness(normalized_smell, item, model, role="relocation")
        for item in relocations[: max(0, WITNESS_LIMIT - len(witness))]
    )
    objectives = _objectives(
        normalized_smell,
        model,
        target_match,
        declarations,
    )
    return _snapshot(
        smell=normalized_smell,
        ok=len(matches) <= 1,
        target_match_count=len(matches),
        target_smell_present=bool(matches or relocations),
        target_missing=not declarations,
        objectives=objectives,
        responsibility_clusters=_responsibility_clusters(
            normalized_smell,
            declarations,
            objectives,
        ),
        entity_identity=dict(baseline_identity),
        receiver_access_worklist=_receiver_access_worklist(
            normalized_smell,
            model,
            target_match,
            declarations,
        ),
        witness=witness,
        guard_violations=violations,
    )


def _supported_smell(smell: str) -> str:
    normalized = str(smell or "").strip().lower()
    if normalized not in SUPPORTED_TARGET_SEMANTIC_GUARDS:
        raise ValueError(f"unsupported target semantic guard: {smell}")
    return normalized


def _run_evaluator(smell: str, model: semantic.ProjectModel) -> list[semantic.SemanticFinding]:
    evaluator = getattr(semantic, _EVALUATOR_NAMES[smell])
    return list(evaluator(model))


def _capture_matches(
    smell: str,
    findings: Sequence[semantic.SemanticFinding],
    model: semantic.ProjectModel,
    target: LocationTarget,
    selector: Mapping[str, Any],
) -> list[semantic.SemanticFinding]:
    candidates = [
        item
        for item in findings
        if _same_file(item.file, target.project_path)
    ]
    wanted_class = _selector_class(target, selector)
    if wanted_class:
        candidates = [
            item
            for item in candidates
            if _same_class(item.class_name, wanted_class)
        ]
    if smell != "god_class":
        wanted_method = _selector_method(target, selector)
        if wanted_method:
            candidates = [
                item
                for item in candidates
                if _same_method(item.method, wanted_method)
            ]
    if smell == "refused_bequest" and selector.get("parent"):
        candidates = [
            item
            for item in candidates
            if _same_class(
                str(item.attributes.get("parent") or ""),
                str(selector["parent"]),
            )
        ]
    parameter_count = selector.get("target_parameter_count")
    if parameter_count is not None:
        candidates = [
            item
            for item in candidates
            if int(item.attributes.get("parameter_count") or -1)
            == int(parameter_count)
        ]
    if target.line:
        containing = [
            item
            for item in candidates
            if int(item.begin_line) <= int(target.line) <= int(item.end_line)
        ]
        candidates = containing
    return sorted(candidates, key=_finding_sort_key)


def _capture_declarations(
    smell: str,
    model: semantic.ProjectModel,
    target: LocationTarget,
    selector: Mapping[str, Any],
) -> list[Any]:
    if smell == "god_class":
        candidates = [
            item
            for item in model.classes.values()
            if _same_file(item.file, target.project_path)
        ]
        wanted_class = _selector_class(target, selector)
        if wanted_class:
            candidates = [
                item for item in candidates if _same_class(item.qualified_name, wanted_class)
            ]
        if target.line:
            candidates = [
                item
                for item in candidates
                if int(item.begin_line) <= int(target.line) <= int(item.end_line)
            ]
        return candidates

    candidates = [
        item
        for item in model.methods
        if _same_file(item.file, target.project_path)
    ]
    wanted_class = _selector_class(target, selector)
    if wanted_class:
        candidates = [
            item for item in candidates if _same_class(item.owner_qualified_name, wanted_class)
        ]
    wanted_method = _selector_method(target, selector)
    if wanted_method:
        candidates = [
            item for item in candidates if _same_method(item.method_signature, wanted_method)
        ]
    parameter_count = selector.get("target_parameter_count")
    if parameter_count is not None:
        candidates = [
            item
            for item in candidates
            if len(item.parameter_descriptors) == int(parameter_count)
        ]
    if target.line:
        candidates = [
            item
            for item in candidates
            if int(item.begin_line) <= int(target.line) <= int(item.end_line)
        ]
    return candidates


def _identity_declarations(
    smell: str,
    model: semantic.ProjectModel,
    identity: Mapping[str, Any],
) -> list[Any]:
    if smell == "god_class":
        return [
            item
            for item in model.classes.values()
            if _same_file(item.file, identity.get("file"))
            and _same_class(item.qualified_name, identity.get("class"))
        ]
    return [
        item
        for item in model.methods
        if _same_file(item.file, identity.get("file"))
        and _same_class(item.owner_qualified_name, identity.get("class"))
        and _same_method(item.method_signature, identity.get("method"))
    ]


def _finding_identity(
    smell: str,
    finding: semantic.SemanticFinding,
    model: semantic.ProjectModel,
) -> dict[str, Any]:
    if smell == "god_class":
        record = _class_record_for_finding(model, finding)
        return {
            "smell": smell,
            "file": _clean_path(finding.file),
            "class": str(
                record.qualified_name if record is not None else finding.class_name
            ),
        }
    record = _method_record_for_finding(model, finding)
    identity: dict[str, Any] = {
        "smell": smell,
        "file": _clean_path(finding.file),
        "class": str(
            record.owner_qualified_name if record is not None else finding.class_name
        ),
        "method": _stable_method(finding.method),
    }
    if record is not None:
        identity.update(
            {
                "begin_line": int(record.begin_line),
                "end_line": int(record.end_line),
                "parameter_types": list(record.parameter_types),
                "lineage_contract": GUMTREE_LINEAGE_CONTRACT,
            }
        )
    if smell == "refused_bequest":
        identity["parent"] = str(finding.attributes.get("parent") or "")
    if smell == "dead_code":
        identity["kind"] = str(finding.attributes.get("kind") or "")
    return identity


def _resolve_semantic_method_lineage(
    project_root: Path,
    baseline_commit: str,
    identity: Mapping[str, Any],
    model: semantic.ProjectModel,
) -> DeclarationLineage:
    frozen_file = str(identity.get("file") or "")
    begin = identity.get("begin_line")
    end = identity.get("end_line")
    if (
        not baseline_commit
        or not frozen_file
        or not isinstance(begin, int)
        or not isinstance(end, int)
    ):
        return DeclarationLineage("unresolved", "baseline_identity_invalid")
    frozen = DeclarationIdentity(
        language="java",
        path=frozen_file,
        name=method_basename(str(identity.get("method") or "")) or "",
        owner=str(identity.get("class") or ""),
        parameter_fingerprints=tuple(
            str(value) for value in list(identity.get("parameter_types") or ())
        ),
        begin_line=begin,
        end_line=end,
    )
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=str(item.file),
            name=str(item.method_name),
            owner=str(item.owner_qualified_name),
            parameter_fingerprints=tuple(str(value) for value in item.parameter_types),
            begin_line=int(item.begin_line),
            end_line=int(item.end_line),
        )
        for item in model.methods
    )
    return resolve_project_declaration_lineage(
        project_root,
        baseline_commit,
        frozen,
        candidate_paths=tuple(sorted({str(item.file) for item in model.methods})),
        paired_scope=True,
        current_declarations=current,
    )


def _mapped_semantic_identity(
    baseline_identity: Mapping[str, Any],
    lineage: DeclarationLineage,
    model: semantic.ProjectModel,
) -> dict[str, Any]:
    declaration = lineage.declaration
    if declaration is None:
        raise ValueError("TARGET_LINEAGE_MAPPED_DECLARATION_MISSING")
    records = [
        item
        for item in model.methods
        if str(item.file) == declaration.path
        and int(item.begin_line) == declaration.begin_line
        and int(item.end_line) == declaration.end_line
    ]
    if len(records) != 1:
        raise ValueError("TARGET_LINEAGE_MAPPED_DECLARATION_MISSING")
    record = records[0]
    return {
        **dict(baseline_identity),
        "file": str(record.file),
        "class": str(record.owner_qualified_name),
        "method": _stable_method(record.method_signature),
        "begin_line": int(record.begin_line),
        "end_line": int(record.end_line),
        "parameter_types": list(record.parameter_types),
    }


def _same_identity(
    smell: str,
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
) -> bool:
    if not _same_file(baseline.get("file"), current.get("file")):
        return False
    if not _same_class(baseline.get("class"), current.get("class")):
        return False
    if smell == "god_class":
        return True
    if not _same_method(baseline.get("method"), current.get("method")):
        return False
    if smell == "refused_bequest" and not _same_class(
        baseline.get("parent"), current.get("parent")
    ):
        return False
    if smell == "dead_code":
        return str(baseline.get("kind") or "") == str(
            current.get("kind") or ""
        )
    return True


def _objectives(
    smell: str,
    model: semantic.ProjectModel,
    finding: semantic.SemanticFinding | None,
    declarations: Sequence[Any],
) -> dict[str, float]:
    if smell == "feature_envy":
        record = declarations[0] if len(declarations) == 1 else None
        if record is not None:
            profile = semantic._designite_feature_envy_profile(model, record)
            return {
                "envy_access_diff": float(profile.envy_access_diff),
                "envy_access": float(profile.envy_access_count),
                "self_access": float(profile.self_access_count),
            }
        return {"envy_access_diff": 0.0, "envy_access": 0.0, "self_access": 0.0}
    if smell == "god_class":
        record = declarations[0] if len(declarations) == 1 else None
        if record is None:
            return {name: 0.0 for name in ("nom", "nof", "wmc", "loc", "atfd")}
        methods = list(record.methods)
        return {
            "nom": float(len(methods) + len(record.bodyless_method_declarations)),
            "nof": float(len(record.fields)),
            "wmc": float(
                sum(semantic._god_class_method_complexity(item) for item in methods)
                + len(record.bodyless_method_declarations)
            ),
            "loc": float(max(0, record.end_line - record.begin_line + 1)),
            "atfd": float(
                semantic._god_class_atfd(
                    methods,
                    record.bodyless_method_declarations,
                )
            ),
        }
    if smell == "refused_bequest":
        present = 1.0 if finding is not None else 0.0
        return {
            "refusal_finding_present": present,
            "rejection_signals": present,
        }
    record = declarations[0] if len(declarations) == 1 else None
    refs = 0
    loc = 0
    if record is not None:
        refs = int(
            semantic._method_reference_counts(model).get(
                semantic._method_identity(record),
                0,
            )
        )
        loc = int(record.loc)
    return {
        "unused_private_finding_present": 1.0 if finding is not None else 0.0,
        "refs": float(refs),
        "loc": float(loc),
    }


def _responsibility_clusters(
    smell: str,
    declarations: Sequence[Any],
    objectives: Mapping[str, Any],
) -> list[dict[str, Any]]:
    if smell != "god_class" or len(declarations) != 1:
        return []
    return semantic.god_class_responsibility_clusters(
        declarations[0],
        objectives,
        limit=3,
    )


def _receiver_access_worklist(
    smell: str,
    model: semantic.ProjectModel,
    finding: semantic.SemanticFinding | None,
    declarations: Sequence[Any],
) -> list[dict[str, Any]]:
    if smell != "feature_envy" or finding is None or len(declarations) != 1:
        return []
    envied_field = str(finding.attributes.get("envied_field") or "")
    if not envied_field:
        return []
    return [
        dict(item)
        for item in semantic._feature_envy_receiver_access_worklist(
            model,
            declarations[0],
            envied_field=envied_field,
        )[:RECEIVER_ACCESS_WORKLIST_LIMIT]
    ]


def _relocations(
    smell: str,
    findings: Sequence[semantic.SemanticFinding],
    target_matches: Sequence[semantic.SemanticFinding],
    model: semantic.ProjectModel,
    baseline: Mapping[str, Any],
) -> list[semantic.SemanticFinding]:
    if smell != "feature_envy":
        return []

    excluded = {id(item) for item in target_matches}
    baseline_lineage = _baseline_lineage(baseline)
    if not baseline_lineage or _baseline_peer_witnesses_truncated(baseline):
        return []

    baseline_peers = _baseline_peer_witnesses(baseline)
    output: list[semantic.SemanticFinding] = []
    for finding in sorted(findings, key=_finding_sort_key):
        if id(finding) in excluded:
            continue
        identity = _finding_identity("feature_envy", finding, model)
        if any(
            _same_witness_identity(smell, peer, identity)
            for peer in baseline_peers
        ):
            continue
        record = _method_record_for_finding(model, finding)
        if _method_lineage(record) == baseline_lineage:
            output.append(finding)
        if len(output) >= WITNESS_LIMIT:
            break
    return output


def _finding_witness(
    smell: str,
    finding: semantic.SemanticFinding,
    model: semantic.ProjectModel,
    *,
    role: str,
) -> dict[str, Any]:
    record = _method_record_for_finding(model, finding)
    witness: dict[str, Any] = {
        "role": role,
        "file": _clean_path(finding.file),
        "class": _bounded(finding.class_name),
        "line": int(finding.begin_line),
    }
    if finding.method:
        witness["method"] = _bounded(_stable_method(finding.method))
    lineage = _method_lineage(record)
    if lineage:
        witness["lineage_sha256"] = lineage
    selected_attributes = {
        "feature_envy": ("envied_type", "envied_field", "envy_access_diff"),
        "god_class": ("nom", "wmc", "loc", "atfd"),
        "refused_bequest": ("parent", "rejection_kind"),
        "dead_code": ("kind", "refs", "loc"),
    }[smell]
    for name in selected_attributes:
        value = finding.attributes.get(name)
        if value not in (None, ""):
            witness[name] = _bounded(value) if isinstance(value, str) else value
    return witness


def _declaration_witness(
    smell: str,
    declaration: Any,
    model: semantic.ProjectModel,
    *,
    role: str,
) -> dict[str, Any]:
    del model
    if smell == "god_class":
        return {
            "role": role,
            "file": _clean_path(declaration.file),
            "class": _bounded(declaration.qualified_name),
            "line": int(declaration.begin_line),
        }
    witness = {
        "role": role,
        "file": _clean_path(declaration.file),
        "class": _bounded(declaration.owner_qualified_name),
        "method": _bounded(_stable_method(declaration.method_signature)),
        "line": int(declaration.begin_line),
    }
    lineage = _method_lineage(declaration)
    if lineage:
        witness["lineage_sha256"] = lineage
    return witness


def _method_record_for_finding(
    model: semantic.ProjectModel,
    finding: semantic.SemanticFinding,
) -> semantic.MethodRecord | None:
    candidates = [
        item
        for item in model.methods
        if _same_file(item.file, finding.file)
        and _same_class(item.class_name, finding.class_name)
        and int(item.begin_line) == int(finding.begin_line)
        and _same_method(item.method_signature, finding.method)
    ]
    return candidates[0] if len(candidates) == 1 else None


def _class_record_for_finding(
    model: semantic.ProjectModel,
    finding: semantic.SemanticFinding,
) -> semantic.ClassRecord | None:
    candidates = [
        item
        for item in model.classes.values()
        if _same_file(item.file, finding.file)
        and _same_class(item.class_name, finding.class_name)
        and int(item.begin_line) == int(finding.begin_line)
    ]
    return candidates[0] if len(candidates) == 1 else None


def _selector_class(target: LocationTarget, selector: Mapping[str, Any]) -> str:
    if selector.get("target_class"):
        return str(selector["target_class"])
    if target.class_name:
        return str(target.class_name)
    if str(selector.get("symbol_kind") or "").lower() in {
        "class",
        "interface",
        "enum",
        "record",
    }:
        return str(selector.get("symbol_name") or "")
    return ""


def _selector_method(target: LocationTarget, selector: Mapping[str, Any]) -> str:
    if target.method:
        return str(target.method)
    if selector.get("container_method"):
        return str(selector["container_method"])
    if str(selector.get("symbol_kind") or "").lower() in {
        "method",
        "constructor",
    }:
        return str(selector.get("symbol_name") or "")
    return ""


def _method_lineage(method: semantic.MethodRecord | None) -> str:
    if method is None:
        return ""
    normalized = re.sub(r"\s+", "", str(method.body_text or ""))
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _baseline_lineage(baseline: Mapping[str, Any]) -> str:
    return _baseline_witness_value(baseline, "lineage_sha256")


def _baseline_witness_value(baseline: Mapping[str, Any], key: str) -> str:
    witness = baseline.get("witness")
    if not isinstance(witness, Sequence) or isinstance(witness, (str, bytes)):
        return ""
    for item in witness:
        if isinstance(item, Mapping) and item.get(key):
            return str(item[key])
    return ""


def _baseline_peer_witnesses(
    baseline: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    witness = baseline.get("witness")
    if not isinstance(witness, Sequence) or isinstance(witness, (str, bytes)):
        return []
    return [
        item
        for item in witness[:WITNESS_LIMIT]
        if isinstance(item, Mapping) and item.get("role") == "baseline_peer"
    ]


def _baseline_peer_witnesses_truncated(
    baseline: Mapping[str, Any],
) -> bool:
    witness = baseline.get("witness")
    if not isinstance(witness, Sequence) or isinstance(witness, (str, bytes)):
        return True
    target = next(
        (
            item
            for item in witness
            if isinstance(item, Mapping) and item.get("role") == "target"
        ),
        None,
    )
    return not isinstance(target, Mapping) or bool(
        target.get("baseline_peer_witness_truncated")
    )


def _same_witness_identity(
    smell: str,
    witness: Mapping[str, Any],
    identity: Mapping[str, Any],
) -> bool:
    if not _same_file(witness.get("file"), identity.get("file")):
        return False
    if not _same_class(witness.get("class"), identity.get("class")):
        return False
    if smell == "god_class":
        return True
    if not _same_method(witness.get("method"), identity.get("method")):
        return False
    if smell == "refused_bequest":
        return _same_class(witness.get("parent"), identity.get("parent"))
    if smell == "dead_code" and witness.get("kind"):
        return str(witness.get("kind")) == str(identity.get("kind"))
    return True


def _finding_label(finding: semantic.SemanticFinding) -> str:
    parts = [
        _clean_path(finding.file),
        str(finding.class_name or ""),
        _stable_method(finding.method) if finding.method else "",
    ]
    return _bounded("#".join(item for item in parts if item))


def _finding_sort_key(finding: semantic.SemanticFinding) -> tuple[Any, ...]:
    return (
        _clean_path(finding.file),
        int(finding.begin_line),
        str(finding.class_name or ""),
        str(finding.method or ""),
    )


def _stable_method(value: Any) -> str:
    return stable_java_method_signature(value)


def _same_method(left: Any, right: Any) -> bool:
    left_text = _stable_method(left)
    right_text = _stable_method(right)
    if not left_text or not right_text:
        return False
    if "(" in str(left or "") and "(" in str(right or ""):
        return left_text == right_text
    return _same_method_name(left_text, right_text)


def _same_method_name(left: Any, right: Any) -> bool:
    left_name = str(method_basename(str(left or "")) or "").lower()
    right_name = str(method_basename(str(right or "")) or "").lower()
    return bool(left_name and left_name == right_name)


def _same_class(left: Any, right: Any) -> bool:
    left_text = str(left or "").replace("$", ".").strip().lower()
    right_text = str(right or "").replace("$", ".").strip().lower()
    if not left_text or not right_text:
        return False
    return left_text == right_text or left_text.rsplit(".", 1)[-1] == right_text.rsplit(".", 1)[-1]


def _same_file(left: Any, right: Any) -> bool:
    return bool(left and right and normalize_path(str(left)) == normalize_path(str(right)))


def _clean_path(value: Any) -> str:
    return str(value or "").replace("\\", "/").lstrip("./")


def _bounded(value: Any) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= TEXT_LIMIT else text[: TEXT_LIMIT - 3] + "..."


def _snapshot(
    *,
    smell: str = "",
    ok: bool,
    target_match_count: int = 0,
    target_smell_present: bool = False,
    target_missing: bool = True,
    objectives: Mapping[str, Any] | None = None,
    responsibility_clusters: Sequence[Mapping[str, Any]] = (),
    entity_identity: Mapping[str, Any] | None = None,
    receiver_access_worklist: Sequence[Mapping[str, Any]] = (),
    witness: Sequence[Mapping[str, Any]] = (),
    guard_violations: Sequence[str] = (),
) -> dict[str, Any]:
    result = {
        "ok": bool(ok),
        "target_match_count": max(0, int(target_match_count)),
        "target_smell_present": bool(target_smell_present),
        "target_missing": bool(target_missing),
        "objectives": {
            str(key): float(value)
            for key, value in dict(objectives or {}).items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        },
        "entity_identity": {
            str(key): value
            for key, value in dict(entity_identity or {}).items()
            if value not in (None, "", [], {})
        },
        "witness": [dict(item) for item in list(witness)[:WITNESS_LIMIT]],
        "guard_violations": [
            _bounded(item) for item in list(guard_violations)[:VIOLATION_LIMIT]
        ],
    }
    if smell == "god_class":
        clusters = [dict(item) for item in responsibility_clusters[:3]]
        result["responsibility_clusters"] = clusters
        result["god_class_profile"] = semantic.god_class_product_profile(
            result["objectives"],
            responsibility_clusters=clusters,
        )
    if smell == "feature_envy":
        result["receiver_access_worklist"] = [
            dict(item)
            for item in receiver_access_worklist[:RECEIVER_ACCESS_WORKLIST_LIMIT]
        ]
    return result


def _analysis_failed(
    exc: Exception,
    *,
    entity_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return _snapshot(
        ok=False,
        entity_identity=entity_identity,
        witness=[{"role": "analysis_error", "message": _bounded(exc)}],
        guard_violations=["ANALYSIS_FAILED"],
    )
