# OpenCode 异味自动重构交付包

## Java 验收版

首次使用，请在 Linux 或 WSL 2 的空目录运行以下两条命令。需要 Python 3.8+、Git、curl 及可运行 Linux/amd64 容器的本地 Docker。

```bash
curl -fL --retry 3 -o accept.py https://github.com/Edisonwudi/Opencode-Refactoing/releases/download/acceptance-v1/accept.py
python3 accept.py --prepare --image-repository docker.io/edisonwd/autorefactor-java
```

脚本从 [GitHub 下载工具源码](https://github.com/Edisonwudi/Opencode-Refactoing/releases/tag/acceptance-v1)，从 [Docker Hub 拉取验收镜像](https://hub.docker.com/r/edisonwd/autorefactor-java/tags)。准备完成后，进入终端打印的源码目录，按[验收版 README](https://github.com/Edisonwudi/Opencode-Refactoing/blob/acceptance-v1/README.md)运行。离线自检使用 `python3 accept.py`；真实 Java 重构示例使用 `python3 scripts/try_java_sample.py`。

面向 Java、Python、C、C++ 的单 Agent 自动重构系统。模型负责定位和修改代码，
`smell_verify`、checkpoint 与 Target Guard 负责用冻结目标、生产源码 diff 和
build/test 做独立验收。

仓库包含 Agent、Skill、插件、checkpoint、数据集 runner、自检和文档；四种语言的
环境镜像单独交付，包含固定工具链、项目快照、离线依赖和 OpenCode 运行时。

## 支持范围

| 语言 | 异味范围 | 默认 Agent |
|---|---|---|
| Java | 10 种通用异味 + `refused_bequest` | `java-refactor-agent` |
| Python / C / C++ | 10 种通用异味 | `smell-refactor-agent` |

10 种通用异味：Long Method、Long Parameter List、Nested Complexity、Switch
Statements、Data Clumps、Type-1 Code Clone、God Class、Dead Code、Feature Envy、
Mysterious Name。

当前 Java 交付镜像不包含 IDEA/IDEA-Refactoring。IDEA backend 仅用于另行配置了
IDEA service 的开发环境。

## 快速上手

### 1. 获取仓库和镜像

```bash
git clone https://github.com/Edisonwudi/Opencode-Refactoing.git
cd Opencode-Refactoing

mkdir -p images runs
cp /path/to/smell-refactor-env-java.tar.gz images/
cp /path/to/SHA256SUMS images/
(cd images && sha256sum -c SHA256SUMS)

docker load -i images/smell-refactor-env-java.tar.gz
```

镜像 tag、归档文件和验收记录见 [`delivery/README.md`](delivery/README.md)。镜像均为
`linux/amd64`；ARM 主机需要仿真运行或按对应 Dockerfile 重建。

Java 日常运行统一使用 `opencode-java-refactor-env:latest`，后续环境更新替换同一标签。
实验配置仍记录实际 image ID 和挂载源码；底层构建依赖与历史交付归档保留固定身份。

### 2. 安装本地依赖并自检源码

```bash
npm ci && (cd .opencode && npm ci && cd ..)
python3 -m pip install pyyaml tree_sitter tree_sitter_language_pack
npm run check
```

要求：Node.js ≥ 18（推荐 22）、Python ≥ 3.10、Docker 24+。Ubuntu 24.04 的系统
Python 建议使用 venv。

### 3. 配置模型

```bash
export SMELL_OPENCODE_API_KEY="<api-key>"
export SMELL_OPENCODE_BASE_URL="https://api.minimaxi.com/v1"
```

key 只放在环境变量或 secret 文件中，不要写进仓库、CSV、日志或命令参数。其他
provider 的配置见 [`docs/advanced-usage.md`](docs/advanced-usage.md)。

### 4. 自检环境镜像

```bash
docker run --rm \
  --pull=never \
  --mount type=bind,src="$PWD",dst=/agent-src,readonly \
  --mount type=bind,src="$PWD/runs",dst=/runs \
  opencode-java-refactor-env:latest \
  self-check
```

`/agent-src` 是容器内挂载点，不是仓库中的目录；上面的 `--mount` 会把当前仓库
`$PWD` 映射到该路径。直接在宿主机运行脚本时应使用仓库本地路径。

该命令不调用模型，会检查只读源码挂载、运行时依赖、项目 revision、离线构建环境和
项目级验证配置。非 Java 镜像需要显式指定本语言的 smoke dataset，命令见
[`docs/language-and-dataset-contracts.md`](docs/language-and-dataset-contracts.md)。

### 5. 跑一个 Java 样本

```bash
: "${SMELL_OPENCODE_API_KEY:?请先设置并 export SMELL_OPENCODE_API_KEY}"

docker run --rm \
  --pull=never \
  --mount type=bind,src="$PWD",dst=/agent-src,readonly \
  --mount type=bind,src="$PWD/runs",dst=/runs \
  -e SMELL_OPENCODE_API_KEY \
  opencode-java-refactor-env:latest \
  --dataset /agent-src/dataset/java/delivery_schema/mysterious_name.csv \
  --sample-id 8 \
  --model minimax/MiniMax-M2.7 \
  --opencode-api-key-env SMELL_OPENCODE_API_KEY \
  --opencode-base-url "$SMELL_OPENCODE_BASE_URL" \
  --verification-mode sample_optimized \
  --agent java-refactor-agent
```

Java 产品只注册 `java-refactor-agent`；不再解析旧 IDEA agent/runner 参数。

### 6. 每种 Java 异味确定性抽 10 条

批量矩阵由宿主机脚本 `scripts/run_java_sample_matrix.py` 编排；
`--samples-per-smell` 是该脚本的选样参数，不是镜像内
`run_smell_dataset.py` 的参数。脚本不使用 `--offset` 表示样本身份，而是配合
`--seed` 为每种异味确定性抽样，并把最终 ID 和逐样本验证模式冻结到
`selection.csv`、`selection.json`。相同 seed 只保证在候选数据不变时重复得到相同
抽样；正式实验应以冻结的 `selection.json` 作为样本身份依据。

下面先只准备 11 种异味 × 10 条，共 110 条；`RUN_ROOT` 必须不存在或为空：

```bash
REPO_ROOT="$PWD"
RUN_ROOT="$REPO_ROOT/runs/java-matrix-$(date +%Y%m%d-%H%M%S)"
JAVA_IMAGE="${JAVA_IMAGE:-opencode-java-refactor-env:latest}"
PROJECTS_MANIFEST="$REPO_ROOT/docker/java-refactor-delivery/projects.java.docker.yaml"

MATRIX_ARGS=(
  --repo-root "$REPO_ROOT"
  --run-root "$RUN_ROOT"
  --image "$JAVA_IMAGE"
  --projects-manifest "$PROJECTS_MANIFEST"
  --samples-per-smell 10
  --seed "java-matrix-v1"
  --jobs 10
  --project-full-jobs 2
  --model minimax/MiniMax-M2.7
  --base-url "${SMELL_OPENCODE_BASE_URL:-https://api.minimaxi.com/v1}"
  --api-key-env SMELL_OPENCODE_API_KEY
  --verification-mode sample_optimized
  --max-smell-verify-cycles 15
  --sample-deadline 2700
  --final-verify-reserve 300
)

python3 "$REPO_ROOT/scripts/run_java_sample_matrix.py" \
  "${MATRIX_ARGS[@]}" \
  --prepare-only
```

`--jobs 10` 控制整批任务的总体并发；`--project-full-jobs 2` 仅限制其中
`project_full` 验证的并发，避免多个全项目测试同时挤占资源。

准备阶段不调用模型。检查 `$RUN_ROOT/run-config.json` 和
`$RUN_ROOT/selection.json`；当前数据应记录 `selected_count=110`，其中 100 条
`sample_optimized`、10 条 Dead Code 为 `project_full`。矩阵脚本优先从声明了
样本级测试的行中抽样；当某种异味没有足够的 `sample_optimized` 行时，会保留
CSV 的逐行验证模式。因此不要把这段流程改写成对所有 CSV 统一调用
`run_smell_dataset.py --verification-mode sample_optimized`。

确认冻结清单后，在同一个 shell 中正式运行：

```bash
: "${SMELL_OPENCODE_API_KEY:?请先设置并 export SMELL_OPENCODE_API_KEY}"

python3 "$REPO_ROOT/scripts/run_java_sample_matrix.py" \
  "${MATRIX_ARGS[@]}" \
  --resume
```

中断后仍使用相同的 `RUN_ROOT`、镜像、seed 和参数再次执行 `--resume`；runner
只续跑尚未产生终态结果的行。如果只需要部分异味，应在首次准备时重复传入
`--smell <name>`，而不是在 `--resume` 时重新筛选。若需要固定某一种异味的明确
ID，则在首次准备时只传一个
`--smell`，并重复传入 10 个 `--sample-id <id>`。显式 ID 模式会采用命令行给定的
验证模式；固定 Dead Code ID 时应把 `--verification-mode` 改为
`project_full`，不能沿用上例的 `sample_optimized`。

### 7. 查看结果

```text
runs/<run-name>/results.csv
runs/<run-name>/samples/<sample>/
  result.json
  verify.json
  runner-final-receipt.json
  diff.patch
  run.log
  artifacts/
    guard-evidence.json
    build.log
    test.log
```

最先看 `results.csv` 的 `status`、`resolution`、`accepted`、
`termination_reason` 和 `duration_seconds`。正式接受必须是 `PASS / resolved`，且
`accepted=true`；指标变化但冻结 finding 仍存在时仍是 Guard failure。完整判定方法见
[`docs/verification-contract.md`](docs/verification-contract.md)。

## 常用运行方式

### Python、C、C++

三种语言共用 runner 和验证合同，只替换镜像与 dataset。以 Python 为例：

```bash
docker run --rm \
  --mount type=bind,src="$PWD",dst=/agent-src,readonly \
  --mount type=bind,src="$PWD/runs",dst=/runs \
  -e SMELL_OPENCODE_API_KEY \
  opencode-smell-python-refactor-env:0.1.1-amd64-delivery-20260720 \
  --dataset /agent-src/dataset/nonjava/python/long_method_30.csv \
  --sample-id 1 \
  --model minimax/MiniMax-M2.7 \
  --opencode-api-key-env SMELL_OPENCODE_API_KEY \
  --opencode-base-url "$SMELL_OPENCODE_BASE_URL" \
  --verification-mode project_full
```

Feature Envy、Mysterious Name、Dead Code 清洗集以及非 Java selector/Guard 约束见
[`docs/language-and-dataset-contracts.md`](docs/language-and-dataset-contracts.md)。

### 原生 OpenCode 能力对照

```bash
: "${SMELL_OPENCODE_API_KEY:?请先设置并 export SMELL_OPENCODE_API_KEY}"

docker run --rm \
  --pull=never \
  --mount type=bind,src="$PWD",dst=/agent-src,readonly \
  --mount type=bind,src="$PWD/runs",dst=/runs \
  -e SMELL_OPENCODE_API_KEY \
  opencode-java-refactor-env:latest \
  --dataset /agent-src/dataset/java/delivery_schema/<smell>.csv \
  --sample-id <id> \
  --model minimax/MiniMax-M2.7 \
  --opencode-api-key-env SMELL_OPENCODE_API_KEY \
  --opencode-base-url "$SMELL_OPENCODE_BASE_URL" \
  --verification-mode project_full \
  --agent opencode-builtin
```

该模式不加载交付 Agent、command、Skill 或插件控制环，也不向模型提供
`smell_verify`。模型单轮退出后，runner 基于预先冻结的 c000 做一次独立最终验证。
它只支持 `direct` backend，且不会降低正式 PASS 合同。实验边界和审计方法见
[`docs/advanced-usage.md`](docs/advanced-usage.md#22-原生-opencode-对照)。

宿主机直接调用 runner、真实项目验证命令、手动 command 和外部
`benchmark-worker` 属于开发调试方式，见
[`docs/advanced-usage.md`](docs/advanced-usage.md)。

## 结果语义速查

| 结果 | 含义 | 接受 |
|---|---|---:|
| `PASS / resolved` | Guard 明确确认冻结 finding 消失，且 production diff、build/test 与正式 receipt 全部通过 | 是 |
| `IMPROVED / improved` | Guard 仍为 `remains`，但真实 production diff 使冻结指标严格改善，且 build/test 通过；继续修复 | 否 |
| `SMELL_GUARD_FAILED` | Guard 明确确认冻结 finding 仍存在（Guard outcome=`remains`） | 否 |
| 具体 detector/profile/contract 状态 | Guard 无法可靠判定（Guard outcome=`unresolved`） | 否 |
| `EDIT_REQUIRED` | 没有有效生产源码改动 | 否 |
| `BUILD_FAILED` / `TEST_FAILED` | 正式构建或测试失败 | 否 |
| `FLAKY_TEST_INCONCLUSIVE` | 同候选测试结果不稳定 | 否 |
| `FINAL_VERIFY_INFRA_FAILED` | 最终验证基础设施失败 | 否 |

不要只根据一个 `status` 字段判断 PASS。`results.csv`、`result.json`、
`verify.json` 与 `runner-final-receipt.json` 必须唯一且语义一致；正式 receipt v2
还会逐项绑定 Guard 三态、生产修改门和 build/test 结果。

## 更新与镜像边界

```bash
git pull
npm run check
```

Agent、Skill、plugin、checkpoint、runner 和权威 dataset 从 `/agent-src` 只读装配，
一般只需更新 Git。只有语言工具链、项目快照、离线依赖、lockfile，或需要固化新的
`/opt/dataset` 快照时才重建镜像。

Java 环境镜像的唯一构建入口是
`docker/java-refactor-delivery/Dockerfile.mounted-source`；交付和离线依赖验收流程见
[`delivery/README.md`](delivery/README.md)。

## 文档导航

| 文档 | 适合查什么 |
|---|---|
| [`docs/advanced-usage.md`](docs/advanced-usage.md) | provider、runner 模式、原生对照、手动 command、参数与外部控制器 |
| [`docs/verification-contract.md`](docs/verification-contract.md) | c000、Target Guard、PASS、loop、最终 receipt 与测试合同 |
| [`docs/language-and-dataset-contracts.md`](docs/language-and-dataset-contracts.md) | 四种语言范围、dataset 路径、非 Java selector、项目原生测试入口 |
| [`docs/legacy-java-image-maven-repair.md`](docs/legacy-java-image-maven-repair.md) | 旧 Java 镜像 Maven 仓库 ID 不匹配的原因与修复流程 |
| [`delivery/README.md`](delivery/README.md) | 镜像 tag/hash、载入、离线依赖和发布验收 |
| [`scripts/README.md`](scripts/README.md) | dataset 与交付物维护、审计脚本 |

`docs/` 下带日期的报告是固定时点审计或实验记录，不是日常运行入口。

## 仓库结构

```text
.opencode/agents/            Java 与多语言 Agent
.opencode/commands/          command loop policy 入口
.opencode/plugins/smell.ts   smell_verify 与 loop 状态机
.opencode/skills/            异味主 Skill 与语言 reference
runtime/python/bridge/       baseline capture / verify 入口
runtime/python/smell_core/   checkpoint、detector 与 Guard
dataset/                     Java 与非 Java 权威 CSV
scripts/                     runner、自检和维护脚本
delivery/                    交付镜像清单与验收说明
docker/                      mounted-source 与 delivery entrypoint
docs/                        使用合同和固定时点审计报告
```

日常全量自检使用 `npm run check`。实验结果、worktree、`runs/`、`node_modules/`、
`images/` 和任何 API key 都不提交到 Git。
