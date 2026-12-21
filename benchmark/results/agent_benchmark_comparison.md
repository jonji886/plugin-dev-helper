# Coding Agent Benchmark: Baseline vs MCP

> 控制变量：各条件只相差「能否访问 plugin-dev-helper MCP」与「是否自带 SDK 上下文」。
> 条件：BASELINE = 无 MCP、无 SDK 上下文；STRONG-BASELINE = 无 MCP、自带 SDK 类型声明与文档；MCP = 可访问 MCP。
> 本结果为 **reference driver（确定性 stand-in）** 的真实校验/评分结果，仅代表 harness 自检。
> 强基线在此同样只是 fixture 原样的下界，不代表真实 Agent 在该条件下的表现。
> 真实 CodeBuddy 实验见 `benchmark/results/codebuddy-*/comparison.md`（`codebuddy-manual` 驱动，manual_execution=true）。

| Metric | BASELINE | STRONG-BASELINE | MCP | Delta(MCP−BASELINE) |
|---:|---:|---:|---:|
| Task Success | 0.0 | 0.0 | 0.9167 | 0.9167 |
| First Pass | UNAVAILABLE | UNAVAILABLE | UNAVAILABLE | - |
| API Correctness | 0.8333 | 0.8333 | 1.0 | 0.1667 |
| Constraint Violation | 0.0 | 0.0 | 0.0 | 0.0 |
| Hallucination | 0.1667 | 0.1667 | 0.0 | -0.1667 |
| Harness 耗时(ms) | 2282.85 | 2339.45 | 2161.24 | -121.61 |
| Token | UNAVAILABLE | UNAVAILABLE | UNAVAILABLE | - |

**说明：reference driver 仅为 harness 自检，不是 Agent 能力分数。Harness 耗时是校验管线自身的耗时，不是 Agent 延迟。**