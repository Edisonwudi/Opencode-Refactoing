#!/usr/bin/env python3
"""Verify that each Java Guard profile hashes its real implementation closure."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.checkpoint_adapters import (  # noqa: E402
    _JAVA_GUARD_DISPATCH_MODULES,
    _JAVA_GUARD_ENTRY_MODULES,
    _JAVA_GUARD_ORCHESTRATOR_MODULE,
    _java_guard_dependency_closure,
    _java_guard_implementation_profile,
    _smell_core_imports,
    _smell_core_module_path,
    detector_profile_for,
)
from smell_core.lineage import GUMTREE_LINEAGE_CONTRACT  # noqa: E402
from smell_core.loop_policy import CHECKPOINT_SMELLS  # noqa: E402


def main() -> int:
    package_root = ROOT / "runtime" / "python" / "smell_core"
    for smell in sorted(CHECKPOINT_SMELLS):
        closure = _java_guard_dependency_closure(smell)
        assert closure == tuple(sorted(set(closure))), (smell, closure)

        profile = _java_guard_implementation_profile(smell)
        assert profile == _java_guard_implementation_profile(smell), smell
        profile_paths = tuple(item["path"] for item in profile["files"])
        assert profile_paths == tuple(sorted(profile_paths)), (smell, profile_paths)
        assert set(profile_paths) == {"checkpoint_adapters.py", *closure}, smell
        assert {"__init__.py", "java/__init__.py"}.issubset(closure), (smell, closure)

        entry_paths = {
            _smell_core_module_path(module).relative_to(package_root).as_posix()
            for module in _JAVA_GUARD_ENTRY_MODULES[smell]
        }
        assert entry_paths.issubset(closure), (smell, entry_paths, closure)

        allowed_dispatch = frozenset(_JAVA_GUARD_ENTRY_MODULES[smell])
        for relative in closure:
            path = package_root / relative
            module_parts = Path(relative).with_suffix("").parts
            if module_parts[-1] == "__init__":
                module_parts = module_parts[:-1]
            module = ".".join(("smell_core", *module_parts))
            for imported, function_local in _smell_core_imports(module, path):
                if (
                    module == _JAVA_GUARD_ORCHESTRATOR_MODULE
                    and function_local
                    and imported in _JAVA_GUARD_DISPATCH_MODULES
                    and imported not in allowed_dispatch
                ):
                    continue
                imported_path = _smell_core_module_path(imported)
                imported_relative = imported_path.relative_to(package_root).as_posix()
                assert imported_relative in closure, (
                    smell,
                    relative,
                    imported_relative,
                )

    clone = set(_java_guard_dependency_closure("code_clone_type1"))
    assert "java/target_clone_guard.py" in clone
    assert "java/semantic_detector.py" in clone
    assert "java/target_relational_guards.py" not in clone

    clumps = set(_java_guard_dependency_closure("data_clumps"))
    assert "java/target_relational_guards.py" in clumps
    assert "java/data_clumps.py" not in clumps

    for scoped_smell in (
        "data_clumps",
        "dead_code",
        "feature_envy",
        "god_class",
        "long_parameter_list",
        "refused_bequest",
    ):
        scoped = set(_java_guard_dependency_closure(scoped_smell))
        assert "java/syntactic_detector.py" not in scoped, (scoped_smell, scoped)

    feature_envy = set(_java_guard_dependency_closure("feature_envy"))
    assert {
        "java/target_feature_envy_scope.py",
        "java/target_relation_scope.py",
        "java/target_semantic_guards.py",
    }.issubset(feature_envy)

    retired_profile_fields = {
        "code_clone_type1": {
            "ast_declaration_identity",
            "catalog_identity_schema",
            "consolidation_contract",
            "declaration_identity_contract",
            "related_occurrence_closure",
            "removed_declaration_witness",
            "retained_endpoint_reanchor_contract",
            "target_deletion_contract",
        },
        "data_clumps": {
            "active_parse_byte_limit",
            "active_parse_file_limit",
            "exclude_parameter_object_owner_constructor",
            "relation_query",
            "track_baseline_body_dispersion",
            "track_baseline_parameter_positions",
            "track_baseline_parameter_types",
        },
        "feature_envy": {"catalog_identity_schema"},
        "mysterious_name": {
            "container_continuity_contract",
            "container_identity_contract",
            "local_successor",
            "new_name_policy",
            "non_target_container_closure",
            "parameter_successor",
            "reference_closure",
            "same_hunk_witness_contract",
            "successor_contract",
        },
    }
    for smell, retired in retired_profile_fields.items():
        profile = detector_profile_for(SimpleNamespace(
            language="java",
            smell=smell,
        ))
        assert retired.isdisjoint(profile), (smell, retired & set(profile), profile)
        assert profile.get("source_parseability_contract"), (smell, profile)
    clone_profile = detector_profile_for(SimpleNamespace(
        language="java",
        smell="code_clone_type1",
    ))
    assert "controller-changed-methods" in clone_profile["relocation_check"], clone_profile
    clump_profile = detector_profile_for(SimpleNamespace(
        language="java",
        smell="data_clumps",
    ))
    assert "controller-explicit-source-scope" in clump_profile["relocation_check"], clump_profile

    for smell in (
        "long_method",
        "nested_complexity",
        "long_parameter_list",
        "switch_statements",
    ):
        profile = detector_profile_for(SimpleNamespace(
            language="python",
            smell=smell,
        ))
        assert profile["version"].endswith(f"/{smell}/v6"), profile
        assert profile["selection_contract"] == GUMTREE_LINEAGE_CONTRACT, profile
        assert "baseline_peer_contract" not in profile, profile
    for smell, version in (
        ("feature_envy", 9),
        ("mysterious_name", 11),
    ):
        profile = detector_profile_for(SimpleNamespace(
            language="python",
            smell=smell,
        ))
        assert profile["version"].endswith(f"/{smell}/v{version}"), profile
        assert profile["relocation_check"] == GUMTREE_LINEAGE_CONTRACT, profile
        assert "baseline_peer_contract" not in profile, profile
    clone_nonjava = detector_profile_for(SimpleNamespace(
        language="python",
        smell="code_clone_type1",
    ))
    assert clone_nonjava["version"].endswith("/code_clone_type1/v9"), (
        clone_nonjava
    )
    assert "peer-quota" in clone_nonjava["baseline_peer_contract"], (
        clone_nonjava
    )

    try:
        _java_guard_dependency_closure("unknown_smell")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown Java Guard route did not fail closed")

    print(
        "guard implementation profile self-check PASS "
        f"smells={len(CHECKPOINT_SMELLS)} retired_fields=absent "
        "nonjava_gumtree_profiles=6"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
