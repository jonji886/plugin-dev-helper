# CodeBuddy Benchmark（真实执行）：弱基线 / 强基线 / MCP

> Agent: codebuddy  |  Model: deepseek-v4.1-flash  |  Driver: codebuddy-headless-sandbox (manual_execution=false)
> Runs/task: 1  |  Tasks: 16  |  HEAD: 18ba6bc3b4e31907e11683499f82ade7aac7ef56  |  Working-tree changed paths: 1
> 控制变量：各条件使用同一 Agent、任务 prompt、初始 fixture 与 Evaluator；条件之间只相差「能否访问 MCP」与「是否自带 SDK 上下文」。

## Experiment

- 目的：定量验证 Coding Agent（CodeBuddy）接入 Plugin Dev Helper MCP 后，在插件 SDK 开发任务上的产出变化。
- 弱基线（baseline）：无 MCP、无 SDK 类型声明与文档，Agent 只能依赖模型先验。
- 强基线（strong-baseline）：无 MCP，但工作区自带 SDK 类型声明与开发文档，且被要求完成后运行类型检查。它代表「把 SDK 和文档直接交给 Agent」这一更简单的替代方案；MCP 的增益必须相对它来评估。
- MCP（mcp）：可访问 Plugin Dev Helper MCP。
- 任务在运行前登记了 MCP 价值假设（gain / neutral / risk），报告按假设分组呈现，不以结果反推任务。
- Evaluator：ProjectValidator（源码 API/规则确定性校验）+ TypeScript typecheck/build + acceptance 字符串断言；不使用 LLM Judge。
- MCP 接入点：http://127.0.0.1:8001/mcp（已部署 Plugin Dev Helper MCP）。

## Run execution status

- 20/32 attempts failed before producing an Agent result: unknown HTTP unknown.
- These attempts are excluded from all task-success, MCP-usage, and cost comparisons; they are not zero-success benchmark samples.

## 汇总

| Metric | STRONG-BASELINE | MCP | Δ(MCP−STRONG-BASELINE) |
|---|---|---|---|
| Task Success Rate | 1.00 (6/6) [0.61, 1.00] | 1.00 (6/6) [0.61, 1.00] | +0.00 |
| First Pass Success Rate | UNAVAILABLE | UNAVAILABLE | - |
| API Correctness | 1.0 | 1.0 | +0.00 |
| Constraint Violation Rate | 0.0 | 0.0 | +0.00 |
| Hallucination Rate | 0.0 | 0.0 | +0.00 |
| Abstention Correct Rate | 1.0 | 1.0 | - |
| Mean Latency (ms) | 52683（n=6，operator_recorded） | 27767（n=6，operator_recorded） | - |
| Token | mean total 642799.3（operator_recorded） | mean total 298041.0（operator_recorded） | - |

> 成功率括号内为 x/n 与 Wilson 95% 置信区间；n 为计入聚合的 run 数（NOT_RUN 与隔离失效的 run 不计入）。

> **First Pass Success Rate = UNAVAILABLE**：当前 CodeBuddy trace 无法可靠区分
> 「首次候选实现」与「后续自修复」，因此不把 Final Success 当作 First Pass，
> 也不伪造该指标。详见 § Limitations。

## 统计检验

| 对比 | MCP 成功率 | 对照成功率 | Δ | Fisher p（双侧） | 0.05 水平 | 结论 |
|---|---|---|---:|---:|---|---|
| MCP vs STRONG-BASELINE | 6/6 | 6/6 | +0.00 | 1.0 | 不显著 | 未达 0.05 显著水平：当前样本量不足以区分两个条件，不能据此声称 MCP 有增益，也不能声称无增益 |

- 检验把每个 run 视为独立样本；同一任务的多次 run 存在任务内相关，p 值偏乐观。
- 显著性只说明差异不像抽样波动，不说明差异来自 MCP 以外的原因是否已排除（见隔离校验与任务设计）。
- 任务集由本项目作者设计；结论仅适用于本任务集所覆盖的任务类型。

## 按预登记假设分组

| 假设 | 任务数 | STRONG-BASELINE | MCP |
|---|---:|---|---|
| 预期有增益（依赖 SDK 知识）（T01, T02, T03, T04, T05, T06, T07, T08, T09, T10, T13, T14, T16） | 13 | 成功 4/4 | 成功 4/4，平均 MCP 调用 5.25 |
| 预期无增益（不依赖 SDK，度量额外开销）（T11） | 1 | 成功 1/1 | 成功 1/1，平均 MCP 调用 0.0 |
| 可能受损（存在易混淆的同名候选）（T12, T15） | 2 | 成功 1/1 | 成功 1/1，平均 MCP 调用 4.0 |

- neutral 组用于度量 MCP 的额外开销：成功率应与对照条件相当，关注 MCP 调用数与耗时。
- risk 组检验 Agent 在易混淆候选下是否选错：MCP 既可能帮助消歧，也可能误导，结果以实测为准。

## Per-task

| Task | 假设 | Mode | Success | Failure Type | Abstained | MCP Calls | 任务外新增文件 |
|---|---|---|---|---|---|---:|---:|
| T01 | gain | strong-baseline | True | - | False | 0 | 0 |
| T02 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T03 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T04 | gain | strong-baseline | True | - | False | 0 | 0 |
| T05 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T06 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T07 | gain | strong-baseline | True | - | False | 0 | 0 |
| T08 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T09 | gain | strong-baseline | True | - | True | 0 | 0 |
| T10 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T11 | neutral | strong-baseline | True | - | False | 0 | 0 |
| T12 | risk | strong-baseline | True | - | False | 0 | 0 |
| T13 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T14 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T15 | risk | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T16 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T01 | gain | mcp | True | - | False | 6 | 0 |
| T02 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T03 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T04 | gain | mcp | True | - | False | 7 | 0 |
| T05 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T06 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T07 | gain | mcp | True | - | False | 3 | 0 |
| T08 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T09 | gain | mcp | True | - | True | 5 | 0 |
| T10 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T11 | neutral | mcp | True | - | False | 0 | 0 |
| T12 | risk | mcp | True | - | False | 4 | 0 |
| T13 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T14 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T15 | risk | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |
| T16 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | - | 0 |

## 成本与开销

| Metric | STRONG-BASELINE | MCP |
|---|---|---|
| 平均任务外新增文件数 | 0.00 | 0.00 |
| 平均 MCP 调用数 | 0.00 | 4.17 |

- 耗时与 token 仅在工作区提供操作者实测 `timing.json` 时汇总，并标注来源；headless stream usage 可采集，但 provider error run 不计入成本比较。

## MCP 使用行为（仅 MCP 条件）

| Metric | MCP | Baseline |
|---|---|---|
| Tool Selection Precision | 0.5056 | N/A |
| Tool Selection Recall | 0.8611 | N/A |
| Tool Selection F1 | 0.5587 | N/A |
| Symbol Coverage | 0.8333 | N/A |
| Redundant Call Rate | 0.0 | N/A |
| Sequence Compliance | 1.0 | N/A |
| Avg MCP Calls / Task | 4.1667 | N/A |

## Failure Analysis

- AGENT_EXECUTION_FAILED: 20

## Limitations

- fixture 为最小 TypeScript 工程，不等价于真实宿主插件运行环境
- CodeBuddy 模型可能具有随机性；样本量小时不声称统计稳定（显著性见 statistics.json）
- headless stream usage / elapsed 可程序化采集；manual/import 未提供 timing.json 时保持 UNAVAILABLE。Provider-error runs 的零用量不是有效成本观测
- baseline 是否真正禁用了全局 MCP 取决于 CodeBuddy 配置合并行为（已披露）
- First Pass Success 因 CodeBuddy trace 无法区分首次候选实现与自修复，标记 UNAVAILABLE
- 任务集由本项目作者设计；mcp_value_hypothesis 为运行前登记的假设，不是结论

**真实 Coding Agent 执行状态：EXECUTED（可计入比较 12 / 32 runs）**