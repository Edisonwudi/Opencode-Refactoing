#!/usr/bin/env python3
"""Check that focused preflight is bounded and never accepts a sample."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.config import (  # noqa: E402
    CommandConfig,
    ProjectOverride,
    load_project_overrides,
    load_refactor_config,
    resolve_run_config,
)
from smell_core.guards import run_focused_preflight  # noqa: E402


PROJECTS = {
    "CMake": ("cpp", "/opt/projects/cpp/CMake"),
    "duckdb": ("cpp", "/opt/projects/cpp/duckdb"),
    "rrdtool": ("c", "/opt/projects/c/rrdtool"),
    "tmux": ("c", "/opt/projects/c/tmux"),
    "protobuf-29.3": ("cpp", "/opt/projects/cpp/protobuf-29.3"),
    "yaml-cpp": ("cpp", "/opt/projects/cpp/yaml-cpp"),
}


def _write_projects(path: Path) -> None:
    lines = ["projects:"]
    for _name, (language, root) in PROJECTS.items():
        lines.extend(
            [
                f"  - root: {root}",
                f"    language: {language}",
                "    build:",
                "      command: old-full-build",
                "    test:",
                "      command: old-full-test",
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _resolved(project: Path, focused: CommandConfig):
    project.mkdir(parents=True, exist_ok=True)
    source = project / "sample.py"
    source.write_text("def target():\n    return 1\n", encoding="utf-8")
    config = resolve_run_config(
        refactor_config=load_refactor_config(None),
        project_overrides=[],
        project_root=str(project),
        smell="long_method",
        location="sample.py:method=target|line=1",
        cli_language="python",
        verification_mode="project_full",
    )
    config.focused_preflight = focused
    return config


def _assert_non_accepting(result: dict[str, object], status: str) -> None:
    assert result["schema_version"] == 1, result
    assert result["type"] == "focused_preflight", result
    assert result["status"] == status, result
    assert result["status"] != "PASS", result
    assert result["acceptance"] is False, result
    assert result["project_full_executed"] is False, result
    assert result["cache_scope"] == "compiler_outputs_only", result
    assert result["test_result_reused"] is False, result
    assert result["pass_reused"] is False, result


def _check_changed_objects(temp: Path) -> None:
    from build_changed_cmake_objects import changed_objects

    project = temp / "independent project"
    project.mkdir()
    (project / "unit.c").write_text("int value(void) { return 1; }\n")
    (project / "part.cpp").write_text("int item() { return 2; }\n")
    (project / "quoted.cpp").write_text("int other() { return 5; }\n")
    (project / "untouched.cpp").write_text("#error unrelated object must not build in preflight\n")
    (project / "api.h").write_text("int value(void);\n")
    (project / "CMakeLists.txt").write_text(r'''cmake_minimum_required(VERSION 3.16)
project(Independent LANGUAGES C CXX)
file(WRITE "${CMAKE_BINARY_DIR}/combined.cpp" "#include <${CMAKE_SOURCE_DIR}/part.cpp>\n#include \"${CMAKE_SOURCE_DIR}/quoted.cpp\"\n")
add_library(ordinary OBJECT unit.c untouched.cpp)
add_library(combined OBJECT "${CMAKE_BINARY_DIR}/combined.cpp")
''')
    for args in (["init", "-q"], ["add", "."],
                 ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "baseline"]):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
    build = project / "out"
    subprocess.run(["cmake", "-S", str(project), "-B", str(build), "-G", "Ninja"], check=True, capture_output=True)
    assert changed_objects(project, build) == []
    (project / "api.h").write_text("int value(void); // header-only diagnostic coverage is not assumed\n")
    assert changed_objects(project, build) == []
    (project / "unit.c").write_text("int value(void) { return 3; }\n")
    (project / "part.cpp").write_text("int item() { return missing_name; }\n")
    targets = changed_objects(project, build)
    assert len(targets) == 2 and not any("untouched" in x for x in targets), targets
    command = [sys.executable, str(ROOT / "scripts/build_changed_cmake_objects.py"),
               "--project-root", str(project), "--build-dir", str(build)]
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode != 0 and "missing_name" in failed.stdout, failed
    (project / "part.cpp").write_text("int item() { return 4; }\n")
    assert subprocess.run(command, capture_output=True).returncode == 0
    (project / "unit.c").write_text("int value(void) { return 1; }\n")
    (project / "part.cpp").write_text("int item() { return 2; }\n")
    (project / "quoted.cpp").write_text("int other() { return 6; }\n")
    assert len(changed_objects(project, build)) == 1


def _check_label_independence(temp: Path, overrides) -> None:
    project = temp / "label-independent"
    project.mkdir()
    prefix = '''cmake() { printf 'cmake %s|%s|%s\\n' "$*" "${CMAKE_CXX_COMPILER_LAUNCHER:-}" "${cxx_extra_debug:-}"; }
python3() { printf 'preflight %s\\n' "$*"; }
'''
    for name in ("CMake", "duckdb"):
        script = overrides[name].focused_preflight.script
        observations = []
        for language, smell in (("cpp", "feature_envy"), ("cpp", "data_clumps"),
                                ("cpp", "mysterious_name"), ("c", "long_method")):
            env = {**os.environ, "project_root": str(project), "SMELL_LANGUAGE": language, "SMELL_SMELL": smell}
            result = subprocess.run(["sh", "-ec", prefix + script], env=env, capture_output=True, text=True, check=True)
            observations.append(result.stdout)
        assert len(set(observations)) == 1, (name, observations)
        assert "build_changed_cmake_objects.py" in observations[0]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="focused-preflight-") as raw_temp:
        temp = Path(raw_temp)

        not_applicable = run_focused_preflight(
            _resolved(temp / "none", CommandConfig())
        )
        _assert_non_accepting(not_applicable, "NOT_APPLICABLE")
        assert not_applicable["success"] is True, not_applicable
        assert not_applicable["execution"] is None, not_applicable

        ready_project = temp / "ready"
        ready_project.mkdir()
        ready = run_focused_preflight(
            _resolved(
                ready_project,
                CommandConfig(
                    script="""
                    cd "${project_root}"
                    mkdir -p build-refactoragent
                    printf ready > build-refactoragent/focused.txt
                    """,
                ),
            )
        )
        _assert_non_accepting(ready, "READY")
        assert ready["success"] is True, ready
        assert ready["execution"]["success"] is True, ready
        assert (ready_project / "build-refactoragent" / "focused.txt").is_file()

        failed_project = temp / "failed"
        failed_project.mkdir()
        failed = run_focused_preflight(
            _resolved(failed_project, CommandConfig(command="exit 17"))
        )
        _assert_non_accepting(failed, "FAILED")
        assert failed["success"] is False, failed
        assert failed["execution"]["returncode"] == 17, failed

        canonical = temp / "canonical"
        execution_root = temp / "execution"
        canonical.mkdir()
        execution_root.mkdir()
        (execution_root / "sample.py").write_text(
            "def target():\n    return 1\n",
            encoding="utf-8",
        )
        rebased = resolve_run_config(
            refactor_config=load_refactor_config(None),
            project_overrides=[
                ProjectOverride(
                    root=canonical,
                    language="python",
                    focused_preflight=CommandConfig(
                        command=f"test -d {canonical.resolve()}"
                    ),
                )
            ],
            project_root=str(execution_root),
            project_override_root=str(canonical),
            smell="long_method",
            location="sample.py:method=target|line=1",
            cli_language="python",
            verification_mode="project_full",
        )
        assert str(canonical.resolve()) not in (
            rebased.focused_preflight.command or ""
        )
        assert str(execution_root.resolve()) in (
            rebased.focused_preflight.command or ""
        )
        assert rebased.to_dict()["focused_preflight"] == {
            "command": f"test -d {execution_root.resolve()}",
            "script": None,
        }

        projects = temp / "projects.yaml"
        _write_projects(projects)
        overrides = {
            item.root.name: item for item in load_project_overrides(str(projects))
        }
        assert set(overrides) == set(PROJECTS), overrides
        for name, item in overrides.items():
            script = item.focused_preflight.script or ""
            assert script, name
            assert "ctest" not in script, (name, script)
            assert "make check" not in script, (name, script)
            assert ".smell-test-reports" not in script, (name, script)
            assert "PASS" not in script, (name, script)

        duckdb = overrides["duckdb"]
        _check_changed_objects(temp)
        _check_label_independence(temp, overrides)
        assert "test/smoke_tests.list" in duckdb.test.script
        assert "--target duckdb " in duckdb.build.script

        protobuf = overrides["protobuf-29.3"]
        protobuf_focused = protobuf.focused_preflight.script or ""
        protobuf_full = protobuf.build.script or ""
        assert (
            'build_dir="${TMPDIR:-/tmp}/refactoragent-protobuf-29.3-build"'
            in protobuf_focused
        )
        assert "--target protoc lite-test upb-test --parallel 1" in protobuf_focused
        assert "rm -rf" not in protobuf_full
        assert (
            'build_dir="${TMPDIR:-/tmp}/refactoragent-protobuf-29.3-build"'
            in protobuf_full
        )
        assert "--target protoc lite-test upb-test --parallel 1" in protobuf_full

        yaml_cpp = overrides["yaml-cpp"]
        yaml_focused = yaml_cpp.focused_preflight.script or ""
        yaml_full = yaml_cpp.build.script or ""
        assert "--target yaml-cpp" in yaml_focused
        assert "--target yaml-cpp yaml-cpp-tests" in yaml_full
        assert "rm -rf" not in yaml_full

        rrdtool = overrides["rrdtool"]
        rrdtool_focused = rrdtool.focused_preflight.script or ""
        assert 'make -j"${SMELL_BUILD_JOBS:-1}"' in rrdtool_focused
        assert "run_rrdtool_project_tests.py" in rrdtool_focused
        assert "--focused-libdbi-probe" in rrdtool_focused
        assert "make distclean" not in (rrdtool.build.script or "")

        tmux = overrides["tmux"]
        tmux_focused = tmux.focused_preflight.script or ""
        assert 'make -C "${build_dir}" -j"${SMELL_BUILD_JOBS:-1}"' in tmux_focused
        assert "run_tmux_project_tests.py" not in tmux_focused
        assert "input-keys.sh" not in tmux_focused
        assert "rm -rf" not in (tmux.build.script or "")

    print(
        "focused preflight self-check: PASS statuses=NOT_APPLICABLE/READY/FAILED "
        "acceptance=false project_full_executed=false tests_cached=0"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
