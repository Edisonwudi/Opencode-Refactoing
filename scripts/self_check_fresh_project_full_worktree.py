#!/usr/bin/env python3
"""Adversarial checks for isolated and direct verification worktrees."""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
PYTHON_RUNTIME = ROOT / "runtime" / "python"
if str(PYTHON_RUNTIME) not in sys.path:
    sys.path.insert(0, str(PYTHON_RUNTIME))

from bridge import smell_bridge
from smell_core.config import (
    CommandConfig,
    DefaultsConfig,
    ResolvedRunConfig,
    SmellProfile,
)
from smell_core.loop_policy import CHECKPOINT_SMELLS


def _run(root: Path, *args: str) -> str:
    return subprocess.run(
        list(args),
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout


def _write(root: Path, relative: str, value: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _status(root: Path) -> str:
    return _run(
        root,
        "git",
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    )


def _config(root: Path) -> ResolvedRunConfig:
    original_marker = root.resolve() / "build-left-this.marker"
    return ResolvedRunConfig(
        project_root=root,
        dataset_root=root,
        build_root=root,
        smell="nested_complexity",
        language="c",
        locations=[],
        defaults=DefaultsConfig(
            shell_timeout=30,
            run_build=True,
            run_tests=True,
        ),
        focused_preflight=CommandConfig(
            command=": > .focused-preflight-ready"
        ),
        build=CommandConfig(
            command=(
                "test -f .focused-preflight-ready && "
                "test -f src/untracked_api.h && "
                "grep -q 'candidate build metadata' Makefile && "
                "grep -q 'candidate test source' tests/declared_test.c && "
                f"test ! -e {shlex.quote(str(original_marker))} && "
                f": > {shlex.quote(str(original_marker))}"
            )
        ),
        test=CommandConfig(
            command=(
                "test ! -e tests/cached/list1-rrdcached.sock && "
                "mkdir -p tests/cached tests/cache && "
                ": > tests/cached/list1-rrdcached.sock && "
                ": > tests/cache/state && "
                "printf '%s\\n' '<testsuite tests=\"1\" failures=\"0\" "
                "errors=\"0\"><testcase name=\"fresh\"/></testsuite>' "
                "> TEST-fresh.xml"
            )
        ),
        sample_test=CommandConfig(),
        env={},
        cwd=root,
        profile=SmellProfile(guards=[]),
        verification_mode="project_full",
        build_source="fixture",
        test_source="fixture",
    )


def _verify_args(artifact_root: Path) -> SimpleNamespace:
    return SimpleNamespace(
        skip_build_test=False,
        run_build_test=True,
        snapshot=True,
        baseline_seal="",
        smell_evidence="",
        artifact_root=str(artifact_root),
        output_detail="decision",
    )


def main() -> None:
    assert hasattr(smell_bridge, "_run_git_cleanup"), (
        "project_full cleanup must use an independent bounded cleanup deadline"
    )
    original_run_git = smell_bridge._run_git
    cleanup_deadlines: list[float | None] = []

    def _capture_cleanup_deadline(
        args: list[str],
        cwd: Path,
        *,
        deadline_monotonic: float | None = None,
    ) -> dict[str, object]:
        cleanup_deadlines.append(deadline_monotonic)
        return {"returncode": 0, "stdout": "", "stderr": ""}

    smell_bridge._run_git = _capture_cleanup_deadline
    try:
        cleanup_probe = smell_bridge._run_git_cleanup(
            ["worktree", "prune"],
            ROOT,
        )
    finally:
        smell_bridge._run_git = original_run_git
    assert cleanup_probe["returncode"] == 0, cleanup_probe
    assert len(cleanup_deadlines) == 1, cleanup_deadlines
    cleanup_remaining = float(cleanup_deadlines[0] or 0) - time.monotonic()
    assert 0 < cleanup_remaining <= 30.0, cleanup_remaining

    def _timeout_cleanup(
        args: list[str],
        cwd: Path,
        *,
        deadline_monotonic: float | None = None,
    ) -> dict[str, object]:
        raise subprocess.TimeoutExpired(["git", *args], 30.0)

    smell_bridge._run_git = _timeout_cleanup
    try:
        timed_out_cleanup = smell_bridge._run_git_cleanup(
            ["worktree", "prune"],
            ROOT,
        )
    finally:
        smell_bridge._run_git = original_run_git
    assert timed_out_cleanup["returncode"] == 124, timed_out_cleanup
    assert "cleanup deadline" in str(timed_out_cleanup["stderr"]), timed_out_cleanup
    with tempfile.TemporaryDirectory(prefix="fresh-project-full-check-") as raw:
        fixture = Path(raw)
        root = fixture / "agent-worktree"
        root.mkdir()
        _run(root, "git", "init", "-q")
        _run(root, "git", "config", "user.email", "guard@example.invalid")
        _run(root, "git", "config", "user.name", "Guard Check")
        _write(root, "src/target.c", "int target(void) { return 1; }\n")
        _write(root, "tests/declared_test.c", "baseline test source\n")
        _write(root, "Makefile", "# baseline build metadata\n")
        _run(root, "git", "add", ".")
        _run(root, "git", "commit", "-qm", "baseline")
        baseline_commit = _run(root, "git", "rev-parse", "HEAD").strip()

        _write(root, "src/target.c", "int target(void) { return 2; }\n")
        _write(root, "src/untracked_api.h", "int target(void);\n")
        _write(root, "tests/declared_test.c", "candidate test source\n")
        _write(root, "Makefile", "# candidate build metadata\n")
        before = _status(root)
        worktrees_before = _run(root, "git", "worktree", "list", "--porcelain")
        config = _config(root)

        original_resolve = smell_bridge._resolve
        original_checkpoint_context = smell_bridge._checkpoint_context
        original_run_smell_guards = smell_bridge.run_smell_guards
        original_run_build_test_guard = smell_bridge.run_build_test_guard
        isolated_envs: list[dict[str, object]] = []

        def _recording_build_test_guard(resolved, **kwargs):
            tmpdir = Path(resolved.env["TMPDIR"])
            tmux_tmpdir = Path(resolved.env["TMUX_TMPDIR"])
            isolated_envs.append({
                "TMPDIR": str(tmpdir),
                "TMUX_TMPDIR": str(tmux_tmpdir),
                "tmpdir_exists": tmpdir.is_dir(),
                "tmux_tmpdir_exists": tmux_tmpdir.is_dir(),
            })
            return original_run_build_test_guard(resolved, **kwargs)

        try:
            smell_bridge._resolve = lambda _args: config
            smell_bridge._checkpoint_context = lambda *_args: (
                None,
                {
                    "baseline_project_commit": baseline_commit,
                    "test_changes": {
                        "allow_test_changes": True,
                        "success": True,
                    },
                },
            )
            smell_bridge.run_smell_guards = lambda *_args, **_kwargs: []
            smell_bridge.run_build_test_guard = _recording_build_test_guard
            first = smell_bridge.cmd_verify(
                _verify_args(fixture / "artifacts-first")
            )
            after_first = _status(root)
            second = smell_bridge.cmd_verify(
                _verify_args(fixture / "artifacts-second")
            )
            after_second = _status(root)
        finally:
            smell_bridge._resolve = original_resolve
            smell_bridge._checkpoint_context = original_checkpoint_context
            smell_bridge.run_smell_guards = original_run_smell_guards
            smell_bridge.run_build_test_guard = original_run_build_test_guard

        assert first["status"] == "PASS", first
        assert second["status"] == "PASS", second
        assert first["project_full_executed"] is True, first
        assert second["project_full_executed"] is True, second
        assert first["build_test_guard"]["focused_preflight"]["status"] == "READY", first
        assert second["build_test_guard"]["focused_preflight"]["status"] == "READY", second
        assert first["build_test_guard"]["project_full_executed"] is True, first
        assert second["build_test_guard"]["project_full_executed"] is True, second
        assert before == after_first == after_second, (
            before,
            after_first,
            after_second,
        )
        assert not (root / "tests/cached/list1-rrdcached.sock").exists()
        assert not (root / "tests/cache/state").exists()
        assert not (root / "build-left-this.marker").exists()
        first_cwd = first["build_test_guard"]["details"]["test"]["cwd"]
        second_cwd = second["build_test_guard"]["details"]["test"]["cwd"]
        first_build_cwd = first["build_test_guard"]["details"]["build"]["cwd"]
        second_build_cwd = second["build_test_guard"]["details"]["build"]["cwd"]
        assert first_build_cwd == first_cwd, (first_build_cwd, first_cwd)
        assert second_build_cwd == second_cwd, (second_build_cwd, second_cwd)
        assert first_cwd != str(root), first_cwd
        assert second_cwd != str(root), second_cwd
        assert first_cwd != second_cwd, (first_cwd, second_cwd)
        assert not Path(first_cwd).exists(), first_cwd
        assert not Path(second_cwd).exists(), second_cwd
        assert Path(first["artifacts"]["diff"]).read_bytes() == Path(
            second["artifacts"]["diff"]
        ).read_bytes()
        assert len(isolated_envs) == 2, isolated_envs
        assert all(item["tmpdir_exists"] for item in isolated_envs), isolated_envs
        assert all(
            item["tmux_tmpdir_exists"] for item in isolated_envs
        ), isolated_envs
        isolated_cwds = (first_cwd, second_cwd)
        for key in ("TMPDIR", "TMUX_TMPDIR"):
            values = [str(item[key]) for item in isolated_envs]
            assert len(set(values)) == 2, (key, values)
            for value, isolated_cwd in zip(values, isolated_cwds):
                try:
                    Path(value).resolve().relative_to(root.resolve())
                except ValueError:
                    pass
                else:
                    raise AssertionError((key, value, root))
                try:
                    Path(value).resolve().relative_to(
                        Path(isolated_cwd).resolve()
                    )
                except ValueError:
                    pass
                else:
                    raise AssertionError((key, value, isolated_cwd))
                assert not Path(value).exists(), value
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        snapshot = smell_bridge._snapshot_project(
            root,
            base_commit=baseline_commit,
        )
        assert "src/untracked_api.h" in snapshot["diff"]["stdout"], snapshot
        assert "tests/declared_test.c" in snapshot["diff"]["stdout"], snapshot
        assert "Makefile" in snapshot["diff"]["stdout"], snapshot

        original_run_build_test_guard = smell_bridge.run_build_test_guard
        focused_full_calls: list[bool] = []

        def _unexpected_full_during_focused(*_args, **_kwargs):
            focused_full_calls.append(True)
            raise AssertionError("focused-only feedback must not run project_full")

        try:
            smell_bridge.run_build_test_guard = _unexpected_full_during_focused
            focused_only_result = smell_bridge._run_project_full_in_fresh_worktree(
                config,
                snapshot,
                focused_only=True,
            )
        finally:
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert focused_full_calls == [], focused_full_calls
        assert focused_only_result["type"] == "focused_preflight", (
            focused_only_result
        )
        assert focused_only_result["status"] == "READY", focused_only_result
        assert focused_only_result["acceptance"] is False, focused_only_result
        assert focused_only_result["project_full_executed"] is False, (
            focused_only_result
        )
        assert focused_only_result["verification_isolation"]["success"] is True, (
            focused_only_result
        )
        assert focused_only_result["verification_isolation"][
            "cleanup_success"
        ] is True, focused_only_result
        assert _status(root) == before, (_status(root), before)
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        original_resolve = smell_bridge._resolve
        original_checkpoint_context = smell_bridge._checkpoint_context
        original_run_build_test_guard = smell_bridge.run_build_test_guard
        try:
            smell_bridge._resolve = lambda _args: config
            smell_bridge._checkpoint_context = lambda *_args, **_kwargs: (
                None,
                {"baseline_project_commit": baseline_commit},
            )
            smell_bridge.run_build_test_guard = _unexpected_full_during_focused
            focused_command_result = smell_bridge.cmd_verify(
                SimpleNamespace(
                    guard_progress_only=False,
                    focused_preflight_only=True,
                    smell_evidence="",
                    baseline_seal="",
                )
            )
        finally:
            smell_bridge._resolve = original_resolve
            smell_bridge._checkpoint_context = original_checkpoint_context
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert focused_command_result["status"] == "READY", focused_command_result
        assert focused_command_result["schema_version"] == (
            "smell.focused-preflight.decision/v1"
        ), focused_command_result
        assert focused_command_result["project_full_executed"] is False, (
            focused_command_result
        )
        assert focused_command_result["verification_isolation"]["success"] is True, (
            focused_command_result
        )
        focused_command_json = json.dumps(focused_command_result)
        assert '"output"' not in focused_command_json, focused_command_result
        assert len(focused_command_json.encode("utf-8")) < (
            smell_bridge.DECISION_MAX_BYTES
        ), focused_command_result
        huge_focused_decision = smell_bridge._focused_preflight_decision_payload({
            "type": "focused_preflight",
            "success": False,
            "status": "FAILED",
            "message": "focused failure",
            "execution": {
                "success": False,
                "returncode": 17,
                "summary_text": "compiler failed",
                "output": "X" * (smell_bridge.DECISION_MAX_BYTES * 2),
            },
        })
        huge_focused_json = json.dumps(huge_focused_decision)
        assert '"output"' not in huge_focused_json, huge_focused_decision
        assert len(huge_focused_json.encode("utf-8")) < (
            smell_bridge.DECISION_MAX_BYTES
        ), huge_focused_decision
        assert _status(root) == before, (_status(root), before)

        original_run_build_test_guard = smell_bridge.run_build_test_guard
        full_calls_after_failed_preflight: list[bool] = []

        def _unexpected_full_after_failed_preflight(*_args, **_kwargs):
            full_calls_after_failed_preflight.append(True)
            raise AssertionError("failed focused preflight must stop before project_full")

        try:
            smell_bridge.run_build_test_guard = _unexpected_full_after_failed_preflight
            failed_preflight_result = smell_bridge._run_project_full_in_fresh_worktree(
                replace(
                    config,
                    focused_preflight=CommandConfig(command="exit 9"),
                ),
                snapshot,
            )
        finally:
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert full_calls_after_failed_preflight == [], full_calls_after_failed_preflight
        assert failed_preflight_result["reason"] == "FOCUSED_PREFLIGHT_FAILED", (
            failed_preflight_result
        )
        assert failed_preflight_result["project_full_executed"] is False, (
            failed_preflight_result
        )
        assert failed_preflight_result["focused_preflight"]["status"] == "FAILED", (
            failed_preflight_result
        )
        assert failed_preflight_result["verification_isolation"]["cleanup_success"] is True, (
            failed_preflight_result
        )

        unresolved = dict(snapshot)
        unresolved["base_commit"] = "missing-frozen-base"
        unresolved_result = smell_bridge._run_project_full_in_fresh_worktree(
            config,
            unresolved,
        )
        assert unresolved_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            unresolved_result
        )
        assert unresolved_result["verification_isolation"]["stage"] == (
            "resolve_base_commit"
        ), unresolved_result

        malformed = dict(snapshot)
        malformed["diff"] = {
            "returncode": 0,
            "stdout": "this is not a Git patch\n",
            "stderr": "",
        }
        malformed_result = smell_bridge._run_project_full_in_fresh_worktree(
            config,
            malformed,
        )
        assert malformed_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            malformed_result
        )
        assert malformed_result["verification_isolation"]["stage"] == (
            "apply_snapshot"
        ), malformed_result

        original_snapshot_project = smell_bridge._snapshot_project
        original_resolve = smell_bridge._resolve
        original_checkpoint_context = smell_bridge._checkpoint_context
        original_run_smell_guards = smell_bridge.run_smell_guards
        original_run_build_test_guard = smell_bridge.run_build_test_guard
        unexpected_guard_calls: list[bool] = []

        def _unexpected_guard(*_args, **_kwargs):
            unexpected_guard_calls.append(True)
            raise AssertionError("malformed snapshot must not run build/test")

        try:
            smell_bridge._snapshot_project = lambda *_args, **_kwargs: malformed
            smell_bridge._resolve = lambda _args: config
            smell_bridge._checkpoint_context = lambda *_args: (
                None,
                {
                    "baseline_project_commit": baseline_commit,
                    "test_changes": {
                        "allow_test_changes": True,
                        "success": True,
                    },
                },
            )
            smell_bridge.run_smell_guards = lambda *_args, **_kwargs: []
            smell_bridge.run_build_test_guard = _unexpected_guard
            malformed_verify = smell_bridge.cmd_verify(
                SimpleNamespace(
                    **{
                        **vars(_verify_args(fixture / "artifacts-malformed")),
                        "snapshot": False,
                    }
                )
            )
        finally:
            smell_bridge._snapshot_project = original_snapshot_project
            smell_bridge._resolve = original_resolve
            smell_bridge._checkpoint_context = original_checkpoint_context
            smell_bridge.run_smell_guards = original_run_smell_guards
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert unexpected_guard_calls == [], unexpected_guard_calls
        assert malformed_verify["accepted"] is False, malformed_verify
        assert malformed_verify["status"] == "FINAL_VERIFY_INFRA_FAILED", (
            malformed_verify
        )
        assert malformed_verify["build_test_guard"]["verification_isolation"][
            "stage"
        ] == "apply_snapshot", malformed_verify
        assert malformed_verify["failure_pack"]["failure_category"] == (
            "FINAL_VERIFY_INFRA_FAILED"
        ), malformed_verify["failure_pack"]
        assert malformed_verify["failure_pack"]["retryable"] is False, (
            malformed_verify["failure_pack"]
        )
        assert malformed_verify["failure_pack"]["repair_contract"][
            "repair_agent_may_edit"
        ] is False, malformed_verify["failure_pack"]
        assert _status(root) == before, (_status(root), before)

        outside_config = replace(config, cwd=fixture / "outside-project")
        original_run_build_test_guard = smell_bridge.run_build_test_guard
        fallback_calls: list[bool] = []

        def _unexpected_fallback(*_args, **_kwargs):
            fallback_calls.append(True)
            raise AssertionError("invalid rebase must not run or fallback")

        try:
            smell_bridge.run_build_test_guard = _unexpected_fallback
            outside_result = smell_bridge._run_project_full_in_fresh_worktree(
                outside_config,
                snapshot,
            )
        finally:
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert fallback_calls == [], fallback_calls
        assert outside_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            outside_result
        )
        assert outside_result["verification_isolation"]["stage"] == (
            "resolve_verification_root"
        ), outside_result
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        try:
            smell_bridge.run_build_test_guard = _unexpected_fallback
            raised_result = smell_bridge._run_project_full_in_fresh_worktree(
                config,
                snapshot,
            )
        finally:
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert fallback_calls == [True], fallback_calls
        assert raised_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", raised_result
        assert raised_result["verification_isolation"]["stage"] == (
            "run_build_test_guard"
        ), raised_result
        assert raised_result["verification_isolation"]["cleanup_success"] is True
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        original_run_git = smell_bridge._run_git

        def _report_cleanup_failure(
            args: list[str],
            cwd: Path,
            *,
            deadline_monotonic: float | None = None,
        ):
            if args[:3] == ["worktree", "remove", "--force"]:
                return {
                    "returncode": 1,
                    "stdout": "",
                    "stderr": "fixture cleanup report failure",
                }
            return original_run_git(
                args,
                cwd,
                deadline_monotonic=deadline_monotonic,
            )

        try:
            smell_bridge._run_git = _report_cleanup_failure
            cleanup_result = smell_bridge._run_project_full_in_fresh_worktree(
                config,
                snapshot,
            )
        finally:
            smell_bridge._run_git = original_run_git
        assert cleanup_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            cleanup_result
        )
        assert cleanup_result["verification_isolation"]["stage"] == (
            "cleanup_worktree"
        ), cleanup_result
        assert cleanup_result["verification_isolation"]["cleanup_success"] is False
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        original_run_git = smell_bridge._run_git

        def _fail_worktree_add(
            args: list[str],
            cwd: Path,
            *,
            deadline_monotonic: float | None = None,
        ):
            if args[:3] == ["worktree", "add", "--detach"]:
                return {
                    "returncode": 128,
                    "stdout": "",
                    "stderr": "fixture worktree creation failure",
                }
            return original_run_git(
                args,
                cwd,
                deadline_monotonic=deadline_monotonic,
            )

        try:
            smell_bridge._run_git = _fail_worktree_add
            create_result = smell_bridge._run_project_full_in_fresh_worktree(
                config,
                snapshot,
            )
        finally:
            smell_bridge._run_git = original_run_git
        assert create_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            create_result
        )
        assert create_result["verification_isolation"]["stage"] == (
            "create_worktree"
        ), create_result
        assert create_result["verification_isolation"]["cleanup_success"] is True
        assert _status(root) == before, (_status(root), before)

        original_run_git = smell_bridge._run_git

        def _partially_register_then_fail(
            args: list[str],
            cwd: Path,
            *,
            deadline_monotonic: float | None = None,
        ):
            result = original_run_git(
                args,
                cwd,
                deadline_monotonic=deadline_monotonic,
            )
            if args[:3] == ["worktree", "add", "--detach"]:
                assert result["returncode"] == 0, result
                return {
                    **result,
                    "returncode": 128,
                    "stderr": "fixture failure after worktree registration",
                }
            return result

        try:
            smell_bridge._run_git = _partially_register_then_fail
            partial_create_result = (
                smell_bridge._run_project_full_in_fresh_worktree(
                    config,
                    snapshot,
                )
            )
        finally:
            smell_bridge._run_git = original_run_git
        assert partial_create_result["reason"] == "FINAL_VERIFY_INFRA_FAILED", (
            partial_create_result
        )
        assert partial_create_result["verification_isolation"]["stage"] == (
            "create_worktree"
        ), partial_create_result
        assert partial_create_result["verification_isolation"][
            "cleanup_success"
        ] is True, partial_create_result
        assert _run(root, "git", "worktree", "list", "--porcelain") == (
            worktrees_before
        )

        java_config = replace(config, language="java")
        candidate_authored_binary = root / "tests/candidate-authored.bin"
        _write(root, "tests/candidate-authored.bin", "candidate fixture\n")
        generated_binary = root / "tests/generated/open-nlp-model.bin"
        original_snapshot_project = smell_bridge._snapshot_project
        original_resolve = smell_bridge._resolve
        original_checkpoint_context = smell_bridge._checkpoint_context
        original_run_smell_guards = smell_bridge.run_smell_guards
        original_run_build_test_guard = smell_bridge.run_build_test_guard
        direct_roots: list[Path] = []

        def _direct_guard(resolved, **_kwargs):
            direct_roots.append(Path(resolved.project_root))
            generated_binary.parent.mkdir(parents=True, exist_ok=True)
            generated_binary.write_bytes(b"verification output\n")
            return {
                "type": "build_test",
                "success": True,
                "message": "fixture direct verification",
                "verification_mode": resolved.verification_mode,
                "build_source": "fixture",
                "test_source": "fixture",
                "sample_test_source": "",
                "test_location": "",
                "test_command_hash": "",
                "details": {
                    "build": {"success": True, "status": "ok"},
                    "test": {"success": True, "status": "ok"},
                    "sample_test": None,
                },
            }

        try:
            smell_bridge._snapshot_project = lambda *_args, **_kwargs: (
                _ for _ in ()
            ).throw(
                AssertionError(
                    "direct sample verification must not force a fresh snapshot"
                )
            )
            smell_bridge._resolve = lambda _args: java_config
            smell_bridge._checkpoint_context = lambda *_args: (
                None,
                {
                    "baseline_project_commit": baseline_commit,
                    "test_changes": {
                        "allow_test_changes": True,
                        "success": True,
                    },
                },
            )
            smell_bridge.run_smell_guards = lambda *_args, **_kwargs: []
            smell_bridge.run_build_test_guard = _direct_guard
            java_verify = smell_bridge.cmd_verify(
                SimpleNamespace(
                    **{
                        **vars(_verify_args(fixture / "artifacts-java")),
                        "snapshot": False,
                    }
                )
            )
            direct_sample_verifies = {}
            direct_generated_remaining = {}
            for language in ("java", "python", "c", "cpp"):
                smells = (
                    sorted(CHECKPOINT_SMELLS)
                    if language == "java"
                    else sorted(CHECKPOINT_SMELLS - {"refused_bequest"})
                )
                for smell in smells:
                    direct_sample_config = replace(
                        config,
                        language=language,
                        smell=smell,
                        verification_mode="sample_optimized",
                    )
                    smell_bridge._resolve = (
                        lambda _args, value=direct_sample_config: value
                    )
                    route = (language, smell)
                    direct_sample_verifies[route] = smell_bridge.cmd_verify(
                        SimpleNamespace(
                            **{
                                **vars(
                                    _verify_args(
                                        fixture
                                        / f"artifacts-{language}-{smell}-sample"
                                    )
                                ),
                                "snapshot": False,
                            }
                        )
                    )
                    direct_generated_remaining[route] = generated_binary.exists()
                    if generated_binary.exists():
                        generated_binary.unlink()
        finally:
            smell_bridge._snapshot_project = original_snapshot_project
            smell_bridge._resolve = original_resolve
            smell_bridge._checkpoint_context = original_checkpoint_context
            smell_bridge.run_smell_guards = original_run_smell_guards
            smell_bridge.run_build_test_guard = original_run_build_test_guard
        assert java_verify["status"] == "PASS", java_verify
        assert all(
            value["status"] == "PASS"
            for value in direct_sample_verifies.values()
        ), direct_sample_verifies
        assert direct_roots == [root] * (1 + len(direct_sample_verifies)), direct_roots
        assert candidate_authored_binary.read_text(encoding="utf-8") == (
            "candidate fixture\n"
        )
        assert not generated_binary.exists(), generated_binary
        assert not any(direct_generated_remaining.values()), (
            direct_generated_remaining
        )
        java_lifecycle = java_verify["build_test_guard"]["verification_isolation"]
        assert java_lifecycle["contract_version"] == (
            "project-full-direct-output-cleanup/v1"
        ), java_lifecycle
        assert java_lifecycle["mode"] == (
            "runner_checkout_with_output_cleanup"
        ), java_lifecycle
        assert java_lifecycle["success"] is True, java_lifecycle
        assert java_lifecycle["cleanup_success"] is True, java_lifecycle
        for route, verify in direct_sample_verifies.items():
            lifecycle = verify["build_test_guard"]["verification_isolation"]
            assert lifecycle["contract_version"] == (
                "direct-verification-output-cleanup/v1"
            ), (route, lifecycle)
            assert lifecycle["mode"] == (
                "runner_checkout_with_output_cleanup"
            ), (route, lifecycle)
            assert lifecycle["success"] is True, (route, lifecycle)
            assert lifecycle["cleanup_success"] is True, (route, lifecycle)
            assert verify["project_full_executed"] is False, (route, verify)

    print(
        "verification worktree self-check passed: consecutive project_full "
        "isolation; 41 Java/Python/C/C++ direct language-smell routes clean "
        "sample outputs; legal untracked source preservation; resolve/create/"
        "apply fail closed"
    )


if __name__ == "__main__":
    main()
