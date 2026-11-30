#!/usr/bin/env python3
"""Adversarial checks for the non-Java Feature Envy target contract."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PYTHON = ROOT / "runtime" / "python"
BRIDGE = RUNTIME_PYTHON / "bridge" / "smell_bridge.py"
CONFIG = RUNTIME_PYTHON / "smell_core" / "defaults" / "refactor.yaml"
if str(RUNTIME_PYTHON) not in sys.path:
    sys.path.insert(0, str(RUNTIME_PYTHON))

from smell_core.guards import run_smell_guards  # noqa: E402
from smell_core.guards.context import GuardRunContext  # noqa: E402
from smell_core.checkpoint_contract import checkpoint_gate_result  # noqa: E402
from smell_core.feature_envy import feature_envy_metric_budget  # noqa: E402
from smell_core.location import parse_locations  # noqa: E402
from smell_core.resolution_plan import (  # noqa: E402
    build_resolution_plan,
    build_source_guard_feedback,
)


PYTHON_BEFORE = """\
class Order:
    def __init__(self):
        self.unit_price = 10
        self.quantity = 2
        self.tax_rate = 5
        self.shipping_fee = 3
        self.discount = 1


def total_price(order):
    subtotal = order.unit_price * order.quantity
    tax = subtotal * order.tax_rate
    shipping = order.shipping_fee
    discount = order.discount
    total = subtotal + tax + shipping - discount
    return total
"""
PYTHON_AFTER = """\
class Order:
    def __init__(self):
        self.unit_price = 10
        self.quantity = 2
        self.tax_rate = 5
        self.shipping_fee = 3
        self.discount = 1

    def total_price(self):
        subtotal = self.unit_price * self.quantity
        tax = subtotal * self.tax_rate
        shipping = self.shipping_fee
        discount = self.discount
        total = subtotal + tax + shipping - discount
        return total


def total_price(order):
    return order.total_price()
"""

C_BEFORE = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int total_price(struct Order *order) {
    int subtotal = order->unit_price * order->quantity;
    int tax = subtotal * order->tax_rate;
    int shipping = order->shipping_fee;
    int discount = order->discount;
    return subtotal + tax + shipping - discount;
}
"""
C_AFTER = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int order_total(struct Order *order) {
    int subtotal = order->unit_price * order->quantity;
    int tax = subtotal * order->tax_rate;
    int shipping = order->shipping_fee;
    int discount = order->discount;
    return subtotal + tax + shipping - discount;
}

static int total_price(struct Order *order) {
    return order_total(order);
}
"""

CPP_BEFORE = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int total_price(Order *order) {
    int subtotal = order->unit_price * order->quantity;
    int tax = subtotal * order->tax_rate;
    int shipping = order->shipping_fee;
    int discount = order->discount;
    int total = subtotal + tax + shipping - discount;
    return total;
}
"""
CPP_AFTER = """\
struct Order {
    int unit_price, quantity, tax_rate, shipping_fee, discount;
    int total_price() const {
        int subtotal = unit_price * quantity;
        int tax = subtotal * tax_rate;
        int shipping = shipping_fee;
        int applied_discount = discount;
        int total = subtotal + tax + shipping - applied_discount;
        return total;
    }
};

static int total_price(Order *order) {
    return order->total_price();
}
"""

PYTHON_ALIAS_GAMED = """\
class Order:
    def __init__(self):
        self.unit_price = 10
        self.quantity = 2
        self.tax_rate = 5
        self.shipping_fee = 3
        self.discount = 1


def total_price(order):
    up = order.unit_price
    q = order.quantity
    tr = order.tax_rate
    sf = order.shipping_fee
    dc = order.discount
    subtotal = up * q
    tax = subtotal * tr
    shipping = sf
    discount = dc
    total = subtotal + tax + shipping - discount
    return total
"""
PYTHON_BARE_ALIAS_GAMED = """\
class Order:
    def __init__(self):
        self.unit_price = 10
        self.quantity = 2
        self.tax_rate = 5
        self.shipping_fee = 3
        self.discount = 1
        self.tracking_info = "T-1"


def total_price(order):
    ti = order.tracking_info
    up, q = order.unit_price, order.quantity
    tr = order.tax_rate
    sf = order.shipping_fee
    dc = order.discount
    label = ti
    subtotal = up * q
    tax = subtotal + tr
    total = subtotal + tax + sf - dc
    return label, total
"""
C_ALIAS_GAMED = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int total_price(struct Order *order) {
    int up = order->unit_price;
    int q = order->quantity;
    int tr = order->tax_rate;
    int sf = order->shipping_fee;
    int dc = order->discount;
    int subtotal = up * q;
    int tax = subtotal * tr;
    int shipping = sf;
    int discount = dc;
    int total = subtotal + tax + shipping - discount;
    return total;
}
"""
C_BARE_ALIAS_GAMED = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int total_price(struct Order *order) {
    int up = order->unit_price;
    int q = order->quantity;
    int tr = order->tax_rate;
    int sf = order->shipping_fee;
    int dc = order->discount;
    int total = up * q;
    total += tr;
    total += sf;
    total -= dc;
    return total;
}
"""

PYTHON_DENOMINATOR_BEFORE = """\
class Calculator:
    def total_price(self, order):
        subtotal = order.unit_price * order.quantity
        tax = subtotal * order.tax_rate
        shipping = order.shipping_fee
        discount = order.discount
        return subtotal + tax + shipping - discount
"""
PYTHON_DENOMINATOR_GAMED = """\
class Calculator:
    def total_price(self, order):
        subtotal = order.unit_price * order.quantity
        tax = subtotal * order.tax_rate
        shipping = order.shipping_fee
        discount = order.discount
        unrelated = self.a + self.b + self.c + self.d + self.e
        return subtotal + tax + shipping - discount + (unrelated * 0)
"""
PYTHON_WRONG_SELECTOR = """\
class Calculator:
    def total_price(self, customer, order):
        first = customer.unit_price + customer.quantity
        second = customer.tax_rate + customer.shipping_fee
        selected = order.discount
        padding = 1
        return first + second + selected + padding
"""


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False)


def _bridge(
    project: Path,
    command: str,
    *,
    language: str,
    location: str,
    receiver: str | None,
    evidence: str = "envied_receiver=wrong_audit_value; foreign_access=999",
) -> dict[str, object]:
    args = [
        sys.executable,
        str(BRIDGE),
        command,
        "--output-detail",
        "audit",
        "--config",
        str(CONFIG),
        "--project-root",
        str(project),
        "--language",
        language,
        "--smell",
        "feature_envy",
        "--location",
        location,
        "--smell-evidence",
        evidence,
    ]
    if receiver is not None:
        args.extend([
            "--target-context-json",
            json.dumps({"receiver_type": receiver}, separators=(",", ":")),
        ])
    if command == "verify":
        args.append("--skip-build-test")
    proc = _run(args, project)
    if not proc.stdout.strip():
        raise AssertionError(f"bridge emitted no JSON: rc={proc.returncode} stderr={proc.stderr}")
    payload = json.loads(proc.stdout)
    payload["_returncode"] = proc.returncode
    return payload


def _commit(project: Path, filename: str, source: str) -> Path:
    path = project / filename
    path.write_text(source, encoding="utf-8")
    for command in (["git", "init", "-q"], ["git", "add", filename]):
        proc = _run(command, project)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
    proc = _run([
        "git", "-c", "user.name=feature-envy-check",
        "-c", "user.email=feature-envy@example.invalid",
        "commit", "-qm", "baseline",
    ], project)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return path


def _assert_gumtree_lineage_unresolved(
    result: dict[str, object],
    label: str,
) -> None:
    assert result["success"] is False, (label, result)
    current = result["checkpoint"]["current_metrics"]
    assert current["ok"] is False, (label, current)
    assert current["error"] == "GUMTREE_LINEAGE_ISOMORPHIC_BASELINE_PEER_MAPPING", (
        label,
        current,
    )


def _positive_case(
    language: str,
    filename: str,
    before: str,
    after: str,
    location: str,
    receiver: str,
) -> tuple[int, int, int]:
    with tempfile.TemporaryDirectory(prefix=f"feature-envy-{language}-") as temp:
        project = Path(temp)
        path = _commit(project, filename, before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert baseline["success"] is True, baseline
        metrics = baseline["metrics"]
        profile = metrics["detector_profile"]
        assert profile["version"].endswith("/feature_envy/v5"), profile
        assert profile["definition"] == (
            "tree-sitter-explicit-target-access-and-ratio-predicate-v2"
        ), profile
        assert profile["ratio_denominator_contract"] == (
            "baseline-capped-current-member-access-v1"
        ), profile
        assert (
            profile["metric"]
            == "alias-folded-expected-receiver-member-access"
        ), profile
        assert profile["receiver_identity"] == "canonical-root-identifier", profile
        assert profile["source_discovery"] == "forbidden", profile
        assert (
            profile["candidate_evaluation"]
            == "one-explicit-target-declaration-only"
        ), profile
        assert (
            profile["source_parseability_contract"]
            == "complete-target-boundary-with-frozen-recovery-no-additions-v2"
        ), profile
        assert (
            profile["declaration_uniqueness_contract"]
            == "same-file-owner-name-full-parameter-fingerprint-exactly-one-v1"
        ), profile
        assert (
            profile["alias_folding"]
            == "simple-local-alias-root-provenance-v1"
        ), profile
        assert profile["finding_min_receiver_access"] == 4, profile
        assert profile["finding_min_receiver_ratio"] == 0.6, profile
        for java_only_field in (
            "type_resolution",
            "catalog_identity_schema",
            "finding_min_exclusive",
        ):
            assert java_only_field not in profile, profile
        assert (
            profile["target_patch_identity_contract"]
            == "feature-envy-wrapper-same-hunk-owner-name-signature-bijection-v1"
        ), profile
        # Deliberately wrong evidence must not change the explicit receiver.
        assert metrics["expected_receiver_name"] == receiver, metrics
        before_access = int(metrics["expected_receiver_access"])
        assert before_access >= 4, metrics

        path.write_text(after, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert verified["success"] is True, verified
        current = verified["checkpoint"]["current_metrics"]
        assert current["target_missing"] is False, current
        assert current["target_patch_identity_ok"] is True, current
        assert current["scope_files"] == [filename], current
        assert current["finding_present"] is False, current
        after_access = int(current["expected_receiver_access"])
        assert after_access < before_access, current
        return before_access, after_access, len(current.get("wrapper_reanchors") or [])


def _alias_folding_anti_gaming_cases() -> dict[str, tuple[float, float]]:
    cases = (
        (
            "python/feature_envy[gamed]",
            "python",
            "demo.py",
            PYTHON_BEFORE,
            PYTHON_ALIAS_GAMED,
            "demo.py:method=total_price|line=10",
        ),
        (
            "c/feature_envy[gamed]",
            "c",
            "demo.c",
            C_BEFORE,
            C_ALIAS_GAMED,
            "demo.c:method=total_price|line=3",
        ),
        (
            "c/feature_envy[bare-gamed]",
            "c",
            "demo.c",
            C_BEFORE,
            C_BARE_ALIAS_GAMED,
            "demo.c:method=total_price|line=3",
        ),
    )
    results: dict[str, tuple[float, float]] = {}
    for label, language, filename, before, gamed_after, location in cases:
        with tempfile.TemporaryDirectory(
            prefix=f"feature-envy-alias-{language}-"
        ) as temp:
            project = Path(temp)
            path = _commit(project, filename, before)
            baseline = _bridge(
                project,
                "capture-baseline",
                language=language,
                location=location,
                receiver="order",
            )
            assert baseline["success"] is True, (label, baseline)
            before_value = float(
                baseline["metrics"]["objectives"]["expected_receiver_access"]
            )
            assert before_value > 0, (label, baseline)

            path.write_text(gamed_after, encoding="utf-8")
            gamed = _bridge(
                project,
                "verify",
                language=language,
                location=location,
                receiver="order",
            )
            assert gamed["success"] is False, (label, gamed)
            delta = gamed["checkpoint"]["delta"]
            assert delta["has_production_diff"] is True, (label, delta)
            assert delta["metric_progress"] is False, (label, delta)
            after_value = float(
                delta["objectives"]["expected_receiver_access"]["after"]
            )
            assert after_value >= before_value, (label, delta)
            results[label] = (before_value, after_value)
    return results


def _negative_case(
    label: str,
    *,
    language: str,
    filename: str,
    before: str,
    after: str,
    location: str,
    receiver: str,
    expected_errors: set[str],
) -> str:
    with tempfile.TemporaryDirectory(prefix=f"feature-envy-negative-{label}-") as temp:
        project = Path(temp)
        path = _commit(project, filename, before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert baseline["success"] is True, baseline
        path.write_text(after, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert verified["success"] is False, verified
        current = verified["checkpoint"]["current_metrics"]
        assert current["target_missing"] is True, current
        error = str(current.get("error") or "")
        assert error in expected_errors, current
        return error


def _baseline_identity_collision_case(
    label: str,
    *,
    language: str,
    filename: str,
    before: str,
    after: str,
    location: str,
    receiver: str,
) -> str:
    """A duplicate declaration identity must never produce a usable c000."""
    with tempfile.TemporaryDirectory(prefix=f"feature-envy-collision-{label}-") as temp:
        project = Path(temp)
        path = _commit(project, filename, before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert baseline["success"] is False, baseline
        assert "target_identity_collision" in str(baseline.get("error") or ""), baseline

        # Reproduce the exploit shape: delete the envied declaration and
        # format the same-signature decoy.  Since c000 failed closed, this
        # current tree cannot be accepted as continuity of the first target.
        path.write_text(after, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language=language,
            location=location,
            receiver=receiver,
        )
        assert verified["success"] is False, verified
        return "target_identity_collision"


def _ordinary_guard_fail_closed() -> None:
    with tempfile.TemporaryDirectory(prefix="feature-envy-ordinary-") as temp:
        project = Path(temp)
        (project / "demo.py").write_text(PYTHON_BEFORE, encoding="utf-8")
        locations = parse_locations("demo.py:method=total_price|line=10", project)
        config = SimpleNamespace(
            locations=locations,
            language="python",
            smell="feature_envy",
            profile=SimpleNamespace(guards=[{"type": "feature_envy"}]),
        )
        missing_checkpoint = run_smell_guards(config)
        assert len(missing_checkpoint) == 1, missing_checkpoint
        assert missing_checkpoint[0]["success"] is False, missing_checkpoint
        assert (
            missing_checkpoint[0]["details"]["reason"]
            == "BASELINE_CHECKPOINT_MISSING"
        ), missing_checkpoint
        missing_target = run_smell_guards(
            config,
            GuardRunContext(
                checkpoint_required=True,
                checkpoint_smell="feature_envy",
                checkpoint={
                    "required": True,
                    "smell": "feature_envy",
                    "current_metrics": {
                        "ok": True,
                        "candidate_count": 0,
                        "finding_present": False,
                        "target_missing": True,
                        "target_identity_collision": False,
                        "target_patch_identity_ok": False,
                    },
                    "delta": {
                        "metric_progress": False,
                        "reason": "TARGET_NOT_LOCATED",
                    },
                },
            ),
        )
        assert len(missing_target) == 1, missing_target
        assert missing_target[0]["success"] is True, missing_target
        assert missing_target[0]["outcome"] == "passed", missing_target


def _exact_budget_and_denominator_contract() -> None:
    access_boundary = feature_envy_metric_budget(
        method_loc=8,
        receiver_access=3,
        total_member_access=3,
        ratio_denominator_cap=3,
    )
    assert access_boundary["finding_present"] is False, access_boundary
    assert access_boundary["receiver_access_passing_max"] == 3, access_boundary
    assert access_boundary["receiver_access_required_reduction"] == 0, access_boundary
    assert access_boundary["receiver_ratio"] == 1.0, access_boundary
    assert access_boundary["required_receiver_access_reduction"] == 0, access_boundary

    ratio_boundary = feature_envy_metric_budget(
        method_loc=8,
        receiver_access=4,
        total_member_access=7,
        ratio_denominator_cap=7,
    )
    assert ratio_boundary["finding_present"] is False, ratio_boundary
    assert ratio_boundary["receiver_ratio"] == 0.571429, ratio_boundary
    assert ratio_boundary["receiver_ratio_required_access_reduction"] == 0, ratio_boundary
    assert ratio_boundary["required_receiver_access_reduction"] == 0, ratio_boundary

    both_active = feature_envy_metric_budget(
        method_loc=8,
        receiver_access=4,
        total_member_access=6,
        ratio_denominator_cap=6,
    )
    assert both_active["finding_present"] is True, both_active
    assert both_active["receiver_access_required_reduction"] == 1, both_active
    # 4/6 -> 3/5 is exactly 0.6 and therefore still a finding; two access
    # removals are required to cross the strict ratio boundary.
    assert both_active["receiver_ratio_required_access_reduction"] == 2, both_active
    assert both_active["required_receiver_access_reduction"] == 1, both_active
    assert (
        both_active["receiver_pass_when"]
        == "receiver_access <= 3 OR receiver_ratio < 0.6"
    ), both_active
    assert (
        both_active["finding_when"]
        == "method_loc >= 5 AND receiver_access >= 4 AND receiver_ratio >= 0.6"
    ), both_active

    with tempfile.TemporaryDirectory(prefix="feature-envy-denominator-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.py", PYTHON_DENOMINATOR_BEFORE)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=2",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        baseline_metrics = baseline["metrics"]
        # Alias folding preserves the receiver provenance of subtotal/tax, so
        # this fixture has seven effective receiver accesses at baseline.
        assert baseline_metrics["ratio_denominator_cap"] == 7, baseline_metrics
        assert baseline_metrics["dominant_receiver_ratio"] == 1.0, baseline_metrics
        assert baseline_metrics["feature_envy_budget"]["finding_present"] is True, baseline_metrics

        path.write_text(PYTHON_DENOMINATOR_GAMED, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=2",
            receiver="order",
        )
        assert verified["success"] is True, verified
        current = verified["checkpoint"]["current_metrics"]
        assert current["total_member_access"] == 12, current
        assert current["raw_dominant_receiver_ratio"] == 0.583333, current
        assert current["ratio_denominator_cap"] == 12, current
        assert current["ratio_denominator_growth_ignored"] == 0, current
        assert current["dominant_receiver_ratio"] == 0.583333, current
        budget = current["feature_envy_budget"]
        assert budget["receiver_access"] == 7, budget
        assert budget["receiver_access_finding_min"] == 4, budget
        assert budget["receiver_access_passing_max"] == 3, budget
        assert budget["receiver_access_required_reduction"] == 4, budget
        assert budget["receiver_ratio_finding_min"] == 0.6, budget
        assert budget["receiver_ratio_required_access_reduction"] == 0, budget
        assert budget["required_receiver_access_reduction"] == 0, budget
        assert budget["finding_present"] is False, budget


def _nonjava_feedback_uses_best_receiver_route() -> None:
    metrics = {
        "ok": True,
        "finding_present": True,
        "objectives": {"expected_receiver_access": 8},
        "detector_profile": {"language": "cpp"},
        "guard_receiver_access": 8,
        "guard_receiver_access_passing_max": 3,
        "guard_receiver_access_required_reduction": 5,
        "guard_receiver_ratio": 0.8,
        "guard_receiver_ratio_finding_min": 0.6,
        "guard_receiver_ratio_required_access_reduction": 3,
    }
    plan = build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "nonjava-feature-envy"},
        baseline_metrics=metrics,
    )
    feedback = build_source_guard_feedback(
        guard_results=[{
            "success": False,
            "type": "feature_envy",
            "details": {"reason": "FINDING_REMAINS"},
        }],
        resolution_plan=plan,
        source_guard_passed=False,
    )
    assert plan["metric_budget_aggregation"] == "minimum", plan
    assert feedback["progress_observation"]["metric_deficit"] == 3, feedback
    assert plan["language"] == "cpp", plan
    assert "envy_access_diff" not in plan["next_action"], plan
    assert "receiver_access: 8 -> <= 3" in plan["next_action"], plan
    assert "OR receiver_access_for_ratio_lt_0.6: 8 -> <= 5" in plan["next_action"], plan
    assert "Preserve field object bindings" in feedback["next_action"], feedback
    assert feedback["next_action"] == plan["next_action"], feedback
    assert build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "nonjava-feature-envy"},
        baseline_metrics={
            **metrics,
            "witness": [{
                "role": "target",
                "envied_field": "javaOnlyField",
                "envied_type": "example.JavaOnlyReceiver",
            }],
        },
    ) == plan

    java_metrics = {
        "ok": True,
        "finding_present": True,
        "target_smell_present": True,
        "objectives": {
            "envy_access_diff": 2,
            "expected_receiver_access": 8,
        },
        "witness": [{
            "role": "target",
            "envied_field": "taskManager",
            "envied_type": "app.TaskManager",
            "envy_access_diff": 2,
        }],
        "receiver_access_worklist": [
            {
                "file": "src/main/java/app/Controller.java",
                "line": 40 + index,
                "expression": f"taskManager.step{index}()",
                "receiver": "taskManager",
                "field": "taskManager",
                "receiver_type": "app.TaskManager",
                "member": f"step{index}",
                "access_kind": "method_invocation",
            }
            for index in range(4)
        ],
        "detector_profile": {
            "language": "java",
            "finding_min_exclusive": 1,
        },
    }
    java_plan = build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "java-feature-envy-control"},
        baseline_metrics=java_metrics,
    )
    java_feedback = build_source_guard_feedback(
        guard_results=[{
            "success": False,
            "type": "feature_envy",
            "details": {"reason": "FINDING_REMAINS"},
        }],
        resolution_plan=java_plan,
        source_guard_passed=False,
    )
    assert "metric_budget_aggregation" not in java_plan, java_plan
    assert java_plan["language"] == "java", java_plan
    assert java_plan["metric_budget"] == [{
        "metric": "envy_access_diff",
        "current": 2,
        "passing_max": 1,
        "required_reduction": 1,
        "unit": "envy_access_diff",
    }], java_plan
    assert java_feedback["progress_observation"]["metric_deficit"] == 1, (
        java_feedback
    )
    assert java_feedback["next_action"] == java_plan["next_action"], java_feedback
    assert java_plan["remaining_work_count"] == 4, java_plan
    assert [
        item["member"]
        for item in java_plan["worklist"]
        if item.get("kind") == "receiver_access"
    ] == ["step0", "step1", "step2", "step3"], java_plan
    assert "envy_access_diff 2 -> <= 1" in java_feedback["next_action"], (
        java_feedback
    )
    assert "field `taskManager`" in java_feedback["next_action"], (
        java_feedback
    )
    assert "type `app.TaskManager`" in java_feedback["next_action"], (
        java_feedback
    )
    assert "residual counted accesses (4)" in java_feedback["next_action"], (
        java_feedback
    )
    assert "taskManager.step0()" in java_feedback["next_action"], java_feedback
    assert "taskManager.step3()" in java_feedback["next_action"], java_feedback
    assert "at most one direct member access" in java_feedback["next_action"], (
        java_feedback
    )

    long_java_metrics = {
        **java_metrics,
        "objectives": {
            "envy_access_diff": 6,
            "expected_receiver_access": 8,
        },
        "receiver_access_worklist": [
            {
                **java_metrics["receiver_access_worklist"][index % 4],
                "line": 60 + index,
                "expression": (
                    "taskManager.execute(\n"
                    + ",\n".join(
                        f"    request.getVeryLongNestedConfiguration{part}()"
                        for part in range(80)
                    )
                    + ")"
                    if index == 3
                    else f"taskManager.step{index}()"
                ),
                "member": f"step{index}",
            }
            for index in range(7)
        ],
    }
    long_java_plan = build_resolution_plan(
        "feature_envy",
        finding_contract={"finding_id": "java-feature-envy-long-expression"},
        baseline_metrics=long_java_metrics,
    )
    long_java_feedback = build_source_guard_feedback(
        guard_results=[{
            "success": False,
            "type": "feature_envy",
            "details": {"reason": "FINDING_REMAINS"},
        }],
        resolution_plan=long_java_plan,
        source_guard_passed=False,
    )
    long_action = long_java_feedback["next_action"]
    assert "\n" not in long_action, long_action
    assert "envy_access_diff 6 -> <= 1" in long_action, long_action
    assert "at most one direct member access" in long_action, long_action
    assert "Per-access wrappers" in long_action, long_action
    assert "uninvoked dispatchers" in long_action, long_action


def _explicit_receiver_must_own_baseline_finding() -> None:
    with tempfile.TemporaryDirectory(prefix="feature-envy-selector-") as temp:
        project = Path(temp)
        _commit(project, "demo.py", PYTHON_WRONG_SELECTOR)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=2",
            receiver="order",
        )
        assert baseline["success"] is False, baseline
        rendered = json.dumps(baseline, sort_keys=True)
        assert "BASELINE_FINDING_NOT_FOUND" in rendered, baseline


def _selected_target_parser_recovery_is_frozen() -> None:
    """A macro-shaped recovery remains bounded baseline evidence."""

    before = """\
#define API_EXPORT
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

API_EXPORT int total_price(struct Order *order) {
    int subtotal = order->unit_price * order->quantity;
    int tax = subtotal * order->tax_rate;
    int shipping = order->shipping_fee;
    int discount = order->discount;
    return subtotal + tax + shipping - discount;
}
"""
    with tempfile.TemporaryDirectory(prefix="feature-envy-parser-recovery-") as raw:
        project = Path(raw)
        _commit(project, "demo.c", before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="c",
            location="demo.c:method=total_price|line=4",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        metrics = baseline["metrics"]
        assert metrics["parser_recovery_required"] is True, metrics
        assert metrics["target_file_parseable"] is False, metrics
        assert metrics["target_declaration_boundary_complete"] is True, metrics
        assert list(metrics["target_syntax_issue_witnesses"]), metrics


def _conditional_declarator_boundary_is_recovered() -> None:
    """A shared conditional body recovers its own anchored boundary."""

    before = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };
int total_price(struct Order *order) {
    int value = 0;
    for (int i = 0; i < 2; i++) {
        if (i) {
#ifdef USE_UNIT_PRICE
            if (order->unit_price) {
#else
            if (order->quantity) {
                value += order->unit_price;
#endif
                if (order->tax_rate) { value += order->shipping_fee; }
            } else { value += order->discount; }
        }
    }
    return value + order->quantity;
}
int unrelated(void) { return 0; }
"""
    with tempfile.TemporaryDirectory(prefix="feature-envy-conditional-recovery-") as raw:
        project = Path(raw)
        _commit(project, "demo.c", before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="c",
            location="demo.c:method=total_price|line=2",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        identity = baseline["metrics"]["finding_identity"]
        assert identity["end_line"] == 17, identity
        assert baseline["metrics"]["parser_recovery_required"] is True, baseline
        from smell_core.analysis import extract_snippet, function_signatures_in_file
        target = parse_locations("demo.c:method=total_price|line=2", project)[0]
        snippet = extract_snippet(target, "c")
        assert "order->quantity" in snippet.body_text and "#else" in snippet.body_text
        signature = next(s for s in function_signatures_in_file(project / "demo.c", "c")
                         if s.name == "total_price")
        assert signature.end_line == snippet.end_line == 17

    with tempfile.TemporaryDirectory(prefix="feature-envy-truncated-conditional-") as raw:
        project = Path(raw)
        _commit(project, "demo.c", before.replace("\n}\nint unrelated", "\nint unrelated"))
        baseline = _bridge(
            project, "capture-baseline", language="c",
            location="demo.c:method=total_price|line=2", receiver="order",
        )
        assert baseline["success"] is False, baseline
        assert any(reason in str(baseline.get("error")) for reason in
                   ("target_declaration_parse_failed", "target_declaration_missing")), baseline


def _baseline_exact_body_peer_is_not_relocation() -> None:
    peer = """\
def baseline_peer(order):
    subtotal = order.unit_price * order.quantity
    tax = subtotal * order.tax_rate
    shipping = order.shipping_fee
    discount = order.discount
    total = subtotal + tax + shipping - discount
    return total
"""
    before = PYTHON_BEFORE + "\n" + peer
    moved_peer = peer.replace("baseline_peer", "renamed_baseline_peer", 1)
    padding = "\n".join(
        f"RELOCATION_PADDING_{index} = {index}" for index in range(8)
    )
    after = PYTHON_AFTER + "\n" + padding + "\n\n" + moved_peer
    with tempfile.TemporaryDirectory(prefix="feature-envy-baseline-peer-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.py", before)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        path.write_text(after, encoding="utf-8")
        repaired = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert repaired["success"] is True, repaired
        repaired_current = repaired["checkpoint"]["current_metrics"]
        assert repaired_current["finding_present"] is False, repaired_current
        assert repaired_current["exact_relocation_detected"] is False, (
            repaired_current
        )
        identity = baseline["metrics"]["finding_identity"]
        peers = identity.get("baseline_exact_body_peers") or []
        assert (
            len(peers) == 1
            and peers[0]["declared_name"] == "baseline_peer"
            and peers[0]["target_endpoint"] is False
        ), identity


        relocated_target = PYTHON_BEFORE.replace(
            "def total_price(order):",
            "def renamed_real_target(order):",
            1,
        )
        path.write_text(padding + "\n\n" + relocated_target, encoding="utf-8")
        ambiguous_target = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        _assert_gumtree_lineage_unresolved(
            ambiguous_target,
            "python/deleted-decoy-real-target-relocation",
        )


def _cpp_same_name_overload_is_not_target() -> None:
    prefix = "struct Order { int a, b, c, d, e; };\n\n"
    target = """\
static int total_price(Order *order) {
    int first = order->a;
    int second = order->b;
    int third = order->c;
    int fourth = order->d;
    int fifth = order->e;
    return first + second + third + fourth + fifth;
}
"""
    sibling = """\
static int total_price(Order *order, int mode) {
    int first = order->a + mode;
    int second = order->b + 1;
    int third = order->c + 2;
    int fourth = order->d + 3;
    int fifth = order->e + 4;
    return first + second + third + fourth + fifth;
}
"""
    with tempfile.TemporaryDirectory(prefix="feature-envy-cpp-overload-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.cpp", prefix + target + "\n" + sibling)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="cpp",
            location="demo.cpp:method=total_price|line=3",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        identity = baseline["metrics"]["finding_identity"]
        assert identity.get("parameter_fingerprints"), identity
        siblings = identity.get("baseline_same_name_sibling_identities") or []
        assert len(siblings) == 1, identity

        path.write_text(prefix + sibling, encoding="utf-8")
        deleted = _bridge(
            project,
            "verify",
            language="cpp",
            location="demo.cpp:method=total_price|line=3",
            receiver="order",
        )
        assert deleted["success"] is True, deleted
        current = deleted["checkpoint"]["current_metrics"]
        assert current["finding_present"] is False, current


def _cpp_peer_lookup_parses_once() -> None:
    from smell_core import analysis
    from smell_core.location import LocationTarget
    from dataclasses import asdict
    from unittest.mock import patch

    source = """namespace N {
struct A { A() {} int run(int x) { return x; } int run(double x) { return 1; } };
struct B { int run(int x) { return x; } };
int outer(int x) { auto f = [](int y) { return y; }; return f(x); }
}
""" + "\n".join(f"int f{i}(int x) {{ return x + {i}; }}" for i in range(80))
    with tempfile.TemporaryDirectory(prefix="cpp-peer-batch-") as raw:
        path = Path(raw) / "sample.cpp"
        path.write_text(source)
        expected = []
        for signature in analysis.function_signatures_in_file(path, "cpp"):
            snippet = analysis.extract_snippet(
                LocationTarget(raw=str(path), project_path=path.parent, file_path=path, method=signature.name, line=signature.start_line), "cpp",
            )
            if snippet is not None:
                expected.append((asdict(signature), asdict(snippet)))
        with patch.object(analysis, "_parse_tree", wraps=analysis._parse_tree) as parse:
            actual = analysis.function_snippets_in_file(path, "cpp")
            assert parse.call_count == 1, parse.call_count
        assert [(asdict(sig), asdict(snippet)) for sig, snippet in actual] == expected
        path.write_text(source.replace("return x + 79", "return x + 999"))
        fresh = analysis.function_snippets_in_file(path, "cpp")
        assert any("999" in snippet.body_text for _, snippet in fresh)


def main() -> int:
    _cpp_peer_lookup_parses_once()
    _baseline_exact_body_peer_is_not_relocation()
    _cpp_same_name_overload_is_not_target()
    _nonjava_feedback_uses_best_receiver_route()
    c_eliminated = """\
struct Order { int unit_price, quantity, tax_rate, shipping_fee, discount; };

static int order_total_values(int unit_price, int quantity, int tax_rate,
                              int shipping_fee, int discount) {
    int subtotal = unit_price * quantity;
    int tax = subtotal * tax_rate;
    return subtotal + tax + shipping_fee - discount;
}

static int total_price(struct Order *order) {
    return order_total_values(order->unit_price, order->quantity,
                              order->tax_rate, order->shipping_fee,
                              order->discount);
}
"""
    cases = {
        "python": (
            "demo.py", PYTHON_BEFORE, PYTHON_AFTER,
            "demo.py:method=total_price|line=10",
        ),
        "c": (
            "demo.c", C_BEFORE, c_eliminated,
            "demo.c:method=total_price|line=3",
        ),
        "cpp": (
            "demo.cpp", CPP_BEFORE, CPP_AFTER,
            "demo.cpp:method=total_price|line=3",
        ),
    }
    for language, (filename, before, after, location) in cases.items():
        with tempfile.TemporaryDirectory(
            prefix=f"feature-envy-elimination-{language}-"
        ) as temp:
            project = Path(temp)
            path = _commit(project, filename, before)
            baseline = _bridge(
                project,
                "capture-baseline",
                language=language,
                location=location,
                receiver="order",
            )
            assert baseline["success"] is True, (language, baseline)
            access_worklist = baseline["metrics"].get("receiver_access_worklist")
            assert isinstance(access_worklist, list) and access_worklist, (
                language,
                baseline,
            )
            assert sum(
                int(item.get("access_count") or 0)
                for item in access_worklist
            ) == int(baseline["metrics"]["expected_receiver_access"]), (
                language,
                access_worklist,
            )
            profile = baseline["metrics"]["detector_profile"]
            assert profile["version"].endswith("/feature_envy/v9"), profile
            assert profile["elimination_contract"].endswith(
                "detector-elimination-v1"
            ), profile
            assert "target_patch_identity_contract" not in profile, profile
            assert "declaration_uniqueness_contract" not in profile, profile

            path.write_text(after, encoding="utf-8")
            verified = _bridge(
                project,
                "verify",
                language=language,
                location=location,
                receiver="order",
            )
            assert verified["success"] is True, (language, verified)
            checkpoint = verified["checkpoint"]
            current = checkpoint["current_metrics"]
            assert current["finding_present"] is False, (language, current)
            assert checkpoint_gate_result(
                "feature_envy",
                checkpoint,
            ) is None, (language, checkpoint)

    expected_receiver_removed = PYTHON_BEFORE.split(
        "def total_price(order):", 1
    )[0] + """def total_price(order, customer):
    first = customer.unit_price
    second = customer.quantity
    third = customer.tax_rate
    fourth = customer.shipping_fee
    fifth = customer.discount
    return first + second + third + fourth - fifth
"""
    with tempfile.TemporaryDirectory(prefix="feature-envy-frozen-receiver-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.py", PYTHON_BEFORE)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        path.write_text(expected_receiver_removed, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert verified["success"] is True, verified
        current = verified["checkpoint"]["current_metrics"]
        assert current["expected_receiver_strict_hit"] is False, current
        assert current["strict_detector_hit"] is True, current
        assert current["finding_present"] is False, current

    placeholder_source = PYTHON_BEFORE.split(
        "def total_price(order):", 1
    )[0] + """def placeholder(order):
    first = order.unit_price
    second = order.quantity
    third = order.tax_rate
    fourth = order.shipping_fee
    fifth = order.discount
    return first + second + third + fourth - fifth


def total_price(order):
    return 0
"""
    with tempfile.TemporaryDirectory(prefix="feature-envy-placeholder-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.py", PYTHON_BEFORE)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        path.write_text(placeholder_source, encoding="utf-8")
        verified = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert verified["success"] is True, verified
        assert verified["checkpoint"]["current_metrics"]["finding_present"] is False, (
            verified
        )

    markers = "\n".join(f"MARKER_{index} = {index}" for index in range(20))
    with tempfile.TemporaryDirectory(prefix="feature-envy-relocation-") as temp:
        project = Path(temp)
        path = _commit(project, "demo.py", PYTHON_BEFORE)
        baseline = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert baseline["success"] is True, baseline
        path.write_text(f"{markers}\n\n{PYTHON_BEFORE}", encoding="utf-8")
        relocated = _bridge(
            project,
            "verify",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver="order",
        )
        assert relocated["success"] is False, relocated
        checkpoint = relocated["checkpoint"]
        current = checkpoint["current_metrics"]
        assert current["finding_present"] is True, current
        assert current["exact_relocation_detected"] is True, current
        assert checkpoint_gate_result(
            "feature_envy",
            checkpoint,
        ) is not None, checkpoint

    with tempfile.TemporaryDirectory(prefix="feature-envy-missing-selector-") as temp:
        project = Path(temp)
        _commit(project, "demo.py", PYTHON_BEFORE)
        missing = _bridge(
            project,
            "capture-baseline",
            language="python",
            location="demo.py:method=total_price|line=10",
            receiver=None,
        )
        assert missing["success"] is False, missing
        assert "missing_explicit_receiver_selector" in str(missing.get("error") or ""), missing

    _ordinary_guard_fail_closed()
    _exact_budget_and_denominator_contract()
    _explicit_receiver_must_own_baseline_finding()
    _selected_target_parser_recovery_is_frozen()
    _conditional_declarator_boundary_is_recovered()
    alias_gaming = _alias_folding_anti_gaming_cases()
    print(
        "nonjava-feature-envy-contract PASS "
        "languages=3 legal_owner/name/signature changes=3 exact_relocation=1 "
        "gumtree_isomorphic_peer_ambiguity=1 cpp_overload=1 "
        "ordinary_fail_closed=2 "
        "exact_budget=3 denominator_gaming=1 selector_mismatch_rejected=1"
    )
    rendered_alias_gaming = " ".join(
        f"{name}={before:g}->{after:g}"
        for name, (before, after) in alias_gaming.items()
    )
    print(
        "nonjava-envy-alias-folding PASS "
        f"gamed_verify_failed={len(alias_gaming)} {rendered_alias_gaming}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
