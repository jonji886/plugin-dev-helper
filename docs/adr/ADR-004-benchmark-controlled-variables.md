# ADR-004：Coding Agent Benchmark 控制变量与诚实性原则

- 状态：已采纳
- 日期：2026-09
- 相关代码：`scripts/run_coding_agent_benchmark.py`、`benchmark/`

## 背景

要回答「MCP 对 Coding Agent 到底有多大增益」，实验必须控制变量且结果必须诚实：
在没有接入真实 LLM Coding Agent 之前，任何“效果数字”都不能冒充真实 Agent 表现。

## 决策

1. **控制变量**：Baseline 与 MCP 两组唯一差异是「是否可访问 plugin-dev-helper MCP」；
   相同任务集（`benchmark/tasks.json`）、相同初始 fixture、相同 ProjectValidator、相同 Evaluator。
2. **确定性评分**：成功判定 = acceptance 断言（contains / not_contains / regex）
   + 源文件级 API/RULE 校验，不引入 LLM Judge。
   - 源码级任务不评估工程完整性规则（KJL-DEV-\* / KJL-MANIFEST-\*），避免与任务目标无关的失败；
   - `dist/`、`build/`、`node_modules/` 一律不参与断言与校验。
3. **驱动分层与诚实性（核心）**：
   - `reference` 驱动：mcp 模式复制参考解、baseline 模式原样使用 fixture。
     它真实执行校验与评分，但 Agent 是确定性 stand-in，结果**只能解读为
     harness 自检（管线可用性 + 指标口径正确性）**，不是 Agent 能力分数；
   - `codebuddy-manual` 驱动：真实 CodeBuddy 执行。Harness 准备隔离工作区 + prompt + MCP 配置
     （baseline 不写 `.codebuddy/mcp.json`、mcp 写入），真实 Agent 执行后回灌 artifact + trace，
     标记 `manual_execution=true`；每次执行均从干净 fixture 开始，禁止复用上次结果；
   - `codebuddy-cli` 驱动：真实调用 `buddycn chat`，但本环境该 CLI 不向 stdout 返回结果/轨迹
     （仅拉起 GUI），无法 headless 采集，故显式判 `NOT_RUN`，绝不伪造输出；
   - **不可得数据（token / cost / latency）标记 `UNAVAILABLE`；未执行标记 `NOT_RUN`**，
     所有产出物（comparison.md 等）必须如实标注真实 Coding Agent 实验状态。
4. **知识库一致性**：Benchmark 的 API/RULE 判定必须使用与线上 MCP 相同的真实知识索引
   （`data/knowledge`）与规则层（`rules/kujiale`），不得使用测试用小知识库。
   *教训记录*：首版自检误用 4 符号玩具索引，导致合法 API（`IDP.Miniapp.view.*`、
   `IDP.Custom.*`）被判“幻觉”，指标完全失真——评测器与线上判定口径不一致时，
   Benchmark 数字没有意义。
5. **强基线（2026-12 补充）**：只与「无 MCP、无 SDK 上下文」的弱基线比较，无法回答「把 SDK 类型声明与文档
   直接放进工程、让 Agent 自己读并跑类型检查，不就行了？」。因此新增 `strong-baseline` 条件：无 MCP，
   工作区自带 SDK 类型声明与开发文档，prompt 要求完成后运行类型检查。MCP 的增益必须相对强基线评估。
   弱基线保留为历史口径，用于与 2026-09 的实验对比。
6. **预登记假设（2026-12 补充）**：每个任务在运行前登记 `mcp_value_hypothesis`：
   `gain`（依赖 SDK 知识）、`neutral`（不依赖 SDK，度量额外开销）、`risk`（存在易混淆的同名候选）。
   报告按假设分组，不根据结果反推或删改任务。只收集「MCP 占优」的任务会让结论失真。
7. **统计与成本口径（2026-12 补充）**：成功率附 Wilson 95% 置信区间，条件间差异附 Fisher 精确检验（双侧）；
   `p ≥ 0.05` 时明确写「不足以区分」。耗时与 token 只在操作者实测记录（`timing.json`）时汇总并标注来源，
   否则 `UNAVAILABLE`；自动可得的开销代理指标为 MCP 调用次数与任务外新增文件数。

## 后果

- 正面：管线正确性可持续回归验证；真实实验一旦接入即可直接产出可比数据。
- 代价：reference 模式指标天然接近上下界（mcp=参考解应全过、baseline=保守下界），
  对外引用时必须限定为“自检”，避免误读。
- 已执行：2026-09-21 通过 `codebuddy-manual` 完成一轮真实实验（10 任务 × 2 条件 × 1 run/task），
  结果见 `benchmark/results/codebuddy-20260921-155307/`；样本量小，不声称统计稳定。
- 已作废（2026-12-21）：虽然真实执行了 strong-baseline / MCP 与 T13–T16 批次，但复核发现 T04 的 MCP 工作区读取了预制 `dist/vm.js` 答案，多条轨迹访问了其他条件工作区；旧 trace evaluator 还把普通 Agent 工具调用计作 MCP Calls。此前报告的成功率、耗时、token 与调用量不能当作有效受控结果。原始记录保留，不回写伪装成新数据。
- 已实施的防错措施：fixture 复制排除 `dist/` / `build/`，工作区存在旧构建产物时拒绝执行；CodeBuddy 子进程通过 macOS `sandbox-exec` 拒绝仓库根目录读写、只放行当前 workspace（TypeScript 编译器只读例外）；import 核验 host 写入的 attestation 与 trace，工具评分只统计 MCP 工具。网络与仓库外用户文件不在该 profile 的完整隔离范围内。
- **修复后运行尝试：32/32 provider quota HTTP 429，排除全部样本**。0 tool calls、0 tokens、无 Agent 产出；无成功率或成本结论。配额提示 2026-12-22 13:24:54 UTC+8 重置，保持同模型重跑才能与当前协议一致。
