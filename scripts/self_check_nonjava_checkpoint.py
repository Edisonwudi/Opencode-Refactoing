#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "runtime" / "python" / "bridge" / "smell_bridge.py"
CONFIG = ROOT / "runtime" / "python" / "smell_core" / "defaults" / "refactor.yaml"


def run(project: Path, *args: str) -> dict:
    bridge_args = [*args, "--output-detail", "audit"]
    result = subprocess.run(
        [sys.executable, str(BRIDGE), *bridge_args, "--config", str(CONFIG)],
        cwd=project,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode not in {0, 1}:
        raise AssertionError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def source(lines: int) -> str:
    body = "\n".join(f"    value += {index}" for index in range(lines))
    return f"def target(a, b, c, d, e, f):\n    value = 0\n{body}\n    return value\n"


def _init_repo(project: Path, filename: str, text: str) -> Path:
    target = project / filename
    target.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    subprocess.run(
        ["git", "config", "user.email", "self-check@example.invalid"],
        cwd=project,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Self Check"],
        cwd=project,
        check=True,
    )
    subprocess.run(["git", "add", filename], cwd=project, check=True)
    subprocess.run(["git", "commit", "-qm", "baseline"], cwd=project, check=True)
    return target


def _syntactic_source(smell: str, name: str = "target") -> str:
    if smell == "long_method":
        return source(65).replace("def target", f"def {name}", 1)
    if smell == "long_parameter_list":
        return (
            f"def {name}(a, b, c, d, e, f, g):\n"
            "    return a + b + c + d + e + f + g\n"
        )
    if smell == "nested_complexity":
        return (
            f"def {name}(value):\n"
            "    if value > 0:\n"
            "        if value > 1:\n"
            "            if value > 2:\n"
            "                if value > 3:\n"
            "                    if value > 4:\n"
            "                        return value\n"
            "    return 0\n"
        )
    if smell == "switch_statements":
        return (
            f"def {name}(value):\n"
            "    if value == 1:\n"
            "        return 'one'\n"
            "    elif value == 2:\n"
            "        return 'two'\n"
            "    else:\n"
            "        return 'other'\n"
        )
    raise AssertionError(smell)


def _check_syntactic_exact_body_peer_contract() -> None:
    smells = (
        "long_method",
        "nested_complexity",
        "long_parameter_list",
        "switch_statements",
    )
    for smell in smells:
        target_source = _syntactic_source(smell)
        peer_source = _syntactic_source(smell, "baseline_peer")
        with tempfile.TemporaryDirectory(prefix=f"nonjava-{smell}-peer-") as raw:
            project = Path(raw)
            path = _init_repo(project, "demo.py", target_source + "\n" + peer_source)
            common = (
                "--project-root", str(project),
                "--language", "python",
                "--smell", smell,
                "--location", f"{path}:method=target|line=1",
            )
            baseline = run(project, "capture-baseline", *common)
            assert baseline["success"] is True, (smell, baseline)

            # Removing only the frozen target leaves an exact-body peer that
            # already existed at c000, even though that peer is renamed and
            # moved. It is not a new relocation.
            moved_peer = _syntactic_source(smell, "renamed_baseline_peer")
            padding = "\n".join(
                f"RELOCATION_PADDING_{index} = {index}" for index in range(8)
            )
            path.write_text(padding + "\n\n" + moved_peer, encoding="utf-8")
            ambiguous_peer = run(
                project,
                "verify",
                *common,
                "--skip-build-test",
            )
            assert ambiguous_peer["success"] is False, (smell, ambiguous_peer)
            current = ambiguous_peer["checkpoint"]["current_metrics"]
            assert current["ok"] is False, (smell, current)
            assert current["error"] == (
                "GUMTREE_LINEAGE_ISOMORPHIC_BASELINE_PEER_MAPPING"
            ), (smell, current)
            identity = baseline["metrics"]["finding_identity"]
            peers = identity.get("baseline_exact_body_peers") or []
            assert (
                len(peers) == 1
                and peers[0]["declared_name"] == "baseline_peer"
                and peers[0]["target_endpoint"] is False
            ), (
                smell,
                identity,
            )

            # Deleting the decoy and renaming the real target is observationally
            # identical when both baseline declarations have the same payload.
            path.write_text(
                padding
                + "\n\n"
                + _syntactic_source(smell, "renamed_real_target"),
                encoding="utf-8",
            )
            ambiguous_target = run(
                project,
                "verify",
                *common,
                "--skip-build-test",
            )
            assert ambiguous_target["success"] is False, (
                smell,
                ambiguous_target,
            )
            target_current = ambiguous_target["checkpoint"]["current_metrics"]
            assert target_current["ok"] is False, (smell, target_current)
            assert target_current["error"] == (
                "GUMTREE_LINEAGE_ISOMORPHIC_BASELINE_PEER_MAPPING"
            ), (smell, target_current)

        with tempfile.TemporaryDirectory(prefix=f"nonjava-{smell}-relocation-") as raw:
            project = Path(raw)
            path = _init_repo(project, "demo.py", target_source)
            common = (
                "--project-root", str(project),
                "--language", "python",
                "--smell", smell,
                "--location", f"{path}:method=target|line=1",
            )
            baseline = run(project, "capture-baseline", *common)
            assert baseline["success"] is True, (smell, baseline)
            path.write_text(
                _syntactic_source(smell, "new_relocation"),
                encoding="utf-8",
            )
            relocated = run(project, "verify", *common, "--skip-build-test")
            assert relocated["success"] is False, (smell, relocated)
            current = relocated["checkpoint"]["current_metrics"]
            assert current["finding_present"] is True, (smell, current)
            assert current["exact_relocation_detected"] is True, (smell, current)


def _cpp_long_body(name: str, parameter: str) -> str:
    lines = [f"int {name}({parameter}) {{", "    int value = 0;"]
    lines.extend(f"    value += {index};" for index in range(65))
    lines.extend(("    return value;", "}"))
    return "\n".join(lines) + "\n"


def _check_cpp_same_name_overloads_are_not_targets() -> None:
    fixtures = (
        (
            "long_method",
            _cpp_long_body("process", "int target_value"),
            _cpp_long_body("process", "double sibling_value"),
        ),
        (
            "long_parameter_list",
            (
                "int process(int a, int b, int c, int d, int e, int f, int g) {\n"
                "    return a + b + c + d + e + f + g;\n"
                "}\n"
            ),
            (
                "int process(double a, double b, double c, double d, double e, "
                "double f, double g) {\n"
                "    return int(a + b + c + d + e + f + g);\n"
                "}\n"
            ),
        ),
    )
    for smell, target_source, sibling_source in fixtures:
        with tempfile.TemporaryDirectory(prefix=f"nonjava-{smell}-overload-") as raw:
            project = Path(raw)
            path = _init_repo(
                project,
                "demo.cpp",
                target_source + "\n" + sibling_source,
            )
            common = (
                "--project-root", str(project),
                "--language", "cpp",
                "--smell", smell,
                "--location", f"{path}:method=process|line=1",
            )
            baseline = run(project, "capture-baseline", *common)
            assert baseline["success"] is True, (smell, baseline)
            identity = baseline["metrics"]["finding_identity"]
            assert identity.get("parameter_fingerprints"), (smell, identity)
            siblings = identity.get("baseline_same_name_sibling_identities") or []
            assert len(siblings) == 1, (smell, identity)

            path.write_text(sibling_source, encoding="utf-8")
            deleted = run(project, "verify", *common, "--skip-build-test")
            assert deleted["success"] is True, (smell, deleted)
            current = deleted["checkpoint"]["current_metrics"]
            assert current["finding_present"] is False, (smell, current)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="nonjava-checkpoint-") as raw:
        project = Path(raw)
        target = project / "demo.py"
        target.write_text(source(65), encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=project, check=True)
        subprocess.run(["git", "config", "user.email", "self-check@example.invalid"], cwd=project, check=True)
        subprocess.run(["git", "config", "user.name", "Self Check"], cwd=project, check=True)
        subprocess.run(["git", "add", "demo.py"], cwd=project, check=True)
        subprocess.run(["git", "commit", "-qm", "baseline"], cwd=project, check=True)
        baseline_commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout.strip()
        common = (
            "--project-root", str(project),
            "--language", "python",
            "--smell", "long_method",
            "--location", f"{target}:method=target|line=1",
        )
        baseline = run(project, "capture-baseline", *common)
        assert baseline["success"] is True, baseline
        unchanged = run(project, "verify", *common, "--skip-build-test")
        assert unchanged["success"] is False, unchanged
        assert unchanged["checkpoint"]["delta"]["has_production_diff"] is False, unchanged
        target.write_text(
            source(2)
            + "\ndef unrelated_helper(a, b, c, d, e, f, g):\n"
            + "    return a + b + c + d + e + f + g\n",
            encoding="utf-8",
        )
        reduced = run(project, "verify", *common, "--skip-build-test")
        assert reduced["success"] is True, reduced
        assert reduced["status"] == "PASS", reduced
        assert (
            "cross_smell_regression"
            not in reduced["checkpoint"]["current_metrics"]
        ), reduced
        assert reduced["checkpoint"]["baseline_project_commit"] == baseline_commit, reduced
        assert reduced["snapshot"]["base_commit"] == baseline_commit, reduced
        delta = reduced["checkpoint"]["delta"]
        assert delta["has_production_diff"] is True and delta["metric_progress"] is True, reduced

        # A different function inserted over the frozen line must not
        # impersonate the original target.  The uniquely named frozen target
        # still exists later in the same explicit file and is below threshold.
        target.write_text(
            source(65).replace("def target", "def placeholder", 1)
            + "\n"
            + source(2),
            encoding="utf-8",
        )
        placeholder = run(project, "verify", *common, "--skip-build-test")
        assert placeholder["success"] is True, placeholder
        current = placeholder["checkpoint"]["current_metrics"]
        assert current["finding_present"] is False, current
        assert current["exact_relocation_detected"] is False, current

    _check_syntactic_exact_body_peer_contract()
    _check_cpp_same_name_overloads_are_not_targets()

    print(
        "Non-Java checkpoint self-check passed: "
        "unchanged=0 reduced=PASS placeholder-line=PASS "
        "gumtree-peer-ambiguity=4 new-relocations=4 cpp-overloads=2"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
