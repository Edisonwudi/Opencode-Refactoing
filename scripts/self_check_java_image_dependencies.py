#!/usr/bin/env python3
"""Self-check dependency-audit classification and aggregation."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from audit_java_image_dependencies import (
    _collect_text,
    classify_dependency_failure,
    parse_args,
    summarize_results,
)


def check_dataset_snapshot_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    dataset_dir = root / "dataset" / "java" / "delivery_schema"
    csv_files = sorted(dataset_dir.glob("*.csv"), key=lambda path: path.name)
    assert len(csv_files) == 11, [path.name for path in csv_files]
    row_count = 0
    manifest_lines: list[str] = []
    for path in csv_files:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        assert rows and all(row["smell_type"] == path.stem for row in rows), path
        row_count += len(rows)
        manifest_lines.append(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        )
    assert row_count == 751, row_count
    dataset_manifest_sha256 = hashlib.sha256(
        "".join(manifest_lines).encode("utf-8")
    ).hexdigest()
    refused_csv = dataset_dir / "refused_bequest.csv"

    dockerfile = (
        root
        / "docker"
        / "java-refactor-delivery"
        / "Dockerfile.mounted-source"
    ).read_text(encoding="utf-8")
    cleanup = "/opt/dataset/java/delivery_schema"
    snapshot_copy = (
        "COPY dataset/java/delivery_schema/ /opt/dataset/java/delivery_schema/"
    )
    assert cleanup in dockerfile
    assert snapshot_copy in dockerfile
    assert dockerfile.index(cleanup) < dockerfile.index(snapshot_copy)
    assert dockerfile.startswith("ARG BASE_ENV_IMAGE=")
    assert (
        dockerfile.splitlines()[0]
        == "ARG BASE_ENV_IMAGE=opencode-smell-opencode:0.1.0-amd64"
    )
    assert (
        "ARG DEPENDENCY_SOURCE_IMAGE="
        "opencode-java-refactor-source:0.1.3-project-full-fixtures-v3"
        in dockerfile
    )
    assert (
        "ARG DEPENDENCY_CLOSURE_IMAGE="
        "opencode-java-refactor-dependency-source:0.1.3-project-full-closure-v3"
        in dockerfile
    )
    assert "FROM ${DEPENDENCY_SOURCE_IMAGE} AS dependency_source" in dockerfile
    assert "FROM ${DEPENDENCY_CLOSURE_IMAGE} AS dependency_closure" in dockerfile
    assert "FROM ${BASE_ENV_IMAGE}" in dockerfile
    assert "org.opencontainers.refactor.base-environment-image=" in dockerfile
    assert (
        "ARG DELIVERY_IMAGE_TAG="
        "opencode-java-refactor-env:latest"
        in dockerfile
    )
    assert 'org.opencontainers.refactor.agent-source-mode="mounted-readonly"' in dockerfile
    assert 'org.opencontainers.refactor.idea-support="absent"' in dockerfile
    assert (
        "COPY --from=dependency_closure /opt/buildenv/ /opt/buildenv/"
        in dockerfile
    )
    assert "COPY --from=dependency_source /opt/projects/ /opt/projects/" in dockerfile
    assert (
        "COPY docker/java-refactor-delivery/projects.java.docker.yaml "
        "\\\n  /opt/opencode-runtime/projects.docker.yaml"
        in dockerfile
    )
    assert (
        "runtime/python/smell_core/defaults/projects.java.docker.yaml"
        not in dockerfile
    )
    assert "COPY .opencode/" not in dockerfile
    assert "COPY runtime/python/" not in dockerfile
    metadata_helper = "COPY scripts/update_project_revision_metadata.py /tmp/update_project_revision_metadata.py"
    assert "COPY scripts/" not in dockerfile.replace(metadata_helper, "")
    assert "rm -rf /tmp/project-full-patches /tmp/update_project_revision_metadata.py" in dockerfile
    assert (
        'ENTRYPOINT ["/usr/local/bin/run-mounted-opencode-agent"]'
        in dockerfile
    )
    assert "ARG DATASET_SNAPSHOT=java-finding-contract-v6-20260828" in dockerfile
    assert (
        f"ARG JAVA_DATASET_MANIFEST_SHA256={dataset_manifest_sha256}"
        in dockerfile
    )
    assert "org.opencontainers.refactor.dataset-snapshot=" in dockerfile
    assert "org.opencontainers.refactor.java-dataset-manifest-sha256=" in dockerfile
    assert "LC_ALL=C sha256sum -- *.csv" in dockerfile
    assert "LC_ALL=C sort -k2,2" in dockerfile
    assert "REFUSED_BEQUEST_CSV_SHA256" not in dockerfile
    assert "refused-bequest-csv-sha256" not in dockerfile

    manifest = json.loads(
        (root / "delivery" / "java-current.json").read_text(encoding="utf-8")
    )
    refused_manifest = manifest["dataset"]["refused_bequest"]
    assert refused_manifest["path"] == str(refused_csv.relative_to(root))
    assert refused_manifest["row_count"] == 30
    # java-current.json describes the already accepted archive and therefore
    # remains immutable while a new mounted-source candidate is under test.
    # The current source dataset is pinned by Dockerfile.mounted-source above;
    # it is promoted into java-current.json only after a replacement archive
    # completes the full image acceptance run.
    assert isinstance(refused_manifest["sha256"], str)
    assert re.fullmatch(r"[0-9a-f]{64}", refused_manifest["sha256"])
    assert manifest["schema_version"] == 2

    closure_dockerfile = (
        root
        / "docker"
        / "java-refactor-delivery"
        / "Dockerfile.project-full-dependency-closure"
    ).read_text(encoding="utf-8")
    for required_dependency in (
        "org.xerial:sqlite-jdbc:3.53.1.0",
        "org.apache.sis.storage:sis-netcdf:1.6",
        "edu.ucar:netcdf4:4.5.5",
        "edu.ucar:grib:4.5.5",
        "artifacts.unidata.ucar.edu/repository/unidata-all",
        "/opt/projects/guava",
        "clean package",
        "arc-jitpack-version.init.gradle",
        "publishMavenPublicationToMavenLocal",
        "-PnoLocalArc",
        "clean assemble -x test",
        "maven-metadata-central.xml",
    ):
        assert required_dependency in closure_dockerfile, required_dependency

    source_fix_dockerfile = (
        root
        / "docker"
        / "java-refactor-delivery"
        / "Dockerfile.project-full-source-fixes"
    ).read_text(encoding="utf-8")
    patch_dir = (
        root / "docker" / "java-refactor-delivery" / "project-full-patches"
    )
    expected_patches = {
        "canal-feature-envy-focused-oracle.patch",
        "canal-fastsql-schema-fixtures.patch",
        "commons-io-url-fixture.patch",
        "commons-text-url-fixture.patch",
        "h2-feature-envy-focused-oracles.patch",
        "stirling-pdf-test-certificates.patch",
        "tika-feature-envy-focused-oracles.patch",
    }
    assert {path.name for path in patch_dir.glob("*.patch")} == expected_patches
    for patch_name in expected_patches:
        assert patch_name in (dockerfile if patch_name == "stirling-pdf-test-certificates.patch" else source_fix_dockerfile)
        patch_text = (patch_dir / patch_name).read_text(encoding="utf-8")
        assert "@Ignore" not in patch_text
        assert "@Disabled" not in patch_text
    assert "cd /opt/projects/h2database" in source_fix_dockerfile
    assert "h2-feature-envy-focused-oracles.patch" in source_fix_dockerfile
    assert "tika-feature-envy-focused-oracles.patch" in source_fix_dockerfile
    assert "canal-feature-envy-focused-oracle.patch" in source_fix_dockerfile
    assert "stirling-pdf-test-certificates.patch" in dockerfile
    assert '--source-image-tag "${DELIVERY_IMAGE_TAG}" Stirling-PDF-v2.1.5' in dockerfile
    assert "f945cc7dc6fb152a59f49a803e9c7a95ec567ae1" in dockerfile
    assert "--manifest /opt/opencode-runtime/project-revisions.json" in dockerfile
    stirling_certificate_paths = {
        "app/core/src/test/resources/certs/test-cert.cer",
        "app/core/src/test/resources/certs/test-cert.crt",
        "app/core/src/test/resources/certs/test-cert.der",
        "app/core/src/test/resources/certs/test-cert.jks",
        "app/core/src/test/resources/certs/test-cert.p12",
        "app/core/src/test/resources/certs/test-cert.pem",
        "app/core/src/test/resources/certs/test-cert.pfx",
        "app/core/src/test/resources/certs/test-key.key",
        "app/core/src/test/resources/certs/test-key.pem",
    }
    stirling_patch = (
        patch_dir / "stirling-pdf-test-certificates.patch"
    ).read_text(encoding="utf-8")
    stirling_patch_paths = {
        match.group(1)
        for match in re.finditer(
            r"^diff --git a/(\S+) b/\S+$", stirling_patch, re.MULTILINE
        )
    }
    assert stirling_patch_paths == stirling_certificate_paths
    for certificate_path in sorted(stirling_certificate_paths):
        assert f"    {certificate_path} \\" in dockerfile or (
            f"    {certificate_path}; \\" in dockerfile
        )
    h2_patch = (patch_dir / "h2-feature-envy-focused-oracles.patch").read_text(
        encoding="utf-8"
    )
    for forbidden_target_call in (
        'getDeclaredMethod("updateSequenceIfRequired"',
        'getDeclaredMethod("cleanupOrder"',
        'getDeclaredMethod("scrubLayoutMap"',
    ):
        assert forbidden_target_call not in h2_patch

    feature_envy_csv = dataset_dir / "feature_envy.csv"
    with feature_envy_csv.open(newline="", encoding="utf-8-sig") as handle:
        feature_envy_rows = list(csv.DictReader(handle))
    assert len(feature_envy_rows) == 100
    assert all(row["verification_mode"] == "sample_optimized" for row in feature_envy_rows)
    focused_feature_envy_tests = {
        "9": (
            "S3FetcherInitialize_ESTest",
            "tika-pipes/tika-pipes-plugins/tika-pipes-s3",
        ),
        "31": (
            "KafkaPipesIteratorConfigure_ESTest",
            "tika-pipes/tika-pipes-plugins/tika-pipes-kafka",
        ),
        "39": ("MixedMetaManagerStart_ESTest", "meta"),
    }
    by_sample_id = {row["sample_id"]: row for row in feature_envy_rows}
    for sample_id, (test_class, module) in focused_feature_envy_tests.items():
        row = by_sample_id[sample_id]
        assert Path(row["test_file"]).stem == test_class
        assert f"-Dtest={test_class}" in row["test_command"]
        assert f"-pl {module}" in row["test_command"]

    tika_patch = (patch_dir / "tika-feature-envy-focused-oracles.patch").read_text(
        encoding="utf-8"
    )
    assert "S3FetcherInitialize_ESTest" in tika_patch
    assert "KafkaPipesIteratorConfigure_ESTest" in tika_patch
    assert ".fetch(" not in tika_patch
    assert ".poll(" not in tika_patch
    canal_patch = (
        patch_dir / "canal-feature-envy-focused-oracle.patch"
    ).read_text(encoding="utf-8")
    assert "MixedMetaManagerStart_ESTest" in canal_patch
    assert "new ZkClientx" not in canal_patch

    acceptance = manifest["acceptance"]
    assert acceptance["sample_count"] == 751
    assert acceptance["project_count"] == 13
    assert acceptance["unique_plan_count"] == 409
    assert acceptance["completed_plan_count"] == 409
    assert acceptance["category_counts"] == {"PASS": 409}
    assert acceptance["dependency_failure_count"] == 0
    assert acceptance["missing_plan_count"] == 0
    assert acceptance["selection_mismatch_count"] == 0
    assert acceptance["network"] == "none"
    assert (
        acceptance["isolation"]
        == "one_fresh_container_per_unique_execution_plan"
    )
    assert manifest["image"]["source_mode"] == "mounted-readonly"
    assert manifest["image"]["idea_support"] == "absent"
    assert manifest["static_integrity"]["errors"] == 0
    assert manifest["static_integrity"]["maven_last_updated_files"] == 0


def check_orchestration() -> None:
    with tempfile.TemporaryDirectory(prefix="dependency-audit-orchestration-") as raw:
        root = Path(raw)
        fake_baseline = root / "fake_baseline.py"
        fake_baseline.write_text(
            textwrap.dedent(
                """\
                import json
                import sys
                from pathlib import Path

                args = sys.argv[1:]
                report = Path(args[args.index("--report") + 1])
                report.parent.mkdir(parents=True, exist_ok=True)
                if "--list-execution-plans" in args:
                    value = {
                        "sample_count": 2,
                        "plans": [
                            {
                                "execution_id": "plan-pass",
                                "project_name": "demo",
                                "sample_keys": ["demo.csv:1"],
                            },
                            {
                                "execution_id": "plan-missing",
                                "project_name": "demo",
                                "sample_keys": ["demo.csv:2"],
                            },
                        ],
                    }
                    report.write_text(json.dumps(value), encoding="utf-8")
                    raise SystemExit(0)

                execution_id = args[args.index("--execution-id") + 1]
                if execution_id == "plan-pass":
                    value = {
                        "execution_id": execution_id,
                        "project_name": "demo",
                        "sample_keys": ["demo.csv:1"],
                        "status": "pass",
                        "first_pass": True,
                        "build_success": True,
                        "test_success": True,
                    }
                    returncode = 0
                else:
                    value = {
                        "execution_id": execution_id,
                        "project_name": "demo",
                        "sample_keys": ["demo.csv:2"],
                        "status": "build_failed",
                        "first_pass": False,
                        "build_success": False,
                        "test_success": False,
                    }
                    (report.parent / "build.log").write_text(
                        "No cached version of org.example:demo:1.0 "
                        "available for offline mode.\\n",
                        encoding="utf-8",
                    )
                    returncode = 1
                report.write_text(json.dumps(value), encoding="utf-8")
                raise SystemExit(returncode)
                """
            ),
            encoding="utf-8",
        )
        output = root / "audit"
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("audit_java_image_dependencies.py")),
                "--baseline-script",
                str(fake_baseline),
                "--dataset-root",
                str(root / "dataset"),
                "--project-revisions",
                str(root / "project-revisions.json"),
                "--jobs",
                "2",
                "--output",
                str(output),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        assert completed.returncode == 1, completed.stderr
        report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        assert report["complete"] is True
        assert report["plan_count"] == 2
        assert report["category_counts"] == {
            "OFFLINE_DEPENDENCY_MISSING": 1,
            "PASS": 1,
        }
        assert report["confirmed_missing_count"] == 1
        assert (output / "plans" / "plan-pass" / "result.json").is_file()
        assert (output / "plans" / "plan-missing" / "build.log").is_file()


def check_mounted_source_defaults() -> None:
    previous = os.environ.get("PROJECT_REVISIONS")
    os.environ["PROJECT_REVISIONS"] = "/opt/opencode-runtime/project-revisions.json"
    try:
        assert (
            parse_args(["--list-only"]).project_revisions
            == "/opt/opencode-runtime/project-revisions.json"
        )
    finally:
        if previous is None:
            os.environ.pop("PROJECT_REVISIONS", None)
        else:
            os.environ["PROJECT_REVISIONS"] = previous


def main() -> int:
    check_dataset_snapshot_contract()
    check_mounted_source_defaults()
    passed = classify_dependency_failure(
        {"first_pass": True},
        "Downloaded org.example:present:1.0.0 before the image was frozen.",
    )
    assert passed["category"] == "PASS"
    assert passed["coordinates"] == []

    gradle = classify_dependency_failure(
        {"first_pass": False, "status": "build_failed", "build_success": False},
        (
            "Could not resolve all artifacts for configuration 'classpath'.\n"
            "Could not download foojay-resolver-1.0.0.jar "
            "(org.gradle.toolchains:foojay-resolver:1.0.0): "
            "No cached version available for offline mode"
        ),
    )
    assert gradle["category"] == "OFFLINE_DEPENDENCY_MISSING"
    assert "org.gradle.toolchains:foojay-resolver:1.0.0" in gradle["coordinates"]

    gradle_variant = classify_dependency_failure(
        {"first_pass": False, "status": "build_failed", "build_success": False},
        "No cached version of com.example:settings-plugin:2.0 available for offline mode.",
    )
    assert gradle_variant["category"] == "OFFLINE_DEPENDENCY_MISSING"

    maven = classify_dependency_failure(
        {"first_pass": False, "status": "test_failed", "test_success": False},
        (
            "Cannot access local-all in offline mode and the artifact "
            "org.example:demo:jar:1.2.3 has not been downloaded from it before."
        ),
    )
    assert maven["category"] == "OFFLINE_DEPENDENCY_MISSING"
    assert "org.example:demo:jar:1.2.3" in maven["coordinates"]

    uncertain = classify_dependency_failure(
        {"first_pass": False, "status": "build_failed", "build_success": False},
        "Could not resolve all dependencies for configuration ':compileClasspath'.",
    )
    assert uncertain["category"] == "DEPENDENCY_RESOLUTION_FAILED"
    assert uncertain["confidence"] == "medium"

    toolchain = classify_dependency_failure(
        {"first_pass": False, "status": "build_failed", "build_success": False},
        (
            "Failed to execute goal org.mvnsearch:toolchains-maven-plugin:4.5.0:toolchain: "
            "Misconfigured toolchains. Non-existing JDK home configuration at "
            "/root/.m2/jdks/jdk-26.0.1+8"
        ),
    )
    assert toolchain["category"] == "BUILD_TOOLCHAIN_MISSING"
    assert toolchain["confidence"] == "high"

    assertion = classify_dependency_failure(
        {
            "first_pass": False,
            "status": "test_failed",
            "build_success": True,
            "test_success": False,
        },
        "Tests run: 1, Failures: 1\nexpected: <true> but was: <false>",
    )
    assert assertion["category"] == "TEST_FAILED"

    checkout = classify_dependency_failure(
        {
            "first_pass": False,
            "status": "checkout_error",
            "build_success": False,
            "test_success": False,
        },
        "checkout failed before build",
    )
    assert checkout["category"] == "INFRA_FAILED"

    with tempfile.TemporaryDirectory(prefix="dependency-audit-self-check-") as raw:
        plan_dir = Path(raw)
        (plan_dir / "build.log").write_text(
            "Could not resolve optional plugin during a successful build warning.\n",
            encoding="utf-8",
        )
        (plan_dir / "test.log").write_text(
            "Tests run: 1, Failures: 1\nexpected true but was false\n",
            encoding="utf-8",
        )
        test_result = {
            "first_pass": False,
            "status": "test_failed",
            "build_success": True,
            "test_success": False,
        }
        failed_phase_text = _collect_text(test_result, plan_dir)
        assert "optional plugin" not in failed_phase_text
        assert (
            classify_dependency_failure(test_result, failed_phase_text)["category"]
            == "TEST_FAILED"
        )

    plans = [{"execution_id": "one"}, {"execution_id": "two"}]
    partial = summarize_results(plans, [dict(passed, execution_id="one")])
    assert partial["success"] is False
    assert partial["completed_plan_count"] == 1

    complete = summarize_results(
        plans,
        [
            dict(passed, execution_id="one"),
            dict(gradle, execution_id="two"),
        ],
    )
    assert complete["success"] is False
    assert complete["confirmed_missing_count"] == 1
    assert complete["resolution_failure_count"] == 0
    assert complete["dependency_related_failure_count"] == 1
    assert complete["category_counts"] == {
        "OFFLINE_DEPENDENCY_MISSING": 1,
        "PASS": 1,
    }
    check_orchestration()
    print("java image dependency audit self-check: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
