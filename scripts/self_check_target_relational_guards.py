#!/usr/bin/env python3
"""Self-check for explicit-scope LPL and Data Clumps Guards."""

from __future__ import annotations

import sys
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime" / "python"
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))

from smell_core.java import target_relational_guards as relational  # noqa: E402
from smell_core.java import target_guard  # noqa: E402
from smell_core.checkpoint_contract import (  # noqa: E402
    checkpoint_gate_result,
    evaluate_checkpoint_contract,
)
from smell_core.resolution_plan import build_resolution_plan  # noqa: E402
from smell_core.java.target_relational_guards import (  # noqa: E402
    evaluate_data_clumps_guard,
    evaluate_long_parameter_list_guard,
)


def _write(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _codes(result: dict) -> set[str]:
    return {
        str(item.get("code") or "")
        for item in result.get("guard_violations", [])
        if isinstance(item, dict)
    }


def _lpl_source(parameter_type: str = "Request") -> str:
    return f"""\
package p;
class Request {{}}
class Service {{
  void process(String message) {{}}
  void process({parameter_type} request) {{}}
}}
"""


def check_long_parameter_list(project: Path) -> None:
    target = _write(
        project,
        "src/main/java/p/Service.java",
        """\
package p;
class Request {}
class Service {
  void process(String message) {}
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
    )
    _write(
        project,
        "unrelated/Trap.java",
        "class Trap { void process(int a, int b, int c, int d, int e, int f) {",
    )
    location = (
        "src/main/java/p/Service.java:method="
        "process(int first, long second, String third, boolean fourth, "
        "double fifth, Request sixth)|line=5"
    )
    ordinary = evaluate_long_parameter_list_guard(
        project,
        location,
        {},
    )
    forged = evaluate_long_parameter_list_guard(
        project,
        location,
        {"score": -1000, "threshold": 1000},
    )
    assert ordinary["ok"] is True, ordinary
    assert ordinary["target_match_count"] == 1, ordinary
    assert ordinary["target_smell_present"] is True, ordinary
    assert ordinary["objectives"] == {"parameter_count": 6}, ordinary
    assert ordinary["entity_identity"] == forged["entity_identity"], forged
    assert ordinary["objectives"] == forged["objectives"], forged
    assert ordinary["witness"]["scope_files"] == [
        "src/main/java/p/Service.java"
    ], ordinary

    # Target context is a selector, not the checkpoint identity.  This is the
    # production shape from the target-only smoke: only the class hint was
    # supplied, while the selected method also had an existing short overload.
    contextual = evaluate_long_parameter_list_guard(
        project,
        location,
        {"target_class": "p.Service"},
    )
    contextual_identity = contextual["entity_identity"]
    assert contextual["target_match_count"] == 1, contextual
    assert contextual_identity["file"] == "src/main/java/p/Service.java", contextual
    assert contextual_identity["class"] == "p.Service", contextual
    assert contextual_identity["method"] == "process", contextual
    assert contextual_identity["begin_line"] == 5, contextual
    assert contextual_identity["end_line"] == 6, contextual
    assert contextual_identity["parameter_types"] == [
        "int",
        "long",
        "java.lang.String",
        "boolean",
        "double",
        "p.Request",
    ], contextual
    assert "baseline_short_overloads" not in contextual_identity, contextual

    varargs_target = _write(
        project,
        "src/main/java/p/VarargsService.java",
        """\
package p;
class VarargsService {
  void join(String separator, int start, int end, boolean skipNulls,
            String prefix, char... characters) {}
}
""",
    )
    varargs = evaluate_long_parameter_list_guard(
        project,
        (
            "src/main/java/p/VarargsService.java:method="
            "join(String separator, int start, int end, boolean skipNulls, "
            "String prefix, char... characters)|line=3"
        ),
        {},
    )
    assert varargs["ok"] is True, varargs
    assert varargs["target_smell_present"] is True, varargs
    assert varargs["objectives"] == {"parameter_count": 6}, varargs
    assert varargs["entity_identity"]["parameter_types"][-1] == "char...", varargs
    assert varargs["witness"]["target"]["parameter_count"] == 6, varargs
    assert varargs_target.exists()

    frozen = contextual_identity
    assert frozen["class"] == "p.Service", frozen
    target.write_text(
        """\
package p;
class Request {}
class Service {
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth { }
}
""",
        encoding="utf-8",
    )
    parse_unresolved = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert parse_unresolved["ok"] is False, parse_unresolved
    assert "TARGET_PARSE_UNRESOLVED" in _codes(parse_unresolved), (
        parse_unresolved
    )

    print("  ok   LPL capture is exact and parse recovery fails closed")



def check_lpl_overload_capture_has_no_peer_quota(project: Path) -> None:
    target = _write(
        project,
        "src/main/java/p/SiblingService.java",
        """\
package p;
class TargetRequest {}
class PeerRequest {}
class SiblingService {
  void process(int first, long second, String third, boolean fourth,
               double fifth, TargetRequest sixth) {}
  void process(byte first, short second, char third, float fourth,
               Object fifth, PeerRequest sixth) {}
}
""",
    )
    location = (
        "src/main/java/p/SiblingService.java:method="
        "process(int first, long second, String third, boolean fourth, "
        "double fifth, TargetRequest sixth)|line=5"
    )
    captured = evaluate_long_parameter_list_guard(
        project,
        location,
        {"target_class": "p.SiblingService"},
    )
    assert captured["ok"] is True, captured
    frozen = captured["entity_identity"]
    assert "baseline_sibling_overload_identities" not in frozen, frozen

    target.write_text(
        """\
package p;
class TargetRequest {}
class PeerRequest {}
class SiblingService {
  void process(TargetRequest request) {}
  void process(byte first, short second, char third, float fourth,
               Object fifth, PeerRequest sixth) {}
}
""",
        encoding="utf-8",
    )
    unresolved = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert unresolved["ok"] is False, unresolved
    assert "TARGET_LINEAGE_UNRESOLVED" in _codes(unresolved), unresolved
    lineage = unresolved["witness"]["declaration_lineage"]
    assert lineage["reason"] == "baseline_commit_missing", lineage

    print("  ok   LPL overload capture has no peer-quota fallback")



def check_lpl_verification_requires_frozen_lineage(project: Path) -> None:
    target = _write(
        project,
        "src/main/java/strict/Service.java",
        """\
package strict;
class Request {}
class Service {
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
    )
    location = (
        "src/main/java/strict/Service.java:method="
        "process(int first, long second, String third, boolean fourth, "
        "double fifth, Request sixth)|line=4"
    )
    captured = evaluate_long_parameter_list_guard(
        project,
        location,
        {"target_class": "strict.Service"},
    )
    assert captured["ok"] is True, captured
    frozen = captured["entity_identity"]

    target.write_text(
        """\
package strict;
class Request {}
class Service {
  void process(Request request) {}
}
""",
        encoding="utf-8",
    )
    missing_baseline = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert missing_baseline["ok"] is False, missing_baseline
    assert "TARGET_LINEAGE_UNRESOLVED" in _codes(missing_baseline), (
        missing_baseline
    )
    assert missing_baseline["witness"]["declaration_lineage"] == {
        "contract": "gumtree-declaration-lineage/v1",
        "status": "unresolved",
        "reason": "baseline_commit_missing",
        "error": "",
        "declaration": None,
    }, missing_baseline

    incomplete = dict(frozen)
    incomplete.pop("begin_line")
    incomplete_identity = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": incomplete},
        analysis_files=(target.relative_to(project),),
        baseline_commit="HEAD",
    )
    assert incomplete_identity["ok"] is False, incomplete_identity
    assert "TARGET_LINEAGE_UNRESOLVED" in _codes(incomplete_identity), (
        incomplete_identity
    )
    assert incomplete_identity["witness"]["declaration_lineage"] == {
        "contract": "gumtree-declaration-lineage/v1",
        "status": "unresolved",
        "reason": "baseline_identity_invalid",
        "error": "",
        "declaration": None,
    }, incomplete_identity

    print("  ok   LPL verification requires complete frozen GumTree lineage")


def _data_clump_source(class_name: str, method_name: str, *, secure: str = "secure") -> str:
    return f"""\
package q;
class {class_name} {{
  void {method_name}(String host, int port, boolean {secure}) {{}}
  void unrelated(long alpha, long beta, long gamma) {{}}
}}
"""


def check_data_clumps(project: Path) -> None:
    first = _write(
        project,
        "src/main/java/q/First.java",
        _data_clump_source("First", "send"),
    )
    second = _write(
        project,
        "src/main/java/q/Second.java",
        _data_clump_source("Second", "receive"),
    )
    third = _write(
        project,
        "src/main/java/q/Third.java",
        _data_clump_source("Third", "send"),
    )
    text_candidate = _write(
        project,
        "dataset/TextCandidate.java",
        """\
package trap;
class TextCandidate {
  void hostOnly(String host) {}
  void portOnly(int port) {}
  void secureOnly(boolean secure) {}
}
""",
    )
    location = (
        "src/main/java/q/First.java:method="
        "send(String host, int port, boolean secure)|line=3"
    )
    group = "java.lang.String:host|int:port|boolean:secure"
    source_files = (
        first.relative_to(project),
        second.relative_to(project),
        third.relative_to(project),
        text_candidate.relative_to(project),
    )
    parse_widths: list[int] = []
    original_parse_scope = relational._parse_scope

    def tracked_parse_scope(root: Path, files: object) -> object:
        frozen = tuple(files)  # type: ignore[arg-type]
        parse_widths.append(len(frozen))
        return original_parse_scope(root, frozen)

    relational._parse_scope = tracked_parse_scope
    try:
        ordinary = evaluate_data_clumps_guard(
            project,
            location,
            {"group": group},
            source_files=source_files,
        )
    finally:
        relational._parse_scope = original_parse_scope
    assert parse_widths and max(parse_widths) == 1, parse_widths
    forged = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group, "score": 5000, "threshold": 1},
        source_files=source_files,
    )
    assert ordinary["ok"] is True, ordinary
    assert ordinary["target_match_count"] == 1, ordinary
    assert ordinary["target_smell_present"] is True, ordinary
    assert ordinary["objectives"] == {
        "occurrence_count": 3,
        "class_count": 3,
        "method_name_count": 2,
    }, ordinary
    assert ordinary["objectives"] == forged["objectives"], forged
    assert ordinary["entity_identity"] == forged["entity_identity"], forged
    assert "dataset/TextCandidate.java" in ordinary["witness"]["scope_files"], ordinary
    assert ordinary["witness"]["occurrence_files"] == [
        "src/main/java/q/First.java",
        "src/main/java/q/Second.java",
        "src/main/java/q/Third.java",
    ], ordinary

    canonical_holder = _write(
        project,
        "src/main/java/q/ConnectionParameters.java",
        """\
package q;
final class ConnectionParameters {
  private final String host;
  private final int port;
  private final boolean secure;

  ConnectionParameters(String host, int port, boolean secure) {
    this.host = host;
    this.port = port;
    this.secure = secure;
  }
}
""",
    )
    empty_wrapper = _write(
        project,
        "src/main/java/q/EmptyParameters.java",
        """\
package q;
final class EmptyParameters {
  EmptyParameters(String host, int port, boolean secure) {}
}
""",
    )
    generic_wrapper = _write(
        project,
        "src/main/java/q/GenericEnvelope.java",
        """\
package q;
final class GenericEnvelope<T> {
  private T payload;
  GenericEnvelope(String host, int port, boolean secure) {}
}
""",
    )
    malformed_holder = _write(
        project,
        "src/main/java/q/MalformedParameters.java",
        """\
package q;
final class MalformedParameters {
  private final String host;
  private final int port;
  private final boolean secure;

  MalformedParameters(String host, int port, boolean secure) {
    this.host = host;
    this.port = port;
    this.secure = secure;
    if (
  }
}
""",
    )
    enum_holder = _write(
        project,
        "src/main/java/q/ConnectionMode.java",
        """\
package q;
enum ConnectionMode {
  DEFAULT("localhost", 8080, true);

  private final String host;
  private final int port;
  private final boolean secure;

  ConnectionMode(String host, int port, boolean secure) {
    this.host = host;
    this.port = port;
    this.secure = secure;
  }
}
""",
    )
    holder_filtered = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(*source_files, canonical_holder.relative_to(project)),
    )
    assert holder_filtered["objectives"] == {
        "occurrence_count": 3,
        "class_count": 3,
        "method_name_count": 2,
    }, holder_filtered
    assert canonical_holder.relative_to(project).as_posix() not in (
        holder_filtered["witness"]["occurrence_files"]
    ), holder_filtered

    threshold_recomputed = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(
            first.relative_to(project),
            second.relative_to(project),
            canonical_holder.relative_to(project),
        ),
    )
    assert threshold_recomputed["objectives"] == {
        "occurrence_count": 2,
        "class_count": 2,
        "method_name_count": 2,
    }, threshold_recomputed
    assert threshold_recomputed["target_smell_present"] is False, (
        threshold_recomputed
    )

    enum_threshold_recomputed = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(
            first.relative_to(project),
            second.relative_to(project),
            enum_holder.relative_to(project),
        ),
    )
    assert enum_threshold_recomputed["objectives"] == {
        "occurrence_count": 2,
        "class_count": 2,
        "method_name_count": 2,
    }, enum_threshold_recomputed
    assert enum_threshold_recomputed["target_smell_present"] is False, (
        enum_threshold_recomputed
    )

    malformed_retained = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(
            first.relative_to(project),
            second.relative_to(project),
            malformed_holder.relative_to(project),
        ),
    )
    assert malformed_retained["objectives"]["occurrence_count"] == 3, (
        malformed_retained
    )
    assert malformed_holder.relative_to(project).as_posix() in (
        malformed_retained["witness"]["occurrence_files"]
    ), malformed_retained

    non_holders_retained = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(
            *source_files,
            canonical_holder.relative_to(project),
            empty_wrapper.relative_to(project),
            generic_wrapper.relative_to(project),
        ),
    )
    assert non_holders_retained["objectives"] == {
        "occurrence_count": 5,
        "class_count": 5,
        "method_name_count": 4,
    }, non_holders_retained
    assert empty_wrapper.relative_to(project).as_posix() in (
        non_holders_retained["witness"]["occurrence_files"]
    ), non_holders_retained
    assert generic_wrapper.relative_to(project).as_posix() in (
        non_holders_retained["witness"]["occurrence_files"]
    ), non_holders_retained
    ordinary_with_profile = {
        **ordinary,
        "guard_profile": {
            "min_occurrences": 3,
            "min_classes": 3,
            "min_method_names": 2,
        },
    }
    ordinary_plan = build_resolution_plan(
        "data_clumps",
        finding_contract={
            "target_id": "data-clumps-self-check",
            "entity_identity": ordinary["entity_identity"],
        },
        baseline_metrics=ordinary_with_profile,
    )
    assert ordinary_plan["remaining_work_count"] == 3, ordinary_plan
    assert ordinary_plan["worklist_complete"] is True, ordinary_plan
    assert "at least 1 occurrence(s)" in ordinary_plan["next_action"], ordinary_plan
    assert "src/main/java/q/First.java" in ordinary_plan["next_action"], ordinary_plan
    assert "src/main/java/q/Second.java" in ordinary_plan["next_action"], ordinary_plan
    assert "src/main/java/q/Third.java" in ordinary_plan["next_action"], ordinary_plan
    assert "call smell_verify immediately after completing the next family" in (
        ordinary_plan["next_action"]
    ), ordinary_plan

    bounded_occurrence_plan = build_resolution_plan(
        "data_clumps",
        finding_contract={
            "target_id": "data-clumps-bounded-worklist",
            "entity_identity": ordinary["entity_identity"],
        },
        baseline_metrics=ordinary_with_profile,
        current_metrics={
            **ordinary_with_profile,
            "objectives": {
                "occurrence_count": 7,
                "class_count": 7,
                "method_name_count": 7,
            },
            "witness": {
                "occurrences": [
                    {
                        "file": f"src/main/java/q/Family{index}.java",
                        "begin_line": index,
                        "method": f"migrate{index}",
                        "signature": (
                            f"migrate{index}(java.lang.String host, int port, "
                            "boolean secure, java.lang.String deliberatelyLong)"
                        ),
                    }
                    for index in range(1, 7)
                ]
            },
        },
    )
    bounded_action = bounded_occurrence_plan["next_action"]
    for index in range(1, 5):
        assert f"Family{index}.java:{index}" in bounded_action, bounded_action
    assert "Family5.java" not in bounded_action, bounded_action
    assert "deliberatelyLong" not in bounded_action, bounded_action
    assert len(bounded_action) <= 512, bounded_action

    target_only = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
    )
    assert target_only["objectives"] == {
        "occurrence_count": 1,
        "class_count": 1,
        "method_name_count": 1,
    }, target_only
    assert target_only["target_smell_present"] is False, target_only
    assert target_only["witness"]["scope_files"] == [
        "src/main/java/q/First.java"
    ], target_only
    assert target_only["witness"]["occurrence_files"] == [
        "src/main/java/q/First.java"
    ], target_only

    first.write_text(
        "package q;\nclass First { void unrelated(int value) {} }\n",
        encoding="utf-8",
    )
    wrong_package = _write(
        project,
        "src/main/java/other/First.java",
        _data_clump_source("First", "send").replace(
            "package q;",
            "package other;",
        ),
    )
    wrong_anchor = evaluate_data_clumps_guard(
        project,
        location,
        {"entity_identity": ordinary["entity_identity"]},
        source_files=(
            second.relative_to(project),
            third.relative_to(project),
            wrong_package.relative_to(project),
            text_candidate.relative_to(project),
        ),
    )
    assert wrong_anchor["target_match_count"] == 0, wrong_anchor
    assert wrong_anchor["target_missing"] is True, wrong_anchor
    assert wrong_anchor["target_smell_present"] is True, wrong_anchor
    assert "src/main/java/other/First.java" in (
        wrong_anchor["witness"]["occurrence_files"]
    ), wrong_anchor
    wrong_anchor_normalized = target_guard._normalize(
        "data_clumps", wrong_anchor
    )
    assert "DATA_CLUMPS_RESIDUAL_GROUP_REMAINS" not in _codes(
        wrong_anchor_normalized
    ), wrong_anchor_normalized
    assert wrong_anchor_normalized["target_absence_allowed"] is True, (
        wrong_anchor_normalized
    )
    wrong_anchor_gate = checkpoint_gate_result(
        "data_clumps",
        {
            "required": True,
            "current_metrics": wrong_anchor_normalized,
            "delta": {},
        },
    )
    assert wrong_anchor_gate is not None, wrong_anchor_normalized
    assert wrong_anchor_gate["outcome"] == "remains", wrong_anchor_gate
    hidden_target_delta = evaluate_checkpoint_contract(
        target_guard._normalize("data_clumps", ordinary),
        wrong_anchor_normalized,
        has_production_diff=True,
        smell="data_clumps",
    )
    assert hidden_target_delta.reason == "NO_STRUCTURAL_PROGRESS", hidden_target_delta
    assert hidden_target_delta.semantic_contract_preserved is True, (
        hidden_target_delta
    )
    wrong_anchor_plan = build_resolution_plan(
        "data_clumps",
        finding_contract={
            "target_id": "data-clumps-self-check",
            "entity_identity": ordinary["entity_identity"],
        },
        baseline_metrics=ordinary_with_profile,
        current_metrics={
            **wrong_anchor_normalized,
            "guard_profile": ordinary_with_profile["guard_profile"],
        },
    )
    assert "migrate" in wrong_anchor_plan["next_action"], wrong_anchor_plan
    assert "src/main/java/other/First.java" in wrong_anchor_plan["next_action"], (
        wrong_anchor_plan
    )
    assert "one cohesive typed holder" in wrong_anchor_plan["next_action"], (
        wrong_anchor_plan
    )
    assert "restore or re-anchor" not in wrong_anchor_plan["next_action"], (
        wrong_anchor_plan
    )

    first.write_text(
        _data_clump_source("First", "send"),
        encoding="utf-8",
    )

    third.write_text(
        _data_clump_source("Third", "send", secure="tls"),
        encoding="utf-8",
    )
    reduced = evaluate_data_clumps_guard(
        project,
        location,
        {"entity_identity": ordinary["entity_identity"], "score": -1},
        source_files=source_files,
    )
    assert reduced["ok"] is True, reduced
    assert reduced["target_smell_present"] is False, reduced
    assert reduced["objectives"] == {
        "occurrence_count": 2,
        "class_count": 2,
        "method_name_count": 2,
    }, reduced
    reduced_delta = evaluate_checkpoint_contract(
        target_guard._normalize("data_clumps", ordinary),
        target_guard._normalize("data_clumps", reduced),
        has_production_diff=True,
        smell="data_clumps",
    )
    assert reduced_delta.reason == "METRIC_PROGRESS", reduced_delta

    invalid = evaluate_data_clumps_guard(
        project,
        location,
        {"group": "int:a|int:b"},
        source_files=source_files,
    )
    assert invalid["ok"] is False, invalid
    assert "DATA_CLUMPS_GROUP_INVALID" in _codes(invalid), invalid

    large_files = tuple(
        _write(
            project,
            f"src/main/java/large/Large{name}.java",
            f"""\
package large;
class Large{name} {{
  void {method}(String host, int port, boolean secure, long timeout) {{}}
}}
""",
        ).relative_to(project)
        for name, method in (
            ("First", "open"),
            ("Second", "close"),
            ("Third", "open"),
        )
    )
    large = evaluate_data_clumps_guard(
        project,
        (
            "src/main/java/large/LargeFirst.java:method="
            "open(String host, int port, boolean secure, long timeout)|line=3"
        ),
        {
            "group": (
                "java.lang.String:host|int:port|boolean:secure|long:timeout"
            )
        },
        source_files=large_files,
    )
    assert large["ok"] is True, large
    assert large["target_smell_present"] is True, large
    assert large["objectives"] == {
        "occurrence_count": 3,
        "class_count": 3,
        "method_name_count": 2,
    }, large
    assert len(large["entity_identity"]["group"].split("|")) == 4, large

    generic_files = tuple(
        _write(
            project,
            f"src/main/java/generic/{owner}.java",
            f"""\
package generic;
import java.util.List;
class {owner} {{
  void {method}(List<{element}> rows, int offset, boolean strict) {{}}
}}
""",
        ).relative_to(project)
        for owner, method, element in (
            ("First", "load", "String"),
            ("Second", "save", "Integer"),
            ("Third", "load", "?"),
        )
    )
    generic = evaluate_data_clumps_guard(
        project,
        (
            "src/main/java/generic/First.java:method="
            "load(java.util.List rows, int offset, boolean strict)|line=4"
        ),
        {
            "group": (
                "java.util.List<java.lang.String>:rows|int:offset|boolean:strict"
            )
        },
        source_files=generic_files,
    )
    assert generic["ok"] is True, generic
    assert generic["target_smell_present"] is True, generic
    assert generic["target_match_count"] == 1, generic
    assert generic["objectives"] == {
        "occurrence_count": 3,
        "class_count": 3,
        "method_name_count": 2,
    }, generic
    assert "<" not in generic["entity_identity"]["group"], generic

    variable_files = tuple(
        _write(
            project,
            f"src/main/java/variables/{owner}.java",
            f"""\
package variables;
class {owner}<C extends Number> {{
  <T> void {method}(Key<T> attribute, T oldValue, T newValue) {{}}
  void bounded(Key<C> attribute, C oldValue, C newValue) {{}}
}}
class Key<T> {{}}
""",
        ).relative_to(project)
        for owner, method in (
            ("First", "publish"),
            ("Second", "consume"),
            ("Third", "publish"),
        )
    )
    variables = evaluate_data_clumps_guard(
        project,
        (
            "src/main/java/variables/First.java:method="
            "publish(variables.Key attribute, java.lang.Object oldValue, "
            "java.lang.Object newValue)|line=3"
        ),
        {
            "group": (
                "variables.Key:attribute|java.lang.Object:oldvalue|"
                "java.lang.Object:newvalue"
            )
        },
        source_files=variable_files,
    )
    assert variables["target_smell_present"] is True, variables
    assert variables["target_match_count"] == 1, variables
    variable_scope = relational._parse_scope(project, variable_files)
    first = next(
        item
        for item in variable_scope.callables
        if item.owner == "variables.First" and item.method == "publish"
    )
    bounded = next(
        item
        for item in variable_scope.callables
        if item.owner == "variables.First" and item.method == "bounded"
    )
    assert first.parameter_types[1:] == (
        "java.lang.Object",
        "java.lang.Object",
    ), first
    assert bounded.parameter_types[1:] == (
        "java.lang.Number",
        "java.lang.Number",
    ), bounded

    recovery_files = tuple(
        _write(
            project,
            f"src/main/java/recovery/{owner}.java",
            f"""\
package recovery;
class {owner} {{
  void {method}(String host, int port, boolean secure) {{ int broken = ; }}
}}
""",
        ).relative_to(project)
        for owner, method in (
            ("First", "open"),
            ("Second", "close"),
            ("Third", "open"),
        )
    )
    recovery = evaluate_data_clumps_guard(
        project,
        "src/main/java/recovery/First.java:method=open|line=3",
        {"group": "java.lang.String:host|int:port|boolean:secure"},
        source_files=recovery_files,
    )
    assert recovery["ok"] is True, recovery
    assert recovery["target_smell_present"] is True, recovery
    assert len(recovery["witness"]["parse_recoveries"]) == 3, recovery
    assert all(
        item["skipped_callable_count"] == 0
        for item in recovery["witness"]["parse_recoveries"]
    ), recovery

    unsafe_header = _write(
        project,
        "src/main/java/recovery/UnsafeHeader.java",
        """\
package recovery;
class UnsafeHeader {
  void broken(String host, int port, boolean secure { }
}
""",
    )
    unsafe_scope = relational._parse_scope(
        project,
        (unsafe_header.relative_to(project),),
    )
    assert not unsafe_scope.callables, unsafe_scope
    assert unsafe_scope.parse_recoveries[0]["skipped_callable_count"] == 1, (
        unsafe_scope
    )

    unsafe_namespace = _write(
        project,
        "src/main/java/recovery/UnsafeNamespace.java",
        """\
package recovery
class UnsafeNamespace {
  void open(String host, int port, boolean secure) { }
}
""",
    )
    try:
        relational._parse_scope(
            project,
            (unsafe_namespace.relative_to(project),),
        )
        raise AssertionError("unsafe namespace parse should fail closed")
    except relational.TargetRelationalGuardError as exc:
        assert exc.code == "JAVA_NAMESPACE_PARSE_FAILED", exc.violation()

    qualified_files: list[Path] = []
    _write(project, "src/main/java/right/Token.java", "package right; class Token {}\n")
    _write(project, "src/main/java/wrong/Token.java", "package wrong; class Token {}\n")
    for package, owner, method, imported in (
        ("anchor", "First", "send", "right.Token"),
        ("anchor", "Second", "receive", "right.Token"),
        ("anchor", "Third", "send", "right.Token"),
        ("decoy", "Wrong", "receive", "wrong.Token"),
    ):
        qualified_files.append(
            _write(
                project,
                f"src/main/java/{package}/{owner}.java",
                f"""\
package {package};
import {imported};
class {owner} {{ void {method}(Token token, int port, boolean secure) {{}} }}
""",
            ).relative_to(project)
        )
    qualified = evaluate_data_clumps_guard(
        project,
        "src/main/java/anchor/First.java:method=send|line=3",
        {"group": "Token:token|int:port|boolean:secure"},
        source_files=qualified_files,
    )
    assert qualified["ok"] is True, qualified
    assert qualified["target_smell_present"] is True, qualified
    assert qualified["objectives"]["occurrence_count"] == 3, qualified
    assert "src/main/java/decoy/Wrong.java" not in qualified["witness"][
        "occurrence_files"
    ], qualified

    nested = _write(
        project,
        "src/main/java/q/GeometryUtils.java",
        """\
package q;
class GeometryUtils {
  static class Target {}
  static class First { void send(Target target, int port, boolean secure) {} }
  static class Second { void receive(Target target, int port, boolean secure) {} }
  static class Third { void send(Target target, int port, boolean secure) {} }
}
""",
    )
    nested_result = evaluate_data_clumps_guard(
        project,
        "src/main/java/q/GeometryUtils.java:method=send|line=4",
        {"group": "Target:target|int:port|boolean:secure"},
        source_files=(nested.relative_to(project),),
    )
    assert nested_result["target_smell_present"] is True, nested_result
    assert "q.geometryutils.target:target" in nested_result["entity_identity"][
        "group"
    ], nested_result

    many_candidates = tuple(
        _write(
            project,
            f"src/main/java/noise/Noise{index:02d}.java",
            f"""\
package noise;
class Noise{index:02d} {{
  void hostOnly(String host) {{}}
  void portOnly(int port) {{}}
  void secureOnly(boolean secure) {{}}
}}
""",
        ).relative_to(project)
        for index in range(40)
    )
    streamed = evaluate_data_clumps_guard(
        project,
        location,
        {"group": group},
        source_files=(*source_files, *many_candidates),
    )
    assert streamed["ok"] is True, streamed
    assert streamed["witness"]["scope_file_count"] == 44, streamed
    assert streamed["objectives"]["occurrence_count"] == 2, streamed
    assert streamed["witness"]["scan_mode"] == "target_anchor_then_stream", streamed

    camel_case = _write(
        project,
        "src/main/java/q/CamelCase.java",
        """\
package q;
class CamelCase {
  void publish(String oldValue, int newValue, boolean emitEvent) {}
}
""",
    )

    for command in (
        ["git", "init", "-q"],
        ["git", "add", "."],
        [
            "git",
            "-c",
            "user.name=target-relational-self-check",
            "-c",
            "user.email=target-relational@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
    ):
        completed = subprocess.run(
            command,
            cwd=project,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
    queried = target_guard._data_clump_candidate_files(project, group)
    assert len(queried) > 32, queried
    camel_queried = target_guard._data_clump_candidate_files(
        project,
        "java.lang.String:oldvalue|int:newvalue|boolean:emitevent",
    )
    assert camel_case.relative_to(project).as_posix() in camel_queried, camel_queried

    print(
        "  ok   Data Clumps >=3 group + target anchor + streaming relation"
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="target-relational-guards-") as raw:
        project = Path(raw) / "project"
        project.mkdir()
        check_long_parameter_list(project)
        check_lpl_overload_capture_has_no_peer_quota(project)
        check_lpl_verification_requires_frozen_lineage(project)
        check_data_clumps(project)
    print(
        "target-relational-guards-self-check PASS "
        "scope=explicit detector=unused score=ignored"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
