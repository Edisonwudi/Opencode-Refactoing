"""Run frozen Java project tests inside the acceptance image and export native JUnit evidence."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

from smell_core.config import load_project_overrides


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_suite(name):
    report = Path("/evidence") / name
    report.mkdir()
    if name == "stirling":
        project = "Stirling-PDF-v2.1.5"
        prefix = "stirling.software.SPDF.controller.api.security."
        required = {prefix + "CertSignControllerTest": 11, prefix + "CertSignControllerCoverageBoost_ESTest": 2}
        command = ["./gradlew", "--offline", "--no-daemon", "--max-workers=4", "--no-build-cache",
                   "-PnoSpotless", ":stirling-pdf:cleanTest", ":stirling-pdf:test"]
        for classname in required:
            command.extend(["--tests", classname])
        pattern = "app/core/build/test-results/test/TEST-*.xml"
    else:
        project = "directory-kerby-2.1.1"
        prefix = "org.apache.kerby.kerberos.kdc."
        required = {prefix + "AnonymousPkinitKdcTest": 1, prefix + "TokenWithAnonymousPkinitKdcTest": 1}
        pattern = "**/target/surefire-reports/TEST-*.xml"
    root = Path("/opt/projects") / project
    manifest = "/opt/opencode-runtime/project-revisions.json"
    expected = json.loads(Path(manifest).read_text())["projects"][project]["project_commit"]
    revision = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if revision != expected:
        raise ValueError(f"{project}: frozen revision mismatch ({revision} vs {expected})")

    config = next(item for item in load_project_overrides("/opt/opencode-runtime/projects.docker.yaml")
                  if item.root == root)
    env = {**os.environ, **config.env}
    if name == "kerby":
        # The same resolved test command is used by the agent for project_full verification.
        env["project_root"] = str(root)
        command = ["bash", "-ec", config.test.script]
        fixtures = [root / directory / (stem + ".pem")
                    for directory in ["kerby-kerb/kerb-common/src/test/resources", "kerby-kdc-test/src/main/resources"]
                    for stem in ["cacerttest", "kdccerttest"]]
    else:
        fixtures = sorted((root / "app/core/src/test/resources/certs").glob("test-cert.*"))
    original = {str(f.relative_to(root)): digest(f) for f in fixtures}
    result = subprocess.run(command, cwd=root, env=env)
    restored = original == {str(f.relative_to(root)): digest(f) for f in fixtures}
    counts = dict(tests=0, failures=0, errors=0, skipped=0)
    selected = {}
    for f in sorted(root.glob(pattern)):
        suite = ET.parse(f).getroot()
        stats = {k: int(suite.get(k, "0")) for k in counts}
        for key, value in stats.items():
            counts[key] += value
        if suite.get("name") in required:
            selected[suite.get("name")] = stats
        dest = report / f.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest)
    complete = all(selected.get(cls) == dict(tests=n, failures=0, errors=0, skipped=0)
                   for cls, n in required.items())
    executed = counts["tests"] - counts["skipped"]
    minimum_executed = 445 if name == "kerby" else 13
    passed = (result.returncode == 0 and complete and restored and executed >= minimum_executed
              and not (counts["errors"] or counts["failures"]))
    details = dict(passed=passed, project=project, revision=revision, command=command, exit_code=result.returncode,
                   counts=counts, required_suites=selected, fixtures_restored=restored)
    (report / "result.json").write_text(json.dumps(details, indent=2) + "\n")
    print(json.dumps(details), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    if sys.argv[1:] not in (["kerby"], ["stirling"]):
        sys.exit("Expected kerby or stirling")
    sys.exit(run_suite(sys.argv[1]))
