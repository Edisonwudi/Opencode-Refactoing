#!/usr/bin/env python3
"""Run a fixed language/smell sample matrix with bounded Docker concurrency.

The historical filename is kept because other delivery checks import this
module.  The same runner supports Java, Python, C and C++.
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "python"))

from smell_core.verification_slots import (  # noqa: E402
    SLOT_DIRECTORY_ENV,
    SLOT_LIMIT_ENV,
)
from smell_core.loop_policy import (  # noqa: E402
    MAX_CONFIGURED_SMELL_VERIFY_CYCLES,
    MAX_SMELL_VERIFY_CYCLES,
)
from run_nonjava_verification_replay_matrix import _docker_gradle_cache_args  # noqa: E402
from sample_matrix_routes import (  # noqa: E402
    JAVA_SMELLS,
    LANGUAGES,
    agent_for_language,
    dataset_path,
    projects_manifest as default_projects_manifest,
    require_language,
    require_smell,
    smells_for_language,
)


DEFAULT_SMELLS = JAVA_SMELLS


def _language(args: argparse.Namespace) -> str:
    # Older delivery self-checks construct a minimal Namespace directly.
    return require_language(getattr(args, "language", "java"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--language", choices=LANGUAGES, default="java")
    parser.add_argument("--projects-manifest", type=Path)
    parser.add_argument("--jobs", type=int, default=10)
    parser.add_argument("--project-full-jobs", type=int, default=2)
    parser.add_argument("--build-jobs", type=int, choices=range(1, 9), help="Opt-in per-project build workers; tests retain their configured execution policy.")
    parser.add_argument("--shared-gradle-cache", action="store_true", help="Share Java compilation outputs through Gradle's native build cache.")
    parser.add_argument("--samples-per-smell", type=int, default=10)
    parser.add_argument("--seed", default="20260822")
    parser.add_argument("--model", default="minimax/MiniMax-M2.7")
    parser.add_argument("--base-url", default="https://api.minimaxi.com/v1")
    parser.add_argument("--api-key-env", default="SMELL_OPENCODE_API_KEY")
    parser.add_argument(
        "--verification-mode",
        default=None,
        help="Explicitly override dataset verification modes; otherwise preserve each CSV row.",
    )
    parser.add_argument("--sample-deadline", type=int, default=1800)
    parser.add_argument("--final-verify-reserve", type=int, default=300)
    parser.add_argument(
        "--max-smell-verify-cycles",
        type=int,
        choices=range(0, MAX_CONFIGURED_SMELL_VERIFY_CYCLES + 1),
        default=MAX_SMELL_VERIFY_CYCLES,
    )
    parser.add_argument("--smell", action="append")
    parser.add_argument(
        "--sample-id",
        action="append",
        dest="sample_ids",
        help="Select an exact sample ID; repeat to freeze a comparable matrix.",
    )
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--resume-verification-mode",
        choices=("sample_optimized", "project_full"),
    )
    parser.add_argument("--resume-concurrency", type=int)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 10:
        parser.error("--jobs must be between 1 and 10")
    if not 1 <= args.project_full_jobs <= args.jobs:
        parser.error("--project-full-jobs must be between 1 and --jobs")
    if args.samples_per_smell < 1:
        parser.error("--samples-per-smell must be positive")
    if args.sample_deadline < 1:
        parser.error("--sample-deadline must be positive")
    if not 60 <= args.final_verify_reserve < args.sample_deadline:
        parser.error(
            "--final-verify-reserve must be at least 60 seconds and smaller "
            "than --sample-deadline"
        )
    if args.resume_verification_mode and not args.resume:
        parser.error("--resume-verification-mode requires --resume")
    if args.resume_concurrency is not None:
        if not args.resume:
            parser.error("--resume-concurrency requires --resume")
        if not 1 <= args.resume_concurrency <= args.jobs:
            parser.error("--resume-concurrency must be between 1 and --jobs")
    args.language = require_language(args.language)
    selected_smells = args.smell or list(smells_for_language(args.language))
    invalid_smells = [
        smell for smell in selected_smells
        if smell not in smells_for_language(args.language)
    ]
    if invalid_smells:
        parser.error(
            f"unsupported {args.language} smell(s): {', '.join(invalid_smells)}"
        )
    if args.language == "java" and args.projects_manifest is None:
        parser.error("--projects-manifest is required for Java")
    if args.language != "java" and args.projects_manifest is not None:
        parser.error("--projects-manifest is only used for Java")
    if args.sample_ids:
        smells = selected_smells
        if len(smells) != 1:
            parser.error("--sample-id requires exactly one --smell")
        if len(args.sample_ids) != len(set(args.sample_ids)):
            parser.error("--sample-id values must be unique")
        if len(args.sample_ids) != args.samples_per_smell:
            parser.error(
                "the number of --sample-id values must match --samples-per-smell"
            )
    return args


def write_json(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def prepare_verification_slots(run_root: Path, limit: int) -> Path:
    """Create the shared lock files mounted into every sample container."""
    directory = run_root / ".project-full-slots"
    directory.mkdir(parents=True, exist_ok=True)
    for index in range(limit):
        slot = directory / f"slot-{index}.lock"
        slot.touch(exist_ok=True)
        slot.chmod(0o666)
    return directory


def numeric_sample_id(value: str) -> tuple[int, str]:
    try:
        return int(value), value
    except ValueError:
        return sys.maxsize, value


def select_samples(args: argparse.Namespace) -> list[dict[str, str]]:
    language = _language(args)
    selected: list[dict[str, str]] = []
    for smell in args.smell or list(smells_for_language(language)):
        dataset = dataset_path(args.repo_root, language, smell)
        require_smell(language, smell)
        with dataset.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if args.sample_ids:
            rows_by_id = {row["sample_id"]: row for row in rows}
            missing = [
                sample_id
                for sample_id in args.sample_ids
                if sample_id not in rows_by_id
            ]
            if missing:
                raise SystemExit(
                    f"{smell} does not contain requested sample IDs: {', '.join(missing)}"
                )
            chosen = [rows_by_id[sample_id] for sample_id in args.sample_ids]
            for row in chosen:
                selected.append(
                    {
                        "index": str(len(selected) + 1),
                        "smell": smell,
                        "sample_id": row["sample_id"],
                        "project_name": row["project_name"],
                        "dataset_verification_mode": row.get("verification_mode", ""),
                        "run_verification_mode": (
                            args.verification_mode
                            or row.get("verification_mode")
                            or "project_full"
                        ),
                        "selection_pool": "fixed_sample_ids",
                        "location": row["location"],
                    }
                )
            continue
        sample_rows = [
            row for row in rows if row.get("verification_mode") == "sample_optimized"
        ]
        candidates = (
            sample_rows
            if len(sample_rows) >= args.samples_per_smell
            else rows
        )
        if len(candidates) < args.samples_per_smell:
            raise SystemExit(
                f"{smell} has only {len(candidates)} eligible samples; "
                f"need {args.samples_per_smell}"
            )
        if candidates is sample_rows and any(
            not row.get("test_command", "").strip() for row in candidates
        ):
            raise SystemExit(f"{smell} has an eligible row without test_command")
        chosen = random.Random(f"{args.seed}:{smell}").sample(
            candidates, args.samples_per_smell
        )
        for row in sorted(chosen, key=lambda item: numeric_sample_id(item["sample_id"])):
            declared_mode = row.get("verification_mode", "")
            run_mode = args.verification_mode or declared_mode
            if not run_mode:
                run_mode = "project_full"
            selected.append(
                {
                    "index": str(len(selected) + 1),
                    "smell": smell,
                    "sample_id": row["sample_id"],
                    "project_name": row["project_name"],
                    "dataset_verification_mode": declared_mode,
                    "run_verification_mode": run_mode,
                    "selection_pool": (
                        "declared_sample_optimized"
                        if candidates is sample_rows
                        else "declared_project_full_exception"
                    ),
                    "location": row["location"],
                }
            )
    return selected


def safe_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip("-")


def read_single_result(result_path: Path) -> dict[str, str] | None:
    if not result_path.is_file():
        return None
    with result_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows[0] if len(rows) == 1 else None


def _result_is_complete(result: dict[str, Any]) -> bool:
    """A missing result is an interrupted attempt, not a completed sample."""
    return bool(str(result.get("status") or "").strip() not in {"", "RESULT_MISSING"})


def _completed_result_indices(results: list[dict[str, Any]]) -> set[str]:
    return {
        str(result.get("index"))
        for result in results
        if _result_is_complete(result)
    }


def run_one(
    args: argparse.Namespace, selected: dict[str, str], experiment_name: str
) -> dict[str, Any]:
    index = int(selected["index"])
    smell = selected["smell"]
    sample_id = selected["sample_id"]
    job_name = safe_name(
        f"{experiment_name}-{index:03d}-{smell}-s{sample_id}"
    )
    container_name = safe_name(f"jsm-{experiment_name}-{index:03d}")[-120:]
    log_path = args.run_root / "logs" / f"{index:03d}-{smell}-s{sample_id}.log"
    result_path = args.run_root / job_name / "results.csv"
    if args.resume:
        container_exists = subprocess.run(
            ["docker", "container", "inspect", container_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0
        if container_exists:
            raise RuntimeError(
                f"cannot resume while pending container still exists: {container_name}"
            )
        shutil.rmtree(args.run_root / job_name, ignore_errors=True)
        log_path.unlink(missing_ok=True)
    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        container_name,
        "--label",
        f"org.opencontainers.refactor.experiment={experiment_name}",
        "--label",
        f"org.opencontainers.refactor.job={index}",
        "--mount",
        f"type=bind,src={args.repo_root},dst=/agent-src,readonly",
        "--mount",
        f"type=bind,src={args.run_root},dst=/runs",
        *(
            [
                "--mount",
                (
                    f"type=bind,src={args.projects_manifest},"
                    "dst=/opt/opencode-runtime/projects.docker.yaml,readonly"
                ),
            ]
            if args.projects_manifest
            else []
        ),
        "-e",
        args.api_key_env,
        "-e",
        "RUN_AS_USER=smell",
        "-e",
        f"{SLOT_DIRECTORY_ENV}=/runs/.project-full-slots",
        "-e",
        f"{SLOT_LIMIT_ENV}={args.project_full_jobs}",
        *(["-e", f"SMELL_BUILD_JOBS={args.build_jobs}"] if getattr(args, "build_jobs", None) else []),
        *(
            _docker_gradle_cache_args(
                image=args.image_id, canonical_project_root=selected["project_name"]
            )
            if getattr(args, "shared_gradle_cache", False)
            and _language(args) == "java"
            else []
        ),
        args.image,
        "--dataset",
        str(dataset_path(Path("/agent-src"), _language(args), smell)),
        "--sample-id",
        sample_id,
        "--model",
        args.model,
        "--opencode-api-key-env",
        args.api_key_env,
        "--opencode-base-url",
        args.base_url,
        "--verification-mode",
        selected["run_verification_mode"],
        "--sample-deadline",
        str(args.sample_deadline),
        "--final-verify-reserve",
        str(args.final_verify_reserve),
        "--max-smell-verify-cycles",
        str(args.max_smell_verify_cycles),
        "--agent",
        agent_for_language(_language(args)),
        "--runs-root",
        "/runs",
        "--run-name",
        job_name,
    ]
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        try:
            completed = subprocess.run(
                command,
                env=os.environ,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=args.sample_deadline + 600,
                check=False,
            )
            docker_exit = completed.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", container_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            docker_exit = 124
            timed_out = True
    result = read_single_result(result_path)
    return {
        **selected,
        "job_name": job_name,
        "container_name": container_name,
        "docker_exit": docker_exit,
        "timed_out": timed_out,
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "status": result.get("status", "RESULT_MISSING") if result else "RESULT_MISSING",
        "resolution": result.get("resolution", "") if result else "",
        "accepted": result.get("accepted", "") if result else "",
        "sample_dir": result.get("sample_dir", "") if result else "",
        "log": str(log_path),
    }


def summarize(
    args: argparse.Namespace,
    selected: list[dict[str, str]],
    results: list[dict[str, Any]],
    image_id: str,
) -> dict[str, Any]:
    language = _language(args)
    status_counts = collections.Counter(result["status"] for result in results)
    completed_indices = _completed_result_indices(results)
    per_smell: dict[str, Any] = {}
    for smell in args.smell or list(smells_for_language(language)):
        rows = [result for result in results if result["smell"] == smell]
        per_smell[smell] = {
            "completed": sum(_result_is_complete(row) for row in rows),
            "accepted": sum(str(row["accepted"]).lower() == "true" for row in rows),
            "status_counts": dict(
                sorted(collections.Counter(row["status"] for row in rows).items())
            ),
        }
    return {
        "complete": all(
            str(sample.get("index")) in completed_indices for sample in selected
        ),
        "selected_count": len(selected),
        "result_count": len(results),
        "completed_count": len(completed_indices),
        "accepted_count": sum(
            str(result["accepted"]).lower() == "true" for result in results
        ),
        "status_counts": dict(sorted(status_counts.items())),
        "per_smell": per_smell,
        "image": args.image,
        "image_id": image_id,
        "language": language,
        "model": args.model,
        "verification_mode_counts": dict(
            sorted(
                collections.Counter(
                    sample["run_verification_mode"] for sample in selected
                ).items()
            )
        ),
        "jobs": args.jobs,
        "project_full_jobs": args.project_full_jobs,
        "build_jobs": getattr(args, "build_jobs", None),
        "shared_gradle_cache": getattr(args, "shared_gradle_cache", False),
        "effective_concurrency": args.resume_concurrency or args.jobs,
        "sample_deadline": args.sample_deadline,
        "final_verify_reserve": args.final_verify_reserve,
        "max_smell_verify_cycles": args.max_smell_verify_cycles,
        "seed": args.seed,
        "results": sorted(results, key=lambda item: int(item["index"])),
    }


def main() -> int:
    args = parse_args()
    args.repo_root = args.repo_root.resolve()
    if args.projects_manifest is None:
        args.projects_manifest = default_projects_manifest(args.repo_root, args.language)
    elif args.projects_manifest is not None:
        args.projects_manifest = args.projects_manifest.resolve()
    if args.language == "java" and (
        args.projects_manifest is None or not args.projects_manifest.is_file()
    ):
        raise SystemExit(f"Java project manifest is missing: {args.projects_manifest}")
    args.run_root = args.run_root.resolve()
    image_id = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"],
        text=True,
    ).strip()
    args.image_id = image_id
    prior_results: list[dict[str, Any]] = []
    if args.resume:
        if args.prepare_only:
            raise SystemExit("--resume cannot be combined with --prepare-only")
        selection_path = args.run_root / "selection.json"
        config_path = args.run_root / "run-config.json"
        if not selection_path.is_file() or not config_path.is_file():
            raise SystemExit("resume requires selection.json and run-config.json")
        selected = json.loads(selection_path.read_text(encoding="utf-8"))
        previous_config = json.loads(config_path.read_text(encoding="utf-8"))
        expected = {
            "language": args.language,
            "image": args.image,
            "image_id": image_id,
            "projects_manifest": str(args.projects_manifest) if args.projects_manifest else None,
            "model": args.model,
            "jobs": args.jobs,
            "project_full_jobs": args.project_full_jobs,
            "build_jobs": getattr(args, "build_jobs", None),
            "shared_gradle_cache": getattr(args, "shared_gradle_cache", False),
            "seed": args.seed,
            "sample_deadline": args.sample_deadline,
            "final_verify_reserve": args.final_verify_reserve,
            "max_smell_verify_cycles": args.max_smell_verify_cycles,
        }
        mismatches = {
            key: {"previous": previous_config.get(key), "current": value}
            for key, value in expected.items()
            if previous_config.get(key, False if key == "shared_gradle_cache" else None) != value
        }
        if mismatches:
            raise SystemExit(f"resume configuration mismatch: {mismatches}")
        progress_path = args.run_root / "progress.json"
        if progress_path.is_file():
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
            prior_results = [
                item
                for item in list(progress.get("results") or [])
                if isinstance(item, dict) and _result_is_complete(item)
            ]
        completed = _completed_result_indices(prior_results)
        pending = [item for item in selected if str(item.get("index")) not in completed]
        if args.resume_verification_mode:
            pending = [
                item
                for item in pending
                if item.get("run_verification_mode")
                == args.resume_verification_mode
            ]
        print(
            f"RESUMED completed={len(prior_results)} pending={len(pending)} "
            f"mode={args.resume_verification_mode or 'all'} "
            f"concurrency={args.resume_concurrency or args.jobs} image_id={image_id}",
            flush=True,
        )
    else:
        if args.run_root.exists() and any(args.run_root.iterdir()):
            raise SystemExit(f"run root is not empty: {args.run_root}")
        args.run_root.mkdir(parents=True, exist_ok=True)
        (args.run_root / "logs").mkdir()
        selected = select_samples(args)
        pending = selected
        with (args.run_root / "selection.csv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=list(selected[0]))
            writer.writeheader()
            writer.writerows(selected)
        write_json(args.run_root / "selection.json", selected)

    config = {
        "image": args.image,
        "image_id": image_id,
        "language": args.language,
        "model": args.model,
        "base_url": args.base_url,
        "api_key_env": args.api_key_env,
        "requested_verification_mode": args.verification_mode,
        "verification_mode_counts": dict(
            sorted(
                collections.Counter(
                    sample["run_verification_mode"] for sample in selected
                ).items()
            )
        ),
        "jobs": args.jobs,
        "project_full_jobs": args.project_full_jobs,
        "build_jobs": getattr(args, "build_jobs", None),
        "shared_gradle_cache": getattr(args, "shared_gradle_cache", False),
        "samples_per_smell": args.samples_per_smell,
        "seed": args.seed,
        "selected_count": len(selected),
        "repo_root": str(args.repo_root),
        "projects_manifest": str(args.projects_manifest) if args.projects_manifest else None,
        "sample_deadline": args.sample_deadline,
        "final_verify_reserve": args.final_verify_reserve,
        "max_smell_verify_cycles": args.max_smell_verify_cycles,
    }
    if not args.resume:
        write_json(args.run_root / "run-config.json", config)
        print(
            f"PREPARED samples={len(selected)} smells={len(args.smell or list(smells_for_language(args.language)))} "
            f"jobs={args.jobs} image_id={image_id}",
            flush=True,
        )
        if args.prepare_only:
            return 0
    if not os.environ.get(args.api_key_env):
        raise SystemExit(f"required environment variable is unset: {args.api_key_env}")

    prepare_verification_slots(args.run_root, args.project_full_jobs)

    experiment_name = safe_name(args.run_root.name)
    results: list[dict[str, Any]] = list(prior_results)
    with ThreadPoolExecutor(
        max_workers=args.resume_concurrency or args.jobs
    ) as executor:
        futures = {
            executor.submit(run_one, args, sample, experiment_name): sample
            for sample in pending
        }
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            summary = summarize(args, selected, results, image_id)
            write_json(args.run_root / "progress.json", summary)
            print(
                f"DONE {len(results)}/{len(selected)} "
                f"{result['smell']}#{result['sample_id']} status={result['status']} "
                f"docker_exit={result['docker_exit']} seconds={result['elapsed_seconds']}",
                flush=True,
            )

    summary = summarize(args, selected, results, image_id)
    write_json(args.run_root / "summary.json", summary)
    completion_label = "COMPLETE" if summary["complete"] else "PHASE_COMPLETE"
    print(
        completion_label + " "
        + json.dumps(
            {
                "accepted": summary["accepted_count"],
                "selected": summary["selected_count"],
                "status_counts": summary["status_counts"],
            },
            sort_keys=True,
        ),
        flush=True,
    )
    completed_indexes = _completed_result_indices(results)
    phase_complete = all(
        str(item.get("index")) in completed_indexes for item in pending
    )
    return 0 if summary["complete"] or phase_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
