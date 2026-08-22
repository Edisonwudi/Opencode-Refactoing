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

    target.write_text(_lpl_source("Request"), encoding="utf-8")
    resolved = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen, "score": 999999},
        analysis_files=("src/main/java/p/Service.java",),
    )
    assert resolved["ok"] is True, resolved
    assert resolved["target_match_count"] == 1, resolved
    assert resolved["target_missing"] is False, resolved
    assert resolved["target_smell_present"] is False, resolved
    assert resolved["objectives"] == {"parameter_count": 1}, resolved
    assert not resolved["guard_violations"], resolved
    assert "successor" not in resolved["witness"], resolved
    assert "successor_candidate_count" not in resolved["witness"], resolved
    normalized = target_guard._normalize("long_parameter_list", resolved)
    assert normalized["target_absence_allowed"] is False, normalized
    delta = evaluate_checkpoint_contract(
        target_guard._normalize("long_parameter_list", ordinary),
        normalized,
        has_production_diff=True,
        smell="long_parameter_list",
    )
    assert delta.reason == "METRIC_PROGRESS", delta
    assert delta.metric_available is True, delta
    assert delta.metric_progress is True, delta

    target.write_text(_lpl_source("Object"), encoding="utf-8")
    weak = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=("src/main/java/p/Service.java",),
    )
    assert weak["ok"] is True, weak
    assert weak["target_missing"] is False, weak
    assert weak["target_smell_present"] is False, weak
    assert weak["objectives"] == {"parameter_count": 1}, weak
    assert not _codes(weak), weak

    target.write_text(_lpl_source("Request"), encoding="utf-8")
    no_changed_scope = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
    )
    assert no_changed_scope["ok"] is True, no_changed_scope
    assert no_changed_scope["target_missing"] is False, no_changed_scope
    assert no_changed_scope["target_smell_present"] is False, no_changed_scope
    assert no_changed_scope["objectives"] == {"parameter_count": 1}, (
        no_changed_scope
    )
    assert not _codes(no_changed_scope), no_changed_scope

    target.write_text(
        "package p;\nclass Request {}\nclass Replacement {}\n",
        encoding="utf-8",
    )
    cross_package = _write(
        project,
        "src/main/java/other/Service.java",
        """\
package other;
class Request {}
class Service {
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
  void process(Request request) {}
}
""",
    )
    wrong_owner = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(
            target.relative_to(project),
            cross_package.relative_to(project),
        ),
    )
    assert wrong_owner["target_match_count"] == 0, wrong_owner
    assert wrong_owner["target_missing"] is True, wrong_owner
    assert wrong_owner["objectives"] == {"parameter_count": 0}, wrong_owner
    assert not _codes(wrong_owner), wrong_owner
    assert "successor" not in wrong_owner["witness"], wrong_owner

    target.write_text(
        """\
package p;
class Request {}
class Service {
  void renamed(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
        encoding="utf-8",
    )
    renamed = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert renamed["ok"] is True, renamed
    assert renamed["target_match_count"] == 1, renamed
    assert renamed["target_missing"] is False, renamed
    assert renamed["target_smell_present"] is True, renamed
    assert renamed["objectives"] == {"parameter_count": 6}, renamed
    assert not _codes(renamed), renamed
    renamed_normalized = target_guard._normalize(
        "long_parameter_list",
        renamed,
    )
    renamed_gate = checkpoint_gate_result(
        "long_parameter_list",
        {
            "required": True,
            "current_metrics": renamed_normalized,
            "delta": {},
        },
    )
    assert renamed_gate is not None, renamed_normalized
    assert renamed_gate["outcome"] == "remains", renamed_gate

    target.write_text(
        """\
package p;
import other.Request;
class Service {
  void renamed(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
        encoding="utf-8",
    )
    renamed_and_retyped = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert renamed_and_retyped["ok"] is True, renamed_and_retyped
    assert renamed_and_retyped["target_match_count"] == 1, (
        renamed_and_retyped
    )
    assert renamed_and_retyped["target_smell_present"] is True, (
        renamed_and_retyped
    )
    assert renamed_and_retyped["objectives"] == {"parameter_count": 6}, (
        renamed_and_retyped
    )

    target.write_text(
        """\
package p;
import other.Request;
class Service {
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
        encoding="utf-8",
    )
    different_parameter_type = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert different_parameter_type["ok"] is True, different_parameter_type
    assert different_parameter_type["target_match_count"] == 1, (
        different_parameter_type
    )
    assert different_parameter_type["target_missing"] is False, (
        different_parameter_type
    )
    assert different_parameter_type["target_smell_present"] is True, (
        different_parameter_type
    )
    assert different_parameter_type["objectives"] == {"parameter_count": 6}, (
        different_parameter_type
    )
    assert not _codes(different_parameter_type), different_parameter_type

    target.write_text(
        """\
package p;
import other.Request;
class Service {






  void process(Object request) {}
  void process(int first, long second, String third, boolean fourth,
               double fifth, Request sixth) {}
}
""",
        encoding="utf-8",
    )
    mixed_correlations = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    # The one-parameter declaration consumes the frozen c000 sibling quota;
    # the remaining long declaration is the target-correlated successor.
    assert mixed_correlations["ok"] is True, mixed_correlations
    assert mixed_correlations["target_smell_present"] is True, mixed_correlations
    assert mixed_correlations["objectives"] == {"parameter_count": 6}, (
        mixed_correlations
    )
    assert not _codes(mixed_correlations), mixed_correlations

    target.write_text(
        """\
package p;
class Request {}
class Service {
  void renamed(Request request) {}
}
""",
        encoding="utf-8",
    )
    renamed_and_shortened = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert renamed_and_shortened["ok"] is True, renamed_and_shortened
    assert renamed_and_shortened["target_match_count"] == 0, (
        renamed_and_shortened
    )
    assert renamed_and_shortened["target_missing"] is True, (
        renamed_and_shortened
    )
    assert renamed_and_shortened["target_smell_present"] is False, (
        renamed_and_shortened
    )
    assert renamed_and_shortened["objectives"] == {"parameter_count": 0}, (
        renamed_and_shortened
    )

    print("  ok   LPL frozen finding disappearance without successor design gate")


def check_lpl_baseline_sibling_overloads(project: Path) -> None:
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
    assert captured["target_smell_present"] is True, captured
    frozen = captured["entity_identity"]
    siblings = frozen["baseline_sibling_overload_identities"]
    assert len(siblings) == 1, frozen
    assert siblings[0]["method"] == "process", siblings
    assert siblings[0]["parameter_count"] == 6, siblings

    # The exact frozen target is shortened while the c000 long overload stays.
    # That sibling is not a successor of the target finding.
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
    resolved = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert resolved["ok"] is True, resolved
    assert resolved["target_smell_present"] is False, resolved
    assert resolved["objectives"] == {"parameter_count": 1}, resolved
    assert not _codes(resolved), resolved

    # A touched baseline overload may change one type. The remaining frozen
    # sibling quota keeps it from becoming the repaired target's successor.
    target.write_text(
        """\
package p;
class TargetRequest {}
class PeerRequest {}
class SiblingService {
  void process(TargetRequest request) {}
  void process(byte first, short second, char third, float fourth,
               Number fifth, PeerRequest sixth) {}
}
""",
        encoding="utf-8",
    )
    touched_peer = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert touched_peer["ok"] is True, touched_peer
    assert touched_peer["target_smell_present"] is False, touched_peer
    assert touched_peer["objectives"] == {"parameter_count": 1}, touched_peer

    # A genuinely new long signature at the frozen target span must still be
    # followed, without requiring a particular parameter-object design.
    target.write_text(
        """\
package p;
class TargetRequest {}
class PeerRequest {}
class SiblingService {
  void process(Object first, long second, String third, boolean fourth,
               double fifth, TargetRequest sixth) {}
  void process(byte first, short second, char third, float fourth,
               Object fifth, PeerRequest sixth) {}
}
""",
        encoding="utf-8",
    )
    true_successor = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert true_successor["ok"] is True, true_successor
    assert true_successor["target_smell_present"] is True, true_successor
    assert true_successor["objectives"] == {"parameter_count": 6}, (
        true_successor
    )

    # If the baseline sibling disappears and one radically changed long
    # same-owner/name declaration remains away from both frozen spans, the
    # Guard cannot know whether it is the target or the old sibling. This is
    # unresolved lineage, never a PASS obtained by consuming peer quota.
    target.write_text(
        """\
package p;
class A {} class B {} class C {} class D {} class E {} class F {}
class SiblingService {







  void process(A a, B b, C c, D d, E e, F f) {}
}
""",
        encoding="utf-8",
    )
    unknown_lineage = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert unknown_lineage["ok"] is False, unknown_lineage
    assert unknown_lineage["target_smell_present"] is False, unknown_lineage
    assert "TARGET_LINEAGE_AMBIGUOUS" in _codes(unknown_lineage), (
        unknown_lineage
    )

    # Two unknown long candidates exceed the one frozen sibling's quota, so
    # at least one must be target/new lineage and the smell still remains.
    target.write_text(
        """\
package p;
class A {} class B {} class C {} class D {} class E {} class F {}
class G {} class H {} class I {} class J {} class K {} class L {}
class SiblingService {







  void process(A a, B b, C c, D d, E e, F f) {}
  void process(G g, H h, I i, J j, K k, L l) {}
}
""",
        encoding="utf-8",
    )
    over_quota = evaluate_long_parameter_list_guard(
        project,
        location,
        {"entity_identity": frozen},
        analysis_files=(target.relative_to(project),),
    )
    assert over_quota["ok"] is True, over_quota
    assert over_quota["target_smell_present"] is True, over_quota
    assert over_quota["objectives"] == {"parameter_count": 6}, over_quota

    print("  ok   LPL baseline sibling overloads are not target successors")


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
    assert "DATA_CLUMPS_RESIDUAL_GROUP_REMAINS" in _codes(
        wrong_anchor_normalized
    ), wrong_anchor_normalized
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
    assert hidden_target_delta.reason == "TARGET_NOT_LOCATED", hidden_target_delta
    assert hidden_target_delta.semantic_contract_preserved is False, (
        hidden_target_delta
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
        check_lpl_baseline_sibling_overloads(project)
        check_data_clumps(project)
    print(
        "target-relational-guards-self-check PASS "
        "scope=explicit detector=unused score=ignored"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
