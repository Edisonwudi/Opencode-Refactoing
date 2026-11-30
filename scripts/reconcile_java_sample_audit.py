#!/usr/bin/env python3
"""Reconcile a previous Java sample-evidence failure list with a new audit."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-failures", type=Path, required=True)
    parser.add_argument("--current-report", type=Path, required=True)
    parser.add_argument("--current-manifest", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-csv", type=Path, required=True)
    return parser.parse_args()


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def main() -> int:
    args = parse_args()
    previous = read_json(args.previous_failures)
    report = read_json(args.current_report)
    manifest = read_json(args.current_manifest)

    sample_to_plan = manifest["sample_to_plan"]
    results = {item["execution_id"]: item for item in report["results"]}
    samples = []
    old_plan_to_samples: dict[str, list[dict]] = {}

    for old in previous["affected_samples"]:
        sample_key = f'{old["csv_name"]}:{old["sample_id"]}'
        new_execution_id = sample_to_plan.get(sample_key)
        result = results.get(new_execution_id) if new_execution_id else None
        row = {
            "sample_key": sample_key,
            "project_name": old["project_name"],
            "smell_type": old["smell_type"],
            "old_execution_id": old["execution_id"],
            "new_execution_id": new_execution_id or "",
            "execution_id_changed": bool(
                new_execution_id and new_execution_id != old["execution_id"]
            ),
            "category": result["category"] if result else "UNMAPPED",
            "status": result["status"] if result else "unmapped",
            "passed": bool(result and result["category"] == "PASS"),
        }
        samples.append(row)
        old_plan_to_samples.setdefault(old["execution_id"], []).append(row)

    plans = []
    for old_plan in previous["plans"]:
        rows = old_plan_to_samples.get(old_plan["execution_id"], [])
        new_execution_ids = sorted(
            {row["new_execution_id"] for row in rows if row["new_execution_id"]}
        )
        plans.append(
            {
                "old_execution_id": old_plan["execution_id"],
                "project_name": old_plan["project_name"],
                "sample_keys": [row["sample_key"] for row in rows],
                "new_execution_ids": new_execution_ids,
                "recovered": bool(rows) and all(row["passed"] for row in rows),
            }
        )

    unmapped = [row["sample_key"] for row in samples if not row["new_execution_id"]]
    non_pass = [row["sample_key"] for row in samples if not row["passed"]]
    recovered_plan_count = sum(plan["recovered"] for plan in plans)
    expected_plan_count = previous["evidence_missing_plan_count"]
    expected_sample_count = previous["affected_sample_count"]
    success = (
        report["complete"]
        and report["success"]
        and report["category_counts"] == {"PASS": report["plan_count"]}
        and len(plans) == expected_plan_count
        and recovered_plan_count == expected_plan_count
        and len(samples) == expected_sample_count
        and not unmapped
        and not non_pass
    )

    output = {
        "schema_version": 1,
        "success": success,
        "previous_failure_report": str(args.previous_failures),
        "current_audit_report": str(args.current_report),
        "current_execution_plan_manifest": str(args.current_manifest),
        "summary": {
            "original_evidence_missing_plan_count": expected_plan_count,
            "recovered_original_plan_count": recovered_plan_count,
            "affected_sample_count": expected_sample_count,
            "mapped_sample_count": len(samples) - len(unmapped),
            "passing_sample_count": len(samples) - len(non_pass),
            "current_plan_count_for_affected_samples": len(
                {row["new_execution_id"] for row in samples if row["new_execution_id"]}
            ),
            "unmapped_samples": unmapped,
            "non_pass_samples": non_pass,
        },
        "plans": plans,
        "samples": samples,
    }

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    with args.output_json.open("w", encoding="utf-8") as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    with args.output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(samples[0]))
        writer.writeheader()
        writer.writerows(samples)

    print(json.dumps(output["summary"], ensure_ascii=False, sort_keys=True))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
