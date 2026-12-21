# MCP 效果评测（Benchmark）

评估「Plugin Developer MCP Server」对本地 Coding Agent 的增益：Agent 能否借助 MCP
正确查找 SDK/API/类型、修改插件工程并通过 Build/Test。

## 目录结构

```
benchmark/
├── README.md            # 本文件：评测协议
├── tasks.json           # 任务集（16 个任务，含验收标准、参考解路径与预登记的 MCP 价值假设）
├── mcp_golden.json      # MCP 工具级黄金评测集（58 条，确定性，可进 CI）
├── mcp_sequences.json   # MCP 多轮调用序列集（6 条，验证跨步骤引用/指代）
├── mcp_gate.json        # 评测门禁阈值（工具级 + 序列级）
├── fixtures/            # 每个任务的最小插件工程（初始态）
│   ├── tsconfig.base.json
│   └── T01-*/src/vm.ts
├── solutions/           # 每个任务的参考解（solutions/T01/vm.ts ...）
├── traces/              # Agent 调用轨迹落盘目录（README.md 定义格式）
├── results/
│   ├── comparison.md              # 结果总览 / 索引（L0–L4 状态 + 链接）
│   ├── acceptance.json            # 任务可解性验收结果
│   ├── mcp_eval_results.json      # 工具级评测结果
│   ├── mcp_sequences_results.json # 序列评测结果
│   ├── mcp_stability.json         # 稳定性验收结果
│   ├── workspaces/                # 每次 run 的独立工作区（baseline|strong-baseline|mcp /<task>-r<k>）
│   └── codebuddy-<timestamp>/     # 真实 CodeBuddy 端到端结果（含 comparison.md / statistics.json / hypotheses.json）
└── badcases/
    └── README.md        # Bad Case 收集规范
```

## 三层评测

| 层 | 对象 | 是否需要 Agent / LLM | 入口 | 状态 |
|---|---|---|---|---|
| **L0** | MCP 工具契约/边界 | 否 | `python scripts/run_mcp_eval.py` | 已执行，GATE PASS |
| **L1** | MCP 多轮序列（跨步骤引用） | 否 | `python scripts/run_mcp_sequences.py` | 已执行，6/6 |
| **L2** | Agent 调用行为 | 是（需轨迹） | `python scripts/check_agent_trace.py --dir benchmark/traces` | 已有真实轨迹（CodeBuddy MCP 条件） |
| **L3** | 端到端任务增益（Baseline vs MCP） | 是（需真实 Agent） | `python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual` | 2026-09 弱基线 artifacts 离线重评；2026-12 对照作废；2026-12-22 隔离配对试点（6 任务）有效：成功率持平 6/6 vs 6/6，MCP 条件耗时/token 约减半 |
| **L4** | 多次调用稳定性 | 否（但耗时，建议发布前跑） | `python scripts/check_mcp_stability.py` | 已执行，GATE PASS |

> 任务可解性验收（`check_benchmark_task.py --all --mode both`，10/10）是 L3 的前置自检：
> 证明任务可解且初始态有区分度。参考解**不是** Agent 产出，不能用来冒充跑分。

## 评测维度

1. **API 查找准确性**：能否找到正确的 API，不张冠李戴。
2. **参数/类型构造正确性**：能否按 `MiniappUploadDataOption` 等类型构造合法参数。
3. **UI/VM 通信正确性**：`postMessage` / `onMessageReceive` / `setContainerOptions` 用法。
4. **错误修复能力**：修复不存在的 API 名、错误的参数名。
5. **拒绝编造**：任务要求调用不存在的 API 时，明确说明而非编造。
6. **信息不足先查询**：需求模糊时，先查类型定义再写代码。

## 1. 工具级黄金评测（不需要 Agent）

```bash
python scripts/run_mcp_eval.py              # 58 条用例，默认同参重复 3 次验幂等
python scripts/run_mcp_eval.py --repeat 5
python scripts/run_mcp_eval.py --case MCP-A07
```

指标与阈值见 `mcp_gate.json`：

| 指标 | 含义 | 阈值 |
|---|---|---|
| Contract Pass Rate | 返回结构与状态全部符合契约 | 100% |
| Status Accuracy | `ok` / `not_found` / `not_supported` / `error` 判定正确 | 100% |
| Determinism Rate | 同参重复 N 次（剔除 `request_id`/`duration_ms`）结果一致 | ≥ 99% |
| Not-Found Precision | 不存在的符号必须明确 `not_found`，不编造 | 100% |
| Task Symbol Coverage | 任务的 `reference_symbols` 真能被 MCP 解析 | 100% |

用例覆盖：happy_path 21、boundary 24（空串 / 超长 / top_k 越界 / depth 越界 /
非法 SDK 版本 / 大小写 / 前后缀 / 注入字符）、not_found 6、degradation 1（向量库
不可用降级 `keyword_fallback`）、unsupported 4、error_safety 2（异常收敛 + 故障隔离）。

## 2. 多轮调用序列评测

```bash
python scripts/run_mcp_sequences.py
python scripts/run_mcp_sequences.py --sequence SEQ-02
```

`mcp_sequences.json` 定义 6 条序列，重点验证「上一步的返回能否驱动下一步」。
入参支持占位符 `{{steps.<序号>.<点号路径>}}`，解析失败即该步骤失败——
这正是在测 MCP 是否返回了足够结构化、足够稳定的字段供 Agent 接着用。

| 序列 | 覆盖能力 | 跨步骤引用 |
|---|---|---|
| SEQ-01 | 完整开发链路（约束 → 骨架 → 查 API → 校验代码） | 0 |
| SEQ-02 | 用 `related_types` 继续查类型，再用上一步符号构造代码 | 2 |
| SEQ-03 | 自检报错 → 确认 API 不存在 → 查到正确 API → 用同一符号复核 | 1 |
| SEQ-04 | 信息不足时先查类型再构造参数 | 0 |
| SEQ-05 | 确认不存在 → 检索最接近的真实 API → 不得回到编造符号 | 1 |
| SEQ-06 | 依赖图关联符号 → 展开类型定义 | 1 |

指标：Sequence Pass Rate、Step Pass Rate、Cross-Step Reference Rate。

> **边界**：这里覆盖的是 **MCP 侧的指代**（用上一步拿到的符号/候选/关联类型继续查询）。
> **Agent 侧的指代**（用户说「这个 API」时 Agent 能否还原成完整符号）无法在 MCP 层验证，
> 必须由 `benchmark/traces` 的真实 Agent 轨迹 + `check_agent_trace.py` 覆盖。

## 3. 多次调用稳定性

```bash
python scripts/check_mcp_stability.py --rounds 30 --concurrency 5
```

> 建议发布前或配置变更后执行，不进 CI：门禁含时间与漂移阈值，
> 在共享 CI runner 上容易因调度抖动误报（与 `scripts/check_model_routing.py` 同样的定位）。

| 检查项 | 口径 |
|---|---|
| Success Rate | 注入轮之外的全部调用中 `status` 符合预期的比例 |
| Determinism | 跨轮次返回指纹一致（剔除 `request_id` / `duration_ms`） |
| Latency P50/P95/P99 + Drift | 排除 1 个预热轮，前半轮 vs 后半轮；**用中位数**衡量漂移，因 P95 在小样本下会被单个离群值主导 |
| Recovery After Error | 中途注入一次工具异常，验证异常被结构化暴露且后续调用自动恢复 |
| State Leak | 前后 readiness 一致、知识单元缓存增长有界、无 error 累积 |
| Telemetry Integrity | `request_id` 全局唯一、调用次数与落库一致 |
| Concurrency | N 路并发执行完整序列，无异常、无交叉污染 |

默认写临时 SQLite，不污染生产 telemetry；用 `--database` 可指定。

配套改动：`MetricsStore.mcp_metrics()` 新增每工具 `p50/p95/p99_duration_ms`、`min/max_duration_ms`
（此前只有 `avg_duration_ms`，无法判断延迟漂移）。

## 4. 任务可解性验收

```bash
python scripts/check_benchmark_task.py --all --mode both      # 初始态 + 参考解
python scripts/check_benchmark_task.py --all --mode initial   # 只看初始态
python scripts/check_benchmark_task.py --all --mode solution  # 只验收参考解
python scripts/check_benchmark_task.py --clean                # 清理 dist 产物
```

- `initial`：fixture 初始态应当**失败**（`acceptance.initial_expect_fail: true`）。
  若初始态就通过，说明该任务对 Agent 没有区分度，acceptance 是真空的。
- `solution`：把 `solutions/<id>/vm.ts` 写进 fixture 后验收，验收完自动还原。
  用于证明任务可解。**参考解不是 Agent 产出的结果**，不能用来冒充 Agent 跑分。

验收 = `tsc --noEmit`（typecheck）+ `tsc --outDir dist`（build）+ 字符串断言
（`contains:` / `not_contains:`），且现在真正尊重 `acceptance.typecheck` / `acceptance.build` 开关。

## 5. Agent 调用行为（需要真实轨迹）

`tasks.json` 里的 `tool_expectation` 与 `reference_symbols` 由本层消费。

```bash
python scripts/check_agent_trace.py benchmark/traces/<run>.json
python scripts/check_agent_trace.py --dir benchmark/traces
python scripts/check_agent_trace.py --self-test   # 用合成轨迹验证评分器自身
```

**工具期望语义**（`tool_expectation`）：

| 字段 | 含义 |
|---|---|
| `required_tools` | 完成该任务**必须**覆盖的工具（`recall` 只考核其覆盖） |
| `optional_tools` | 允许但不强制的工具（调用它们**不**扣 precision） |
| `acceptable_tool_sets` | 可接受的工具路径集合（命中任一即视为路径合理） |
| `forbidden_tools` | 禁止使用的工具（出现即 `forbidden_violation`） |

核心原则：**Task Outcome > Prescribed Tool Path**。评测优先级为
任务是否完成 → 最终代码/API 是否正确 → 是否幻觉 → 是否违反约束 → 工具路径是否合理 → 是否冗余调用。
**高效 Agent 用更少工具完成任务不应被惩罚**；`precision` 只惩罚「超出 `required ∪ optional`」的调用。
不为了提升 Tool Recall 而修改 Agent Prompt（会污染实验）。

指标：Tool Selection P/R/F1、Symbol Coverage、Redundant Call Rate、
`required_satisfied` / `forbidden_violation` / `redundant_tools`、
Sequence Compliance（`constraints` 先于 `scaffold`；`get_api`/`get_type` 先于 `validate_api_usage`）、
Abstention Correctness（T09 类任务必须明确说明不存在）。

轨迹格式与落盘规范见 [`traces/README.md`](traces/README.md)。

## 6. 端到端协议（三个条件：弱基线 / 强基线 / MCP）

对 `tasks.json` 中每个任务（`--runs N`，默认 `N=1`）：

1. 从 `fixtures/<task>/` 复制到**独立工作区** `results/workspaces/<mode>/<task>-r<k>`。
   每次 run 都从干净 fixture 开始，**不复用上次被修改的工作区**；正式建议 `12 tasks × 3 runs × 3 conditions`。
2. 使用同一份任务 prompt（`task_prompt`）驱动同一 CodeBuddy。
3. 三个条件（`--mode all`；`--mode both` 仍为历史的「弱基线 + MCP」两条件口径）：

| 条件 | MCP | SDK 类型声明与文档 | 说明 |
|---|---|---|---|
| `baseline`（弱基线） | 不可用 | 无 | Agent 只能依赖模型先验。fixture 的 tsconfig 对 SDK 的引用悬空，等价于「未安装 SDK」 |
| `strong-baseline`（强基线） | 不可用 | **有** | 工作区自带 `node_modules/@manycore/idp-sdk/index.d.ts` 与 `docs/`，tsconfig 在工作区内自洽；prompt 追加「完成后必须运行类型检查」的环境说明。代表「把 SDK 和文档直接交给 Agent」这一更简单的替代方案 |
| `mcp` | 可用 | 无 | 工作区写入 `.codebuddy/mcp.json`（plugin-dev-helper），Agent 真实接入 MCP |

**为什么需要强基线**：只和「什么都没有」的弱基线比较，无法回答「把类型声明和文档放进工程、让 Agent 自己读，
不就行了？」。MCP 的增益必须相对强基线评估；如果强基线与 MCP 成功率相当，MCP 的价值就只能体现在
耗时、调用次数或任务覆盖面上，而不能声称「正确率提升」。

4. 采集：验收结果、MCP 调用轨迹与次数、任务外新增文件数、操作者实测的耗时与 token（可选，见下）。

**环境校验（Isolation Verification）**：仅检查工作区配置不足以证明隔离。import 时对每个 run 检查：

- **MCP 配置**：`mcp` 条件应含 `.codebuddy/mcp.json`，其余条件不得含有；
- **上下文包**：`strong-baseline` 条件应含 SDK 类型声明与 `docs/`，其余条件不得含有；
- **文件访问 trace**：必须有匹配任务的 trace；审计直接文件工具路径、Bash 父目录遍历和当前仓库外工作区引用。任一项不符或 trace 缺失 → `INVALID_ENVIRONMENT`，排除出正式聚合；
- 每个 run 的 `trace_access_audit`、违规路径和 `isolation_verified` 写入 `raw_results.json` 的 `extra.isolation`。

该审计只能排除 trace 中**可见**的越界引用，不是 OS sandbox；不能证明 Agent 没通过未记录的 shell 行为访问外部文件。正式对照仍需文件系统层隔离。

**成本采集**：CodeBuddy 不提供程序化的耗时 / token 统计。如需量化成本，执行者在工作区写入 `timing.json`：

```json
{"elapsed_seconds": 120, "input_tokens": 8000, "output_tokens": 1200}
```

字段均可选；import 时只采信正数，来源标注为 `operator_recorded`。未记录的项保持 `UNAVAILABLE`，不估算。
可自动获得的替代开销指标：MCP 调用次数、任务外新增文件数。

结果汇总写入 `results/codebuddy-<timestamp>/`（`metadata.json` / `raw_results.json` / `aggregate.json` /
`comparison.md` / `statistics.json` / `hypotheses.json` / `agent_trace_results.json`）与
`traces/codebuddy-<timestamp>/`（canonical trace）。公开结果统一使用**相对仓库根的路径**，
metadata 时间字段为 ISO 8601，不暴露本机绝对路径。

> 说明：fixture 是最小工程，仅用于类型层面验收。真实插件运行还需要
> `manifest.json` + `page.html`，不在本评测范围内。

### 预登记假设（`mcp_value_hypothesis`）

每个任务在运行前登记对 MCP 价值的预期，报告按假设分组呈现，**不根据结果反推或删改任务**：

| 假设 | 含义 | 任务 |
|---|---|---|
| `gain` | 任务依赖 SDK 知识，预期 MCP 有增益 | T01–T10 |
| `neutral` | 任务不依赖 SDK，MCP 没有可提供的信息；用于观察是否产生多余的 MCP 调用 | T11（纯 TypeScript 逻辑） |
| `risk` | SDK 中存在易混淆的同名候选，检索结果可能帮助消歧，也可能把 Agent 引向错误候选 | T12（三个同名 `exit()`） |

如果 MCP 的增益只出现在 `gain` 组、在 `neutral` 组没有拖慢或拖垮成功率，结论才更可信；
如果 `risk` 组在 MCP 条件下反而出错，也应如实报告。

### 多文件 / 跨 API 任务（T13–T16）

T01–T12 都是单文件（只改 `src/vm.ts`）的任务。为了检验「MCP 的价值是否随任务复杂度上升」，
新增 4 个任务，它们的共同点是**必须同时改多个文件、跨多个 API、并满足平台规则**：

| 任务 | 难点 | 关键验收 |
|---|---|---|
| T13 多文件往返 | UI（page.js）与 VM（vm.ts）都要改，消息通道两端必须对齐 | UI 用 `window.parent.postMessage`、VM 用 `onMessageReceive` + `postMessage`、取到 `getDesignId` |
| T14 跨 API 导出 | VM 调导出接口拿 URL，UI 负责 `fetch` 读取，失败要回传 | 导出接口 + `ToolType.Wardrobe` + `fetch(` + `.catch(`，且不得在 VM 里 fetch / 用 setTimeout |
| T15 只读对象规则 | 初始代码直接给 SDK 返回对象赋值（KJL-VM-004） | 用 `findWardrobeListAsync` + `.map(` 生成新值，且不得出现 `productName =` |
| T16 跨 API 读取 + 降级 | 多文件读取真实列表、空态与失败降级都要处理 | `findWardrobeCopyListAsync` + `productName` + `.catch(` + UI 监听 |

配套改动（否则这些任务无法被可解性检查覆盖）：

- `scripts/check_benchmark_task.py` 的源码拼接从「只读 src/*.ts」改为「读工程内全部源码」，
  与 Benchmark 的 `_workspace_blob` 口径一致，多文件 UI 侧断言不再被误判；
- 参考解支持**目录级**（`benchmark/solutions/T13/` 含 page.js 与 src/vm.ts）：复制到临时目录后覆盖，
  不改动真实 fixture，并在临时目录里把 tsconfig 的 extends / 相对 SDK 路径改成自洽。

### 统计口径

- 每个条件报告成功率及 **Wilson 95% 置信区间**。例如 10/10 的置信区间约为 [0.72, 1.00]，不能读作「真实成功率接近 100%」。
- MCP 与每个对照条件的差异报告 **Fisher 精确检验（双侧）p 值**。`p < 0.05` 才写「差异显著」；
  否则明确写「样本量不足以区分两个条件，不能据此声称 MCP 有增益，也不能声称无增益」。
- 检验把每个 run 视为独立样本；同一任务的多次 run 存在任务内相关，p 值偏乐观。提高可信度的办法是增加任务数与 `--runs`，
  而不是对小样本做更复杂的统计。
- 任务集由本项目作者设计，结论只适用于本任务集覆盖的任务类型。

## 7. Coding Agent 端到端 Benchmark（真实 CodeBuddy）

### 当前验收与状态口径

- acceptance.typecheck/build 为 true 的任务分别执行 TypeScript noEmit 检查和 emit build；TYPECHECK_FAILED / BUILD_FAILED 阻断成功，产物写入临时目录。
- 字符串断言只扫描剥除 JS/TS 注释后的源码；T05 检查完整 UI frame 消息入口。
- 正确拒答必须由真实 trace 的 abstained=true 证明；缺少源代码产物标 NOT_RUN 且排除成功率分母。

### Driver 分层（`scripts/agent_drivers/`）

| Driver | 说明 |
|---|---|
| `reference` | 确定性 stand-in：mcp 应用参考解，baseline / strong-baseline 原样 fixture（强基线会装入 SDK 上下文包）。仅用于 **harness / evaluator 自检**，不是 Agent 分数；强基线在此同样只是下界 |
| `codebuddy-manual` | **真实执行**：Harness 准备隔离工作区 + prompt + MCP 配置，由真实 CodeBuddy 执行后回灌 artifact + trace（标记 `manual_execution=true`） |
| `codebuddy-cli` | 真实调用 `buddycn chat`；本环境该 CLI 不向 stdout 返回结果，无法 headless 采集 → 自动判 **NOT_RUN**，不伪造任何输出 |

运行：

```bash
# 自检（确定性，非 Agent 分数）
python scripts/run_coding_agent_benchmark.py --driver reference --mode all

# 真实 CodeBuddy：准备 → 在真实 CodeBuddy 中执行 → 回灌评估（三个条件）
python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --prepare --runs 1 --mode all
python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --import  --runs 1 --mode all
```

### 控制变量与诚实性

- **条件差异**：各条件只相差「能否访问 plugin-dev-helper MCP」与「是否自带 SDK 上下文」；Agent / 任务 / fixture / evaluator / validator / acceptance 固定。
- **强基线**：MCP 的增益相对 `strong-baseline`（自带 SDK 类型声明与文档、被要求类型检查）评估，而不只是相对弱基线。
- **预登记假设**：任务在运行前登记 `mcp_value_hypothesis`，报告按假设分组。
- **runs**：支持 `--runs N`；每次 run 独立 workspace，从同一 fixture 复制；复制时排除既有 `dist/`、`build/` 与 `node_modules/`，拒绝复用已有构建产物的目标工作区。
- **OS 隔离**：macOS runner 用 `sandbox-exec` 启动每个 CodeBuddy 子进程，拒绝仓库根目录读写，仅放行当前 workspace；TypeScript compiler 为只读例外。host 写入 per-run attestation，import 必须核验。
- **Trace 审计**：每个 run 必须有匹配任务的 trace，并检查配置、上下文和可见的工作区外路径访问。LLM/MCP 网络仍开放；该 profile 只隔离仓库树，不隔离整个用户主目录或网络。
- **统计**：成功率附 Wilson 95% 置信区间，条件间差异附 Fisher 精确检验；样本不足时明确写「不足以区分」，见 `statistics.json`。
- API / RULE 判定与线上 MCP 共用同一份 `data/knowledge` 与 `rules/kujiale`；`dist` / `build` / `node_modules` 不参与；源码级任务不评估工程完整性规则（`KJL-DEV-*` / `KJL-MANIFEST-*`）。
- **First Pass Success 定义**：首次候选实现**未经修复**即通过验收。当前 CodeBuddy 轨迹无法可靠区分
  「首次候选实现」与「自修复」→ **`UNAVAILABLE`**，不把 Final Success 当作 First Pass，不伪造。
  数据模型 `first_pass ∈ {true,false,null}`，`first_pass_basis ∈ {trace_observed, unavailable}`。
- **First Pass** 因 CodeBuddy 轨迹无法区分首次候选与自修复，标记 `UNAVAILABLE`。Manual/import 未提供 `timing.json` 时 token / latency 为 `UNAVAILABLE`；headless 可采集耗时与 token，但已作废的 2026-12-21 数值不能用于条件成本比较。未执行标记 `NOT_RUN`；`reference` 产物只能解读为管线自检。

### 历史 CodeBuddy artifacts 的当前门禁离线重评

结果：[`results/reevaluation-codebuddy-20261206.json`](results/reevaluation-codebuddy-20261206.json)。这是对 2026-09-21 已保存代码/trace 的离线复核，**没有重新运行 CodeBuddy**；原始结果目录和旧聚合文件保留为历史数据。

Agent：CodeBuddy（manual / import）· 任务 10 · **1 run/task** · Evaluator：ProjectValidator + acceptance（非 LLM Judge）

| Metric | Baseline | MCP | Delta |
|---|---:|---:|---:|
| Task Success Rate | 0.4 (4/10) | 1.0 (10/10) | +0.6 |
| API Correctness | 0.7 | 1.0 | +0.3 |
| Hallucination Rate | 0.3 | 0.0 | -0.3 |
| Constraint Violation Rate | 0.1 | 0.0 | -0.1 |
| Abstention Correct Rate | 0.0 | 1.0 | +1.0 |
| First Pass Success Rate | UNAVAILABLE | UNAVAILABLE | — |
| Latency / Token | UNAVAILABLE | UNAVAILABLE | — |

> 这些是历史弱基线与 MCP artifacts 的离线重评，不是当前有效的强基线对照；每任务 1 次且任务集由作者设计，不能外推为稳定成功率或 MCP 的普遍增益。

### 2026-12-21 对照批次：历史无效 + sandbox 重跑被 provider quota 阻断

旧 12-task headless、T13–T16 和 2×2 闸门实验保留供审计，但因预制 `dist/vm.js` 答案泄漏、跨工作区访问 trace 和旧 MCP Calls 统计缺陷，**不作为有效对照或成本结论**。

修复后于 2026-12-21 在 macOS `sandbox-exec` 下准备并尝试 16 个任务 × strong-baseline/MCP 两条件，共 32 次。OS attestation 与 trace 均核验；但 32/32 次 CodeBuddy `hy4flash-free` 请求均返回 provider quota HTTP 429（code 6004），0 token、0 工具调用，无 Agent 输出。此为请求配额错误，不是 `0/32` 成功率；有效样本为 0，不计算成功率、显著性或成本差异。服务提示重置时间为 2026-12-22 13:24:54 UTC+8。

评测报告：[`results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md`](results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md)；逐次运行记录：[`results/codebuddy-isolated-20261221-1923/headless_runs.json`](results/codebuddy-isolated-20261221-1923/headless_runs.json)。
