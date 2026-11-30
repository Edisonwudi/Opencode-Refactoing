#!/usr/bin/env python3
"""Run the Java example documented in the acceptance README."""
import datetime as dt
import getpass
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]


def main():
    release = runpy.run_path(str(ROOT / "accept.py"))
    image = release["prepare_image"](ROOT.parent / release["ARCHIVE"])
    key = os.environ.get("SMELL_OPENCODE_API_KEY") or getpass.getpass(
        "粘贴智谱 Coding Plan 密钥，再按回车（输入时隐藏）："
    )
    if not key.strip():
        raise ValueError("需要有 GLM-5.3-Flash 调用权限的智谱 Coding Plan 密钥。")

    runs = ROOT / "runs" / "model"
    name = dt.datetime.now().strftime("commons-lang-13-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
    destination = runs / name
    destination.mkdir(parents=True)
    container = "autorefactor-" + name
    print(f"正在运行 Commons Lang 样本 13。本次结果保存在 {destination}", flush=True)
    # Pass the key on stdin so it stays out of the command line and Docker configuration.
    command = [
        "docker", "run", "--name", container, "-i", "--pull=never",
        "-v", f"{ROOT}:/agent-src:ro",
        "--entrypoint", "sh", image, "-c",
        'IFS= read -r SMELL_OPENCODE_API_KEY && export SMELL_OPENCODE_API_KEY && exec "$@"',
        "sample", "/usr/local/bin/run-mounted-opencode-agent",
        "--dataset", "/agent-src/dataset/java/delivery_schema/mysterious_name.csv",
        "--sample-id", "13", "--agent", "java-refactor-agent",
        "--model", "zai/glm-5.3-flash", "--opencode-api-key-env", "SMELL_OPENCODE_API_KEY",
        "--opencode-base-url", "https://open.bigmodel.cn/api/coding/paas/v4",
        "--verification-mode", "sample_optimized", "--run-name", name,
    ]
    # OpenCode needs Linux permissions for session files, even when ROOT is on NTFS.
    # Export only the review files, leaving temporary model state inside the container.
    sample = f"/runs/{name}/samples/sample-13-commons-lang-3.20.0"
    try:
        process = subprocess.run(command, input=key.strip() + "\n", text=True)
        for filename in ("result.json", "diff.patch", "verify.json", "run.log"):
            copied = subprocess.run(["docker", "cp", f"{container}:{sample}/{filename}",
                                     str(destination / filename)], capture_output=True)
            if filename == "result.json" and copied.returncode:
                raise ValueError(f"样本未生成结果，请查看终端中的错误。结果目录为 {destination}")
    finally:
        subprocess.run(["docker", "rm", "-fv", container], capture_output=True)
    report = destination / "result.json"
    result = json.loads(report.read_text(encoding="utf-8"))
    passed = (process.returncode == 0 and result.get("status") == "PASS"
              and result.get("resolution") == "resolved" and result.get("accepted") is True)
    print(f"测试结果 {report}")
    patch = report.with_name("diff.patch")
    if patch.is_file() and patch.stat().st_size:
        print(f"代码改动 {patch}")
    print("样本通过" if passed else "样本未通过")
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, EOFError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(f"样本未完成：{exc or type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
