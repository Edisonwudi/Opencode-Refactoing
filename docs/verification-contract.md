# 验证与结果合同

本文说明 `smell_verify`、checkpoint、Target Guard 和 runner 最终验收共同执行的
正式合同。它是行为解释文档；实际 schema 和状态枚举以代码与自检为准。

## 1. 两层验收

### 1.1 通用 checkpoint contract

`runtime/python/smell_core/checkpoint_contract.py` 统一处理：

- c000 baseline；
- 生产源码 diff；
- 目标指标及其前后差值；
- build/test 结果；
- 失败原因、剩余工作和续跑条件。

checkpoint contract v8 把 source Guard 收敛为三态：

- `passed`：当前 detector 明确确认冻结 finding 已不存在；
- `remains`：冻结 finding 仍存在，或 provider 确认它被精确搬运；
- `unresolved`：detector、解析、controller、profile 或 checkpoint 无法给出可靠结论。

生产 diff、指标变化、目标连续性、successor 形态和 `semantic_closure`
不再决定 smell Guard PASS。若 Guard 明确为 `remains`，真实 production diff
带来冻结指标严格改善且 build/test 通过，可记录为非验收的 `IMPROVED`，继续
同一修复循环；它不能替代 `PASS`。`unresolved` 不得
包装为 `SMELL_GUARD_FAILED`，也不消耗 smell 修复循环；它可继续执行
独立 build/test 以保留行为证据，但不能验收为 PASS。

### 1.2 Target Guard

调用方必须提供异味类别和目标位置或身份。Guard 只验证冻结目标，不负责扫描项目并
发现所有异味：

- Long Method 等局部异味只解析目标文件；
- 只有精确冻结身份或精确代码谱系能证明是同一 finding 时，搬运才会记为 `remains`；
- 删除、重命名、移动、改签名或拆分目标本身不是失败原因；
- Guard 不再要求强类型 successor、同 hunk、引用数守恒或特定设计形态；
- Guard 不通过全仓遍历扩大目标，也不在解析失败时猜测替代目标。

c000 冻结 Guard rule/profile、唯一目标身份、baseline objectives、selector、项目
revision、目标源码、测试修改策略、解析后的 build/test 命令和验证配置；controller
另持有外部 baseline seal。身份、合同或 seal 缺失时直接拒绝。

dataset 只通过 `target_context_json` 传递白名单内的 selector 身份，例如 symbol、
container、receiver、参数组或父类。CSV 的 `evidence` 只供审计展示，不能反向构造
异味或 PASS。

## 2. Guard 的有界范围

Guard 的基本解析边界是冻结目标文件。Git diff 中的生产路径只是候选元数据，不会
自动变成全项目 AST 输入。

- 局部异味、God Class 和 Dead Code 只读显式目标及 provider 能高置信关联的精确搬运；
- Long Parameter List 只跟随冻结 owner/name，或具有精确参数/代码谱系证据的窄 successor；
- Data Clumps 只判断冻结参数组是否仍达到 product threshold；
- Feature Envy 与 Code Clone 只拒绝精确方法体或 exact token window 搬运。

Java Guard 最多解析 32 个生产文件、8 MiB 源码；超限返回
`GUARD_SCOPE_TOO_LARGE`，不会退回全仓扫描。checkpoint 只保留 bounded witness，
模型侧 decision 硬上限为 64 KiB，详细 Guard 证据硬上限为 2 MiB；build/test 日志和
diff 独立保存。

## 3. PASS 与非接受状态

### PASS / resolved

唯一接受状态。必须同时满足：

- 同版本 Target Guard 明确确认冻结 finding 已消失；
- 不存在 provider 能高置信确认的同一 finding 精确搬运；
- 存在非空生产源码 diff；
- 测试修改合同满足；
- 正式 build/test 全部通过；
- bridge 返回码、`status`、`resolution`、`success`、`accepted` 彼此一致。

Guard 不可用、结果无效或目标歧义时返回 `unresolved`，而不是 smell
失败。dataset evidence 不参与 PASS 判定。指标变化只作为诊断；冻结 finding
仍存在时继续返回 Guard failure，不形成另一种验收状态。

## 4. 有效 PASS 的硬规则

- 无生产源码 diff 时 PASS 恒为 0；这是独立候选验收门。只有在没有更高优先级的
  `remains`、`unresolved` 或 build/test 结果时才对外返回 `EDIT_REQUIRED`，且不改写
  smell Guard 结果。
- capture 后只跟踪冻结目标；selector 不能唯一定位 baseline 时直接拒绝。
- Feature Envy 的新 owner、新参数和 Move Method 设计交给 build/test；Guard 只拒绝冻结
  finding 仍在，或精确 body lineage 候选在新位置仍被 detector 判为同类异味。
- Data Clumps 只检查冻结旧参数组是否仍达到异味阈值；声明、caller、override
  和行为迁移由独立测试验证。
- `BUILD_FAILED`、`TEST_FAILED`、`SAMPLE_TEST_FAILED` 按真实失败阶段归因，不能被
  smell 状态覆盖。
- test source 不进入生产 diff；构建描述符或验证脚本变化返回
  `VERIFICATION_CONFIG_MODIFIED`。
- 正式 `project_full` 必须产生 fresh、非零且非全 skipped 的测试证据。版本输出、
  帮助输出、文件存在性和 collection-only 不能证明测试通过。

## 5. 正式验证生命周期

验证按以下阶段执行：

1. source-only Guard 返回 `passed / remains / unresolved`；
2. `remains` 才进入 smell 修复循环；`unresolved` 不让模型盲改业务代码；
3. 非 `remains` 候选在正式 fresh worktree 中执行配置的 sample 或 project-level
   build/test；测试可提供独立证据，但 `unresolved` 仍不能 PASS。

前两阶段只提供修复反馈，`acceptance=false`，不能缓存或复用为最终 PASS。最终快照
以 c000 为基线采集完整 Git diff/status，包括已提交、已暂存、未暂存和未跟踪的生产
源码与构建元数据；模型自行 commit 不能隐藏改动。

runner 最终只选择一个权威终态：

- 若最后一次 Agent `project_full` PASS 的候选 diff、fresh isolation、build/test、
  Guard、测试冻结和 artifact 都与当前候选一致，复用该次正式验证并写独立 receipt；
- 否则执行一次新的 `runner_final` 正式验证。

`sample_optimized` 的 Agent 结果始终只是修复反馈，必须由 runner 独立重跑
sample test 才能 PASS。若独立终验剩余不足，统一返回
`FINAL_VERIFY_BUDGET_EXHAUSTED`，不使用 Agent 的 PASS 替代。

正式 receipt 使用 `smell.formal-verification-receipt/v2`。已接受的 PASS 必须在
decision 与 receipt 两侧一致记录：Guard outcome=`passed` 且无失败/不确定项、存在
非空生产源码修改、build/test success=`true`。旧 v1 receipt 不可复用。

同一 diff 若 Agent 测试失败而 final 单次转绿，记为
`FLAKY_TEST_INCONCLUSIVE`；Agent 已通过而 final 仅因超时或 OOM 翻红，记为
`FINAL_VERIFY_INFRA_FAILED`。二者都不自动接受。

## 6. 修复循环与预算

- `--sample-deadline` 是样本总时间预算，默认 1800 秒；扣除终验保留时间后，
  baseline/模型阶段必须在 60–7200 秒内；
- `--final-verify-reserve` 默认 300 秒、最少 60 秒，仅供 runner 独立终验；
  baseline、模型回合和 continuation 共享前一阶段预算，到达阶段边界即停止，
  不得侵占终验保留时间；
- `--model-event-inactivity-timeout` 默认 300 秒；模型没有新 JSON 事件且没有正在运行
  的 bridge/build/test 子进程时，runner 以 `OPENCODE_TIMEOUT` fail closed；
- `--max-smell-verify-cycles` 默认 10，范围 0–10；
- `--loop-no-progress-limit` 默认 3，范围 1–5；
- 初始验证与终态 receipt 重放不消耗修复周期。

只有 production diff、当前 blocker、指标缺口和结构失败数量都未变化时才累计一次
no-progress；任一项真实变化即清零。基础设施等待不计入停滞周期。预算内失败会把
有界的基线、当前值、差值、剩余目标和唯一下一步动作反馈给同一 session。

## 7. 测试变更合同

默认策略是 `immutable`。启用 `--allow-test-changes` 后切换为
`api_migration`，但仍必须满足：

- 不删除已有测试文件；
- 不减少测试方法或断言；
- 不新增 disabled、ignored 或 assumption-skip；
- 不修改测试资源、构建描述符和验证脚本；
- 所有声明测试产生 fresh、非零的执行证据。

未变化测试复用冻结 manifest 的强度审计，added/changed test source 重新审计。
任何 PASS 都必须通过这份合同。

## 8. 状态解释

| 类别 | 典型状态 | 是否接受 |
|---|---|---:|
| 目标已解决且正式验证通过 | `PASS` / `resolved` | 是 |
| finding 仍在但 production 指标严格改善，且 build/test 通过 | `IMPROVED` / `improved`；继续循环 | 否 |
| 冻结 finding 明确仍存在 | `SMELL_GUARD_FAILED`；Guard outcome=`remains` | 否 |
| Detector/profile/contract 无法可靠判定 | 对应具体状态；Guard outcome=`unresolved` | 否 |
| 模型候选不满足合同 | `EDIT_REQUIRED`、`BUILD_FAILED`、`TEST_FAILED`、Guard failure | 否 |
| 同候选测试不稳定 | `FLAKY_TEST_INCONCLUSIVE` | 否 |
| 最终验证基础设施失败 | `FINAL_VERIFY_INFRA_FAILED` | 否 |
| Provider 或执行异常 | 对应 infra/provider 状态 | 否 |

判断结果时应同时查看 `results.csv`、`result.json`、`verify.json` 和
`runner-final-receipt.json`，不要只根据某一个 `status` 字段下结论。
