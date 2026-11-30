#!/usr/bin/env python3
"""Contract checks for deterministic GumTree declaration lineage."""

from __future__ import annotations

import sys
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime" / "python"
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))

from smell_core.lineage import (  # noqa: E402
    DeclarationIdentity,
    GumTreeReport,
    MappedDeclaration,
    resolve_declaration_lineage,
    resolve_declaration_lineage_from_sources,
)
from smell_core.guard_scope import GuardVerificationScope  # noqa: E402
from smell_core.checkpoint_adapters import (  # noqa: E402
    _nonjava_guard_failure_reason,
)
from smell_core.java.target_guard import (  # noqa: E402
    capture_java_target_guard,
    evaluate_java_target_guard,
)
from smell_core.location import parse_location_descriptor  # noqa: E402


def _identity(language: str) -> DeclarationIdentity:
    suffix = {"java": "java", "python": "py", "c": "c", "cpp": "cpp"}[language]
    return DeclarationIdentity(
        language=language,
        path=f"src/Target.{suffix}",
        name="calculate",
        owner="Calculator",
        parameter_fingerprints=("int", "int", "int", "int", "int", "int"),
        begin_line=4,
        end_line=8,
    )


def _mapped(
    *,
    path: str,
    name: str,
    owner: str = "Calculator",
    begin_line: int,
    end_line: int,
    parameter_fingerprints: tuple[str, ...] = ("Request",),
    descendant_declarations: tuple[str, ...] = (),
    identical_inserted_declarations: tuple[str, ...] = (),
) -> MappedDeclaration:
    return MappedDeclaration(
        path=path,
        name=name,
        owner=owner,
        parameter_fingerprints=parameter_fingerprints,
        begin_line=begin_line,
        end_line=end_line,
        descendant_declarations=descendant_declarations,
        identical_inserted_declarations=identical_inserted_declarations,
    )


def _same_name_owner(
    frozen: DeclarationIdentity,
    current: DeclarationIdentity,
) -> bool:
    return frozen.name == current.name and frozen.owner == current.owner


def check_lpl_identity_transition() -> None:
    frozen = _identity("cpp")
    successor = DeclarationIdentity(
        **{
            **frozen.__dict__,
            "parameter_fingerprints": ("Request",),
            "begin_line": 40,
            "end_line": 48,
        }
    )
    helper = DeclarationIdentity(
        language="cpp",
        path=frozen.path,
        name="Request",
        owner="",
        parameter_fingerprints=("int", "int", "int", "int", "int", "int"),
        begin_line=30,
        end_line=37,
    )

    # Parameter Object may insert a helper declaration inside GumTree's mapped
    # region.  The helper is evidence, not a competing successor.
    mapped_helper = _mapped(
        path=helper.path,
        name=helper.name,
        owner=helper.owner,
        begin_line=helper.begin_line,
        end_line=helper.end_line,
        parameter_fingerprints=helper.parameter_fingerprints,
        descendant_declarations=(
            f"{helper.path}:{helper.begin_line}:{helper.end_line}",
            f"{successor.path}:{successor.begin_line}:{successor.end_line}",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(helper, successor),
        report=GumTreeReport(valid=True, mappings=(mapped_helper,)),
        successor_predicate=_same_name_owner,
    )
    assert result.status == "mapped" and result.declaration == successor, result
    assert result.reason == "gumtree_identity_transition", result

    # A same-name declaration under another owner is also not a competing
    # successor for Long Parameter List.
    callback = DeclarationIdentity(
        **{
            **successor.__dict__,
            "owner": "",
            "begin_line": 12,
            "end_line": 20,
        }
    )
    mapped_target = _mapped(
        path=successor.path,
        name=successor.name,
        owner=successor.owner,
        begin_line=successor.begin_line,
        end_line=successor.end_line,
        parameter_fingerprints=successor.parameter_fingerprints,
        descendant_declarations=(
            f"{callback.path}:{callback.begin_line}:{callback.end_line}",
            f"{successor.path}:{successor.begin_line}:{successor.end_line}",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(callback, successor),
        report=GumTreeReport(valid=True, mappings=(mapped_target,)),
        successor_predicate=_same_name_owner,
    )
    assert result.status == "mapped" and result.declaration == successor, result

    # Two eligible declarations remain a real ambiguity and must fail closed.
    duplicate = DeclarationIdentity(
        **{
            **successor.__dict__,
            "begin_line": 60,
            "end_line": 68,
        }
    )
    ambiguous_mapping = _mapped(
        path=successor.path,
        name=successor.name,
        owner=successor.owner,
        begin_line=successor.begin_line,
        end_line=successor.end_line,
        parameter_fingerprints=successor.parameter_fingerprints,
        descendant_declarations=(
            f"{successor.path}:{successor.begin_line}:{successor.end_line}",
            f"{duplicate.path}:{duplicate.begin_line}:{duplicate.end_line}",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(successor, duplicate),
        report=GumTreeReport(valid=True, mappings=(ambiguous_mapping,)),
        successor_predicate=_same_name_owner,
    )
    assert result.status == "unresolved", result
    assert result.reason == "multiple_eligible_successors", result

    duplicate_evidence = _mapped(
        path=successor.path,
        name=successor.name,
        owner=successor.owner,
        begin_line=successor.begin_line,
        end_line=successor.end_line,
        parameter_fingerprints=successor.parameter_fingerprints,
        descendant_declarations=(
            f"{helper.path}:{helper.begin_line}:{helper.end_line}",
            f"{successor.path}:{successor.begin_line}:{successor.end_line}",
        ),
        identical_inserted_declarations=(
            f"{successor.path}:80:88",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(helper, successor),
        report=GumTreeReport(True, (duplicate_evidence,)),
        successor_predicate=_same_name_owner,
    )
    assert result.status == "unresolved", result
    assert result.reason == "duplicate_successor", result
    assert _nonjava_guard_failure_reason({
        "ok": False,
        "error": "GUMTREE_LINEAGE_MULTIPLE_ELIGIBLE_SUCCESSORS",
    }) == "TARGET_AMBIGUOUS"
    assert _nonjava_guard_failure_reason({
        "ok": False,
        "error": "GUMTREE_LINEAGE_IDENTITY_TRANSITION_SPLIT_UNRESOLVED",
    }) == "TARGET_LINEAGE_UNRESOLVED"


def check_language(language: str) -> None:
    frozen = _identity(language)

    # GumTree may map an extracted-method ancestor incorrectly. A declaration
    # whose frozen identity still exists is authoritative.
    exact = DeclarationIdentity(**{**frozen.__dict__, "begin_line": 18, "end_line": 22})
    wrong_mapping = _mapped(
        path=frozen.path,
        name="finish",
        begin_line=9,
        end_line=12,
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(exact,),
        report=GumTreeReport(valid=True, mappings=(wrong_mapping,)),
    )
    assert result.status == "mapped" and result.declaration == exact, result
    assert result.reason == "exact_frozen_declaration", result

    # Same-owner declarations may legally share a signature (for example
    # enum-constant overrides). Stable identity alone is then insufficient;
    # the unique GumTree mapping must disambiguate the frozen source span.
    same_signature_peer = DeclarationIdentity(
        **{**exact.__dict__, "begin_line": 30, "end_line": 34}
    )
    disambiguated = _mapped(
        path=frozen.path,
        name=frozen.name,
        begin_line=exact.begin_line,
        end_line=exact.end_line,
        parameter_fingerprints=exact.parameter_fingerprints,
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(exact, same_signature_peer),
        report=GumTreeReport(valid=True, mappings=(disambiguated,)),
    )
    assert result.status == "mapped" and result.declaration == exact, result
    assert result.reason == "gumtree_mapping", result
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(exact, same_signature_peer),
        report=GumTreeReport(valid=True, mappings=()),
    )
    assert result.status == "unresolved", result
    assert result.reason == "duplicate_frozen_declaration", result

    anchored = DeclarationIdentity(
        **{**frozen.__dict__, "end_line": frozen.end_line + 20}
    )
    extracted = _mapped(
        path=frozen.path,
        name=frozen.name,
        begin_line=anchored.begin_line,
        end_line=anchored.end_line,
        parameter_fingerprints=anchored.parameter_fingerprints,
        descendant_declarations=(
            f"{frozen.path}:{anchored.begin_line}:{anchored.end_line}",
            f"{frozen.path}:40:44",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(anchored, same_signature_peer),
        report=GumTreeReport(valid=True, mappings=(extracted,)),
    )
    assert result.status == "unresolved", result
    assert result.reason == "split_successor", result

    renamed = _mapped(
        path=f"src/Moved.{frozen.path.rsplit('.', 1)[-1]}",
        name="compute",
        begin_line=5,
        end_line=9,
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(),
        report=GumTreeReport(valid=True, mappings=(renamed,)),
    )
    assert result.status == "mapped" and result.declaration is not None, result
    assert result.declaration.name == "compute", result
    assert result.reason == "gumtree_mapping", result

    split = _mapped(
        path=frozen.path,
        name="prepare",
        begin_line=4,
        end_line=6,
        descendant_declarations=(
            f"{frozen.path}:4:6",
            f"{frozen.path}:8:10",
        ),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(),
        report=GumTreeReport(valid=True, mappings=(split,)),
    )
    assert result.status == "unresolved" and result.reason == "split_successor", result

    duplicate = _mapped(
        path=frozen.path,
        name="calculateA",
        begin_line=4,
        end_line=8,
        identical_inserted_declarations=(f"{frozen.path}:10:14",),
    )
    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(),
        report=GumTreeReport(valid=True, mappings=(duplicate,)),
    )
    assert result.status == "unresolved" and result.reason == "duplicate_successor", result

    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(),
        report=GumTreeReport(valid=True, mappings=()),
    )
    assert result.status == "deleted" and result.reason == "gumtree_unmapped", result

    result = resolve_declaration_lineage(
        frozen,
        current_declarations=(),
        report=GumTreeReport(valid=False, mappings=(), error="missing_node"),
    )
    assert result.status == "unresolved" and result.reason == "parse_invalid", result


def check_wrapper(language: str) -> None:
    suffix = {"java": "java", "python": "py", "c": "c", "cpp": "cpp"}[language]
    path = f"src/Target.{suffix}"
    moved = f"src/Moved.{suffix}"
    if language == "java":
        baseline = "class Calculator {\n  int calculate(int a, int b) {\n    return a + b;\n  }\n}\n"
        current = "class Calculator {\n  int compute(int a, int b) {\n    return a + b;\n  }\n}\n"
        begin, end = 2, 4
    elif language == "python":
        baseline = "def calculate(a, b):\n    return a + b\n"
        current = "def compute(a, b):\n    return a + b\n"
        begin, end = 1, 2
    else:
        baseline = "int calculate(int a, int b) {\n  return a + b;\n}\n"
        current = "int compute(int a, int b) {\n  return a + b;\n}\n"
        begin, end = 1, 3
    frozen = DeclarationIdentity(
        language=language,
        path=path,
        name="calculate",
        owner="Calculator" if language == "java" else "",
        parameter_fingerprints=("int", "int"),
        begin_line=begin,
        end_line=end,
    )
    successor = DeclarationIdentity(
        language=language,
        path=moved,
        name="compute",
        owner=frozen.owner,
        parameter_fingerprints=frozen.parameter_fingerprints,
        begin_line=begin,
        end_line=end,
    )
    result = resolve_declaration_lineage_from_sources(
        frozen,
        baseline_source=baseline,
        current_sources={moved: current},
        current_declarations=(successor,),
        jar_path=ROOT / "runtime/gumtree-lineage/target/gumtree-lineage.jar",
    )
    assert result.status == "mapped" and result.declaration == successor, result

    if language == "java":
        noise_source = "class Noise { int unrelated(int x) { return x * 2; } }\n"
        noise_owner = "Noise"
    elif language == "python":
        noise_source = "def unrelated(x):\n    return x * 2\n"
        noise_owner = ""
    else:
        noise_source = "int unrelated(int x) {\n  return x * 2;\n}\n"
        noise_owner = ""
    same_file_successor = DeclarationIdentity(
        **{**successor.__dict__, "path": path}
    )
    noise = DeclarationIdentity(
        language=language,
        path=f"src/Noise.{suffix}",
        name="unrelated",
        owner=noise_owner,
        parameter_fingerprints=("int",),
        begin_line=1,
        end_line=1 if language == "java" else end,
    )
    result = resolve_declaration_lineage_from_sources(
        frozen,
        baseline_source=baseline,
        current_sources={path: current, noise.path: noise_source},
        current_declarations=(same_file_successor, noise),
        jar_path=ROOT / "runtime/gumtree-lineage/target/gumtree-lineage.jar",
    )
    assert result.status == "mapped", result
    assert result.declaration == same_file_successor, result


def check_missing_token_rejected() -> None:
    frozen = DeclarationIdentity(
        language="c",
        path="src/Target.c",
        name="calculate",
        owner="",
        parameter_fingerprints=("int", "int"),
        begin_line=1,
        end_line=3,
    )
    current = DeclarationIdentity(
        language="c",
        path="src/Target.c",
        name="compute",
        owner="",
        parameter_fingerprints=("int", "int"),
        begin_line=1,
        end_line=3,
    )
    result = resolve_declaration_lineage_from_sources(
        frozen,
        baseline_source="int calculate(int a, int b) {\n  return a + b;\n}\n",
        current_sources={
            current.path: "int compute(int a, int b) {\n  return a + b\n}\n"
        },
        current_declarations=(current,),
        jar_path=ROOT / "runtime/gumtree-lineage/target/gumtree-lineage.jar",
    )
    assert result.status == "unresolved" and result.reason == "parse_invalid", result
    assert "missing_node" in result.error, result


def check_java_lpl_overload_deletion() -> None:
    baseline = """\
package p;
class Placement {
  boolean validPlace(int type, int team, int x, int y, int rotation) {
    return validPlace(type, team, x, y, rotation, false, false);
  }
  boolean validPlace(int type, int team, int x, int y, int rotation,
                     boolean checkUnits) {
    return type > 0 && team > 0 && (!checkUnits || x != y);
  }
  boolean validPlace(int type, int team, int x, int y, int rotation,
                     boolean checkUnits, boolean ignoreUnits) {
    return validPlace(type, team, x, y, rotation, checkUnits);
  }
}
"""
    current = """\
package p;
class Placement {
  boolean validPlace(int type, int team, int x, int y, int rotation) {
    return validPlace(type, team, x, y, rotation, false, false);
  }
  boolean validPlace(int type, int team, int x, int y, int rotation,
                     boolean checkUnits, boolean ignoreUnits) {
    return validPlace(type, team, x, y, rotation, checkUnits);
  }
}
"""
    with tempfile.TemporaryDirectory(prefix="gumtree-lpl-overload-") as raw:
        project = Path(raw)
        source = project / "src/main/java/p/Placement.java"
        source.parent.mkdir(parents=True)
        source.write_text(baseline, encoding="utf-8")
        for command in (
            ("git", "init", "-q"),
            ("git", "add", "."),
            (
                "git",
                "-c",
                "user.name=lineage-self-check",
                "-c",
                "user.email=lineage@example.invalid",
                "commit",
                "-qm",
                "baseline",
            ),
        ):
            subprocess.run(command, cwd=project, check=True)
        location = parse_location_descriptor(
            "src/main/java/p/Placement.java:method=validPlace|line=7",
            project,
        )
        config = type("GuardConfig", (), {})()
        config.project_root = project
        config.smell = "long_parameter_list"
        config.locations = [location]
        config.target_context = {
            "target_class": "p.Placement",
            "target_parameter_count": 6,
        }
        config.guard_contract = {}
        config.guard_scope = GuardVerificationScope(
            changed_files=(),
            changed_production_files=(),
            target_files=("src/main/java/p/Placement.java",),
            analysis_files=("src/main/java/p/Placement.java",),
        )
        captured = capture_java_target_guard(config)
        assert captured["ok"] is True, captured
        source.write_text(current, encoding="utf-8")
        config.guard_contract = {"entity_identity": captured["entity_identity"]}
        config.guard_scope = GuardVerificationScope(
            changed_files=("src/main/java/p/Placement.java",),
            changed_production_files=("src/main/java/p/Placement.java",),
            target_files=("src/main/java/p/Placement.java",),
            analysis_files=("src/main/java/p/Placement.java",),
            baseline_commit="HEAD",
        )
        result = evaluate_java_target_guard(config)
        assert result["ok"] is True, result
        assert result["target_missing"] is True, result
        assert result["target_smell_present"] is False, result
        assert result["objectives"] == {"parameter_count": 0}, result
        assert result["witness"]["declaration_lineage"]["reason"] == (
            "gumtree_unmapped"
        ), result


def check_java_lpl_parameter_object_migration() -> None:
    baseline = """\
class Weather {
  void draw(int a, int b, int c, int d, int e, int f) {
    sink(a, b, c, d, e, f);
  }
  void sink(int a, int b, int c, int d, int e, int f) {}
}
"""
    current = """\
class Weather {
  static final class Config {
    final int a, b, c, d, e, f;
    Config(int a, int b, int c, int d, int e, int f) {
      this.a = a; this.b = b; this.c = c; this.d = d; this.e = e; this.f = f;
    }
  }
  void draw(Config config) {
    sink(config.a, config.b, config.c, config.d, config.e, config.f);
  }
  void sink(int a, int b, int c, int d, int e, int f) {}
}
"""
    frozen = DeclarationIdentity(
        language="java",
        path="Weather.java",
        name="draw",
        owner="Weather",
        parameter_fingerprints=("int", "int", "int", "int", "int", "int"),
        begin_line=2,
        end_line=4,
    )
    successor = DeclarationIdentity(
        language="java",
        path="Weather.java",
        name="draw",
        owner="Weather",
        parameter_fingerprints=("Config",),
        begin_line=8,
        end_line=10,
    )
    result = resolve_declaration_lineage_from_sources(
        frozen,
        baseline_source=baseline,
        current_sources={"Weather.java": current},
        current_declarations=(successor,),
        jar_path=ROOT / "runtime/gumtree-lineage/target/gumtree-lineage.jar",
    )
    assert result.status == "mapped" and result.declaration == successor, result
    assert result.reason == "gumtree_mapping", result


def check_java_local_method_rename() -> None:
    body = "\n".join(f"    consume({index});" for index in range(65))
    baseline = (
        "class Fixture {\n"
        "  void target() {\n"
        f"{body}\n"
        "  }\n"
        "  void consume(int value) {}\n"
        "}\n"
    )
    with tempfile.TemporaryDirectory(prefix="gumtree-java-local-") as raw:
        project = Path(raw)
        source = project / "Fixture.java"
        source.write_text(baseline, encoding="utf-8")
        for command in (
            ("git", "init", "-q"),
            ("git", "add", "."),
            (
                "git",
                "-c",
                "user.name=lineage-self-check",
                "-c",
                "user.email=lineage@example.invalid",
                "commit",
                "-qm",
                "baseline",
            ),
        ):
            subprocess.run(command, cwd=project, check=True)
        location = parse_location_descriptor(
            "Fixture.java:method=target|line=2",
            project,
        )
        config = type("GuardConfig", (), {})()
        config.project_root = project
        config.smell = "long_method"
        config.locations = [location]
        config.target_context = {}
        config.guard_contract = {}
        config.guard_scope = GuardVerificationScope(
            changed_files=(),
            changed_production_files=(),
            target_files=("Fixture.java",),
            analysis_files=("Fixture.java",),
        )
        captured = capture_java_target_guard(config)
        assert captured["ok"] is True and captured["target_smell_present"] is True, captured

        source.write_text(baseline.replace("void target()", "void renamedTarget()"), encoding="utf-8")
        config.guard_contract = {"entity_identity": captured["entity_identity"]}
        config.guard_scope = GuardVerificationScope(
            changed_files=("Fixture.java",),
            changed_production_files=("Fixture.java",),
            target_files=("Fixture.java",),
            analysis_files=("Fixture.java",),
            baseline_commit="HEAD",
        )
        evaluated = evaluate_java_target_guard(config)
        assert evaluated["ok"] is True and evaluated["target_smell_present"] is True, evaluated
        lineage = evaluated["witness"]["declaration_lineage"]
        assert lineage["status"] == "mapped", lineage
        assert lineage["reason"] == "gumtree_mapping", lineage


def check_image_contracts() -> None:
    dockerfiles = {
        "java": ROOT / "docker/java-refactor-delivery/Dockerfile.mounted-source",
        "python": ROOT / "docker/python-refactor-delivery/Dockerfile.gumtree-lineage",
        "c": ROOT / "docker/c-refactor-delivery/Dockerfile.project-test-dependencies",
        "cpp": ROOT / "docker/cpp-refactor-delivery/Dockerfile.project-test-dependencies",
    }
    for language, path in dockerfiles.items():
        source = path.read_text(encoding="utf-8")
        assert "maven:3.9.11-eclipse-temurin-21 AS gumtree_lineage" in source, language
        assert "runtime/gumtree-lineage/pom.xml" in source, language
        assert "runtime/gumtree-lineage/src/" in source, language
        assert "COPY --from=gumtree_lineage /src/target/gumtree-lineage.jar" in source, language
        assert "SMELL_GUMTREE_LINEAGE_JAR=/opt/opencode-runtime/gumtree-lineage/gumtree-lineage.jar" in source, language


def main() -> None:
    for language in ("java", "python", "c", "cpp"):
        check_language(language)
        check_wrapper(language)
    check_missing_token_rejected()
    check_lpl_identity_transition()
    check_java_lpl_overload_deletion()
    check_java_lpl_parameter_object_migration()
    check_java_local_method_rename()
    check_image_contracts()
    print(
        "gumtree-lineage self-check PASS "
        "languages=4 contracts=38 lpl_identity_transition=4 "
        "lpl_overload=1 lpl_parameter_object=1 "
        "java_local_rename=1 images=4"
    )


if __name__ == "__main__":
    main()
