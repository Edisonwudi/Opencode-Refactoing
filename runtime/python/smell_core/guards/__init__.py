"""Checkpoint-backed smell guards and build/test verification."""
from __future__ import annotations

import json
import os
import re
import hashlib
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

from ..config import CommandConfig, ResolvedRunConfig, interpolate_command_text
from ..checkpoint_contract import checkpoint_gate_result
from ..loop_policy import CHECKPOINT_SMELLS
from ..java_test_attestation_runner import (
    ATTESTATION_ADAPTER_ID,
    ATTESTATION_SCHEMA,
)
from ..java_test_evidence import (
    declared_java_test_sources,
    prepare_java_sample_test_command,
    reset_java_sample_test_evidence,
)
from .context import GuardRunContext


SAMPLE_DEADLINE_EPOCH_MS_ENV = "SMELL_SAMPLE_DEADLINE_EPOCH_MS"
COMMAND_TERMINATE_GRACE_SECONDS = 1.0
COMMAND_KILL_WAIT_SECONDS = 1.0
COMMAND_OUTPUT_DRAIN_SECONDS = 1.0


SUMMARY_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"BUILD FAILURE",
        r"FAILURE",
        r"There are test failures",
        r"Tests run:\s*\d+",
        r"Failed tests:",
        r"Exception",
        r"error:",
    ]
]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
FAILED_TEST_RE = re.compile(r"^\s*(?P<test>.+\s>\s.+)\s+FAILED\s*$")
MAVEN_TEST_FAILURE_RE = re.compile(
    r"^\[ERROR\]\s+(?P<test>[A-Za-z0-9_.$]+(?:Test|IT)[A-Za-z0-9_.$]*\.[^\s]+.*(?:»|:).*)$"
)
MAVEN_JAVAC_DIAGNOSTIC_RE = re.compile(
    r"^\[ERROR\]\s+(?P<file>.+?\.java):\[(?P<line>\d+),(?P<column>\d+)\]\s+(?P<message>.+)$"
)
PLAIN_JAVAC_DIAGNOSTIC_RE = re.compile(
    r"^(?P<file>.+?\.java):(?P<line>\d+):\s+(?P<message>.+)$"
)
JAVAC_CONTEXT_PREFIXES = (
    "需要:",
    "找到:",
    "原因:",
    "符号:",
    "位置:",
    "方法 ",
    "required:",
    "found:",
    "reason:",
    "symbol:",
    "location:",
    "method ",
    "class ",
)
CRITICAL_FAILURE_PATTERNS = [
    re.compile(pattern)
    for pattern in [
        r"\b(?:NoSuchMethodException|NoSuchMethodError|ClassNotFoundException)\b",
        r"\b(?:AssertionError|ComparisonFailure)\b",
        r"\b(?:NullPointerException|IllegalArgumentException|IllegalStateException)\b",
        r"\bCompilation failed\b",
        r"\berror:",
        r"错误:",
        r"^\s*Caused by:\s+",
    ]
]

GRADLE_COMMAND_RE = re.compile(
    r"(?<![\w./-])"
    r"(?P<launcher>(?:\./)?gradlew(?:\.bat)?|gradle)"
    r"(?![\w.-])"
    r"(?P<body>(?:\\\r?\n|[^\n;&|])*)"
)
GRADLE_TEST_TASK_RE = re.compile(
    r"(?<!\S)"
    r"(?P<task>(?:(?::[A-Za-z0-9_.-]+)+:test|:test|test))"
    r"(?=\s|$)"
)
JAVA_NATIVE_TEST_REPORT_DIRS = {
    "failsafe-reports",
    "surefire-reports",
    "test-reports",
    "test-results",
}


def _validate_java_smell_guard_contract(
    config: ResolvedRunConfig,
) -> List[Dict[str, str]]:
    if str(getattr(config, "language", "")).strip().lower() != "java":
        return []
    violations: List[Dict[str, str]] = []
    smell = str(getattr(config, "smell", "")).strip()
    profile = getattr(config, "profile", None)
    guards = list(getattr(profile, "guards", []) or [])
    if len(guards) != 1:
        violations.append({
            "code": "JAVA_GUARD_COUNT_INVALID",
            "message": f"Java requires exactly one smell guard; configured {len(guards)}.",
        })
    else:
        guard_type = str(guards[0].get("type", "")).strip()
        if not smell or guard_type != smell:
            violations.append({
                "code": "JAVA_GUARD_SMELL_MISMATCH",
                "message": (
                    f"Java guard type '{guard_type}' must equal configured smell '{smell}'."
                ),
            })
    return violations


def validate_java_strict_verification_contract(
    config: ResolvedRunConfig,
) -> List[Dict[str, str]]:
    """Return Java-only configuration violations for formal verification.

    This validation intentionally lives below the bridge so direct Python
    callers cannot obtain a Java PASS by omitting a smell guard, disabling a
    build phase, or relying on ``_run_command_config``'s generic skipped result.
    Non-Java configurations retain their existing behavior.
    """
    if str(getattr(config, "language", "")).strip().lower() != "java":
        return []

    violations = _validate_java_smell_guard_contract(config)

    defaults = getattr(config, "defaults", None)
    if getattr(defaults, "run_build", None) is not True:
        violations.append({
            "code": "JAVA_BUILD_DISABLED",
            "message": "Java strict verification requires defaults.run_build=true.",
        })
    if getattr(defaults, "run_tests", None) is not True:
        violations.append({
            "code": "JAVA_TESTS_DISABLED",
            "message": "Java strict verification requires defaults.run_tests=true.",
        })

    for phase, command_config, code in (
        ("build", getattr(config, "build", None), "JAVA_BUILD_COMMAND_MISSING"),
        ("test", getattr(config, "test", None), "JAVA_TEST_COMMAND_MISSING"),
    ):
        command = str(getattr(command_config, "command", "") or "").strip()
        script = str(getattr(command_config, "script", "") or "").strip()
        if not command and not script:
            violations.append({
                "code": code,
                "message": f"Java strict verification requires a non-empty {phase} command or script.",
            })
    sample_test = getattr(config, "sample_test", None)
    sample_command = str(getattr(sample_test, "command", "") or "").strip()
    sample_script = str(getattr(sample_test, "script", "") or "").strip()
    if (
        str(getattr(config, "verification_mode", "") or "").strip()
        == "sample_optimized"
        and not sample_command
        and not sample_script
    ):
        violations.append({
            "code": "JAVA_SAMPLE_TEST_COMMAND_MISSING",
            "message": (
                "Java sample_optimized verification requires a sample test command."
            ),
        })
    return violations


def _java_verification_contract_failure(
    config: ResolvedRunConfig,
    result_type: str,
    violations: List[Dict[str, str]],
    *,
    reason: str = "JAVA_VERIFICATION_CONTRACT_INVALID",
    outcome: str = "",
) -> Dict[str, object]:
    codes = ", ".join(item["code"] for item in violations)
    result: Dict[str, object] = {
        "type": result_type,
        "success": False,
        "reason": reason,
        "message": f"Java strict verification contract is invalid: {codes}.",
        "details": {
            "detector": "java_strict_verification_contract",
            "reason": reason,
            "smell": str(getattr(config, "smell", "") or ""),
            "violations": violations,
        },
    }
    if outcome:
        result["outcome"] = outcome
        result["details"]["outcome"] = outcome
    return result


def run_smell_guards(config: ResolvedRunConfig, context: Optional[GuardRunContext] = None) -> List[Dict[str, object]]:
    smell_config_violations = _validate_java_smell_guard_contract(config)
    if smell_config_violations:
        return [
            _java_verification_contract_failure(
                config,
                str(getattr(config, "smell", "") or "java_smell_guard"),
                smell_config_violations,
                reason="JAVA_GUARD_CONTRACT_INVALID",
                outcome="unresolved",
            )
        ]

    outcomes: List[Dict[str, object]] = []
    for guard in config.profile.guards:
        guard_type = str(guard.get("type", "")).strip()

        if guard_type in CHECKPOINT_SMELLS:
            checkpoint_matches = (
                context is not None
                and context.checkpoint_required
                and context.checkpoint_smell == guard_type
                and str(getattr(config, "smell", "") or "").strip() == guard_type
            )
            if not checkpoint_matches:
                checkpoint = {
                    "required": False,
                    "reason": "baseline_checkpoint_missing",
                }
            else:
                checkpoint = context.checkpoint

            checkpoint_failure = checkpoint_gate_result(guard_type, checkpoint)
            if checkpoint_failure is not None:
                outcomes.append(checkpoint_failure)
            else:
                outcomes.append({
                    "type": guard_type,
                    "success": True,
                    "outcome": "passed",
                    "message": (
                        f"{guard_type} resolved: the frozen target-Guard finding is absent."
                    ),
                    "details": {
                        "guard": "checkpoint_contract",
                        "outcome": "passed",
                        "checkpoint_id": checkpoint.get("checkpoint_id"),
                        "guard_contract": checkpoint.get("guard_contract"),
                        "current_metrics": checkpoint.get("current_metrics"),
                        "metric_delta": checkpoint.get("delta"),
                    },
                })
            continue

        outcomes.append(
            {
                "type": guard_type or "unknown",
                "success": False,
                "outcome": "unresolved",
                "message": f"Unknown guard type '{guard_type}'.",
                "details": {
                    "reason": "GUARD_TYPE_UNKNOWN",
                    "outcome": "unresolved",
                },
            }
        )
    return outcomes


def _has_command_config(config: CommandConfig) -> bool:
    return bool(
        str(getattr(config, "command", "") or "").strip()
        or str(getattr(config, "script", "") or "").strip()
    )


def _resolved_verification_cwd(config: ResolvedRunConfig) -> Path:
    value = getattr(config, "verification_cwd", None) or getattr(
        config, "cwd", None
    )
    if value is None:
        raise ValueError("Resolved verification configuration is missing verification_cwd")
    return Path(value)


def _sample_test_cwd(config: ResolvedRunConfig) -> Path:
    # Command provenance is audit metadata, not an execution-directory
    # selector.  Every verification phase consumes the controller-resolved
    # project build root unless its immutable command plan says otherwise.
    return _resolved_verification_cwd(config)


def run_build_test_guard(
    config: ResolvedRunConfig,
    *,
    require_test_execution: bool = False,
) -> Dict[str, object]:
    metadata = _verification_metadata(config)
    strict_violations = validate_java_strict_verification_contract(config)
    if strict_violations:
        failure = _java_verification_contract_failure(
            config,
            "build_test",
            strict_violations,
        )
        details = dict(failure.get("details") or {})
        details.update({"build": None, "test": None, "sample_test": None})
        return {**failure, **metadata, "details": details}
    build_result = None
    test_result = None
    sample_test_result = None
    if config.defaults.run_build:
        build_result = _run_command_config(
            config.build,
            cwd=_resolved_verification_cwd(config),
            env=config.env,
            label="build",
            project_root=config.project_root,
            source=config.build_source,
            timeout_seconds=config.defaults.shell_timeout,
        )
        if not build_result["success"]:
            return {
                "type": "build_test",
                "success": False,
                "message": f"Build failed. {build_result['summary_text']}",
                **metadata,
                "details": {
                    "build": build_result,
                    "test": None,
                    "sample_test": None,
                },
            }
    if require_test_execution and not config.defaults.run_tests:
        test_result = {
            "label": "test",
            "success": False,
            "status": "test_not_executed",
            "returncode": None,
            "command": "",
            "script": "",
            "cwd": str(_resolved_verification_cwd(config)),
            "source": config.test_source,
            "summary": [],
            "failure_highlights": [
                "Fresh test execution is required, but defaults.run_tests is false."
            ],
            "diagnostics": [],
            "tail": [],
            "summary_text": (
                "Fresh test execution is required, but test execution is disabled."
            ),
            "output": "",
        }
        return {
            "type": "build_test",
            "success": False,
            "reason": "TEST_EXECUTION_DISABLED",
            "message": str(test_result["summary_text"]),
            **metadata,
            "details": {
                "build": build_result,
                "test": test_result,
                "sample_test": None,
            },
        }
    if config.defaults.run_tests:
        test_cwd = (
            _sample_test_cwd(config)
            if config.verification_mode == "sample_optimized"
            else _resolved_verification_cwd(config)
        )
        fresh_execution_required = bool(
            config.verification_mode == "sample_optimized"
            or require_test_execution
        )
        test_command = config.test
        test_evidence_adapter = None
        java_verification = (
            str(getattr(config, "language", "") or "").strip().lower()
            == "java"
        )
        reports_reset = False
        if java_verification and fresh_execution_required:
            _reset_java_native_test_reports(config.project_root)
            reports_reset = True
        if java_verification and config.verification_mode == "sample_optimized":
            reset_java_sample_test_evidence(config.project_root)
            test_command, test_evidence_adapter = prepare_java_sample_test_command(
                config
            )
        test_started_ns = time.time_ns()
        test_result = _run_command_config(
            test_command,
            cwd=test_cwd,
            env=config.env,
            label="test",
            project_root=config.project_root,
            source=config.test_source,
            force_fresh_test_execution=fresh_execution_required,
            timeout_seconds=config.defaults.shell_timeout,
        )
        if test_evidence_adapter is not None:
            test_result["evidence_adapter"] = test_evidence_adapter
        if not test_result["success"]:
            if (
                config.language in {"c", "cpp"}
                and config.smell == "feature_envy"
                and test_result["status"] == "fail"
            ):
                failures = _extract_ctest_failure_highlights(test_result["output"])
                if config.language == "c":
                    failed_rows = _extract_c_test_failure_rows(test_result["output"])
                    previous = test_result["summary_text"]
                    if failed_rows and previous and not re.match(
                        r"^(?:PASS(?:ED)?|OK|SKIP(?:PED)?)\b", previous
                    ):
                        # Retain existing cause details alongside the named
                        # failure, but do not re-promote a passing test record.
                        failed_rows = _dedupe_lines(failed_rows[:2] + [previous])
                    failures = (
                        _extract_c_assertion_failures(test_result["output"])
                        + failures
                        + failed_rows
                    )
                if failures:
                    test_result["summary_text"] = " | ".join(failures[:3])
                    test_result["failure_highlights"] = _dedupe_lines(
                        failures + test_result["failure_highlights"]
                    )[:12]
                    test_result["summary"] = _dedupe_lines(
                        failures + test_result["summary"]
                    )[:8]
            message = f"Tests failed. {test_result['summary_text']}"
            if config.verification_mode == "sample_optimized":
                message = f"Sample test failed. {test_result['summary_text']}"
            return {
                "type": "build_test",
                "success": False,
                "message": message,
                **metadata,
                "details": {
                    "build": build_result,
                    "test": test_result,
                    "sample_test": None,
                },
            }
        if config.verification_mode == "sample_optimized" or require_test_execution:
            execution = (
                _sample_test_execution_evidence(
                    config,
                    test_started_ns,
                    reports_reset=reports_reset,
                )
                if (
                    config.verification_mode == "sample_optimized"
                    and str(config.sample_test_location or "").strip()
                )
                else _project_test_execution_evidence(
                    config,
                    test_started_ns,
                    test_result,
                    reports_reset=reports_reset,
                )
            )
            test_result["execution_evidence"] = execution
            if not execution["success"]:
                test_result["success"] = False
                test_result["status"] = "test_not_executed"
                test_result["failure_highlights"] = [
                    str(execution["message"])
                ]
                test_result["summary_text"] = str(execution["message"])
                return {
                    "type": "build_test",
                    "success": False,
                    "message": (
                        "Declared test execution failed. "
                        f"{execution['message']}"
                    ),
                    **metadata,
                    "details": {
                        "build": build_result,
                        "test": test_result,
                        "sample_test": None,
                    },
                }
        if (
            str(getattr(config, "language", "")).strip().lower() == "java"
            and config.verification_mode == "project_full"
            and _has_command_config(config.sample_test)
        ):
            reset_java_sample_test_evidence(config.project_root)
            _reset_java_native_test_reports(config.project_root)
            sample_test_started_ns = time.time_ns()
            sample_test_command, evidence_adapter = (
                prepare_java_sample_test_command(config)
            )
            sample_test_result = _run_command_config(
                sample_test_command,
                cwd=_sample_test_cwd(config),
                env=config.env,
                label="sample_test",
                project_root=config.project_root,
                source=str(getattr(config, "sample_test_source", "") or ""),
                force_fresh_test_execution=True,
                timeout_seconds=config.defaults.shell_timeout,
            )
            sample_test_result["evidence_adapter"] = evidence_adapter
            if not sample_test_result["success"]:
                return {
                    "type": "build_test",
                    "success": False,
                    "message": (
                        "Sample test failed. "
                        f"{sample_test_result['summary_text']}"
                    ),
                    **metadata,
                    "details": {
                        "build": build_result,
                        "test": test_result,
                        "sample_test": sample_test_result,
                    },
                }
            sample_execution = (
                _sample_test_execution_evidence(
                    config,
                    sample_test_started_ns,
                    reports_reset=True,
                )
                if str(config.sample_test_location or "").strip()
                else _project_test_execution_evidence(
                    config,
                    sample_test_started_ns,
                    sample_test_result,
                )
            )
            sample_test_result["execution_evidence"] = sample_execution
            if not sample_execution["success"]:
                sample_test_result["success"] = False
                sample_test_result["status"] = "test_not_executed"
                sample_test_result["failure_highlights"] = [
                    str(sample_execution["message"])
                ]
                sample_test_result["summary_text"] = str(
                    sample_execution["message"]
                )
                return {
                    "type": "build_test",
                    "success": False,
                    "message": (
                        "Declared sample test execution failed. "
                        f"{sample_execution['message']}"
                    ),
                    **metadata,
                    "details": {
                        "build": build_result,
                        "test": test_result,
                        "sample_test": sample_test_result,
                    },
                }
    return {
        "type": "build_test",
        "success": True,
        "message": _build_success_message(
            build_result,
            test_result,
            sample_test_result,
        ),
        **metadata,
        "details": {
            "build": build_result,
            "test": test_result,
            "sample_test": sample_test_result,
        },
    }


def run_focused_preflight(config: ResolvedRunConfig) -> Dict[str, object]:
    """Run a declared bounded preflight without accepting the sample.

    The command runs in the caller's project root, so a fresh project-full
    worktree can reuse its compiler outputs for the immediately following full
    build. Any focused test or behavior probe is a gate only: its evidence and
    result are never reused for final acceptance.
    """
    command = config.focused_preflight
    common: Dict[str, object] = {
        "schema_version": 1,
        "type": "focused_preflight",
        "acceptance": False,
        "project_full_executed": False,
        "cache_scope": "compiler_outputs_only",
        "test_result_reused": False,
        "pass_reused": False,
    }
    if not command.command and not command.script:
        return {
            **common,
            "success": True,
            "status": "NOT_APPLICABLE",
            "message": "No focused preflight is declared for this project.",
            "execution": None,
        }
    execution = _run_command_config(
        command,
        cwd=_resolved_verification_cwd(config),
        env=config.env,
        label="focused_preflight",
        project_root=config.project_root,
        source="project_manifest",
        timeout_seconds=config.defaults.shell_timeout,
    )
    ready = bool(execution["success"])
    return {
        **common,
        "success": ready,
        "status": "READY" if ready else "FAILED",
        "message": (
            "Focused preflight is ready; final project verification "
            "has not run."
            if ready
            else f"Focused preflight failed. {execution['summary_text']}"
        ),
        "execution": execution,
    }


def _verification_metadata(config: ResolvedRunConfig) -> Dict[str, object]:
    return {
        "verification_mode": config.verification_mode,
        "verification_command_source": str(
            getattr(config, "verification_command_source", "") or ""
        ),
        "verification_cwd": str(_resolved_verification_cwd(config)),
        "build_source": config.build_source,
        "test_source": config.test_source,
        "test_location": config.sample_test_location,
        "test_command_hash": _command_hash(config.sample_test_command),
        "sample_test_source": (
            str(getattr(config, "sample_test_source", "") or "")
            if str(config.sample_test_command or "").strip()
            else ""
        ),
    }


def _command_hash(command: str) -> str:
    text = str(command or "").strip()
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sample_test_execution_evidence(
    config: ResolvedRunConfig,
    started_ns: int,
    *,
    reports_reset: bool = False,
) -> Dict[str, object]:
    """Require native evidence for every explicitly declared Java test class.

    JUnit tests must produce a fresh non-empty XML report. A direct Java main
    test must produce a fresh attestation written only after that class exits
    successfully in its own JVM. Main executions are counted separately from
    JUnit tests; they are never represented as invented test cases.
    """
    locations = [
        part.strip()
        for part in str(config.sample_test_location or "").split(";")
        if part.strip() and Path(part.strip()).stem
    ]
    if not locations:
        return {
            "success": False,
            "message": "Pinned sample test location does not identify a test class.",
            "test_class": "",
            "test_classes": [],
            "classes": [],
            "executed_test_classes": [],
            "missing_test_classes": [],
            "reports": [],
            "tests": 0,
            "skipped": 0,
            "executions": 0,
        }

    entries: List[Dict[str, object]] = [
        {
            "location": location,
            "test_class": Path(location).stem,
            "declared_class": "",
            "source": None,
        }
        for location in locations
    ]
    try:
        declared_sources, source_error = declared_java_test_sources(config)
    except (AttributeError, OSError, ValueError):
        declared_sources, source_error = {}, "source_context_unavailable"
    if not source_error and len(declared_sources) == len(entries):
        for entry, (declared_class, source) in zip(
            entries,
            declared_sources.items(),
        ):
            entry["declared_class"] = declared_class
            entry["source"] = source

    test_classes = [str(entry["test_class"]) for entry in entries]
    fresh_reports = _fresh_test_reports(
        config.project_root,
        started_ns,
        reports_reset=reports_reset,
    )
    attestations, invalid_attestations = _fresh_main_attestations(
        config,
        started_ns,
        declared_sources,
    )

    classes: List[Dict[str, object]] = []
    for entry in entries:
        test_class = str(entry["test_class"])
        declared_class = str(entry["declared_class"] or "")
        class_reports: List[str] = []
        class_executed = 0
        class_skipped = 0
        for report, root in fresh_reports:
            suite_names = [str(root.attrib.get("name") or "")]
            suite_names.extend(
                str(case.attrib.get("classname") or "")
                for case in root.findall(".//testcase")
            )
            if declared_class:
                matched = any(
                    name == declared_class or name.startswith(f"{declared_class}$")
                    for name in suite_names
                    if name
                )
            else:
                simple_names = {
                    name.rsplit(".", 1)[-1]
                    for name in suite_names
                    if name
                }
                matched = any(
                    name == test_class or name.startswith(f"{test_class}$")
                    for name in simple_names
                )
            if not matched:
                continue
            tests = _junit_report_count(root, "tests", "testcase")
            skipped = _junit_report_count(root, "skipped", "skipped")
            disabled = _junit_report_count(root, "disabled", "disabled")
            failures = _junit_report_count(root, "failures", "failure")
            errors = _junit_report_count(root, "errors", "error")
            non_skipped = max(tests - skipped - disabled, 0)
            if non_skipped <= 0 or failures > 0 or errors > 0:
                continue
            class_reports.append(
                str(
                    report.resolve().relative_to(
                        Path(config.project_root).expanduser().resolve()
                    )
                )
            )
            class_executed += non_skipped
            class_skipped += skipped

        class_attestations = attestations.get(declared_class, [])
        class_executions = sum(
            int(payload.get("executions") or 0)
            for _report, payload in class_attestations
        )
        if class_executed > 0:
            evidence_mode = "xml"
        elif class_executions > 0:
            evidence_mode = "declared_main_attestation"
            class_reports.extend(
                str(
                    report.resolve().relative_to(
                        Path(config.project_root).expanduser().resolve()
                    )
                )
                for report, _payload in class_attestations
            )
        else:
            evidence_mode = ""
        classes.append(
            {
                "test_class": test_class,
                "declared_class": declared_class,
                "success": class_executed > 0 or class_executions > 0,
                "reports": sorted(class_reports),
                "tests": class_executed,
                "skipped": class_skipped,
                "executions": class_executions,
                "evidence_mode": evidence_mode,
            }
        )

    missing = [
        str(item["test_class"])
        for item in classes
        if not bool(item["success"])
    ]
    executed_classes = [
        str(item["test_class"])
        for item in classes
        if bool(item["success"])
    ]
    reports = sorted(
        str(report)
        for item in classes
        for report in item["reports"]  # type: ignore[union-attr]
    )
    executed = sum(int(item["tests"]) for item in classes)
    executions = sum(int(item["executions"]) for item in classes)
    skipped_total = sum(int(item["skipped"]) for item in classes)
    evidence_units = executed + executions
    success = evidence_units > 0 and not missing
    return {
        "success": success,
        "message": (
            f"Pinned sample tests executed {executed} JUnit test(s) and "
            f"{executions} declared main program(s) across "
            f"{len(executed_classes)} declared class(es)"
            + (
                f"; no fresh report for {', '.join(missing)}."
                if missing
                else "."
            )
            if success
            else (
                "Pinned sample test evidence is incomplete; no fresh valid "
                "XML or main attestation for declared class(es): " + ", ".join(missing)
                if evidence_units > 0
                else "Pinned sample test evidence contains no fresh valid XML or "
                "main attestation "
                "for declared class(es): " + ", ".join(missing)
            )
        ),
        "test_class": test_classes[0] if len(test_classes) == 1 else "",
        "test_classes": test_classes,
        "classes": classes,
        "executed_test_classes": executed_classes,
        "missing_test_classes": missing,
        "reports": reports,
        "console_evidence": {},
        "tests": executed,
        "skipped": skipped_total,
        "executions": executions,
        "evidence_units": evidence_units,
        "invalid_attestations": invalid_attestations,
    }


def _fresh_main_attestations(
    config: ResolvedRunConfig,
    started_ns: int,
    declared_sources: Dict[str, Path],
) -> tuple[Dict[str, List[tuple[Path, Dict[str, object]]]], List[Dict[str, str]]]:
    valid: Dict[str, List[tuple[Path, Dict[str, object]]]] = {}
    invalid: List[Dict[str, str]] = []
    root = Path(config.project_root).expanduser().resolve()
    report_root = root / ".smell-artifacts" / "test-attestations"
    if not report_root.is_dir():
        return valid, invalid
    for report in sorted(report_root.glob("ATTEST-*.json")):
        try:
            stat = report.stat()
            if stat.st_mtime_ns < started_ns:
                continue
            if stat.st_size <= 0 or stat.st_size > 64 * 1024:
                raise ValueError("attestation_size_invalid")
            payload = json.loads(report.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("attestation_not_object")
            declared_class = str(payload.get("declared_class") or "")
            source = declared_sources.get(declared_class)
            if source is None:
                raise ValueError("declared_class_not_frozen")
            _validate_main_attestation(
                payload,
                config=config,
                started_ns=started_ns,
                source=source,
            )
            valid.setdefault(declared_class, []).append((report, payload))
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            invalid.append(
                {
                    "report": str(report.relative_to(root)),
                    "reason": str(exc),
                }
            )
    return valid, invalid[:20]


def _validate_main_attestation(
    payload: Dict[str, object],
    *,
    config: ResolvedRunConfig,
    started_ns: int,
    source: Path,
) -> None:
    expected = {
        "schema_version": ATTESTATION_SCHEMA,
        "adapter_id": ATTESTATION_ADAPTER_ID,
        "evidence_kind": "declared_main",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "contract_command_sha256": _command_hash(config.sample_test_command),
        "returncode": 0,
        "executions": 1,
    }
    for field, value in expected.items():
        if payload.get(field) != value:
            raise ValueError(f"{field}_mismatch")

    argv_hash = str(payload.get("argv_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", argv_hash):
        raise ValueError("argv_sha256_invalid")
    for field in ("uid", "euid", "started_ns", "ended_ns"):
        value = payload.get(field)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{field}_invalid")
    if payload["uid"] != os.getuid() or payload["euid"] != os.geteuid():
        raise ValueError("process_identity_mismatch")
    if int(payload["started_ns"]) < started_ns:
        raise ValueError("started_ns_stale")
    if int(payload["ended_ns"]) < int(payload["started_ns"]):
        raise ValueError("ended_ns_invalid")

    cwd_text = str(payload.get("cwd") or "").strip()
    if not cwd_text:
        raise ValueError("cwd_missing")
    cwd = Path(cwd_text).expanduser().resolve()
    project_root = Path(config.project_root).expanduser().resolve()
    try:
        cwd.relative_to(project_root)
    except ValueError as exc:
        raise ValueError("cwd_outside_project") from exc


def _is_java_native_test_report(project_root: Path, report: Path) -> bool:
    try:
        relative = report.relative_to(project_root)
    except ValueError:
        return False
    return any(part in JAVA_NATIVE_TEST_REPORT_DIRS for part in relative.parts)


def _reset_java_native_test_reports(project_root: Path) -> None:
    root = Path(project_root).expanduser().resolve()
    for report in root.rglob("TEST-*.xml"):
        if _is_java_native_test_report(root, report):
            report.unlink()


def _fresh_test_reports(
    project_root: Path,
    started_ns: int,
    *,
    reports_reset: bool = False,
) -> List[tuple[Path, ET.Element]]:
    root = Path(project_root).expanduser().resolve()
    reports: List[tuple[Path, ET.Element]] = []
    for report in root.rglob("TEST-*.xml"):
        try:
            if reports_reset:
                if not _is_java_native_test_report(root, report):
                    continue
            elif report.stat().st_mtime_ns < started_ns:
                continue
            reports.append((report, ET.parse(report).getroot()))
        except (OSError, ET.ParseError):
            continue
    return reports


def _junit_report_count(root: ET.Element, attribute: str, marker: str) -> int:
    structural_count = (
        len(root.findall(".//testcase"))
        if attribute == "tests"
        else len(root.findall(f".//testcase/{marker}"))
    )
    raw_root = root.attrib.get(attribute)
    if raw_root is not None:
        try:
            return max(int(str(raw_root)), structural_count, 0)
        except ValueError:
            pass
    suite_counts: List[int] = []
    for suite in root.findall(".//testsuite"):
        raw_suite = suite.attrib.get(attribute)
        if raw_suite is None:
            continue
        try:
            suite_counts.append(max(int(str(raw_suite)), 0))
        except ValueError:
            continue
    if suite_counts:
        return max(sum(suite_counts), structural_count)
    return structural_count


def _project_test_execution_evidence(
    config: ResolvedRunConfig,
    started_ns: int,
    command_result: Optional[Dict[str, object]] = None,
    *,
    reports_reset: bool = False,
) -> Dict[str, object]:
    """Require fresh non-zero execution when no narrower test is pinned."""
    reports: List[str] = []
    failed_reports: List[str] = []
    executed = 0
    skipped_total = 0
    disabled_total = 0
    for report, root in _fresh_test_reports(
        config.project_root,
        started_ns,
        reports_reset=reports_reset,
    ):
        tests = _junit_report_count(root, "tests", "testcase")
        skipped = _junit_report_count(root, "skipped", "skipped")
        disabled = _junit_report_count(root, "disabled", "disabled")
        failures = _junit_report_count(root, "failures", "failure")
        errors = _junit_report_count(root, "errors", "error")
        skipped_total += skipped
        disabled_total += disabled
        relative_report = str(
            report.relative_to(
                Path(config.project_root).expanduser().resolve()
            )
        )
        if failures > 0 or errors > 0:
            failed_reports.append(relative_report)
            continue
        non_skipped = max(tests - skipped - disabled, 0)
        if non_skipped <= 0:
            continue
        reports.append(relative_report)
        executed += non_skipped

    output = str(command_result.get("output") or "") if isinstance(command_result, dict) else ""
    invocation = ""
    if isinstance(command_result, dict):
        invocation = "\n".join(
            str(command_result.get(field) or "") for field in ("command", "script")
        )
    maven_console_tests = 0
    if re.search(r"(?:^|[\s/])mvn(?:w)?(?:\s|$)|\bmaven\b", invocation):
        for match in re.finditer(
            r"Tests run:\s*(\d+),\s*Failures:\s*0,\s*Errors:\s*0,\s*Skipped:\s*(\d+)",
            output,
        ):
            maven_console_tests += max(
                int(match.group(1)) - int(match.group(2)), 0
            )
    junit_console_tests = 0
    if re.search(r"\b(?:JUnitCore|junit-platform|junit)\b", invocation, re.IGNORECASE):
        junit_match = re.search(r"\bOK\s+\((\d+)\s+tests?\)", output)
        if junit_match:
            junit_console_tests = int(junit_match.group(1))
    console_tests = maven_console_tests + junit_console_tests
    language = str(getattr(config, "language", "") or "").strip().lower()
    pytest_console_tests = (
        _pytest_console_test_count(output) if language == "python" else 0
    )
    unittest_console_tests = (
        _unittest_console_test_count(output) if language == "python" else 0
    )
    ctest_console_tests = (
        _ctest_console_test_count(output) if language in {"c", "cpp"} else 0
    )
    curl_runtests_console_tests = (
        _curl_runtests_console_test_count(invocation, output)
        if language == "c"
        else 0
    )
    redis_native_console_tests = (
        _redis_native_console_test_count(invocation, output)
        if language == "c"
        else 0
    )
    console_tests += (
        pytest_console_tests
        + unittest_console_tests
        + ctest_console_tests
        + curl_runtests_console_tests
        + redis_native_console_tests
    )
    executed = max(executed, console_tests)
    success = executed > 0 and not failed_reports
    return {
        "success": success,
        "mode": "project_full",
        "message": (
            f"Project-full verification executed {executed} non-skipped test(s)."
            if success
            else (
                "Project-full test command produced a fresh report containing "
                "test failures or errors."
                if failed_reports
                else "Project-full test command exited successfully but produced no "
                "fresh non-skipped test execution evidence."
            )
        ),
        "reports": sorted(reports),
        "failed_reports": sorted(failed_reports),
        "tests": executed,
        "skipped": skipped_total,
        "disabled": disabled_total,
        "console_tests": console_tests,
        "maven_console_tests": maven_console_tests,
        "junit_console_tests": junit_console_tests,
        "pytest_console_tests": pytest_console_tests,
        "unittest_console_tests": unittest_console_tests,
        "ctest_console_tests": ctest_console_tests,
        "curl_runtests_console_tests": curl_runtests_console_tests,
        "redis_native_console_tests": redis_native_console_tests,
    }


def _pytest_console_test_count(output: str) -> int:
    """Count only pytest's terminal success summaries.

    Collection/progress lines are deliberately insufficient: a successful
    project-full run must contain pytest's final ``N passed ... in Ns`` line.
    The caller has already established a zero command return code.
    """
    count = 0
    pattern = re.compile(
        r"^(?:=+\s*)?(?P<passed>\d+)\s+passed\b.*"
        r"\bin\s+\d+(?:\.\d+)?s"
        r"(?:\s+\(\d+:\d{2}(?::\d{2})?\))?(?:\s*=+)?$",
        re.IGNORECASE,
    )
    for raw_line in str(output or "").splitlines():
        match = pattern.fullmatch(_clean_log_line(raw_line).strip())
        if match:
            count += int(match.group("passed"))
    return count


def _unittest_console_test_count(output: str) -> int:
    """Count a completed Python unittest run from its strict terminal pair.

    Progress lines and a bare ``OK`` are insufficient.  A successful witness
    requires unittest's ``Ran N tests in ...s`` line followed by its terminal
    ``OK`` line.  Tests reported as skipped are excluded so an all-skipped run
    still fails closed.
    """

    cleaned_lines = [
        _clean_log_line(line).strip()
        for line in str(output or "").replace("\r", "\n").splitlines()
    ]
    for index, line in reversed(list(enumerate(cleaned_lines))):
        match = re.fullmatch(
            r"Ran\s+(?P<tests>[1-9][0-9]*)\s+tests?\s+in\s+"
            r"[0-9]+(?:\.[0-9]+)?s",
            line,
        )
        if not match:
            continue
        terminal = next(
            (
                later
                for later in cleaned_lines[index + 1 :]
                if re.fullmatch(r"OK(?:\s*\([^\n]*\))?", later)
            ),
            "",
        )
        if not terminal:
            return 0
        skipped_match = re.search(r"\bskipped=(\d+)\b", terminal)
        skipped = int(skipped_match.group(1)) if skipped_match else 0
        return max(int(match.group("tests")) - skipped, 0)
    return 0


def _ctest_console_test_count(output: str) -> int:
    """Count ctest cases only when detailed passes and a clean summary agree."""
    cleaned_lines = [
        _clean_log_line(line).strip()
        for line in str(output or "").splitlines()
    ]
    passed_cases = sum(
        1
        for line in cleaned_lines
        if re.fullmatch(
            r"\d+/\d+\s+Test\s+#\d+:\s+.+?\s+\.{2,}\s+Passed\s+"
            r"\d+(?:\.\d+)?\s+sec",
            line,
            flags=re.IGNORECASE,
        )
    )
    clean_totals = [
        int(match.group("total"))
        for line in cleaned_lines
        if (
            match := re.fullmatch(
                r"100%\s+tests\s+passed,\s+0\s+tests\s+failed\s+out\s+of\s+"
                r"(?P<total>\d+)",
                line,
                flags=re.IGNORECASE,
            )
        )
    ]
    if passed_cases <= 0 or not clean_totals:
        return 0
    total = sum(clean_totals)
    return passed_cases if total >= passed_cases else 0


def _curl_runtests_console_test_count(invocation: str, output: str) -> int:
    """Count curl's native Perl suite only from its clean terminal summary."""
    if not re.search(
        r"(?:^|[\s/])tests/runtests\.pl[\"']?(?:\s|$)", invocation
    ):
        return 0
    counts = []
    for raw_line in str(output or "").splitlines():
        match = re.fullmatch(
            r"TESTDONE:\s+(?P<passed>[1-9][0-9]*)\s+tests\s+out\s+of\s+"
            r"(?P<total>[1-9][0-9]*)\s+reported\s+OK:\s+100%",
            _clean_log_line(raw_line).strip(),
        )
        if match and match.group("passed") == match.group("total"):
            counts.append(int(match.group("passed")))
    return counts[-1] if counts else 0


def _redis_native_console_test_count(invocation: str, output: str) -> int:
    """Count Redis' compiled-in C tests, never version/smoke output."""
    if not re.search(r"(?:^|[\s/])redis-server\s+test\s+all(?:\s|$)", invocation):
        return 0
    counts = []
    for raw_line in str(output or "").splitlines():
        match = re.fullmatch(
            r"Tests:\s+(?P<passed>[1-9][0-9]*)\s+passed,\s+0\s+failed,\s+"
            r"(?P<total>[1-9][0-9]*)\s+total",
            _clean_log_line(raw_line).strip(),
        )
        if match and match.group("passed") == match.group("total"):
            counts.append(int(match.group("passed")))
    return counts[-1] if counts else 0


def dead_code_checkpoint_absence_allowed(
    context: Optional[GuardRunContext],
) -> bool:
    if (
        context is None
        or not context.checkpoint_required
        or context.checkpoint_smell != "dead_code"
    ):
        return False
    evidence = context.current_metrics.get("target_absence_evidence")
    return bool(
        context.current_metrics.get("target_absence_allowed") is True
        and isinstance(evidence, dict)
        and evidence.get("contract") == "frozen-target-detector-absence-v1"
        and evidence.get("allowed") is True
    )


def _run_command_config(
    command_config: CommandConfig,
    *,
    cwd: Path,
    env: Dict[str, str],
    label: str,
    project_root: Path,
    source: str = "",
    force_fresh_test_execution: bool = False,
    timeout_seconds: int = 0,
) -> Dict[str, object]:
    rendered_command = ""
    rendered_script = ""
    if command_config.script:
        rendered_script = interpolate_command_text(command_config.script, project_root)
        if force_fresh_test_execution:
            rendered_script = _force_fresh_gradle_test_execution(rendered_script)
        command, shell = _build_script_command(
            rendered_script,
            label,
        )
    elif command_config.command:
        rendered_command = interpolate_command_text(command_config.command, project_root)
        if force_fresh_test_execution:
            rendered_command = _force_fresh_gradle_test_execution(rendered_command)
        command, shell = f"set -e\n{rendered_command}", True
    else:
        return {
            "label": label,
            "success": True,
            "status": "skipped",
            "returncode": 0,
            "command": "",
            "script": "",
            "cwd": str(cwd),
            "source": source,
            "summary": [],
            "failure_highlights": [],
            "diagnostics": [],
            "tail": [],
            "summary_text": f"No configured {label} command.",
            "output": "",
        }
    command_env = {**os.environ, **env}
    effective_timeout = _effective_command_timeout(
        max(1, int(timeout_seconds)) if timeout_seconds else None,
        command_env,
    )
    try:
        proc = _run_captured_command(
            command,
            cwd=str(cwd),
            env=command_env,
            shell=shell,
            timeout=effective_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        captured = exc.stdout or ""
        output = (
            captured.decode("utf-8", errors="replace")
            if isinstance(captured, bytes)
            else str(captured)
        )
        elapsed_limit = effective_timeout if effective_timeout is not None else timeout_seconds
        message = f"{label.capitalize()} timed out after {float(elapsed_limit):.1f} seconds."
        command_summary = _summarize_command_output(output, label=label, returncode=124)
        return {
            "label": label,
            "success": False,
            "status": "timeout",
            "returncode": 124,
            "command": rendered_command,
            "script": rendered_script,
            "cwd": str(cwd),
            "source": source,
            "summary": command_summary["summary"],
            "failure_highlights": [message, *command_summary["failure_highlights"]],
            "diagnostics": command_summary["diagnostics"],
            "tail": command_summary["tail"],
            "summary_text": message,
            "output": output,
        }
    output = proc.stdout or ""
    command_summary = _summarize_command_output(output, label=label, returncode=proc.returncode)
    return {
        "label": label,
        "success": proc.returncode == 0,
        "status": "ok" if proc.returncode == 0 else "fail",
        "returncode": proc.returncode,
        "command": rendered_command,
        "script": rendered_script,
        "cwd": str(cwd),
        "source": source,
        "summary": command_summary["summary"],
        "failure_highlights": command_summary["failure_highlights"],
        "diagnostics": command_summary["diagnostics"],
        "tail": command_summary["tail"],
        "summary_text": command_summary["summary_text"],
        "output": output,
    }


def _effective_command_timeout(
    configured_timeout: Optional[float],
    env: Dict[str, str],
) -> Optional[float]:
    raw_deadline = str(env.get(SAMPLE_DEADLINE_EPOCH_MS_ENV, "")).strip()
    if not raw_deadline.isdigit():
        return configured_timeout
    remaining = (int(raw_deadline) / 1000.0) - time.time()
    if configured_timeout is None:
        return max(0.0, remaining)
    return max(0.0, min(float(configured_timeout), remaining))


def _run_captured_command(
    command: object,
    *,
    cwd: str,
    env: Dict[str, str],
    shell: bool,
    timeout: Optional[float],
) -> subprocess.CompletedProcess[str]:
    """Run one build/test command and terminate its whole process group on timeout."""
    proc = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        shell=shell,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        start_new_session=os.name == "posix",
    )
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate_process_group(proc)
        try:
            stdout, _ = proc.communicate(timeout=COMMAND_OUTPUT_DRAIN_SECONDS)
        except subprocess.TimeoutExpired as drain_exc:
            stdout = drain_exc.stdout or ""
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except (OSError, ValueError):
                    pass
        captured = exc.stdout or ""
        if isinstance(captured, bytes):
            captured = captured.decode("utf-8", errors="replace")
        final_output = str(stdout or "")
        initial_output = str(captured)
        if final_output.startswith(initial_output):
            # ``communicate`` after termination normally returns the complete
            # stream, including bytes already attached to TimeoutExpired.
            captured = final_output
        elif not initial_output.startswith(final_output):
            # Be conservative for platform-specific pipe behavior where the
            # second read contains only the post-timeout tail.
            captured = f"{initial_output}{final_output}"
        raise subprocess.TimeoutExpired(
            exc.cmd,
            exc.timeout,
            output=str(captured),
        ) from exc
    return subprocess.CompletedProcess(command, proc.returncode, stdout=stdout, stderr=None)


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    if os.name == "posix":
        # ``communicate`` can time out after the shell/group leader has
        # already exited when a background child still owns stdout.  The
        # process group may therefore remain alive even though ``poll`` is no
        # longer ``None``; always address the group by its original pgid.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            try:
                proc.wait(timeout=COMMAND_KILL_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            return
        # Give every group member a bounded grace period to flush termination
        # diagnostics. Waiting only on the leader is insufficient: it may
        # already have exited while a background child still owns the pipe.
        grace_deadline = time.monotonic() + COMMAND_TERMINATE_GRACE_SECONDS
        try:
            proc.wait(timeout=COMMAND_TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            try:
                proc.wait(timeout=COMMAND_KILL_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            return
        except PermissionError:
            # macOS can report EPERM briefly for an exited/zombie group.
            pass
        remaining_grace = grace_deadline - time.monotonic()
        if remaining_grace > 0:
            time.sleep(remaining_grace)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=COMMAND_KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        return

    # Non-POSIX runtimes cannot address a process group by the leader's pid.
    # Retain the best-effort direct-child behavior for completeness.
    if proc.poll() is not None:  # pragma: no cover - delivery/runtime is POSIX
        return
    proc.terminate()  # pragma: no cover - delivery/runtime is POSIX
    try:  # pragma: no cover - delivery/runtime is POSIX
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:  # pragma: no cover - delivery/runtime is POSIX
        proc.kill()
        try:
            proc.wait(timeout=COMMAND_KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass


def _force_fresh_gradle_test_execution(command_text: str) -> str:
    """Precede explicit Gradle ``test`` tasks with their matching clean task.

    ``--no-build-cache`` does not disable Gradle's local up-to-date checks.  A
    configured test command can therefore exit zero without executing a test
    after the build phase (or a prior verification) has produced the same task
    outputs.  When fresh evidence is required, cleaning only the named test
    tasks invalidates those outputs without forcing compilation and dependency
    tasks to rerun as the broader ``--rerun-tasks`` option would.

    Commands without an explicit Gradle ``test`` task are left unchanged and
    continue to fail closed if they produce no fresh execution evidence.
    """

    def add_clean_tasks(match: re.Match[str]) -> str:
        launcher = match.group("launcher")
        body = match.group("body")
        clean_tasks: List[str] = []
        for task_match in GRADLE_TEST_TASK_RE.finditer(body):
            test_task = task_match.group("task")
            clean_task = f"{test_task[:-4]}cleanTest"
            if clean_task in clean_tasks:
                continue
            if re.search(
                rf"(?<!\S){re.escape(clean_task)}(?=\s|$)",
                body,
            ):
                continue
            clean_tasks.append(clean_task)
        if not clean_tasks:
            return match.group(0)
        return f"{launcher} {' '.join(clean_tasks)}{body}"

    return GRADLE_COMMAND_RE.sub(add_clean_tasks, str(command_text or ""))


def _summarize_command_output(output: str, *, label: str, returncode: int) -> Dict[str, object]:
    lines = [_clean_log_line(line) for line in (output or "").splitlines()]
    summary = [line for line in lines if line and any(pattern.search(line) for pattern in SUMMARY_PATTERNS)]
    diagnostics = _extract_javac_diagnostics(lines)
    diagnostic_highlights = [str(diagnostic["highlight"]) for diagnostic in diagnostics]
    failure_highlights = _dedupe_lines(diagnostic_highlights + _extract_failure_highlights(lines))
    prioritized = _dedupe_lines(failure_highlights + summary)
    tail = lines[-20:]
    if diagnostic_highlights:
        summary_text = " | ".join(diagnostic_highlights[:3])
    elif failure_highlights:
        summary_text = " | ".join(failure_highlights[:3])
    elif summary:
        summary_text = summary[-1]
    else:
        summary_text = tail[-1] if tail else f"{label} command returned {returncode}"
    return {
        "summary": prioritized[:8],
        "failure_highlights": failure_highlights,
        "diagnostics": diagnostics,
        "tail": tail,
        "summary_text": summary_text,
    }


def _extract_javac_diagnostics(lines: List[str]) -> List[Dict[str, object]]:
    diagnostics: List[Dict[str, object]] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        diagnostic = _parse_javac_diagnostic_line(stripped)
        if diagnostic is None:
            continue
        diagnostic["context"] = _javac_context_lines(lines, index + 1)
        diagnostic["highlight"] = _format_javac_diagnostic(diagnostic)
        diagnostics.append(diagnostic)
    return _dedupe_diagnostics(diagnostics)[:12]


def _parse_javac_diagnostic_line(line: str) -> Optional[Dict[str, object]]:
    maven = MAVEN_JAVAC_DIAGNOSTIC_RE.match(line)
    if maven:
        return {
            "tool": "javac",
            "format": "maven",
            "file": maven.group("file"),
            "line": int(maven.group("line")),
            "column": int(maven.group("column")),
            "message": maven.group("message").strip(),
        }
    plain = PLAIN_JAVAC_DIAGNOSTIC_RE.match(line)
    if plain:
        return {
            "tool": "javac",
            "format": "plain",
            "file": plain.group("file"),
            "line": int(plain.group("line")),
            "column": None,
            "message": plain.group("message").strip(),
        }
    return None


def _javac_context_lines(lines: List[str], start_index: int) -> List[str]:
    context: List[str] = []
    for raw_line in lines[start_index : start_index + 6]:
        stripped = raw_line.strip()
        if not stripped:
            if context:
                break
            continue
        if _parse_javac_diagnostic_line(stripped) is not None:
            break
        text = stripped
        if text.startswith("[ERROR]"):
            text = text[len("[ERROR]") :].strip()
        lowered = text.lower()
        if (
            text == "^"
            or text.startswith("^")
            or text.startswith(JAVAC_CONTEXT_PREFIXES)
            or lowered.startswith(JAVAC_CONTEXT_PREFIXES)
        ):
            context.append(text)
        elif context:
            break
        else:
            break
        if len(context) >= 4:
            break
    return context


def _format_javac_diagnostic(diagnostic: Dict[str, object]) -> str:
    location = f"{diagnostic['file']}:{diagnostic['line']}:"
    if diagnostic.get("column") is not None:
        location = f"{diagnostic['file']}:[{diagnostic['line']},{diagnostic['column']}]"
    parts = [f"{location} {diagnostic['message']}"]
    parts.extend(str(item) for item in diagnostic.get("context", []))
    return " | ".join(parts)


def _dedupe_diagnostics(diagnostics: List[Dict[str, object]]) -> List[Dict[str, object]]:
    seen = set()
    deduped: List[Dict[str, object]] = []
    for diagnostic in diagnostics:
        key = (
            diagnostic.get("file"),
            diagnostic.get("line"),
            diagnostic.get("column"),
            diagnostic.get("message"),
            tuple(diagnostic.get("context", [])),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(diagnostic)
    return deduped


def _extract_c_assertion_failures(output: str) -> List[str]:
    """Recognize native assertion diagnostics, regardless of the test harness."""
    assertion = re.compile(
        r"(?:^|:\s+)(?:Assertion\s+.+\s+failed\.|Assertion failed:\s+.+)$"
    )
    lines = [_clean_log_line(line).strip() for line in output.splitlines()]
    return _dedupe_lines([line for line in lines if assertion.search(line)])[:3]


def _extract_c_test_failure_rows(output: str) -> List[str]:
    """Prefer explicit FAIL records over passing test names containing 'Failure'."""
    failed_row = re.compile(r"^FAIL(?:ED)?(?:\s+|:\s*)\S")
    lines = [_clean_log_line(line).strip() for line in output.splitlines()]
    return _dedupe_lines([line for line in lines if failed_row.match(line)])[:3]


def _extract_ctest_failure_highlights(output: str) -> List[str]:
    """Read failing CTest blocks, not test names that happen to contain 'Failure'."""
    failed_row = re.compile(
        r"^\s*\d+/\d+\s+Test\s+#\d+:.*\*{3}(?:Failed|Timeout|Exception|Not Run)\b"
    )
    boundary = re.compile(r"^\s*(?:Start\s+\d+:|\d+/\d+\s+Test\s+#\d+:|\d+% tests passed)")
    lines = [_clean_log_line(line).strip() for line in output.splitlines()]
    highlights: List[str] = []
    for index, line in enumerate(lines):
        if not failed_row.match(line):
            continue
        highlights.append(line)
        block: List[str] = []
        for context in lines[index + 1:]:
            if boundary.match(context):
                break
            if context and context.strip("-=."):
                block.append(context)
        # The end of the block retains the failed assertion and final counts,
        # without leading expected-failure output flooding the short feedback.
        if block:
            highlights.append(" | ".join(block[-8:]))
        if len(highlights) >= 6:
            break
    return highlights


def _extract_failure_highlights(lines: List[str]) -> List[str]:
    failed_test_highlights: List[str] = []
    standalone_highlights: List[str] = []
    for index, line in enumerate(lines):
        if not line:
            continue
        failed_test = FAILED_TEST_RE.match(line)
        if failed_test:
            failed_test_highlights.append(line.strip())
            failed_test_highlights.extend(_nearby_failure_causes(lines, index + 1))
            continue
        maven_failure = MAVEN_TEST_FAILURE_RE.match(line.strip())
        if maven_failure:
            failed_test_highlights.append(maven_failure.group("test").strip())
            continue
        if any(pattern.search(line) for pattern in CRITICAL_FAILURE_PATTERNS):
            standalone_highlights.append(line.strip())
    return _dedupe_lines(failed_test_highlights + standalone_highlights)[:12]


def _nearby_failure_causes(lines: List[str], start_index: int) -> List[str]:
    causes: List[str] = []
    for line in lines[start_index : start_index + 20]:
        stripped = line.strip()
        if not stripped:
            if causes:
                break
            continue
        if (
            any(pattern.search(stripped) for pattern in CRITICAL_FAILURE_PATTERNS)
            or stripped.startswith("java.")
            or stripped.startswith("org.")
            or stripped.startswith("com.")
            or stripped.startswith("at ")
        ):
            causes.append(stripped)
        if len(causes) >= 5:
            break
    return causes


def _dedupe_lines(lines: List[str]) -> List[str]:
    seen = set()
    deduped: List[str] = []
    for line in lines:
        text = line.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        deduped.append(text)
    return deduped


def _clean_log_line(line: str) -> str:
    return ANSI_ESCAPE_RE.sub("", line).rstrip()


def _build_script_command(script: str, label: str) -> tuple:
    suffix = ".cmd" if os.name == "nt" else ".sh"
    temp_dir = Path(tempfile.mkdtemp(prefix=f"smell-core-{label}-"))
    script_path = temp_dir / f"{label}{suffix}"
    script_body = script if script.endswith("\n") else script + "\n"
    if os.name != "nt":
        # Project scripts are verification transactions.  A failed build/test
        # step must not be hidden by a later command (for example, a stamp or
        # report-writing command) that exits successfully.
        script_body = "set -e\n" + script_body
    script_path.write_text(script_body, encoding="utf-8")
    if os.name != "nt":
        script_path.chmod(0o700)
        return f"sh {script_path}", True
    return str(script_path), False

def _build_success_message(
    build_result: Optional[Dict[str, object]],
    test_result: Optional[Dict[str, object]],
    sample_test_result: Optional[Dict[str, object]] = None,
) -> str:
    parts = []
    if build_result and build_result["status"] != "skipped":
        parts.append("build passed")
    if test_result and test_result["status"] != "skipped":
        parts.append("project tests passed" if sample_test_result else "tests passed")
    if sample_test_result and sample_test_result["status"] != "skipped":
        parts.append("sample tests passed")
    if not parts:
        return "Build/test verification skipped."
    return " and ".join(parts).capitalize() + "."
