"""Metric adapters for the generic checkpoint contract."""
from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

from .analysis import (
    COMPLEXITY_NODE_TYPES,
    FUNCTION_NODE_TYPES,
    callable_uses_in_file,
    clone_normalized_tokens,
    clone_normalized_token_score,
    count_meaningful_lines,
    count_parameters,
    estimate_nesting_depth,
    estimate_switch_branches,
    extract_class_definition_candidate_records,
    extract_snippet,
    extract_snippet_candidates,
    function_signatures_in_file,
    function_signatures_in_text,
    method_basename,
    nonjava_finding_threshold,
    parse_function_nodes,
    python_switch_metrics,
    source_snippet_boundary_complete,
    source_syntax_issue_witnesses,
    syntax_issue_witness_additions,
)
from .data_clumps import (
    data_clump_occurrence_threshold as generic_data_clump_occurrence_threshold,
    evaluate_data_clump_checkpoint_contract,
    evaluate_data_clump_targets,
)
from .feature_envy_target_contract import (
    FEATURE_ENVY_TARGET_CONTRACT,
    feature_envy_target_snapshot,
)
from .feature_envy import (
    FEATURE_ENVY_FOREIGN_RATIO,
    FEATURE_ENVY_MIN_FOREIGN_ACCESS,
    FEATURE_ENVY_MIN_LOC,
    FEATURE_ENVY_RATIO_DENOMINATOR_CONTRACT,
)
from .exact_body_peers import (
    BASELINE_EXACT_BODY_PEER_CONTRACT,
    classify_exact_body_lineage,
    classify_frozen_function_lineage,
    function_peer_identity,
    new_exact_body_occurrence_indexes,
)
from .mysterious_name import evaluate_mysterious_name_target
from .target_patch_identity import (
    current_target_added_blocks,
)
from .guard_scope import (
    GuardScopeError,
    MAX_GUARD_ANALYSIS_BYTES,
    MAX_GUARD_ANALYSIS_FILES,
    validate_guard_analysis_scope,
)
from .lineage import (
    GUMTREE_LINEAGE_CONTRACT,
    DeclarationIdentity,
    resolve_project_declaration_lineage,
)
from .god_class import (
    nonjava_god_class_product_profile,
    nonjava_god_class_snapshot,
)
from .java.source_layout import standard_test_root
from .java.catalog_identity import CATALOG_IDENTITY_SCHEMA
from .java.semantic_detector import god_class_product_profile
from .java.target_guard import capture_java_target_guard, evaluate_java_target_guard
from .loop_policy import CHECKPOINT_SMELLS


NONJAVA_TARGET_GUARD_PROFILE_VERSION = 6
DATA_CLUMPS_TARGET_GUARD_PROFILE_VERSION = 9
CODE_CLONE_TARGET_GUARD_PROFILE_VERSION = 9
MYSTERIOUS_NAME_TARGET_GUARD_PROFILE_VERSION = 11
FEATURE_ENVY_TARGET_GUARD_PROFILE_VERSION = 9
GOD_CLASS_TARGET_GUARD_PROFILE_VERSION = 8
DEAD_CODE_TARGET_GUARD_PROFILE_VERSION = 5
PRODUCT_THRESHOLDS = {
    "long_method": 60,
    "long_parameter_list": 6,
    "nested_complexity": 20,
    "code_clone_type1": 30,
    "data_clumps": 3,
}

DETECTOR_PROFILES = {
    "long_method": {
        "metric": "ast_ncss",
        "finding_min": 60,
        "selection_contract": "capture-line-verify-frozen-signature-v3",
    },
    "long_parameter_list": {"metric": "parameter_count", "finding_min": 6},
    "nested_complexity": {
        "metric": "cognitive_complexity",
        "finding_min": 20,
        "selection_contract": "capture-line-verify-frozen-signature-v3",
    },
    "switch_statements": {
        "definition": "target_method_contains_switch",
        "selection_contract": "capture-line-verify-frozen-signature-v3",
    },
    "code_clone_type1": {
        "definition": "exact_contiguous_token_window_in_frozen_endpoint_pair",
        "finding_min_tokens": 30,
        "selection_contract": "frozen-two-endpoint-method-identity-v1",
        "size_metric": "selected_exact_window_tokens",
        "relocation_check": (
            "baseline-exact-window-in-controller-changed-methods-v1"
        ),
        "source_parseability_contract": "explicit-scope-unresolved-v1",
    },
    "feature_envy": {
        "definition": "designite_2.8.6_envy_access_diff_alias_provenance_self_symbols",
        "finding_min_exclusive": 1,
        "type_resolution": "two-phase-source-and-classpath-symbols-v4",
        "selection_contract": "frozen-file-owner-method-identity-v1",
        "relocation_check": "baseline-lineage-in-explicit-impact-cone-v1",
        "source_parseability_contract": "explicit-scope-unresolved-v1",
    },
    "data_clumps": {
        "definition": "frozen-parameter-group-in-explicit-source-scope",
        "minimum_group_size": 3,
        "min_occurrences": 3,
        "min_classes": 3,
        "min_method_names": 2,
        "group_identity": "frozen-normalized-qualified-parameter-group-v1",
        "selection_contract": "frozen-target-declaration-identity-v1",
        "relocation_check": "exact-group-in-controller-explicit-source-scope-v1",
        "source_parseability_contract": "explicit-scope-unresolved-v1",
    },
    "mysterious_name": {
        "definition": "frozen-suspicious-symbol-finding-present",
        "profile": "strict",
        "selection_contract": "frozen-container-and-symbol-identity-v1",
        "elimination_contract": "frozen-symbol-finding-absent-v1",
        "source_parseability_contract": "explicit-target-file-unresolved-v1",
    },
    "refused_bequest": {
        "definition": "method_level_rejecting_override_baseline_delta",
        "hierarchy_resolution": "two-phase-unique-qualified-parent-v4",
        "catalog_identity_schema": CATALOG_IDENTITY_SCHEMA,
    },
    "dead_code": {
        "definition": "frozen-dead-code-finding-present",
        "selection_contract": "frozen-file-owner-method-kind-identity-v1",
        "reference_semantics": "current-scoped-detector-reference-count-v1",
        "source_parseability_contract": "explicit-scope-unresolved-v1",
    },
    "god_class": {
        "definition": "multi_metric_profile",
        "profile": god_class_product_profile(),
    },
}


_JAVA_GUARD_ENTRY_MODULES = {
    "long_method": ("smell_core.java.target_guard_predicates",),
    "nested_complexity": ("smell_core.java.target_guard_predicates",),
    "long_parameter_list": ("smell_core.java.target_relational_guards",),
    "feature_envy": (
        "smell_core.java.target_semantic_guards",
        "smell_core.java.target_feature_envy_scope",
    ),
    "data_clumps": ("smell_core.java.target_relational_guards",),
    "code_clone_type1": ("smell_core.java.target_clone_guard",),
    "god_class": ("smell_core.java.target_semantic_guards",),
    "refused_bequest": (
        "smell_core.java.target_semantic_guards",
        "smell_core.java.target_relation_scope",
    ),
    "switch_statements": ("smell_core.java.target_guard_predicates",),
    "mysterious_name": ("smell_core.java.target_guard_predicates",),
    "dead_code": ("smell_core.java.target_semantic_guards",),
}

_JAVA_GUARD_DISPATCH_MODULES = frozenset(
    module
    for modules in _JAVA_GUARD_ENTRY_MODULES.values()
    for module in modules
)
_JAVA_GUARD_ORCHESTRATOR_MODULE = "smell_core.java.target_guard"
_JAVA_GUARD_PROFILE_OWNER = "checkpoint_adapters.py"


def capture_metric_snapshot(
    config: Any,
    evidence: str,
    *,
    changed_patch: str | None = None,
    production_patch: str | None = None,
) -> dict[str, Any]:
    """Capture or evaluate one target Guard snapshot.

    ``evidence`` is accepted for CLI compatibility and audit logging only. It
    must never influence candidate discovery, selection, metrics, or verdicts.
    """
    del evidence
    if str(config.language).lower() == "java":
        return _capture_java_guard_snapshot(config)
    adapter = _ADAPTERS.get(str(config.smell))
    if adapter is None:
        return {"ok": False, "adapter": "unsupported", "objectives": {}, "error": "unsupported_smell"}
    try:
        target_scope = _explicit_nonjava_target_scope(config)
        if str(config.smell) == "data_clumps":
            snapshot = _data_clumps(
                config,
                "",
                changed_patch=changed_patch,
                production_patch=production_patch,
            )
        elif str(config.smell) == "code_clone_type1":
            snapshot = _code_clone(config, "", changed_patch=changed_patch)
        elif str(config.smell) == "feature_envy":
            snapshot = _feature_envy(config, "", changed_patch=changed_patch)
        elif str(config.smell) == "mysterious_name":
            snapshot = _mysterious_name(
                config,
                "",
                changed_patch=changed_patch,
            )
        else:
            snapshot = adapter(config, "")
    except GuardScopeError as exc:
        return {
            "ok": False,
            "adapter": str(config.smell),
            "objectives": {},
            "error": exc.status,
            "guard_scope": dict(exc.details),
        }
    except Exception as exc:
        return {
            "ok": False,
            "adapter": str(config.smell),
            "objectives": {},
            "error": f"metric adapter failed: {exc}",
        }
    snapshot.setdefault("adapter", str(config.smell))
    snapshot.setdefault("objectives", {})
    snapshot.setdefault("ok", bool(snapshot["objectives"]))
    snapshot.setdefault("detector_profile", detector_profile_for(config))
    snapshot.setdefault("guard_scope", target_scope)
    if snapshot.get("ok") is True and "candidate_count" not in snapshot:
        snapshot["ok"] = False
        snapshot.setdefault("error", "DETECTOR_CANDIDATE_COUNT_UNAVAILABLE")
    failure_reason = _nonjava_guard_failure_reason(snapshot)
    if failure_reason:
        snapshot["guard_failure_reason"] = failure_reason
    return snapshot


def _nonjava_guard_failure_reason(snapshot: Mapping[str, Any]) -> str:
    """Classify a failed non-Java snapshot without weakening its verdict."""
    if snapshot.get("ok") is True:
        return ""
    error = str(snapshot.get("error") or "").upper()
    if (
        "AMBIGUOUS" in error
        or "NO UNIQUE" in error
        or "MULTIPLE_GUMTREE_MAPPINGS" in error
        or "MULTIPLE_ELIGIBLE_SUCCESSORS" in error
        or "SPLIT_SUCCESSOR" in error
        or "DUPLICATE_FROZEN_DECLARATION" in error
        or "DUPLICATE_SUCCESSOR" in error
        or "ISOMORPHIC_BASELINE_PEER_MAPPING" in error
    ):
        return "TARGET_AMBIGUOUS"
    if (
        "IDENTITY_TRANSITION_SPLIT_UNRESOLVED" in error
        or "IDENTITY_TRANSITION_REJECTED" in error
    ):
        return "TARGET_LINEAGE_UNRESOLVED"
    if (
        snapshot.get("target_file_parseable") is False
        or bool(snapshot.get("target_syntax_issue_witnesses"))
        or "NOT_PARSEABLE" in error
        or "PARSE_INVALID" in error
        or "PARSE_FAILED" in error
        or "SYNTAX_INVALID" in error
    ):
        return "CURRENT_SOURCE_PARSE_UNRESOLVED"
    return ""


def _explicit_nonjava_target_scope(config: Any) -> dict[str, Any]:
    """Freeze the only source files a non-Java Target Guard may inspect."""
    root = Path(config.project_root).expanduser().resolve()
    files: set[str] = set()
    for target in config.locations:
        try:
            files.add(target.file_path.resolve().relative_to(root).as_posix())
        except (OSError, ValueError) as exc:
            raise GuardScopeError(
                "TARGET_OUTSIDE_PROJECT_ROOT",
                "Non-Java Guard target is outside project root",
                target=str(target.file_path),
                project_root=str(root),
            ) from exc
    ordered = tuple(sorted(files))
    validate_guard_analysis_scope(root, ordered)
    source_bytes = sum(
        (root / relative).stat().st_size
        for relative in ordered
        if (root / relative).is_file()
    )
    return {
        "mode": "explicit_target_locations",
        "files": list(ordered),
        "file_count": len(ordered),
        "source_bytes": source_bytes,
        "source_discovery": "forbidden",
    }


def _capture_java_guard_snapshot(config: Any) -> dict[str, Any]:
    """Run one Java predicate without source or smell discovery."""
    try:
        for location in config.locations:
            try:
                relative = location.file_path.resolve().relative_to(
                    config.project_root.expanduser().resolve()
                ).as_posix()
            except (OSError, ValueError):
                relative = str(location.project_path or location.file_path)
            if standard_test_root(relative) is not None:
                return {
                    "ok": False,
                    "adapter": str(config.smell),
                    "objectives": {},
                    "error": "TARGET_NOT_PRODUCTION_SOURCE",
                    "target": relative,
                }
        snapshot = (
            evaluate_java_target_guard(config)
            if bool(getattr(config, "guard_contract", {}) or {})
            else capture_java_target_guard(config)
        )
    except GuardScopeError as exc:
        return {
            "ok": False,
            "adapter": str(config.smell),
            "objectives": {},
            "error": exc.status,
            "guard_scope": dict(exc.details),
        }
    except Exception as exc:
        return {
            "ok": False,
            "adapter": str(config.smell),
            "objectives": {},
            "error": f"guard evaluation failed: {exc}",
        }
    snapshot.setdefault("adapter", str(config.smell))
    snapshot.setdefault("objectives", {})
    snapshot.setdefault("ok", bool(snapshot["objectives"]))
    guard_profile = detector_profile_for(config)
    snapshot.setdefault("guard_profile", guard_profile)
    # Wire alias for existing compact result consumers; c000 freezes only the
    # canonical guard_profile field.
    snapshot.setdefault("detector_profile", guard_profile)
    if snapshot.get("ok") is True and "target_match_count" not in snapshot:
        snapshot["ok"] = False
        snapshot.setdefault("error", "GUARD_TARGET_MATCH_COUNT_UNAVAILABLE")
    return snapshot


def detector_profile_for(config: Any) -> dict[str, Any]:
    """Return one immutable Guard profile per Java smell.

    A profile is Guard configuration, not task evidence.  Its identifier
    changes only when that smell's product semantics change; the canonical hash
    makes accidental implementation drift visible to checkpoint verification.
    """
    smell = str(config.smell)
    language = str(config.language).lower()
    if language == "java":
        profile = {
            "id": f"java-target-guard/{smell}/v5",
            "schema": 5,
            "language": "java",
            "smell": smell,
            "source_layout": "static-build-descriptor-roles-v4",
            "selector_input": "caller-target-context-only-v5",
            "scope": "target-base-plus-smell-exact-relations-v3",
            "scope_file_limit": MAX_GUARD_ANALYSIS_FILES,
            "scope_byte_limit": MAX_GUARD_ANALYSIS_BYTES,
            "source_discovery": "forbidden",
            "smell_discovery": "forbidden",
            "smell_evidence": "audit-only",
            **DETECTOR_PROFILES.get(smell, {}),
        }
        if smell == "data_clumps":
            profile["scope"] = "target-plus-streamed-parameter-relations-v4"
            profile.pop("scope_file_limit", None)
            profile.pop("scope_byte_limit", None)
    else:
        detector_specific = dict(DETECTOR_PROFILES.get(smell, {}))
        threshold = nonjava_finding_threshold(language, smell, -1)
        if threshold >= 0:
            threshold_key = "finding_min_tokens" if smell == "code_clone_type1" else "finding_min"
            detector_specific[threshold_key] = threshold
        if smell == "long_method":
            detector_specific["metric"] = "meaningful_line_count"
        elif smell == "nested_complexity":
            detector_specific["metric"] = "max_nesting_depth"
        if smell in {
            "long_method",
            "nested_complexity",
            "long_parameter_list",
            "switch_statements",
        }:
            detector_specific["selection_contract"] = (
                GUMTREE_LINEAGE_CONTRACT
            )
        if smell == "feature_envy":
            # The non-Java detector is target-local and receiver-root based;
            # it does not use Designite's Java type-resolution semantics.
            detector_specific = {
                "definition": (
                    "tree-sitter-explicit-target-access-and-ratio-predicate-v2"
                ),
                "metric": "alias-folded-expected-receiver-member-access",
                "receiver_identity": "canonical-root-identifier",
                "finding_min_method_loc": FEATURE_ENVY_MIN_LOC,
                "finding_min_receiver_access": (
                    FEATURE_ENVY_MIN_FOREIGN_ACCESS
                ),
                "finding_min_receiver_ratio": FEATURE_ENVY_FOREIGN_RATIO,
                "alias_folding": "simple-local-alias-root-provenance-v1",
                "ratio_denominator_contract": (
                    FEATURE_ENVY_RATIO_DENOMINATOR_CONTRACT
                ),
                "candidate_evaluation": "one-explicit-target-declaration-only",
                "source_parseability_contract": (
                    "complete-target-boundary-with-frozen-recovery-no-additions-v2"
                ),
                "elimination_contract": FEATURE_ENVY_TARGET_CONTRACT,
                "relocation_check": GUMTREE_LINEAGE_CONTRACT,
            }
        elif smell == "data_clumps":
            detector_specific = {
                "definition": "frozen_group_present_at_explicit_function_locations",
                "minimum_group_size": 3,
                "min_occurrences": 3,
                "group_identity": "tree-sitter-normalized-type-and-name-v1",
                "relation_query": "caller-listed-function-locations-only-v1",
                "candidate_evaluation": "explicit-signatures-only-v1",
                "elimination_contract": "frozen-group-below-threshold-v1",
                "relocation_check": (
                    "exact-group-in-explicit-changed-production-hunks-v2"
                ),
            }
            if language == "cpp":
                detector_specific["cpp_owner_resolution"] = (
                    "function-declarator-spine-v2"
                )
        elif smell == "dead_code":
            detector_specific = {
                "definition": (
                    "unused-frozen-declaration-with-no-explicit-nonrecursive-reference"
                ),
                "selection_contract": "frozen-name-in-explicit-target-file-v1",
                "absence_transition": "frozen-target-detector-absence-v1",
                "reference_scope": (
                    "explicit-target-file-plus-explicit-changed-production-files-v1"
                ),
                "target_declaration_parseability": (
                    "selected-declaration-subtree-no-error-or-missing-v1"
                ),
                "parser_recovery_contract": (
                    "frozen-explicit-target-file-witness-multiset-no-additions-v1"
                ),
            }
        elif smell == "code_clone_type1":
            detector_specific = {
                "definition": "exact_normalized_body_pair_at_frozen_locations",
                "finding_min_tokens": threshold,
                "elimination_contract": "frozen-clone-pair-absent-v1",
                "relocation_check": "target-or-new-exact-body-copies-v3",
                "baseline_peer_contract": (
                    "stable-identity-plus-baseline-peer-quota-v2"
                ),
            }
        elif smell == "mysterious_name":
            detector_specific = {
                "definition": "frozen_suspicious_symbol_declaration_present",
                "selection_contract": "frozen-container-and-symbol-identity-v3",
                "elimination_contract": "old-symbol-declaration-absent-v1",
                "relocation_check": GUMTREE_LINEAGE_CONTRACT,
            }
        elif smell == "god_class":
            detector_specific = {
                "definition": "source_derived_multi_metric_profile",
                "profile": nonjava_god_class_product_profile(),
                "target_kind": (
                    "source_module" if language == "c" else "class_definition"
                ),
                "target_definition_contract": (
                    "caller-selected-complete-source-module-v1"
                    if language == "c"
                    else "unique-body-bearing-class-definition-v1"
                ),
                "forward_declarations": (
                    "not_applicable" if language == "c" else "excluded"
                ),
                "target_definition_parseability": (
                    "selected-target-frozen-parser-recovery-no-additions-v1"
                ),
            }
            if language == "cpp":
                detector_specific["cpp_owner_definition_closure"] = (
                    "same-explicit-file-exact-qualified-owner-v1"
                )
        profile_version = (
            CODE_CLONE_TARGET_GUARD_PROFILE_VERSION
            if smell == "code_clone_type1"
            else (
                DATA_CLUMPS_TARGET_GUARD_PROFILE_VERSION
                if smell == "data_clumps"
                else (
                    FEATURE_ENVY_TARGET_GUARD_PROFILE_VERSION
                    if smell == "feature_envy"
                    else (
                        MYSTERIOUS_NAME_TARGET_GUARD_PROFILE_VERSION
                        if smell == "mysterious_name"
                        else (
                            GOD_CLASS_TARGET_GUARD_PROFILE_VERSION
                            if smell == "god_class"
                            else (
                                DEAD_CODE_TARGET_GUARD_PROFILE_VERSION
                                if smell == "dead_code"
                                else NONJAVA_TARGET_GUARD_PROFILE_VERSION
                            )
                        )
                    )
                )
            )
        )
        profile = {
            "version": f"nonjava-target-guard/{language}/{smell}/v{profile_version}",
            "smell": smell,
            "language": language,
            "scope": "explicit-target-locations-v1",
            "scope_file_limit": MAX_GUARD_ANALYSIS_FILES,
            "scope_byte_limit": MAX_GUARD_ANALYSIS_BYTES,
            "source_discovery": "forbidden",
            "smell_evidence": "audit-only",
            **detector_specific,
        }
        if smell == "code_clone_type1":
            profile["scope"] = (
                "explicit-targets-plus-changed-production-hunks-v1"
            )
            profile["production_hunk_byte_limit"] = MAX_GUARD_ANALYSIS_BYTES
        elif smell == "mysterious_name":
            profile["scope"] = "explicit-target-file-v1"
    if smell == "feature_envy":
        # Relocation analysis is implemented only by the Java target Guard.
        profile["reject_finding_relocation_in_impact_cone"] = language == "java"
        if language != "java":
            profile["selection_contract"] = (
                "target-context-explicit-receiver-root-v1"
            )
            profile["declaration_continuity_contract"] = (
                FEATURE_ENVY_TARGET_CONTRACT
            )
    if language != "java":
        return profile
    profile["implementation"] = _java_guard_implementation_profile(smell)
    return profile


def _java_guard_implementation_profile(smell: str) -> dict[str, Any]:
    """Hash the executable target-Guard surface so drift recaptures c000."""
    package_root = Path(__file__).resolve().parent
    relative_files = sorted(
        {_JAVA_GUARD_PROFILE_OWNER, *_java_guard_dependency_closure(smell)}
    )
    files: list[dict[str, str]] = []
    digest = hashlib.sha256()
    for relative in relative_files:
        path = package_root / relative
        content = path.read_bytes()
        content_sha256 = hashlib.sha256(content).hexdigest()
        files.append({"path": relative, "sha256": content_sha256})
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content_sha256.encode("ascii"))
        digest.update(b"\n")
    return {
        "files": files,
        "sha256": digest.hexdigest(),
    }


def _java_guard_dependency_closure(smell: str) -> tuple[str, ...]:
    """Return the deterministic in-package import closure for one Guard route.

    ``target_guard`` is the shared orchestrator.  Its function-local imports
    are dispatch edges, so only the entries for the selected smell are
    followed.  Every other ``smell_core`` import is traversed transitively.
    Missing modules and invalid syntax are profile errors, never a reason to
    silently retain the previous hand-written file set.
    """
    entries = _JAVA_GUARD_ENTRY_MODULES.get(smell)
    if entries is None:
        raise ValueError(f"unsupported Java Guard implementation profile: {smell}")

    pending = [_JAVA_GUARD_ORCHESTRATOR_MODULE, *entries]
    visited: set[str] = set()
    relative_files: set[str] = set()
    allowed_dispatch = frozenset(entries)
    while pending:
        module = pending.pop()
        if module in visited:
            continue
        visited.add(module)
        path = _smell_core_module_path(module)
        relative_files.add(path.relative_to(Path(__file__).resolve().parent).as_posix())
        # Importing a submodule executes every parent package initializer.
        # Treat those files as normal closure nodes so their imports are also
        # followed instead of silently omitting package-level behavior.
        parts = module.split(".")
        for length in range(1, len(parts)):
            package = ".".join(parts[:length])
            if package not in visited:
                pending.append(package)
        for imported, function_local in _smell_core_imports(module, path):
            if (
                module == _JAVA_GUARD_ORCHESTRATOR_MODULE
                and function_local
                and imported in _JAVA_GUARD_DISPATCH_MODULES
                and imported not in allowed_dispatch
            ):
                continue
            if imported not in visited:
                pending.append(imported)
    return tuple(sorted(relative_files))


def _smell_core_module_path(module: str) -> Path:
    package_root = Path(__file__).resolve().parent
    if module == "smell_core":
        candidates = (package_root / "__init__.py",)
    elif module.startswith("smell_core."):
        relative = Path(*module.split(".")[1:])
        candidates = (
            package_root / relative.with_suffix(".py"),
            package_root / relative / "__init__.py",
        )
    else:
        raise RuntimeError(f"Guard implementation import escaped smell_core: {module}")
    existing = [candidate for candidate in candidates if candidate.is_file()]
    if len(existing) != 1:
        raise RuntimeError(
            f"Guard implementation module must resolve exactly once: {module}"
        )
    return existing[0]


def _smell_core_imports(module: str, path: Path) -> tuple[tuple[str, bool], ...]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as exc:
        raise RuntimeError(f"Cannot inspect Guard implementation imports: {path}") from exc

    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    imports: set[tuple[str, bool]] = set()

    class ImportVisitor(ast.NodeVisitor):
        function_depth = 0

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.function_depth += 1
            self.generic_visit(node)
            self.function_depth -= 1

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(self, node: ast.Lambda) -> None:
            self.function_depth += 1
            self.generic_visit(node)
            self.function_depth -= 1

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                if alias.name == "smell_core" or alias.name.startswith("smell_core."):
                    _smell_core_module_path(alias.name)
                    imports.add((alias.name, self.function_depth > 0))

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            base = _resolve_smell_core_import(package, node.level, node.module)
            if base is None:
                return
            _smell_core_module_path(base)
            imports.add((base, self.function_depth > 0))
            for alias in node.names:
                candidate = f"{base}.{alias.name}"
                try:
                    _smell_core_module_path(candidate)
                except RuntimeError:
                    if node.module is None and alias.name != "*":
                        raise
                    continue
                imports.add((candidate, self.function_depth > 0))

    ImportVisitor().visit(tree)
    return tuple(sorted(imports))


def _resolve_smell_core_import(
    package: str,
    level: int,
    imported_module: str | None,
) -> str | None:
    if level:
        parts = package.split(".")
        keep = len(parts) - level + 1
        if keep < 1:
            raise RuntimeError(
                f"Guard implementation relative import escapes smell_core: {package}"
            )
        resolved = parts[:keep]
        if imported_module:
            resolved.extend(imported_module.split("."))
        module = ".".join(resolved)
        if module != "smell_core" and not module.startswith("smell_core."):
            raise RuntimeError(
                f"Guard implementation relative import escaped smell_core: {module}"
            )
        return module
    if imported_module == "smell_core" or str(imported_module).startswith("smell_core."):
        return str(imported_module)
    return None


def _identity(config: Any, target: Any, **extra: Any) -> dict[str, Any]:
    identity = {
        "smell": str(config.smell),
        "file": str(target.project_path).replace("\\", "/"),
        "method": str(target.method or ""),
        "class": str(target.class_name or ""),
    }
    identity.update({key: value for key, value in extra.items() if value not in (None, "")})
    return identity


def _contract_identity(config: Any) -> dict[str, Any]:
    contract = getattr(config, "finding_contract", None)
    if not isinstance(contract, dict):
        return {}
    identity = contract.get("entity_identity")
    return dict(identity) if isinstance(identity, dict) else {}


def _selector_context(config: Any) -> dict[str, Any]:
    value = getattr(config, "target_context", None)
    return dict(value) if isinstance(value, dict) else {}


def _target(config: Any) -> Any:
    if not config.locations:
        raise ValueError("target location is missing")
    return config.locations[0]


def _syntactic_exact_body_candidates(
    config: Any,
    target: Any,
    frozen_body: tuple[str, ...],
) -> list[tuple[Any, Any, dict[str, Any]]]:
    candidates: list[tuple[Any, Any, dict[str, Any]]] = []
    for signature in function_signatures_in_file(
        target.file_path,
        str(config.language),
    ):
        candidate_target = replace(
            target,
            method=signature.name,
            line=signature.start_line,
        )
        snippet = extract_snippet(candidate_target, str(config.language))
        if snippet is None or clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        ) != frozen_body:
            continue
        candidates.append((
            signature,
            snippet,
            function_peer_identity(
                signature,
                file_name=str(target.project_path),
                begin_line=snippet.start_line,
                end_line=snippet.end_line,
            ),
        ))
    return candidates


def _gumtree_syntactic_snippet(
    config: Any,
    target: Any,
    identity: Mapping[str, Any],
) -> tuple[Any | None, bool, str, dict[str, Any]]:
    """Follow one non-Java declaration through the shared GumTree adapter."""

    baseline_commit = str(getattr(config, "baseline_commit", "") or "")
    frozen_file = str(identity.get("file") or "").replace("\\", "/")
    begin_line = identity.get("begin_line")
    end_line = identity.get("end_line")
    if (
        not baseline_commit
        or not frozen_file
        or not isinstance(begin_line, int)
        or not isinstance(end_line, int)
        or begin_line <= 0
        or end_line < begin_line
    ):
        return None, False, "GUMTREE_LINEAGE_BASELINE_UNAVAILABLE", {}
    language = str(config.language).lower()
    allowed_suffixes = {
        "python": {".py"},
        "c": {".c", ".h"},
        "cpp": {".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"},
    }.get(language, set())
    raw_candidates = {
        frozen_file,
        *(
            str(value).replace("\\", "/")
            for value in tuple(
                getattr(config, "lineage_candidate_files", ()) or ()
            )
        ),
    }
    candidate_paths = tuple(
        sorted(
            path
            for path in raw_candidates
            if Path(path).suffix.casefold() in allowed_suffixes
        )
    )
    current_declarations: list[DeclarationIdentity] = []
    try:
        for relative in candidate_paths:
            path = Path(config.project_root) / relative
            if not path.is_file():
                continue
            for signature in function_signatures_in_file(path, language):
                current_declarations.append(
                    DeclarationIdentity(
                        language=language,
                        path=relative,
                        name=str(signature.name or ""),
                        owner=str(signature.owner_qualified_name or ""),
                        parameter_fingerprints=tuple(
                            str(value)
                            for value in signature.parameter_fingerprints
                        ),
                        begin_line=int(signature.start_line),
                        end_line=int(signature.end_line),
                    )
                )
    except (OSError, ValueError):
        return None, False, "TARGET_SOURCE_NOT_PARSEABLE", {}

    frozen = DeclarationIdentity(
        language=language,
        path=frozen_file,
        name=(method_basename(str(identity.get("declared_name") or "")) or ""),
        owner=str(identity.get("declared_owner") or ""),
        parameter_fingerprints=tuple(
            str(value)
            for value in list(identity.get("parameter_fingerprints") or ())
        ),
        begin_line=begin_line,
        end_line=end_line,
    )
    lineage = resolve_project_declaration_lineage(
        config.project_root,
        baseline_commit,
        frozen,
        candidate_paths=candidate_paths,
        current_declarations=tuple(current_declarations),
        successor_predicate=(
            _long_parameter_list_successor
            if str(config.smell) == "long_parameter_list"
            else None
        ),
    )
    if lineage.status == "unresolved":
        reason = re.sub(r"[^A-Za-z0-9]+", "_", lineage.reason).strip("_").upper()
        return None, False, f"GUMTREE_LINEAGE_{reason or 'UNRESOLVED'}", {}
    if lineage.status == "deleted":
        return None, False, "", {}
    declaration = lineage.declaration
    if declaration is None:
        return None, False, "GUMTREE_LINEAGE_MAPPED_DECLARATION_MISSING", {}
    candidate = replace(
        target,
        project_path=Path(declaration.path),
        file_path=Path(config.project_root) / declaration.path,
        method=declaration.name,
        line=declaration.begin_line,
    )
    snippet = extract_snippet(candidate, language)
    if snippet is None:
        return None, False, "GUMTREE_LINEAGE_MAPPED_DECLARATION_MISSING", {}
    return snippet, lineage.reason in {
        "gumtree_mapping",
        "gumtree_identity_transition",
    }, "", {}


def _long_parameter_list_successor(
    frozen: DeclarationIdentity,
    current: DeclarationIdentity,
) -> bool:
    """Admit only the declaration identity that Parameter Object preserves."""
    return frozen.name == current.name and frozen.owner == current.owner



def _frozen_syntactic_snippet(
    config: Any,
    target: Any,
) -> tuple[Any | None, bool, str, dict[str, Any]]:
    identity = _contract_identity(config)
    if not identity:
        try:
            snippet = extract_snippet(target, str(config.language))
            if snippet is None:
                return None, False, "", {}
            signatures = function_signatures_in_file(
                target.file_path,
                str(config.language),
            )
            selected_signatures = [
                signature
                for signature in signatures
                if (
                    int(signature.start_line),
                    int(signature.end_line),
                ) == (
                    int(snippet.start_line),
                    int(snippet.end_line),
                )
            ]
            if len(selected_signatures) != 1:
                return None, False, "TARGET_IDENTITY_AMBIGUOUS", {}
            selected_signature = selected_signatures[0]
            selected_record = function_peer_identity(
                selected_signature,
                file_name=str(target.project_path),
                begin_line=snippet.start_line,
                end_line=snippet.end_line,
                target_endpoint=True,
            )
            frozen_body = tuple(clone_normalized_tokens(
                snippet.body_text,
                str(config.language),
            ))
            peers = [
                record
                for _signature, candidate, record in (
                    _syntactic_exact_body_candidates(
                        config,
                        target,
                        frozen_body,
                    )
                    if frozen_body
                    else []
                )
                if (
                    int(candidate.start_line),
                    int(candidate.end_line),
                ) != (
                    int(snippet.start_line),
                    int(snippet.end_line),
                )
            ]
            same_name_siblings = [
                function_peer_identity(
                    signature,
                    file_name=str(target.project_path),
                )
                for signature in signatures
                if signature is not selected_signature
                and method_basename(str(signature.name or ""))
                == method_basename(str(selected_signature.name or ""))
                and str(signature.owner_qualified_name or "")
                == str(selected_signature.owner_qualified_name or "")
            ]
            return snippet, False, "", {
                "parameter_fingerprints": list(
                    selected_record["parameter_fingerprints"]
                ),
                "end_line": int(snippet.end_line),
                "lineage_contract": GUMTREE_LINEAGE_CONTRACT,
                "baseline_same_name_sibling_identities": same_name_siblings,
                "baseline_exact_body_peers": peers,
            }
        except Exception:
            return None, False, "TARGET_SOURCE_NOT_PARSEABLE", {}
    if identity.get("lineage_contract") == GUMTREE_LINEAGE_CONTRACT:
        return _gumtree_syntactic_snippet(config, target, identity)
    current_witnesses = source_syntax_issue_witnesses(
        target.file_path,
        str(config.language),
    )
    additions = syntax_issue_witness_additions(
        identity.get("baseline_syntax_issue_witnesses"),
        current_witnesses,
    )
    if additions:
        return None, False, "TARGET_SOURCE_NOT_PARSEABLE", {}
    try:
        signatures = function_signatures_in_file(
            target.file_path,
            str(config.language),
        )
    except Exception:
        return None, False, "TARGET_SOURCE_NOT_PARSEABLE", {}
    frozen_name = method_basename(str(identity.get("declared_name") or "")) or ""
    frozen_owner = str(identity.get("declared_owner") or "")
    owner_frozen = "declared_owner" in identity
    named = [
        signature
        for signature in signatures
        if frozen_name
        and method_basename(str(signature.name or "")) == frozen_name
        and (
            not owner_frozen
            or str(signature.owner_qualified_name or "") == frozen_owner
        )
    ]
    named_records = [
        function_peer_identity(
            signature,
            file_name=str(target.project_path),
        )
        for signature in named
    ]
    lineage = classify_frozen_function_lineage(
        named_records,
        identity,
        [
            dict(sibling)
            for sibling in list(
                identity.get("baseline_same_name_sibling_identities") or ()
            )
            if isinstance(sibling, Mapping)
        ],
    )
    if lineage.ambiguous:
        return None, False, "TARGET_LINEAGE_AMBIGUOUS", {}
    if lineage.selected_index is not None:
        selected = named[lineage.selected_index]
        candidate = replace(
            target,
            method=selected.name,
            line=selected.start_line,
        )
        return extract_snippet(candidate, str(config.language)), False, "", {}
    frozen_body = tuple(identity.get("baseline_body_tokens") or ())
    if not frozen_body:
        return None, False, "", {}
    try:
        exact = _syntactic_exact_body_candidates(config, target, frozen_body)
    except Exception:
        return None, False, "TARGET_SOURCE_NOT_PARSEABLE", {}
    exact_lineage = classify_exact_body_lineage(
        [record for _signature, _snippet, record in exact],
        [
            dict(peer)
            for peer in list(identity.get("baseline_exact_body_peers") or ())
            if isinstance(peer, Mapping)
        ],
        peer_policy="unresolved",
    )
    if exact_lineage.ambiguous:
        return None, False, "EXACT_BODY_LINEAGE_AMBIGUOUS", {}
    if exact_lineage.new_indexes:
        return exact[exact_lineage.new_indexes[0]][1], True, "", {}
    return None, False, "", {}


def _matching_syntactic(
    config: Any,
    smell: str,
) -> dict[str, Any]:
    target = _target(config)
    contract_identity = _contract_identity(config)
    if not target.file_path.is_file() and not contract_identity:
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {_objective_name(smell): 0},
            "target_missing": True,
            "target_absence_allowed": True,
            "target_file_exists": False,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
        }
    snippet, exact_relocation, error, baseline_identity = (
        _frozen_syntactic_snippet(config, target)
    )
    if error:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "target_missing": True,
            "target_file_exists": True,
            "target_file_parseable": False,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
            "error": error,
        }
    if snippet is None:
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {_objective_name(smell): 0},
            "target_missing": True,
            "target_absence_allowed": True,
            "target_file_exists": True,
            "target_file_parseable": True,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
        }
    score = {
        "long_method": count_meaningful_lines(snippet.body_text, config.language),
        "nested_complexity": estimate_nesting_depth(snippet, config.language),
        "long_parameter_list": count_parameters(snippet.signature_text, config.language),
    }[smell]
    threshold = float(
        nonjava_finding_threshold(config.language, smell, PRODUCT_THRESHOLDS[smell])
    )
    finding_present = score >= threshold
    identity = contract_identity or _identity(
        config,
        target,
        declared_name=str(snippet.declared_name or ""),
        declared_owner=str(snippet.owner_qualified_name or ""),
        begin_line=int(snippet.start_line),
        end_line=int(snippet.end_line),
        baseline_body_tokens=list(clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        )),
        baseline_syntax_issue_witnesses=source_syntax_issue_witnesses(
            target.file_path,
            str(config.language),
        ),
    )
    if not contract_identity:
        identity["declared_owner"] = str(snippet.owner_qualified_name or "")
        identity.update(baseline_identity)
    result = {
        "ok": True,
        "detector": "tree_sitter_generic",
        "objectives": {_objective_name(smell): float(score)},
        "target_missing": False,
        "exact_relocation_detected": exact_relocation,
        "finding_present": finding_present,
        "candidate_count": 1,
        "finding_identity": identity,
    }
    if smell == "long_method" and str(config.language) == "c":
        result["extraction_worklist"] = _c_long_method_extraction_worklist(
            target.file_path,
            file_name=str(target.project_path).replace("\\", "/"),
            start_line=int(snippet.start_line),
            end_line=int(snippet.end_line),
        )
    if smell == "nested_complexity":
        result["complexity_worklist"] = _nested_complexity_worklist(
            target.file_path,
            language=str(config.language),
            file_name=str(target.project_path).replace("\\", "/"),
            start_line=int(snippet.start_line),
            end_line=int(snippet.end_line),
        )
    return result


def _c_long_method_extraction_worklist(
    file_path: Path,
    *,
    file_name: str,
    start_line: int,
    end_line: int,
) -> list[dict[str, Any]]:
    """Rank direct C statement blocks as cohesive extraction candidates."""
    candidates: list[dict[str, Any]] = []
    for function, source_bytes in parse_function_nodes(file_path, "c"):
        function_start = int(function.start_point.row) + 1
        function_end = int(function.end_point.row) + 1
        if (function_start, function_end) != (start_line, end_line):
            continue
        body = function.child_by_field_name("body")
        if body is None:
            return []
        for child in body.named_children:
            text = source_bytes[child.start_byte : child.end_byte].decode(
                "utf-8",
                errors="replace",
            )
            ast_ncss = count_meaningful_lines(text, "c")
            if ast_ncss < 4:
                continue
            candidates.append({
                "kind": str(child.type),
                "file": file_name,
                "begin_line": int(child.start_point.row) + 1,
                "end_line": int(child.end_point.row) + 1,
                "ast_ncss": int(ast_ncss),
            })
        break
    candidates.sort(
        key=lambda item: (-int(item["ast_ncss"]), int(item["begin_line"]))
    )
    return candidates[:32]


def _nested_complexity_worklist(
    file_path: Path,
    *,
    language: str,
    file_name: str,
    start_line: int,
    end_line: int,
) -> list[dict[str, Any]]:
    """Return the deepest control nodes in the frozen non-Java function."""
    # C's frozen Guard measures maximum nesting over these five control
    # forms.  ``COMPLEXITY_NODE_TYPES`` also contains case labels for the
    # broader complexity estimator; counting them here made the edit
    # worklist disagree with the metric that decides acceptance.
    controls = (
        {
            "if_statement",
            "for_statement",
            "while_statement",
            "do_statement",
            "switch_statement",
        }
        if language == "c"
        else COMPLEXITY_NODE_TYPES.get(language, set())
    )
    callable_types = FUNCTION_NODE_TYPES.get(language, set())
    candidates: list[dict[str, Any]] = []
    for function, _source_bytes in parse_function_nodes(file_path, language):
        function_start = int(function.start_point.row) + 1
        function_end = int(function.end_point.row) + 1
        if (function_start, function_end) != (start_line, end_line):
            continue
        body = function.child_by_field_name("body")
        if body is None:
            return []

        def else_if_ladder(node: Any) -> tuple[int, Any]:
            if language not in {"c", "cpp"} or node.type != "if_statement":
                return 0, node
            count = 1
            last = node
            alternative = node.child_by_field_name("alternative")
            while alternative is not None:
                if alternative.type == "else_clause":
                    alternative = next(
                        (
                            child
                            for child in alternative.named_children
                            if child.type == "if_statement"
                        ),
                        None,
                    )
                if alternative is None or alternative.type != "if_statement":
                    break
                count += 1
                last = alternative
                alternative = alternative.child_by_field_name("alternative")
            return count, last

        def visit(node: Any, depth: int) -> None:
            nested_depth = depth + (1 if node.type in controls else 0)
            if node.type in controls:
                ladder_count, ladder_last = else_if_ladder(node)
                parent = node.parent
                is_nested_else_if = (
                    parent is not None
                    and parent.type == "else_clause"
                    and parent.parent is not None
                    and parent.parent.type == "if_statement"
                )
                if ladder_count >= 3 and not is_nested_else_if:
                    candidates.append({
                        "kind": "else_if_ladder",
                        "file": file_name,
                        "begin_line": int(node.start_point.row) + 1,
                        "end_line": int(ladder_last.end_point.row) + 1,
                        "nesting_depth": nested_depth + ladder_count - 1,
                        "branch_count": ladder_count,
                    })
                candidates.append({
                    "kind": str(node.type),
                    "file": file_name,
                    "begin_line": int(node.start_point.row) + 1,
                    "end_line": int(node.end_point.row) + 1,
                    "nesting_depth": nested_depth,
                })
            for child in node.named_children:
                if child.type in callable_types or child.type == "lambda_expression":
                    continue
                visit(child, nested_depth)

        visit(body, 0)
        break
    candidates.sort(key=lambda item: (
        -int(item["nesting_depth"]),
        0 if item["kind"] == "else_if_ladder" else 1,
        -(int(item["end_line"]) - int(item["begin_line"])),
        int(item["begin_line"]),
    ))
    return candidates[:32]


def _objective_name(smell: str) -> str:
    return {
        # Keep checkpoint objective keys stable for existing consumers. The
        # v2 detector profile records the actual non-Java metric semantics.
        "long_method": "ast_ncss",
        "nested_complexity": "cognitive_complexity",
        "long_parameter_list": "parameter_count",
    }[smell]


def _long_method(config: Any, evidence: str) -> dict[str, Any]:
    return _matching_syntactic(config, "long_method")


def _nested_complexity(config: Any, evidence: str) -> dict[str, Any]:
    return _matching_syntactic(config, "nested_complexity")


def _long_parameter_list(config: Any, evidence: str) -> dict[str, Any]:
    return _matching_syntactic(config, "long_parameter_list")


def _switch_statements(config: Any, evidence: str) -> dict[str, Any]:
    del evidence
    target = _target(config)
    contract_identity = _contract_identity(config)
    if not target.file_path.is_file() and not contract_identity:
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {"switch_case_count": 0, "switch_density": 0.0},
            "target_missing": True,
            "target_absence_allowed": True,
            "target_file_exists": False,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
        }
    snippet, exact_relocation, error, baseline_identity = (
        _frozen_syntactic_snippet(config, target)
    )
    if error:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "target_missing": True,
            "target_file_exists": True,
            "target_file_parseable": False,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
            "error": error,
        }
    if snippet is None:
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {"switch_case_count": 0, "switch_density": 0.0},
            "target_missing": True,
            "target_absence_allowed": True,
            "target_file_exists": True,
            "target_file_parseable": True,
            "finding_present": False,
            "candidate_count": 0,
            "exact_relocation_detected": False,
            "finding_identity": contract_identity or _identity(config, target),
        }
    if config.language == "python":
        switch_count, case_count, density = python_switch_metrics(snippet)
    else:
        switch_count = len(re.findall(r"\bswitch\s*\(", snippet.body_text))
        case_count = estimate_switch_branches(snippet, config.language)
        body_lines = max(1, count_meaningful_lines(snippet.body_text, config.language))
        density = case_count / body_lines
    identity = contract_identity or _identity(
        config,
        target,
        declared_name=str(snippet.declared_name or ""),
        declared_owner=str(snippet.owner_qualified_name or ""),
        begin_line=int(snippet.start_line),
        end_line=int(snippet.end_line),
        baseline_body_tokens=list(clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        )),
        baseline_syntax_issue_witnesses=source_syntax_issue_witnesses(
            target.file_path,
            str(config.language),
        ),
    )
    if not contract_identity:
        identity["declared_owner"] = str(snippet.owner_qualified_name or "")
        identity.update(baseline_identity)
    return {
        "ok": True,
        "detector": "tree_sitter_generic",
        "objectives": {
            "switch_case_count": float(case_count),
            "switch_density": round(float(density), 6),
            "switch_count": float(switch_count),
        },
        "switch_count": switch_count,
        "exact_relocation_detected": exact_relocation,
        "target_missing": False,
        "finding_present": switch_count > 0,
        "candidate_count": 1 if switch_count > 0 else 0,
        "finding_identity": identity,
    }
def _mysterious_name(
    config: Any,
    evidence: str,
    *,
    changed_patch: str | None = None,
) -> dict[str, Any]:
    del evidence
    if len(config.locations) != 1:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "finding_present": False,
            "candidate_count": len(config.locations),
            "error": "MN_EXACTLY_ONE_TARGET_LOCATION_REQUIRED",
        }
    target = _target(config)
    contract_identity = _contract_identity(config)
    selector = _selector_context(config)
    frozen_selector = {
        "symbol_kind": str(
            contract_identity.get("symbol_kind")
            or selector.get("symbol_kind")
            or ""
        ),
        "symbol_name": str(
            contract_identity.get("symbol_name")
            or selector.get("symbol_name")
            or ""
        ),
        "declaration_lines": (
            contract_identity.get("declaration_lines")
            or selector.get("declaration_lines")
            or []
        ),
    }
    return evaluate_mysterious_name_target(
        target,
        language=str(config.language),
        selector=frozen_selector,
        frozen_identity=contract_identity,
        changed_patch=changed_patch,
        project_root=config.project_root,
        baseline_commit=str(getattr(config, "baseline_commit", "") or ""),
        lineage_candidate_files=tuple(
            getattr(config, "lineage_candidate_files", ()) or ()
        ),
    )



def _dead_code_nonrecursive_uses(
    file_path: Path,
    *,
    language: str,
    target_name: str,
    target_owner: str,
    parameter_count: int,
) -> tuple[list[Any], str]:
    try:
        uses = callable_uses_in_file(file_path, language, {target_name})
    except Exception:
        return [], "target_reference_analysis_failed"
    nonrecursive: list[Any] = []
    for use in uses:
        enclosing_name = method_basename(str(use.enclosing_name or ""))
        enclosing_owner = str(use.enclosing_owner or "")
        if enclosing_name == target_name and (
            not target_owner or enclosing_owner == target_owner
        ):
            continue
        if (
            use.argument_count is not None
            and target_owner == ""
            and int(use.argument_count) != parameter_count
        ):
            continue
        nonrecursive.append(use)
    return nonrecursive, ""


def _dead_code_signature(
    config: Any,
    target: Any,
    *,
    target_name: str,
    identity: Mapping[str, Any],
) -> tuple[Any | None, str]:
    try:
        signatures = function_signatures_in_file(
            target.file_path,
            str(config.language),
        )
    except Exception:
        return None, "target_file_parse_failed"
    frozen_owner = str(identity.get("declared_owner") or "")
    named = [
        signature
        for signature in signatures
        if method_basename(str(signature.name or "")) == target_name
        and (
            not frozen_owner
            or str(signature.owner_qualified_name or "") == frozen_owner
        )
    ]
    if len(named) == 1:
        return named[0], ""
    if len(named) > 1:
        return None, "target_declaration_ambiguous"
    return None, ""


def _dead_code(config: Any, evidence: str) -> dict[str, Any]:
    target = _target(config)
    identity = _contract_identity(config)
    target_name = method_basename(str(identity.get("method") or target.method or ""))
    if not target_name:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "error": "target_method_missing_from_location",
        }
    anchored_target = target if target.method else replace(target, method=target_name)
    if not target.file_path.is_file():
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {
                "unused_private_finding_present": 0,
                "target_declaration_present": 0,
            },
            "finding_present": False,
            "candidate_count": 0,
            "target_missing": True,
            "target_file_exists": False,
            "target_file_parseable": False,
            "target_name": target_name,
            "finding_identity": identity
            or _identity(config, target, method=target.method or target_name),
        }
    syntax_witnesses = source_syntax_issue_witnesses(
        target.file_path,
        str(config.language),
    )
    finding_identity = dict(identity) if identity else _identity(
        config,
        target,
        method=target.method or target_name,
    )
    if not identity:
        finding_identity["baseline_syntax_issue_witnesses"] = list(
            syntax_witnesses
        )
    syntax_additions = (
        syntax_issue_witness_additions(
            identity.get("baseline_syntax_issue_witnesses"),
            syntax_witnesses,
        )
        if identity
        else []
    )
    if syntax_additions:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "error": "target_file_parse_failed",
            "finding_present": False,
            "candidate_count": 0,
            "target_missing": True,
            "target_file_exists": True,
            "target_file_parseable": False,
            "parser_recovery_required": True,
            "target_syntax_issue_witnesses": syntax_witnesses,
            "new_syntax_issue_witnesses": syntax_additions,
            "target_name": target_name,
            "finding_identity": finding_identity,
        }
    if str(config.language) == "python" and syntax_witnesses:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {
                "unused_private_finding_present": 0,
                "target_declaration_present": 0,
            },
            "error": "target_file_parse_failed",
            "finding_present": False,
            "candidate_count": 0,
            "target_missing": True,
            "target_file_exists": True,
            "target_file_parseable": False,
            "parser_recovery_required": True,
            "target_syntax_issue_witnesses": syntax_witnesses,
            "target_name": target_name,
            "finding_identity": finding_identity,
        }
    signature, signature_error = _dead_code_signature(
        config,
        anchored_target,
        target_name=target_name,
        identity=identity,
    )
    if signature_error:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "error": signature_error,
            "candidate_count": 0,
            "target_missing": True,
            "target_file_exists": True,
            "target_file_parseable": not syntax_witnesses,
            "parser_recovery_required": bool(syntax_witnesses),
            "target_syntax_issue_witnesses": syntax_witnesses,
            "target_name": target_name,
            "finding_identity": finding_identity,
        }
    present = signature is not None
    target_owner = str(signature.owner_qualified_name or "") if signature else ""
    parameter_count = len(signature.parameter_fingerprints) if signature else 0
    if (
        signature is not None
        and str(config.language) == "python"
        and target_owner
        and signature.parameter_fingerprints
        and signature.parameter_fingerprints[0].rsplit(":", 1)[-1] in {"self", "cls"}
    ):
        parameter_count = max(0, parameter_count - 1)
    references: list[Any] = []
    reference_error = ""
    if signature is not None:
        references, reference_error = _dead_code_nonrecursive_uses(
            target.file_path,
            language=str(config.language),
            target_name=target_name,
            target_owner=target_owner,
            parameter_count=parameter_count,
        )
    if reference_error:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "error": reference_error,
            "finding_present": False,
            "candidate_count": 0,
            "target_missing": not present,
            "target_file_exists": True,
            "target_file_parseable": not syntax_witnesses,
            "target_name": target_name,
            "finding_identity": finding_identity,
        }
    if not identity and signature is not None:
        finding_identity.update({
            "declared_name": str(signature.name or target_name),
            "declared_owner": target_owner,
            "parameter_count": parameter_count,
            "begin_line": int(signature.start_line),
        })
    finding_present = bool(present and not references)
    result = {
        "ok": True,
        "detector": "tree_sitter_generic",
        "objectives": {
            "unused_private_finding_present": 1 if finding_present else 0,
            "target_declaration_present": 1 if present else 0,
        },
        "finding_present": finding_present,
        "candidate_count": 1 if finding_present else 0,
        "target_missing": not present,
        "declaration_present": present,
        "target_file_exists": True,
        "target_file_parseable": not syntax_witnesses,
        "parser_recovery_required": bool(syntax_witnesses),
        "target_syntax_issue_witnesses": syntax_witnesses,
        "target_name": target_name,
        "nonrecursive_reference_count": len(references),
        "reference_scope_files": [
            str(target.project_path).replace("\\", "/")
        ],
        "finding_identity": finding_identity,
    }
    return result


def authorize_dead_code_target_absence(
    config: Any,
    baseline: dict[str, Any],
    current: dict[str, Any],
    *,
    production_patch: str,
    changed_production_source_files: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Authorize disappearance of the frozen declaration from detector scope."""
    del baseline, production_patch
    result = dict(current)
    if (
        str(getattr(config, "smell", "")) != "dead_code"
        or str(getattr(config, "language", "")) not in {"python", "c", "cpp"}
    ):
        return result
    if result.get("ok") is not True:
        return result
    if result.get("finding_present") is True and result.get("target_missing") is not True:
        identity = result.get("finding_identity")
        identity = dict(identity) if isinstance(identity, Mapping) else {}
        target_name = method_basename(
            str(identity.get("declared_name") or identity.get("method") or "")
        )
        target_owner = str(identity.get("declared_owner") or "")
        parameter_count = int(identity.get("parameter_count") or 0)
        root = Path(config.project_root).expanduser().resolve()
        target_files = {
            str(item).replace("\\", "/")
            for item in list(result.get("reference_scope_files") or [])
        }
        reference_files = set(target_files)
        additional_references: list[Any] = []
        for relative in sorted({str(item).replace("\\", "/") for item in changed_production_source_files}):
            if not relative or relative in target_files:
                continue
            source_path = (root / relative).resolve()
            try:
                source_path.relative_to(root)
            except ValueError:
                return {
                    **result,
                    "ok": False,
                    "error": "changed_reference_scope_outside_project",
                }
            if not source_path.is_file():
                continue
            uses, error = _dead_code_nonrecursive_uses(
                source_path,
                language=str(config.language),
                target_name=target_name,
                target_owner=target_owner,
                parameter_count=parameter_count,
            )
            if error:
                return {**result, "ok": False, "error": error}
            reference_files.add(relative)
            additional_references.extend(uses)
        if additional_references:
            objectives = dict(result.get("objectives") or {})
            objectives["unused_private_finding_present"] = 0
            result.update({
                "objectives": objectives,
                "finding_present": False,
                "candidate_count": 0,
                "nonrecursive_reference_count": int(
                    result.get("nonrecursive_reference_count") or 0
                ) + len(additional_references),
                "reference_scope_files": sorted(reference_files),
            })
            return result
    if result.get("target_missing") is not True:
        return result
    result["target_absence_allowed"] = True
    result["target_absence_evidence"] = {
        "contract": "frozen-target-detector-absence-v1",
        "allowed": True,
        "reason": "DEAD_CODE_TARGET_ABSENT",
        "target_file_exists": bool(result.get("target_file_exists")),
        "target_file_parseable": bool(result.get("target_file_parseable")),
    }
    return result


def _feature_envy(
    config: Any,
    evidence: str,
    *,
    changed_patch: str | None = None,
) -> dict[str, Any]:
    """Delegate to the explicit selector and target-hunk identity contract."""
    del evidence
    return feature_envy_target_snapshot(config, changed_patch=changed_patch)


def _data_clumps(
    config: Any,
    evidence: str,
    *,
    changed_patch: str | None = None,
    production_patch: str | None = None,
) -> dict[str, Any]:
    del evidence
    selector_group = str(_selector_context(config).get("group") or "")
    finding_contract = getattr(config, "finding_contract", None)
    baseline_occurrence_contract = (
        finding_contract.get("baseline_occurrence_contract")
        if isinstance(finding_contract, dict)
        else None
    )
    analysis = evaluate_data_clump_targets(
        config.project_root,
        language=config.language,
        group=selector_group,
        targets=config.locations,
        baseline_occurrence_contract=baseline_occurrence_contract,
        changed_patch=changed_patch,
    )
    threshold = generic_data_clump_occurrence_threshold()
    occurrence_contract = list(analysis.get("occurrence_contract") or [])
    has_frozen_contract = isinstance(finding_contract, dict) and bool(finding_contract)
    if has_frozen_contract:
        closure = evaluate_data_clump_checkpoint_contract(
            analysis,
            language=config.language,
            baseline_occurrence_contract=baseline_occurrence_contract,
            changed_patch=changed_patch,
            production_patch=production_patch,
        )
    else:
        closure = {
            "continuity_ok": analysis.get("success") is True,
            "continuity_occurrence_count": int(
                analysis.get("occurrence_count") or 0
            ),
            "continuity_occurrences": list(analysis.get("occurrences") or []),
        }
    occurrence_count = int(
        closure.get("continuity_occurrence_count")
        if has_frozen_contract
        else analysis.get("occurrence_count")
        or 0
    )
    passing_max = max(0, threshold - 1)
    absent_targets = list(analysis.get("absent_targets") or [])
    target_missing = bool(absent_targets)
    finding_present = occurrence_count >= threshold
    identity = _contract_identity(config) or {
        "smell": str(config.smell),
        "group": str(analysis.get("group") or selector_group),
        "targets": [
            {
                "file": str(target.project_path).replace("\\", "/"),
                "method": str(target.method or ""),
                "line": int(target.line or 0),
            }
            for target in config.locations
        ],
    }
    unresolved_targets = list(analysis.get("unresolved_targets") or [])
    result = {
        "ok": bool(
            analysis.get("success")
            and closure.get("continuity_ok") is True
            and (has_frozen_contract or bool(occurrence_contract))
        ),
        "detector": "tree_sitter_generic",
        "group": analysis.get("group", ""),
        "objectives": {"occurrence_count": occurrence_count},
        "passing_max": passing_max,
        "remaining_reductions": max(0, occurrence_count - passing_max),
        "occurrences": list(analysis.get("occurrences") or []),
        "witness": {"occurrences": list(analysis.get("occurrences") or [])},
        "occurrence_contract": occurrence_contract,
        **closure,
        "target_missing": target_missing,
        "unresolved_targets": unresolved_targets,
        "scope_mode": analysis.get("scope_mode", "explicit_target_locations"),
        "scope_files": list(analysis.get("scope_files") or []),
        "parsed_file_count": len(analysis.get("scope_files") or []),
        "finding_present": finding_present,
        "candidate_count": 1 if finding_present else 0,
        "finding_identity": identity,
        "error": analysis.get("error") or closure.get(
            "checkpoint_contract_error", ""
        ),
    }
    if result["ok"] is False and any(
        item.get("reason") in {
            "target_source_not_parseable",
            "target_declaration_not_parseable",
        }
        for item in unresolved_targets
        if isinstance(item, Mapping)
    ):
        result["guard_failure_reason"] = "CURRENT_SOURCE_PARSE_UNRESOLVED"
    if target_missing and result["ok"] is True:
        result["target_absence_allowed"] = True
    return result
def _clone_target_record(
    config: Any,
    target_index: int,
    target: Any,
    snippet: Any | None,
) -> dict[str, Any]:
    root = Path(config.project_root).expanduser().resolve()
    try:
        file_name = target.file_path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        file_name = str(target.project_path).replace("\\", "/")
    return {
        "target_index": target_index,
        "file": file_name,
        "method": str(
            snippet.declared_name if snippet is not None else target.method or ""
        ),
        "declared_name": str(snippet.declared_name or "") if snippet is not None else "",
        "declared_owner": str(snippet.owner_qualified_name or "") if snippet is not None else "",
        "begin_line": int(snippet.start_line) if snippet is not None else 0,
        "end_line": int(snippet.end_line) if snippet is not None else 0,
        "resolved": snippet is not None,
        "body_tokens": list(
            clone_normalized_tokens(snippet.body_text, config.language)
        ) if snippet is not None else [],
        "complete_tokens": list(
            clone_normalized_tokens(snippet.declaration_text, config.language)
        ) if snippet is not None else [],
    }


def _clone_file_functions(
    config: Any,
) -> tuple[list[tuple[str, Any, Any]], str]:
    root = Path(config.project_root).expanduser().resolve()
    prototypes: dict[str, Any] = {}
    functions: list[tuple[str, Any, Any]] = []
    for target in config.locations[:2]:
        try:
            relative = target.file_path.resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            return [], "TARGET_OUTSIDE_PROJECT_ROOT"
        prototypes.setdefault(relative, target)
    for relative, prototype in prototypes.items():
        if not prototype.file_path.is_file():
            continue
        syntax_witnesses = source_syntax_issue_witnesses(
            prototype.file_path,
            str(config.language),
        )
        if str(config.language) == "python" and syntax_witnesses:
            return [], "TARGET_SOURCE_NOT_PARSEABLE"
        try:
            signatures = function_signatures_in_file(
                prototype.file_path,
                str(config.language),
            )
        except Exception:
            return [], "TARGET_SOURCE_NOT_PARSEABLE"
        for signature in signatures:
            candidate = replace(
                prototype,
                method=signature.name,
                line=signature.start_line,
            )
            snippet = extract_snippet(candidate, str(config.language))
            if snippet is None or not source_snippet_boundary_complete(
                snippet,
                str(config.language),
            ):
                return [], "TARGET_SOURCE_NOT_PARSEABLE"
            functions.append((relative, signature, snippet))
    return functions, ""


def _clone_at_frozen_identity(
    functions: list[tuple[str, Any, Any]],
    frozen: Mapping[str, Any],
    *,
    language: str,
) -> tuple[Any | None, str]:
    file_name = str(frozen.get("file") or "")
    frozen_name = method_basename(str(
        frozen.get("declared_name") or frozen.get("method") or ""
    )) or ""
    frozen_owner = str(frozen.get("declared_owner") or "")
    owner_frozen = "declared_owner" in frozen
    matches = [
        snippet
        for relative, signature, snippet in functions
        if relative == file_name
        and frozen_name
        and method_basename(str(signature.name or "")) == frozen_name
        and (
            not owner_frozen
            or str(signature.owner_qualified_name or "") == frozen_owner
        )
    ]
    if not matches:
        return None, ""
    frozen_body = tuple(frozen.get("body_tokens") or ())
    if frozen_body:
        exact_body_matches = [
            snippet
            for snippet in matches
            if tuple(clone_normalized_tokens(snippet.body_text, language))
            == frozen_body
        ]
        if len(exact_body_matches) == 1:
            return exact_body_matches[0], ""
        if len(exact_body_matches) > 1:
            return None, "TARGET_IDENTITY_AMBIGUOUS"
    if len(matches) != 1:
        return None, "TARGET_IDENTITY_AMBIGUOUS"
    return matches[0], ""


def _baseline_clone_exact_body_peers(
    config: Any,
    functions: list[tuple[str, Any, Any]],
    frozen_targets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    frozen_body = tuple(frozen_targets[0].get("body_tokens") or ())
    endpoint_locations = {
        (
            str(item.get("file") or ""),
            int(item.get("begin_line") or 0),
            int(item.get("end_line") or 0),
        )
        for item in frozen_targets
    }
    return [
        function_peer_identity(
            signature,
            file_name=relative,
            begin_line=snippet.start_line,
            end_line=snippet.end_line,
            target_endpoint=(
                relative,
                int(snippet.start_line),
                int(snippet.end_line),
            ) in endpoint_locations,
        )
        for relative, signature, snippet in functions
        if frozen_body
        and clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        ) == frozen_body
    ]


def _exact_clone_relocation_count(
    config: Any,
    functions: list[tuple[str, Any, Any]],
    frozen_targets: list[dict[str, Any]],
    *,
    changed_patch: str | None,
) -> tuple[int, str]:
    frozen_body = tuple(frozen_targets[0].get("body_tokens") or ())
    frozen_complete = {
        tuple(item.get("complete_tokens") or ())
        for item in frozen_targets
        if item.get("complete_tokens")
    }
    if not frozen_body:
        return 0, "BASELINE_CLONE_BODY_UNAVAILABLE"
    baseline_peers = [
        dict(item)
        for item in list(
            frozen_targets[0].get("baseline_exact_body_peers") or ()
        )
        if isinstance(item, Mapping)
    ]
    if not baseline_peers:
        baseline_peers = [
            {
                "file": str(item.get("file") or ""),
                "declared_name": str(
                    item.get("declared_name") or item.get("method") or ""
                ),
                "declared_owner": str(item.get("declared_owner") or ""),
                "begin_line": int(item.get("begin_line") or 0),
                "target_endpoint": True,
            }
            for item in frozen_targets
        ]
    occurrences = {
        (relative, int(snippet.start_line), int(snippet.end_line)): (
            function_peer_identity(
                signature,
                file_name=relative,
                begin_line=snippet.start_line,
                end_line=snippet.end_line,
            )
        )
        for relative, signature, snippet in functions
        if clone_normalized_tokens(
            snippet.body_text,
            str(config.language),
        ) == frozen_body
    }
    if changed_patch is not None and changed_patch.strip() and frozen_complete:
        added_blocks, patch_error = current_target_added_blocks(changed_patch)
        if patch_error:
            return 0, patch_error
        for block in added_blocks:
            file_name = str(block.get("file") or "")
            body_text = str(block.get("body_text") or "")
            start_line = int(block.get("start_line") or 0)
            if not file_name or not body_text.strip() or start_line < 1:
                continue
            try:
                signatures = function_signatures_in_text(
                    body_text,
                    str(config.language),
                    file_path=Path(file_name),
                    start_line=start_line,
                )
            except Exception:
                return 0, "CHANGED_CLONE_HUNK_PARSE_FAILED"
            for signature in signatures:
                tokens = tuple(clone_normalized_tokens(
                    signature.declaration_text,
                    str(config.language),
                ))
                if tokens in frozen_complete:
                    occurrences.setdefault(
                        (
                            file_name,
                            int(signature.start_line),
                            int(signature.end_line),
                        ),
                        function_peer_identity(
                            signature,
                            file_name=file_name,
                        ),
                    )
    relevant = new_exact_body_occurrence_indexes(
        list(occurrences.values()),
        baseline_peers,
        allow_unmatched_peer_quota=True,
    )
    return len(relevant), ""


def _code_clone(
    config: Any,
    evidence: str,
    *,
    changed_patch: str | None = None,
) -> dict[str, Any]:
    del evidence
    if len(config.locations) < 2:
        return {
            "ok": False,
            "objectives": {},
            "candidate_count": 0,
            "error": "clone pair requires two locations",
        }
    left, right = config.locations[:2]
    identity = _contract_identity(config) or {
        "smell": str(config.smell),
        "left_file": str(left.project_path).replace("\\", "/"),
        "left_method": str(left.method or ""),
        "right_file": str(right.project_path).replace("\\", "/"),
        "right_method": str(right.method or ""),
    }
    functions, parse_error = _clone_file_functions(config)
    if parse_error:
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "finding_present": False,
            "candidate_count": 0,
            "target_missing": True,
            "target_absence_allowed": False,
            "finding_identity": identity,
            "error": parse_error,
        }

    contract = getattr(config, "finding_contract", None)
    frozen_targets = (
        [dict(item) for item in list(contract.get("baseline_target_anchors") or [])]
        if isinstance(contract, dict)
        else []
    )
    baseline_capture = not frozen_targets
    current_snippets: list[Any | None] = []
    if frozen_targets:
        if len(frozen_targets) != 2:
            return {
                "ok": False,
                "detector": "tree_sitter_generic",
                "objectives": {},
                "finding_present": False,
                "candidate_count": 0,
                "target_missing": True,
                "finding_identity": identity,
                "error": "BASELINE_CLONE_TARGETS_UNAVAILABLE",
            }
        for frozen in frozen_targets:
            snippet, error = _clone_at_frozen_identity(
                functions,
                frozen,
                language=str(config.language),
            )
            if error:
                return {
                    "ok": False,
                    "detector": "tree_sitter_generic",
                    "objectives": {},
                    "finding_present": False,
                    "candidate_count": 0,
                    "target_missing": True,
                    "finding_identity": identity,
                    "error": error,
                }
            current_snippets.append(snippet)
    else:
        for target in (left, right):
            if not target.file_path.is_file():
                current_snippets.append(None)
                continue
            try:
                snippet = extract_snippet(target, str(config.language))
            except Exception:
                snippet = None
            current_snippets.append(snippet)
        frozen_targets = [
            _clone_target_record(config, index, target, current_snippets[index])
            for index, target in enumerate((left, right))
        ]
        if any(item is None for item in current_snippets):
            return {
                "ok": False,
                "detector": "tree_sitter_generic",
                "objectives": {},
                "target_anchor_contract": frozen_targets,
                "finding_present": False,
                "candidate_count": 0,
                "target_missing": True,
                "finding_identity": identity,
                "error": "BASELINE_CLONE_TARGETS_UNAVAILABLE",
            }
        baseline_peers = _baseline_clone_exact_body_peers(
            config,
            functions,
            frozen_targets,
        )
        for frozen in frozen_targets:
            frozen["baseline_exact_body_peers"] = baseline_peers

    resolved_pair = (
        len(current_snippets) == 2
        and current_snippets[0] is not None
        and current_snippets[1] is not None
        and (
            current_snippets[0].start_line,
            current_snippets[0].end_line,
            left.file_path,
        ) != (
            current_snippets[1].start_line,
            current_snippets[1].end_line,
            right.file_path,
        )
    )
    score = 0
    if resolved_pair:
        _left_text, _right_text, score = clone_normalized_token_score(
            current_snippets[0].body_text,
            current_snippets[1].body_text,
            str(config.language),
        )
    threshold = nonjava_finding_threshold(
        config.language,
        "code_clone_type1",
        PRODUCT_THRESHOLDS["code_clone_type1"],
    )
    relocation_count = 0
    relocation_error = ""
    if contract:
        relocation_count, relocation_error = _exact_clone_relocation_count(
            config,
            functions,
            frozen_targets,
            changed_patch=changed_patch,
        )
        if relocation_error:
            return {
                "ok": False,
                "detector": "tree_sitter_generic",
                "objectives": {},
                "finding_present": False,
                "candidate_count": 0,
                "target_missing": not resolved_pair,
                "finding_identity": identity,
                "error": relocation_error,
            }
    exact_relocation = relocation_count >= 2
    if exact_relocation and score < threshold:
        score = len(tuple(frozen_targets[0].get("body_tokens") or ()))
    finding_present = score >= threshold or exact_relocation
    target_missing = not resolved_pair
    current_records = (
        frozen_targets
        if baseline_capture
        else [
            _clone_target_record(config, index, target, current_snippets[index])
            for index, target in enumerate((left, right))
        ]
    )
    result = {
        "ok": True,
        "detector": "tree_sitter_generic",
        "objectives": {"clone_token_count": float(score)},
        "target_anchor_contract": current_records,
        "target_missing": target_missing,
        "unresolved_targets": [],
        "clone_pair_present": finding_present,
        "exact_relocation_detected": exact_relocation,
        "exact_relocation_occurrence_count": relocation_count,
        "finding_present": finding_present,
        "candidate_count": 1 if finding_present else 0,
        "finding_identity": identity,
    }
    if target_missing and not finding_present:
        result["target_absence_allowed"] = True
    return result
def _god_class(config: Any, evidence: str) -> dict[str, Any]:
    target = _target(config)
    contract_identity = _contract_identity(config)
    if not target.file_path.is_file():
        profile = nonjava_god_class_product_profile({})
        return {
            "ok": True,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "god_class_profile": profile,
            "unsupported_metrics": list(profile["unsupported_metrics"]),
            "target_missing": True,
            "target_absence_allowed": True,
            "target_match_count": 0,
            "target_parseable_match_count": 0,
            "finding_present": False,
            "candidate_count": 0,
            "finding_identity": _contract_identity(config) or _identity(
                config,
                target,
                class_name=target.class_name or "",
            ),
        }
    candidate_records = extract_class_definition_candidate_records(
        target,
        str(config.language),
    )
    if not candidate_records:
        syntax_witnesses = source_syntax_issue_witnesses(
            target.file_path,
            str(config.language),
        )
        profile = nonjava_god_class_product_profile({})
        return {
            "ok": not syntax_witnesses,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "god_class_profile": profile,
            "unsupported_metrics": list(profile["unsupported_metrics"]),
            "target_missing": True,
            "target_absence_allowed": not syntax_witnesses,
            "target_match_count": 0,
            "target_parseable_match_count": 0,
            "target_syntax_issue_witnesses": syntax_witnesses,
            "finding_present": False,
            "candidate_count": 0,
            "finding_identity": _contract_identity(config) or _identity(
                config,
                target,
                class_name=target.class_name or "",
            ),
            "error": "TARGET_SOURCE_NOT_PARSEABLE" if syntax_witnesses else "",
        }
    candidates = [
        (str(record.get("text") or ""), bool(record.get("parseable")))
        for record in candidate_records
    ]
    definitions = [text for text, parseable in candidates if parseable]
    selected = candidate_records[0] if len(candidate_records) == 1 else None
    recovery_allowed = str(config.language) in {"c", "cpp"}
    text = (
        str(selected.get("text") or "")
        if selected is not None
        and (bool(selected.get("parseable")) or recovery_allowed)
        else None
    )
    syntax_witnesses = (
        list(selected.get("syntax_issue_witnesses") or [])
        if selected is not None
        else []
    )
    if contract_identity and syntax_issue_witness_additions(
        contract_identity.get("baseline_syntax_issue_witnesses"),
        syntax_witnesses,
    ):
        return {
            "ok": False,
            "detector": "tree_sitter_generic",
            "objectives": {},
            "target_missing": True,
            "target_match_count": len(candidates),
            "target_parseable_match_count": len(definitions),
            "parser_recovery_required": True,
            "target_syntax_issue_witnesses": syntax_witnesses,
            "finding_present": False,
            "candidate_count": 0,
            "finding_identity": contract_identity,
            "error": "TARGET_SOURCE_NOT_PARSEABLE",
        }
    metric_text = text
    metric_class_name = ""
    if text is not None and str(config.language) == "cpp":
        # The explicit target file is already caller-selected.  Read that one
        # file so Owner::method definitions outside the class body contribute
        # their real complexity; no project discovery or source scan occurs.
        try:
            metric_text = target.file_path.read_text(
                encoding="utf-8",
                errors="surrogateescape",
            )
            metric_class_name = str(
                target.class_name
                or (selected or {}).get("declared_name")
                or ""
            )
        except OSError:
            metric_text = None
    analysis = (
        nonjava_god_class_snapshot(
            metric_text,
            str(config.language),
            class_name=metric_class_name,
        )
        if metric_text is not None
        else None
    )
    metrics = dict(analysis["metrics"]) if analysis is not None else {}
    responsibility_clusters = (
        list(analysis["responsibility_clusters"])
        if analysis is not None
        else []
    )
    metric_ready = text is not None and metric_text is not None
    profile = (
        dict(analysis["profile"])
        if analysis is not None
        else nonjava_god_class_product_profile(metrics)
    )
    error = (
        ""
        if metric_ready
        else (
            "target_source_unavailable"
            if text is not None and metric_text is None
            else "target_class_not_found"
            if not candidates
            else "target_class_definition_syntax_invalid"
            if len(candidates) == 1 and not definitions
            else "target_class_definition_ambiguous"
        )
    )
    finding_present = metric_ready and profile["finding_present"] is True
    return {
        "ok": metric_ready,
        "detector": "tree_sitter_generic",
        "objectives": {name: float(value) for name, value in metrics.items()},
        "god_class_profile": profile,
        "responsibility_clusters": responsibility_clusters,
        "unsupported_metrics": list(profile["unsupported_metrics"]),
        "target_missing": text is None,
        "target_match_count": len(candidates),
        "target_parseable_match_count": len(definitions),
        "parser_recovery_required": bool(syntax_witnesses),
        "target_syntax_issue_witnesses": syntax_witnesses,
        "finding_present": finding_present,
        "candidate_count": 1 if finding_present else 0,
        "finding_identity": contract_identity or _identity(
            config,
            target,
            class_name=target.class_name or "",
            baseline_syntax_issue_witnesses=syntax_witnesses,
        ),
        "error": error,
    }


_ADAPTERS: dict[str, Callable[[Any, str], dict[str, Any]]] = {
    "long_method": _long_method,
    "nested_complexity": _nested_complexity,
    "long_parameter_list": _long_parameter_list,
    "feature_envy": _feature_envy,
    "data_clumps": _data_clumps,
    "code_clone_type1": _code_clone,
    "god_class": _god_class,
    "switch_statements": _switch_statements,
    "mysterious_name": _mysterious_name,
    "dead_code": _dead_code,
}
