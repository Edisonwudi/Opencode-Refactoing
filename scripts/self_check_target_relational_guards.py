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
from smell_core.lineage import DeclarationIdentity, MappedDeclaration  # noqa: E402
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



def check_lpl_overload_capture_freezes_peer_signatures(project: Path) -> None:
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
    assert frozen["baseline_same_name_sibling_parameter_types"] == [[
        "byte",
        "short",
        "char",
        "float",
        "java.lang.Object",
        "p.PeerRequest",
    ]], frozen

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

    print("  ok   LPL overload capture freezes exact peer signatures")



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


def _commit_lpl_fixture(project: Path) -> None:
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
            "baseline",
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


def _check_java_lpl_historical_successor(
    *,
    case_name: str,
    relative: str,
    owner: str,
    method: str,
    target_marker: str,
    baseline_source: str,
    current_source: str,
    baseline_parameter_count: int,
    expected_parameter_count: int,
) -> None:
    with tempfile.TemporaryDirectory(prefix=f"java-lpl-{case_name}-") as raw:
        project = Path(raw) / "project"
        project.mkdir()
        target = _write(project, relative, baseline_source)
        target_line = next(
            index
            for index, line in enumerate(baseline_source.splitlines(), start=1)
            if target_marker in line
        )
        location = f"{relative}:method={method}|line={target_line}"
        captured = evaluate_long_parameter_list_guard(
            project,
            location,
            {"target_class": owner},
        )
        assert captured["ok"] is True, captured
        assert captured["objectives"] == {
            "parameter_count": baseline_parameter_count
        }, captured
        frozen = captured["entity_identity"]
        _commit_lpl_fixture(project)

        target.write_text(current_source, encoding="utf-8")
        verified = evaluate_long_parameter_list_guard(
            project,
            location,
            {"entity_identity": frozen},
            analysis_files=(relative,),
            lineage_candidate_files=(relative,),
            baseline_commit="HEAD",
        )
        assert verified["ok"] is True, verified
        assert verified["target_match_count"] == 1, verified
        assert verified["objectives"] == {
            "parameter_count": expected_parameter_count
        }, verified
        assert verified["target_smell_present"] is (
            expected_parameter_count >= 6
        ), verified
        target_witness = verified["witness"]["target"]
        assert target_witness["class"] == owner, verified
        assert target_witness["method"] == method, verified
        assert target_witness["parameter_count"] == expected_parameter_count, (
            verified
        )
        lineage = verified["witness"]["declaration_lineage"]
        assert lineage["status"] == "mapped", verified
        assert lineage["declaration"]["method"] == method, verified
        assert len(lineage["declaration"]["parameter_types"]) == (
            expected_parameter_count
        ), verified


def check_java_lpl_historical_successors() -> None:
    # Constructor targets stay inside the constructor family when their
    # parameter boundary migrates to an options object.
    _check_java_lpl_historical_successor(
        case_name="constructor-options",
        relative="src/main/java/fixture/Widget.java",
        owner="fixture.Widget",
        method="Widget",
        target_marker="Widget(int left, int top, int width, int height,",
        baseline_parameter_count=6,
        expected_parameter_count=1,
        baseline_source="""\
package fixture;
class Widget {
  Widget(int left, int top, int width, int height,
      boolean visible, String label) {}
}
""",
        current_source="""\
package fixture;
class Widget {
  record Options(int left, int top, int width, int height,
      boolean visible, String label) {}

  Widget(Options options) {}
}
""",
    )

    # Mindustry #35: the six-parameter target is migrated into a PlacementPos
    # overload family.  The semantic successor is the middle, four-parameter
    # overload, not the three-parameter convenience overload or five-parameter
    # implementation overload.
    _check_java_lpl_historical_successor(
        case_name="35-valid-place",
        relative="src/main/java/fixture/Build.java",
        owner="fixture.Build",
        method="validPlace",
        target_marker="boolean validPlace(Block type, Team team, int x, int y, int rotation,",
        baseline_parameter_count=6,
        expected_parameter_count=4,
        baseline_source="""\
package fixture;
class Block {}
class Team {}
class Build {
  static boolean validPlace(Block type, Team team, int x, int y, int rotation) {
    return validPlace(type, team, x, y, rotation, true);
  }
  static boolean validPlace(Block type, Team team, int x, int y, int rotation,
                            boolean checkVisible) {
    return validPlace(type, team, x, y, rotation, checkVisible, true);
  }
  static boolean validPlace(Block type, Team team, int x, int y, int rotation,
                            boolean checkVisible, boolean checkCoreRadius) {
    return checkVisible && checkCoreRadius && x + y + rotation >= 0;
  }
}
""",
        current_source="""\
package fixture;
class Block {}
class Team {}
class Build {
  record PlacementPos(int x, int y, int rotation) {}

  static boolean validPlace(Block type, Team team, PlacementPos pos) {
    return validPlace(type, team, pos, true);
  }
  static boolean validPlace(Block type, Team team, PlacementPos pos,
                            boolean checkVisible) {
    return validPlace(type, team, pos, checkVisible, true);
  }
  static boolean validPlace(Block type, Team team, PlacementPos pos,
                            boolean checkVisible, boolean checkCoreRadius) {
    return checkVisible && checkCoreRadius
        && pos.x() + pos.y() + pos.rotation() >= 0;
  }
}
""",
    )

    # Mindustry #42: GumTree descendants include the new ParticleOptions
    # constructor, but the tracked declaration remains drawParticles with
    # seven parameters.  Seven is still an LPL finding under the >=6 profile.
    _check_java_lpl_historical_successor(
        case_name="42-draw-particles",
        relative="src/main/java/fixture/Weather.java",
        owner="fixture.Weather",
        method="drawParticles",
        target_marker="static void drawParticles(TextureRegion region, Color color,",
        baseline_parameter_count=16,
        expected_parameter_count=7,
        baseline_source="""\
package fixture;
class TextureRegion {}
class Color {}
class Weather {
  static void drawParticles(TextureRegion region, Color color,
      float sizeMin, float sizeMax, float density, float intensity, float opacity,
      float windx, float windy, float minAlpha, float maxAlpha,
      float sinSclMin, float sinSclMax, float sinMagMin, float sinMagMax,
      boolean randomParticleRotation) {
    sink(region, color, sizeMin, sizeMax, density, intensity, opacity,
        windx, windy, minAlpha, maxAlpha, sinSclMin, sinSclMax,
        sinMagMin, sinMagMax, randomParticleRotation);
  }
  static void sink(Object... values) {}
}
""",
        current_source="""\
package fixture;
class TextureRegion {}
class Color {}
class Weather {
  static class ParticleOptions {
    TextureRegion region;
    Color color;
    float sizeMin, sizeMax, density, intensity, opacity, minAlpha, maxAlpha;
    boolean randomParticleRotation;

    ParticleOptions(TextureRegion region, Color color, float sizeMin, float sizeMax,
        float density, float intensity, float opacity,
        float minAlpha, float maxAlpha, boolean randomParticleRotation) {
      this.region = region;
      this.color = color;
      this.sizeMin = sizeMin;
      this.sizeMax = sizeMax;
      this.density = density;
      this.intensity = intensity;
      this.opacity = opacity;
      this.minAlpha = minAlpha;
      this.maxAlpha = maxAlpha;
      this.randomParticleRotation = randomParticleRotation;
    }
  }

  static void drawParticles(ParticleOptions opts, float windx, float windy,
      float sinSclMin, float sinSclMax, float sinMagMin, float sinMagMax) {
    sink(opts.region, opts.color, opts.sizeMin, opts.sizeMax, opts.density,
        opts.intensity, opts.opacity, windx, windy, opts.minAlpha, opts.maxAlpha,
        sinSclMin, sinSclMax, sinMagMin, sinMagMax,
        opts.randomParticleRotation);
  }
  static void sink(Object... values) {}
}
""",
    )

    # Mindustry #95: a baseline create sibling survives while the tracked
    # ten-parameter overload is split into a BulletParams core and a new
    # eight-parameter compatibility overload.  Baseline-existing siblings are
    # not successors; the new eight-parameter overload is the LPL residue.
    _check_java_lpl_historical_successor(
        case_name="95-bullet-create",
        relative="src/main/java/fixture/BulletType.java",
        owner="fixture.BulletType",
        method="create",
        target_marker="Bullet create(Entityc owner, Team team, float x, float y, float angle,",
        baseline_parameter_count=10,
        expected_parameter_count=8,
        baseline_source="""\
package fixture;
class Bullet {}
class Entityc {}
class Teamc extends Entityc { Team team() { return new Team(); } }
class Team {}
class Mover {}
class BulletType {
  Bullet create(Teamc owner, float x, float y, float angle) {
    return create(owner, owner.team(), x, y, angle, -1f, 1f, 1f, null, null);
  }

  Bullet create(Entityc owner, Team team, float x, float y, float angle,
      float damage, float velocityScl, float lifetimeScl, Object data, Mover mover) {
    return create(owner, team, x, y, angle, damage, velocityScl, lifetimeScl,
        data, mover, -1f, -1f);
  }

  Bullet create(Entityc owner, Team team, float x, float y, float angle,
      float damage, float velocityScl, float lifetimeScl, Object data, Mover mover,
      float aimX, float aimY) {
    return new Bullet();
  }
}
""",
        current_source="""\
package fixture;
class Bullet {}
class Entityc {}
class Teamc extends Entityc { Team team() { return new Team(); } }
class Team {}
class Mover {}
class BulletType {
  record BulletParams(Entityc owner, Team team, float x, float y, float angle,
      float damage, float velocityScl, float lifetimeScl, Object data, Mover mover) {}

  Bullet create(Teamc owner, float x, float y, float angle) {
    return create(new BulletParams(owner, owner.team(), x, y, angle,
        -1f, 1f, 1f, null, null));
  }

  Bullet create(Entityc owner, Team team, float x, float y, float angle,
      float velocityScl, float lifetimeScl, Object data) {
    return create(new BulletParams(owner, team, x, y, angle,
        -1f, velocityScl, lifetimeScl, data, null));
  }

  Bullet create(BulletParams params) {
    return new Bullet();
  }
}
""",
    )

    print("  ok   Java LPL historical successor selection (#35/#42/#95)")


def check_lpl_selector_rejects_unmapped_same_patch_overload() -> None:
    frozen = DeclarationIdentity(
        language="java",
        path="src/main/java/fixture/Processor.java",
        name="process",
        owner="fixture.Processor",
        parameter_fingerprints=("int",) * 6,
        begin_line=3,
        end_line=5,
    )

    def callable_at(
        parameter_types: tuple[str, ...],
        parameter_names: tuple[str, ...],
        begin_line: int,
    ):
        return relational._JavaCallable(
            file=frozen.path,
            owner=frozen.owner,
            method=frozen.name,
            signature="process()",
            parameter_types=parameter_types,
            parameter_names=parameter_names,
            owner_fields=(),
            body_text="",
            is_constructor=False,
            begin_line=begin_line,
            end_line=begin_line + 1,
        )

    mapped = callable_at(("fixture.Request",), ("request",), 10)
    unrelated = callable_at((), (), 20)
    callables = (mapped, unrelated)
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=item.file,
            name=item.method,
            owner=item.owner,
            parameter_fingerprints=item.parameter_types,
            begin_line=item.begin_line,
            end_line=item.end_line,
        )
        for item in callables
    )
    mapping = MappedDeclaration(
        path=mapped.file,
        name=mapped.method,
        owner=mapped.owner,
        parameter_fingerprints=mapped.parameter_types,
        begin_line=mapped.begin_line,
        end_line=mapped.end_line,
    )
    selector = relational._lpl_successor_selector(
        frozen,
        callables,
        {
            "parameter_names": [f"value{index}" for index in range(6)],
            "baseline_same_name_sibling_parameter_types": [],
            "is_constructor": False,
        },
    )
    assert selector(frozen, mapping, current) == (current[0],)
    print("  ok   LPL selector ignores unmapped same-patch overloads")


def check_lpl_selector_follows_one_baseline_peer_bridge() -> None:
    """A baseline overload may lead to, but may not become, the successor."""

    frozen = DeclarationIdentity(
        language="java",
        path="src/main/java/fixture/Drawf.java",
        name="construct",
        owner="fixture.Drawf",
        parameter_fingerprints=(
            "float",
            "float",
            "fixture.TextureRegion",
            "float",
            "float",
            "float",
            "float",
        ),
        begin_line=10,
        end_line=12,
    )
    bridge_types = (
        "float",
        "float",
        "fixture.TextureRegion",
        "fixture.Color",
        "float",
        "float",
        "float",
        "float",
    )
    bridge = relational._JavaCallable(
        file=frozen.path,
        owner=frozen.owner,
        method=frozen.name,
        signature="construct(float, float, TextureRegion, Color, float, float, float, float)",
        parameter_types=bridge_types,
        parameter_names=(
            "x",
            "y",
            "region",
            "color",
            "rotation",
            "progress",
            "alpha",
            "time",
        ),
        owner_fields=(),
        body_text="{ construct(new ConstructDrawParams(x, y, region, color, rotation, progress, alpha, time)); }",
        is_constructor=False,
        begin_line=20,
        end_line=22,
    )
    endpoint = relational._JavaCallable(
        file=frozen.path,
        owner=frozen.owner,
        method=frozen.name,
        signature="construct(ConstructDrawParams)",
        parameter_types=("fixture.Drawf.ConstructDrawParams",),
        parameter_names=("params",),
        owner_fields=(),
        body_text="{ sink(params); }",
        is_constructor=False,
        begin_line=24,
        end_line=26,
    )
    callables = (bridge, endpoint)
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=item.file,
            name=item.method,
            owner=item.owner,
            parameter_fingerprints=item.parameter_types,
            begin_line=item.begin_line,
            end_line=item.end_line,
        )
        for item in callables
    )
    mapping = MappedDeclaration(
        path=bridge.file,
        name=bridge.method,
        owner=bridge.owner,
        parameter_fingerprints=bridge.parameter_types,
        begin_line=bridge.begin_line,
        end_line=bridge.end_line,
    )
    selector = relational._lpl_successor_selector(
        frozen,
        callables,
        {
            "parameter_names": [
                "x",
                "y",
                "region",
                "rotation",
                "progress",
                "alpha",
                "time",
            ],
            "baseline_same_name_sibling_parameter_types": [
                list(bridge_types)
            ],
            "is_constructor": False,
        },
    )
    assert selector(frozen, mapping, current) == (current[1],)
    print("  ok   LPL selector follows one baseline-peer delegation bridge")


def check_lpl_selector_accepts_direct_pull_up_mapping() -> None:
    """A direct GumTree successor may move to a parent file and owner."""

    frozen = DeclarationIdentity(
        language="java",
        path="src/main/java/fixture/Statements.java",
        name="addOp",
        owner="fixture.Statements.JumpStatement",
        parameter_fingerprints=(
            "fixture.Statement",
            "fixture.Table",
            "fixture.ConditionOp",
            "fixture.Cons",
            "java.lang.String",
            "fixture.Cons",
            "java.lang.String",
            "fixture.Cons",
        ),
        begin_line=30,
        end_line=34,
    )
    moved = relational._JavaCallable(
        file="src/main/java/fixture/Statement.java",
        owner="fixture.Statement",
        method="addOp",
        signature="addOp(Table, ConditionOp, Cons, FieldPair, FieldPair)",
        parameter_types=(
            "fixture.Table",
            "fixture.ConditionOp",
            "fixture.Cons",
            "fixture.Statement.FieldPair",
            "fixture.Statement.FieldPair",
        ),
        parameter_names=("table", "op", "getter", "left", "right"),
        owner_fields=(),
        body_text="{ sink(table, op, getter, left, right); }",
        is_constructor=False,
        begin_line=12,
        end_line=14,
    )
    current = (
        DeclarationIdentity(
            language="java",
            path=moved.file,
            name=moved.method,
            owner=moved.owner,
            parameter_fingerprints=moved.parameter_types,
            begin_line=moved.begin_line,
            end_line=moved.end_line,
        ),
    )
    mapping = MappedDeclaration(
        path=moved.file,
        name=moved.method,
        owner=moved.owner,
        parameter_fingerprints=moved.parameter_types,
        begin_line=moved.begin_line,
        end_line=moved.end_line,
    )
    selector = relational._lpl_successor_selector(
        frozen,
        (moved,),
        {
            "parameter_names": [
                "statement",
                "table",
                "op",
                "getter",
                "left",
                "setLeft",
                "right",
                "setRight",
            ],
            "baseline_same_name_sibling_parameter_types": [],
            "is_constructor": False,
        },
    )
    assert selector(frozen, mapping, current) == current
    print("  ok   LPL selector accepts one direct pull-up mapping")


def check_lpl_selector_uses_frozen_constructor_descendant() -> None:
    frozen = DeclarationIdentity(
        language="java",
        path="src/main/java/fixture/EntityProcess.java",
        name="GroupDefinition",
        owner="fixture.EntityProcess.GroupDefinition",
        parameter_fingerprints=(
            "java.lang.String",
            "fixture.ClassName",
            "fixture.Seq",
            "boolean",
            "boolean",
            "boolean",
        ),
        begin_line=30,
        end_line=36,
    )
    holder = relational._JavaCallable(
        file=frozen.path,
        owner="fixture.EntityProcess.GroupDefinition.GroupFlags",
        method="GroupFlags",
        signature="GroupFlags(boolean, boolean, boolean)",
        parameter_types=("boolean", "boolean", "boolean"),
        parameter_names=("spatial", "mapping", "collides"),
        owner_fields=(),
        body_text="{ sink(spatial, mapping, collides); }",
        is_constructor=True,
        begin_line=34,
        end_line=36,
    )
    endpoint = relational._JavaCallable(
        file=frozen.path,
        owner=frozen.owner,
        method=frozen.name,
        signature="GroupDefinition(String, ClassName, Seq, GroupFlags)",
        parameter_types=(
            "java.lang.String",
            "fixture.ClassName",
            "fixture.Seq",
            "fixture.EntityProcess.GroupDefinition.GroupFlags",
        ),
        parameter_names=("name", "bestType", "components", "flags"),
        owner_fields=(),
        body_text="{ sink(name, bestType, components, flags); }",
        is_constructor=True,
        begin_line=39,
        end_line=42,
    )
    callables = (holder, endpoint)
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=item.file,
            name=item.method,
            owner=item.owner,
            parameter_fingerprints=item.parameter_types,
            begin_line=item.begin_line,
            end_line=item.end_line,
        )
        for item in callables
    )
    mapping = MappedDeclaration(
        path=holder.file,
        name=holder.method,
        owner=holder.owner,
        parameter_fingerprints=holder.parameter_types,
        begin_line=holder.begin_line,
        end_line=holder.end_line,
        descendant_declarations=(
            f"{endpoint.file}:{endpoint.begin_line}:{endpoint.end_line}",
        ),
    )
    selector = relational._lpl_successor_selector(
        frozen,
        callables,
        {
            "parameter_names": [
                "name",
                "bestType",
                "components",
                "spatial",
                "mapping",
                "collides",
            ],
            "baseline_same_name_sibling_parameter_types": [],
            "is_constructor": True,
        },
    )
    assert selector(frozen, mapping, current) == (current[1],)
    print("  ok   LPL selector keeps the frozen constructor family")


def check_lpl_selector_keeps_ambiguous_bridge_unresolved() -> None:
    frozen = DeclarationIdentity(
        language="java",
        path="src/main/java/fixture/Service.java",
        name="process",
        owner="fixture.Service",
        parameter_fingerprints=("int",) * 6,
        begin_line=3,
        end_line=5,
    )
    bridge_types = ("int",) * 7
    bridge = relational._JavaCallable(
        file=frozen.path,
        owner=frozen.owner,
        method=frozen.name,
        signature="process(int, int, int, int, int, int, int)",
        parameter_types=bridge_types,
        parameter_names=("a", "b", "c", "d", "e", "f", "g"),
        owner_fields=(),
        body_text="{ process(new RequestA(a, b, c, d, e, f, g)); }",
        is_constructor=False,
        begin_line=10,
        end_line=12,
    )
    endpoints = tuple(
        relational._JavaCallable(
            file=frozen.path,
            owner=frozen.owner,
            method=frozen.name,
            signature=f"process({kind})",
            parameter_types=(f"fixture.{kind}",),
            parameter_names=("request",),
            owner_fields=(),
            body_text="{ sink(request); }",
            is_constructor=False,
            begin_line=line,
            end_line=line + 1,
        )
        for kind, line in (("RequestA", 14), ("RequestB", 17))
    )
    callables = (bridge, *endpoints)
    current = tuple(
        DeclarationIdentity(
            language="java",
            path=item.file,
            name=item.method,
            owner=item.owner,
            parameter_fingerprints=item.parameter_types,
            begin_line=item.begin_line,
            end_line=item.end_line,
        )
        for item in callables
    )
    mapping = MappedDeclaration(
        path=bridge.file,
        name=bridge.method,
        owner=bridge.owner,
        parameter_fingerprints=bridge.parameter_types,
        begin_line=bridge.begin_line,
        end_line=bridge.end_line,
    )
    selector = relational._lpl_successor_selector(
        frozen,
        callables,
        {
            "parameter_names": ["a", "b", "c", "d", "e", "f"],
            "baseline_same_name_sibling_parameter_types": [
                list(bridge_types)
            ],
            "is_constructor": False,
        },
    )
    assert selector(frozen, mapping, current) == current[1:]
    print("  ok   LPL selector preserves ambiguous bridge endpoints")


def check_java_lpl_pull_up_ignores_same_file_decoy() -> None:
    """Formal LPL verification must inspect a moved file after a weak local map."""

    relative = "src/main/java/fixture/LStatements.java"
    moved_relative = "src/main/java/fixture/LStatement.java"
    baseline_source = """\
package fixture;
class Table {}
class ConditionOp {}
class Cons {}
class LStatement { static void sink(Object... values) {} }
class LStatements {
  static class JumpStatement extends LStatement {
    static void addOp(LStatement statement, Table table, ConditionOp op,
        Cons getter, String left, Cons setLeft, String right, Cons setRight) {
      sink(table, op, getter, left, right);
    }
  }
}
"""
    current_source = """\
package fixture;
class Table {}
class ConditionOp {}
class Cons {}
class LStatements {
  static class JumpStatement extends LStatement {
    static void unrelated(Table table, ConditionOp op, Cons getter,
        String left, String right) {
      LStatement.sink(table, op, getter, left, right);
    }
  }
}
"""
    moved_source = """\
package fixture;
class LStatement {
  record FieldPair(String value, Cons setter) {}
  static void addOp(Table table, ConditionOp op, Cons getter,
      FieldPair left, FieldPair right) {
    sink(table, op, getter, left, right);
  }
  static void sink(Object... values) {}
}
"""
    with tempfile.TemporaryDirectory(prefix="java-lpl-pull-up-") as raw:
        project = Path(raw) / "project"
        project.mkdir()
        target = _write(project, relative, baseline_source)
        target_line = next(
            index
            for index, line in enumerate(baseline_source.splitlines(), start=1)
            if "static void addOp" in line
        )
        location = f"{relative}:method=addOp|line={target_line}"
        captured = evaluate_long_parameter_list_guard(
            project,
            location,
            {"target_class": "fixture.LStatements.JumpStatement"},
        )
        assert captured["ok"] is True, captured
        _commit_lpl_fixture(project)
        target.write_text(current_source, encoding="utf-8")
        _write(project, moved_relative, moved_source)

        verified = evaluate_long_parameter_list_guard(
            project,
            location,
            {"entity_identity": captured["entity_identity"]},
            analysis_files=(relative,),
            lineage_candidate_files=(relative, moved_relative),
            baseline_commit="HEAD",
        )
        assert verified["ok"] is True, verified
        assert verified["objectives"] == {"parameter_count": 5}, verified
        target_witness = verified["witness"]["target"]
        assert target_witness["file"] == moved_relative, verified
        assert target_witness["class"] == "fixture.LStatement", verified
    print("  ok   Java LPL formal pull-up ignores a same-file decoy mapping")


def check_java_lpl_prefers_same_file_successor_over_cross_file_decoy() -> None:
    """A valid local successor remains authoritative over a new peer elsewhere."""

    relative = "src/main/java/fixture/Sub.java"
    decoy_relative = "src/main/java/fixture/Other.java"
    baseline_source = """\
package fixture;
class Sub {
  static void create(int a, int b, int c, int d, int e, int f) {
    sink(a, b, c, d, e, f);
  }
  static void sink(Object... values) {}
}
"""
    current_source = """\
package fixture;
class Sub {
  record Request(int a, int b, int c, int d) {}
  static void create(Request request, int e) {
    sink(request, e);
  }
  static void sink(Object... values) {}
}
"""
    decoy_source = """\
package fixture;
class Other {
  record Request(int a, int b, int c, int d) {}
  static void create(Request request, int e) {
    sink(request, e);
  }
  static void sink(Object... values) {}
}
"""
    with tempfile.TemporaryDirectory(prefix="java-lpl-local-first-") as raw:
        project = Path(raw) / "project"
        project.mkdir()
        target = _write(project, relative, baseline_source)
        captured = evaluate_long_parameter_list_guard(
            project,
            f"{relative}:method=create|line=3",
            {"target_class": "fixture.Sub"},
        )
        assert captured["ok"] is True, captured
        _commit_lpl_fixture(project)
        target.write_text(current_source, encoding="utf-8")
        _write(project, decoy_relative, decoy_source)

        verified = evaluate_long_parameter_list_guard(
            project,
            f"{relative}:method=create|line=3",
            {"entity_identity": captured["entity_identity"]},
            analysis_files=(relative,),
            lineage_candidate_files=(relative, decoy_relative),
            baseline_commit="HEAD",
        )
        assert verified["ok"] is True, verified
        target_witness = verified["witness"]["target"]
        assert target_witness["file"] == relative, verified
        assert target_witness["class"] == "fixture.Sub", verified
        assert verified["objectives"] == {"parameter_count": 2}, verified
    print("  ok   Java LPL prefers one same-file successor over cross-file decoys")


def check_java_lpl_parse_invalid_is_precise() -> None:
    relative = "src/main/java/fixture/Damage.java"
    baseline_source = """\
package fixture;
class Damage {
  static void collideLine(int a, int b, int c, int d, int e, int f) {}
}
"""
    current_source = """\
package fixture;
class Damage {
  record Line(int a, int b, int c, int d) {}
  static void collideLine(Line line, int e, int f) {}
}
}
"""
    with tempfile.TemporaryDirectory(prefix="java-lpl-parse-invalid-") as raw:
        project = Path(raw) / "project"
        project.mkdir()
        target = _write(project, relative, baseline_source)
        captured = evaluate_long_parameter_list_guard(
            project,
            f"{relative}:method=collideLine|line=3",
            {"target_class": "fixture.Damage"},
        )
        assert captured["ok"] is True, captured
        _commit_lpl_fixture(project)
        target.write_text(current_source, encoding="utf-8")
        verified = evaluate_long_parameter_list_guard(
            project,
            f"{relative}:method=collideLine|line=3",
            {"entity_identity": captured["entity_identity"]},
            analysis_files=(relative,),
            lineage_candidate_files=(relative,),
            baseline_commit="HEAD",
        )
        assert verified["ok"] is False, verified
        assert (
            verified["guard_failure_reason"]
            == "CURRENT_SOURCE_PARSE_UNRESOLVED"
        ), verified
        assert (
            verified["witness"]["declaration_lineage"]["reason"]
            == "parse_invalid"
        ), verified
    print("  ok   Java LPL parse-invalid lineage has precise attribution")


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
        check_lpl_overload_capture_freezes_peer_signatures(project)
        check_lpl_verification_requires_frozen_lineage(project)
        check_data_clumps(project)
    check_java_lpl_historical_successors()
    check_lpl_selector_rejects_unmapped_same_patch_overload()
    check_lpl_selector_follows_one_baseline_peer_bridge()
    check_lpl_selector_accepts_direct_pull_up_mapping()
    check_lpl_selector_uses_frozen_constructor_descendant()
    check_lpl_selector_keeps_ambiguous_bridge_unresolved()
    check_java_lpl_pull_up_ignores_same_file_decoy()
    check_java_lpl_prefers_same_file_successor_over_cross_file_decoy()
    check_java_lpl_parse_invalid_is_precise()
    print(
        "target-relational-guards-self-check PASS "
        "scope=explicit detector=unused score=ignored"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
