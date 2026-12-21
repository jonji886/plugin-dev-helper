# CodeBuddy Benchmark（真实执行）：弱基线 / 强基线 / MCP

> Agent: codebuddy  |  Model: UNAVAILABLE  |  Driver: codebuddy-manual (manual_execution=true)
> Runs/task: 1  |  Tasks: 16  |  Commit: 41b882e2d5998a6d639009a28c232d1f99bfc553
> 控制变量：各条件使用同一 Agent、任务 prompt、初始 fixture 与 Evaluator；条件之间只相差「能否访问 MCP」与「是否自带 SDK 上下文」。

## Experiment

- 目的：定量验证 Coding Agent（CodeBuddy）接入 Plugin Dev Helper MCP 后，在插件 SDK 开发任务上的产出变化。
- 弱基线（baseline）：无 MCP、无 SDK 类型声明与文档，Agent 只能依赖模型先验。
- 强基线（strong-baseline）：无 MCP，但工作区自带 SDK 类型声明与开发文档，且被要求完成后运行类型检查。它代表「把 SDK 和文档直接交给 Agent」这一更简单的替代方案；MCP 的增益必须相对它来评估。
- MCP（mcp）：可访问 Plugin Dev Helper MCP。
- 任务在运行前登记了 MCP 价值假设（gain / neutral / risk），报告按假设分组呈现，不以结果反推任务。
- Evaluator：ProjectValidator（源码 API/规则确定性校验）+ TypeScript typecheck/build + acceptance 字符串断言；不使用 LLM Judge。
- MCP 接入点：http://124.223.217.62:8011/mcp（已部署 Plugin Dev Helper MCP）。

## 汇总

| Metric |  | 
|---|
| Task Success Rate |  |
| First Pass Success Rate |  |
| API Correctness |  |
| Constraint Violation Rate |  |
| Hallucination Rate |  |
| Abstention Correct Rate |  |
| Mean Latency (ms) |  |
| Token |  |

> 成功率括号内为 x/n 与 Wilson 95% 置信区间；n 为计入聚合的 run 数（NOT_RUN 与隔离失效的 run 不计入）。

> **First Pass Success Rate = UNAVAILABLE**：当前 CodeBuddy trace 无法可靠区分
> 「首次候选实现」与「后续自修复」，因此不把 Final Success 当作 First Pass，
> 也不伪造该指标。详见 § Limitations。

## 统计检验

- 本次运行没有可比较的条件（需要 MCP 与至少一个对照条件同时有已执行的 run）。

- 检验把每个 run 视为独立样本；同一任务的多次 run 存在任务内相关，p 值偏乐观。
- 显著性只说明差异不像抽样波动，不说明差异来自 MCP 以外的原因是否已排除（见隔离校验与任务设计）。
- 任务集由本项目作者设计；结论仅适用于本任务集所覆盖的任务类型。

## 按预登记假设分组

| 假设 | 任务数 |  |
|---|---:|
| 预期有增益（依赖 SDK 知识）（T01, T02, T03, T04, T05, T06, T07, T08, T09, T10, T13, T14, T16） | 13 |  |
| 预期无增益（不依赖 SDK，度量额外开销）（T11） | 1 |  |
| 可能受损（存在易混淆的同名候选）（T12, T15） | 2 |  |

- neutral 组用于度量 MCP 的额外开销：成功率应与对照条件相当，关注 MCP 调用数与耗时。
- risk 组检验 Agent 在易混淆候选下是否选错：MCP 既可能帮助消歧，也可能误导，结果以实测为准。

## Per-task

| Task | 假设 | Mode | Success | Failure Type | Abstained | MCP Calls | 任务外新增文件 |
|---|---|---|---|---|---|---:|---:|
| T01 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T02 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T03 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T04 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T05 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T06 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T07 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T08 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T09 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T10 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T11 | neutral | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T12 | risk | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T13 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T14 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T15 | risk | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T16 | gain | strong-baseline | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T01 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T02 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T03 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T04 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T05 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T06 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T07 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T08 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T09 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T10 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T11 | neutral | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T12 | risk | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T13 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T14 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T15 | risk | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |
| T16 | gain | mcp | False | AGENT_EXECUTION_FAILED | False | 0 | 1 |

## 成本与开销

| Metric |  |
|---|
| 平均任务外新增文件数 |  |
| 平均 MCP 调用数 |  |

- 耗时与 token 仅在工作区提供操作者实测 `timing.json` 时汇总，并标注来源；CodeBuddy 不提供程序化统计，未记录即为 UNAVAILABLE，不估算。

## MCP 使用行为（仅 MCP 条件）

| Metric | MCP | Baseline |
|---|---|---|
| Tool Selection Precision | 0.0 | N/A |
| Tool Selection Recall | 0.0625 | N/A |
| Tool Selection F1 | 0.0 | N/A |
| Symbol Coverage | 0.0 | N/A |
| Redundant Call Rate | 0.0 | N/A |
| Sequence Compliance | 1.0 | N/A |
| Avg MCP Calls / Task | 0.0 | N/A |

## Failure Analysis

- AGENT_EXECUTION_FAILED: 32

## Limitations

- fixture 为最小 TypeScript 工程，不等价于真实宿主插件运行环境
- CodeBuddy 模型可能具有随机性；样本量小时不声称统计稳定（显著性见 statistics.json）
- token / cost / latency 无法从 CodeBuddy 程序化获取；仅当工作区提供操作者实测 timing.json 时汇总，并标注来源，否则标记 UNAVAILABLE
- baseline 是否真正禁用了全局 MCP 取决于 CodeBuddy 配置合并行为（已披露）
- First Pass Success 因 CodeBuddy trace 无法区分首次候选实现与自修复，标记 UNAVAILABLE
- 任务集由本项目作者设计；mcp_value_hypothesis 为运行前登记的假设，不是结论

**真实 Coding Agent 执行状态：无有效 runs（32 次尝试均被隔离 / 执行门禁排除）**