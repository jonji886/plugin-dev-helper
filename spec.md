# SPEC：Plugin Dev Helper

版本: v2.0
负责人: Season
状态: Living Document（与代码同步维护）

> 本文档描述**当前真实实现**的系统定位、架构、可靠性模型、评估体系与验收标准。
> 所有内容以仓库代码为事实来源（Source of Truth）：实现了什么就写什么，未实现的能力
> 明确标记，未执行的实验标记 NOT_RUN，不可获取的数据标记 UNAVAILABLE。

---

# 1. Problem / Background

某设计平台开放平台向第三方提供插件二次开发能力（OpenAPI / JS-TS SDK / 插件框架）。围绕这套能力，
真实存在的工程问题不是「缺一个聊天机器人」，而是：

- **开发知识分散**：SDK 类型定义（`*.d.ts`）、开发规范、方案导出说明散落在多个来源，检索成本高。
- **SDK 类型复杂**：命名空间深（`IDP.Custom.Common.*`）、类型/枚举/可选参数多，凭记忆容易用错。
- **API 易幻觉**：模型与编码助手容易生成「看起来合理但并不存在」的 API（如 `IDP.Miniapp.exitMiniapp`），
  或写错参数名、命名空间。
- **Coding Agent 缺少领域上下文**：通用编码助手没有本平台 SDK 的结构化知识，也没有平台级强制约束
  （UI/VM 职责、iframe 通信、本地 HTTP Server、CORS/OPTIONS 等）。
- **生成代码缺少确定性验证**：LLM 产出不可信，需要不依赖 LLM 的确定性校验来判定「是否可交付」。
- **AI 系统效果难量化**：RAG / MCP / Agent 的真实增益如果不可测量，就只能靠主观描述。

# 2. Goals

- 提供**可信的 SDK/API 查询**：精确定位符号、参数、返回值、源码行号与 SDK 版本。
- 支持 **Coding Agent 获取领域知识**：通过 MCP 把结构化能力暴露给宿主 IDE / Agent。
- **降低 API 幻觉**：查询侧精确匹配 + 校验侧确定性检测 + 拒答语义。
- 生成结果经过 **deterministic validation**：项目级校验不依赖 LLM。
- 支持 **质量追踪与回归**：请求级观测、Prompt A/B、回归门禁、分层评测。
- 能够 **定量验证 MCP 对 Coding Agent 的价值**：Baseline vs MCP 控制变量实验。

# 3. Non-goals

明确不做（避免被误解为通用平台）：

- **不是通用 Coding Agent**：不提供通用代码生成/改写能力，只聚焦本平台 SDK / 插件开发。
- **不是 IDE**：前端是知识问答与反馈界面，不是代码编辑器。
- **不是模型训练平台**：不训练/微调模型，只做应用层编排与路由。
- **不是生产插件宿主**：不提供插件运行时，不替代平台官方 Runtime。
- **不替代平台规范**：Rule Layer 是项目内维护的 POC 约束集，不代表官方规范的完整或永久版本。

# 4. Users / Use Cases

| 角色 | 场景 | 依赖能力 |
|---|---|---|
| Developer | 查 API 怎么用、参数怎么构造、源码在哪 | Chat（RAG + Citation） |
| Support / Solution Engineer | 复用标准答案、沉淀 badcase、看指标 | Observability + Feedback + Eval |
| Coding Agent（宿主 IDE） | 在本平台插件工程里写代码、修错、做平台约束自检 | MCP Tools + Validator |
| 项目维护者 | 改 Prompt / 检索 / 规则后做回归 | Prompt A/B + Regression Gate + 分层评测 |

# 5. System Architecture

```mermaid
flowchart TB
  subgraph SRC[知识来源]
    DTS[SDK *.d.ts]
    MD[docs/rag Markdown]
  end

  subgraph KB[知识层 - 离线构建]
    AST[tree-sitter AST Parser\nsdk_parser/]
    KBB[Knowledge Builder\nknowledge_builder/]
    GRAPH[Dependency Graph\nnetworkx]
    SYNC[sync_rag_docs]
    VS[(Chroma 向量库\nall-MiniLM-L6-v2)]
  end

  DTS --> AST --> KBB
  MD --> SYNC --> KBB
  KBB --> GRAPH
  KBB --> VS
  SYNC --> VS

  subgraph CONSUMER[消费方 - 在线]
    COPILOT[Developer Copilot\nFastAPI + LangGraph]
    MCP[MCP Server\n9 个只读工具]
  end
  VS --> COPILOT
  VS --> MCP
  GRAPH --> COPILOT

  subgraph AGENTENG[Coding Agent Engineering]
    VALID[Project Validator\n确定性]
    RT[Task Runtime\n状态机 + Checkpoint]
    REPAIR[Bounded Repair Loop]
    TRACE[Trace / Telemetry]
  end
  MCP --> VALID
  RT --> VALID
  VALID --> REPAIR
  RT --> TRACE

  subgraph EVAL[评估层]
    RAGEV[RAG Eval / Prompt A-B / Gate]
    MCPEV[MCP L0 / L1 / L4]
    BENCH[Coding Agent Benchmark\nBaseline vs MCP]
  end
  COPILOT --> RAGEV
  MCP --> MCPEV
  VALID --> BENCH
  TRACE --> BENCH
```

说明：Copilot 与 MCP **共享同一份知识索引与向量库**（MCP 只读复用 `VectorStore.search_hybrid`）。
Task Runtime 与 MCP / Chat 一样调用同一个 `ProjectValidator`。Benchmark 复用同一 Validator 与轨迹评分器。

# 6. Knowledge Layer

真实实现：

- **TypeScript AST 解析**（`sdk_parser/parser.py`）：基于 **tree-sitter** + `tree_sitter_typescript`
  解析 `*.d.ts`，提取 interface / type_alias / enum / class / function / const、参数、属性、方法、
  枚举、泛型与 JSDoc（含 `@deprecated`）。
- **符号模型**（`sdk_parser/models.py::Symbol`）：`aliases` 自动生成（短名 + 逐级命名空间前缀）；
  `start_line` / `end_line` 保留源码行号；`sdk_version` 默认 `1.83.0`。
- **知识产物**（`knowledge_builder/builder.py::KnowledgeBuilder`）：为每个符号写
  `data/knowledge/<id>.md` + `<id>.json`，并汇总 `data/knowledge/_index.json`
  （字段：id / name / type / namespace / description / aliases / source / sdkVersion /
   mdFile / jsonFile / references / startLine / endLine / contentHash）。
- **文档知识**（`scripts/sync_rag_docs.py`）：把 `docs/rag/**/*.md` 转成 `namespace="docs.rag"` 的知识单元。
- **依赖图**（`GraphBuilder`，位于 `knowledge_builder/builder.py`）：用 **networkx** 构建有向图，
  输出 `data/graph/dependency_graph.json`。
  - 注意：`graph_builder/` 目录当前为空占位，依赖图实现实际在 `knowledge_builder/` 内。
- **Hybrid Retrieval**（`vector_store/store.py`）：Chroma（`data/chroma`，collection `sdk_knowledge`，
  cosine）+ 自定义**词法打分**（符号/别名子串匹配 + 中文 bigram）合并。
  - 诚实说明：词法侧是自研轻量打分，**不是 BM25**，也不是标准稀疏检索。

# 7. Developer Copilot / RAG

- **后端**（`app/main.py`，FastAPI）：`/api/chat`、`/api/health`、`/api/ready`、`/api/metrics`、
  `/api/metrics/failures`、`/api/badcases*`、`/api/feedback` 等。
- **Agent 编排**（`agent/assistant.py`，LangGraph `StateGraph`），固定节点顺序：
  1. `intent_router`：识别意图/复杂度/置信度（LLM 输出 JSON，失败降级到确定性 `infer_task_type()`）。
  2. `query_rewrite`：仅当多轮（`len(messages) > 2`）时用 LLM 重写。
  3. `retrieve`：`VectorStore.search_hybrid`。
  4. `graph_expansion`：按 `dependency_graph.json` 展开相关类型并读取知识 md。
  5. `answer_generator`：生成回答。
- **Citation 装配方式**：**由系统确定性装配**（`agent/assistant.py::build_citations()` 依据
  `retrieved_docs` + `_index.json`），**不是 LLM 生成**。`citation_validity` 校验每条引用必须指向已检索文档。
- **模型路由**（`app/model_router.py`）：Router / Main / Reason / Vision 四角色（或旧三 profile）。
  默认 provider `deepseek`（`app/config.py`）。`app/llm_adapter.py` 基于 `langchain_openai.ChatOpenAI` 构造
  OpenAI 兼容适配器；**DeepSeek 故障转移真实存在**（`_deepseek_fallback_route()` + `FailoverAdapter`，
  仅对瞬时错误生效，Vision 默认不兜底）。

# 8. MCP Layer

服务：`mcp_server/`（FastMCP，**Streamable HTTP**，默认 `127.0.0.1:8001`，端点 `/mcp`；
另有 `GET /health`、`GET /ready`）。每个工具经 `container.telemetry.guarded(...)` 包裹，
异常收敛为 `{status:"error", error_type, message}` 并附加 `request_id/tool/duration_ms`。

本机默认注册 **9 个工具**；非本机监听默认不注册 `validate_plugin_project`（也可由 `MCP_PROJECT_VALIDATION_ENABLED` 显式配置）。项目校验读取服务端本地目录，不可对不可信调用方开放。指定未收录 SDK 版本时，支持版本参数的查询和校验返回 `version_unavailable`；示例与文档无独立版本证据时需明确说明。工具（`mcp_server/tools/__init__.py`）：

| Tool | purpose | input | output（要点） | failure 语义 |
|---|---|---|---|---|
| `search_docs` | 自然语言检索 SDK/API/文档 | `query`, `top_k`, `sdk_version` | `status/result_count/results[]`，含 `mode=hybrid\|keyword_fallback` | 无结果 `not_found`；向量不可用降级 `keyword_fallback` |
| `get_api` | 按符号精确查 API | `symbol`, `sdk_version` | `signature/parameters/aliases/related_types/source_lines/location` | 未命中 `found:false,status:not_found,candidate_symbols[]`（不冒充精确结果） |
| `get_type` | 查 interface/type/enum | `name`, `sdk_version` | `fields[]/enum_members[]/dependencies[]` | 未命中 `not_found + candidate_symbols` |
| `get_related_symbols` | 依赖/被引展开 | `symbol`, `depth`(1–3) | `dependencies[]/referenced_by[]` | 无关系 `not_found` |
| `get_examples` | 返回真实代码示例 | `symbol`, `language`, `sdk_version` | `examples[{code,verified_source,match}]` | 无可信示例 `not_found`，**不临时生成** |
| `validate_api_usage` | 单段代码 API 用法静态校验 | `code`, `sdk_version` | `issues[{type,severity,symbol,line,suggestions}]`，`status=ok\|invalid` | 有问题 `status:invalid` |
| `get_plugin_constraints` | 平台结构约束（Rule Layer） | `platform`, `component`, `task` | `constraints[]/required_patterns[]/references[]` | 非 kujiale `not_supported` |
| `get_plugin_scaffold` | 最小插件骨架 | `platform`, `plugin_type`, `stack`(`vanilla`/`react-ts-webpack`) | `files{}/responsibilities/communication_pattern/guidance` | 非 kujiale/tool_plugin `not_supported`；未知 stack `unsupported_stack` |
| `validate_plugin_project` | 项目级确定性校验 | `project_dir`, `sdk_version` | `ValidationResult.as_dict() + status/message` | 目录非法 `status:error, invalid_project_dir` |

# 9. Coding Agent Engineering

以下能力均**真实实现**，各自边界见「现状」列。

| 组件 | 位置 | 现状 |
|---|---|---|
| Project Validator | `mcp_server/services/project_validator.py` | 五类检查：STRUCTURE / MANIFEST / RULE / API / BUILD；统一 Issue（issue_id/severity/category/code/file/line/evidence/suggested_fix/repairable）；CORS/OPTIONS/HTTP 探活标记 `runtime_required=True`（WARNING，不静态宣布通过）；`BUILD_FAILED` 在配置了 build（`tsc_cmd`）时为 `HIGH` 且 `valid=false`（交付阻断），未配置 build 时不产生该 Issue |
| Task Runtime | `agent/runtime/task_runtime.py` | 状态机驱动生命周期、SQLite 持久化、Checkpoint、`resume()` 从最新 checkpoint 恢复、**Runtime Retry（真正消费 `RetryPolicy`）**、ArtifactVersion、Trace、**Build Gate** |
| Runtime Retry | `agent/runtime/task_runtime.py::_do_generate` | 仅对 `RETRYABLE`（Provider 超时 / 429 / 5xx / 临时网络 / MCP 临时超时）退避重试；`NON_RETRYABLE`（401/403/权限/配置）**立即失败不重试**；`REPAIRABLE` 交给 Repair Loop；耗尽 → `FAILED / RETRY_EXHAUSTED`，保留 `last_error/attempts/taxonomy`；每次尝试落 Trace（`AGENT_CALL_STARTED` / `AGENT_CALL_FAILED` / `RETRY_SCHEDULED`） |
| Build Gate | `agent/runtime/task_runtime.py::_do_build` | 配置 `build_cmd` 时用 `subprocess` 真正执行（受控配置，非 LLM 输出），捕获 exit_code / stdout / stderr / duration_ms / timeout；`exit_code==0` → `build_verified=true`，否则 `BUILD_FAILED` 并阻断 VERIFIED；**未配置 → `BUILD_SKIPPED`（`build_verified=false`），绝不冒充编译通过** |
| State Machine | `agent/runtime/state_machine.py` | 显式合法迁移表，非法迁移抛 `IllegalTransitionError` |
| Artifact Version | `agent/runtime/task_runtime.py::_save_artifact` | 每次产出 v1/v2…，与 TraceEvent 关联 |
| Checkpoint / Resume | `agent/runtime/task_runtime.py` + `repositories.py` | checkpoint 落盘（含 validation_*.json）；`resume()` 从中断处继续 |
| Repair Loop | `agent/runtime/repair.py` | `BoundedRepairLoop(max_attempts=2)`；证据驱动，仅取上轮 `repairable` 且 severity∈{CRITICAL,HIGH} 的 Issue；修复后生成新 ArtifactVersion 并**重校验**；默认 `EvidenceBasedRepairDriver` 为确定性（无 LLM，仅替换 `API_UNKNOWN_API` 幻觉符号） |
| Failure Taxonomy | `agent/runtime/errors.py` | RETRIEVAL / KNOWLEDGE_MISSING / API_HALLUCINATION / API_PARAMETER / RULE_VIOLATION / MANIFEST / PERMISSION / SDK_VERSION / MODEL / PROVIDER / MCP / VALIDATION / BUILD / RUNTIME / CHECKPOINT / UNKNOWN；附 `FailureClass`(RETRYABLE/REPAIRABLE/NON_RETRYABLE)、`RetryPolicy` 与异常分类器 `classify_agent_error` |
| Trace | `agent/runtime/trace.py` | `TaskTraceRecorder`（Task→Run→Step）；`analyze_root_cause()`（First Divergence Principle）把 Issue 映射到 Taxonomy 并落 FailureRecord |

# 10. Reliability Model

核心不变量：**LLM 输出不可信**。

```text
Agent / Provider（瞬时错误）
        ↓
Retry Policy（RETRYABLE 才重试；NON_RETRYABLE 立即失败；耗尽 RETRY_EXHAUSTED / Trace）
        ↓
LLM / Agent output（不可信）
        ↓
Static Validation（Project Validator，不依赖 LLM）
        ↓
Build Gate（配置了 build 命令才真正执行；未配置 = SKIPPED，不冒充通过）
        ↓
   ┌─────────────┬──────────────┐
   PASS          REPAIR          REJECT / FAILED
   ↓             ↓（有界 2 次）       ↓
  交付        重新校验           记录 FailureRecord + 根因

进程崩溃 → Checkpoint / Resume（从最新 checkpoint 继续，不重复已完成步骤）
```

**Retry ≠ Repair ≠ Resume**（三者不可混用）：

| 机制 | 触发条件 | 行为 |
|---|---|---|
| **Retry** | Agent / Provider / MCP **瞬时**错误（超时、429/5xx、临时网络） | 按 `RetryPolicy` 退避重试；`NON_RETRYABLE`（401/403/权限/配置）**不重试**；耗尽 → `FAILED / RETRY_EXHAUSTED` |
| **Repair** | 首次生成**成功**但确定性校验**失败**（API 幻觉 / 参数错误等 REPAIRABLE） | 证据驱动的**有界**修复（默认 2 次），修复后**重校验** |
| **Resume** | 进程崩溃 / 中断 | 从最新 Checkpoint 继续，不重复已完成步骤 |

**Retry 设计**（`agent/runtime/errors.py`）：

- `RetryPolicy(max_attempts, backoff_base_seconds, backoff_factor)`；第 n 次失败后等待
  `backoff_base_seconds × backoff_factor^(n-1)`（指数退避，测试可注入 `backoff=0` / fake sleeper）。
- 分类：**RETRYABLE**（PROVIDER 超时 / 429 / 5xx、MCP 临时超时）/ **NON_RETRYABLE**（PERMISSION 401/403、非法配置）/
  **REPAIRABLE**（API 幻觉、代码校验失败，交给 Repair）。
- 每次尝试产生 Trace：`AGENT_CALL_STARTED` → `AGENT_CALL_FAILED{taxonomy,retryable,attempt,max_attempts}`
  → `RETRY_SCHEDULED{attempt,backoff_ms}` → `AGENT_CALL_STARTED(attempt=2)…`。
- 耗尽后：`status=FAILED`、`reason=RETRY_EXHAUSTED`，保留 `last_error` 与 `attempts`。

**Build 语义**：`Static Validation ≠ Build Verification`。状态区分：

| 状态 | 含义 |
|---|---|
| `STATIC_VALIDATED` | 静态校验通过（结构/契约/API/RULE），未执行构建 |
| `BUILD_VERIFIED` | 构建命令真实执行且 `exit_code == 0`（`build_verified=true`） |
| `BUILD_SKIPPED` | 未配置 build 命令 → 显式跳过，`build_verified=false`，**不代表编译通过** |
| `BUILD_FAILED` | 构建命令 `exit_code != 0` 或超时 → 阻断交付，`severity=HIGH` |

区分三类可靠性：

- **model reliability**：LLM 输出有随机性与幻觉 → 不把 Prompt 当作可靠性边界，用确定性校验兜底。
- **tool reliability**：MCP 工具异常被 `telemetry.guarded` 收敛为结构化错误；未命中返回 `not_found`
  而不返回近似结果；检索向量不可用时降级 `keyword_fallback`。
- **business / platform constraints**：Rule Layer 的「必须/禁止」由确定性规则检查；
  宿主运行期行为（CORS / OPTIONS / HTTP 探活）**无法静态判定**，显式标记 `HOST_VALIDATION_REQUIRED`。

# 11. Evaluation System

| 层 | 目标 | 需要 LLM？ | 确定性 | 状态 | 命令 |
|---|---|---|---|---|---|
| RAG Eval | Recall@1/3/5 + 答案正确性 + Citation Validity | 是 | 评分确定性 | 已执行（有真实报告） | `python eval/run_eval.py` |
| Prompt A/B + Regression Gate | 同数据集比较两 Prompt 版本 | 是 | Gate 确定性 | 已执行（有真实报告） | `python scripts/run_prompt_eval.py --baseline v1 --candidate v2` |
| 检索门禁 | 不调 LLM 的检索质量门禁 | 否 | 是 | 可执行 | `python scripts/check_retrieval_gate.py` |
| MCP L0（工具级） | 契约/边界/not_found/降级/异常隔离/幂等（`mcp_golden.json`，58 条） | 否 | 是 | 已执行，GATE PASS | `python scripts/run_mcp_eval.py` |
| MCP L1（多轮序列） | 跨步骤引用/指代传递（`mcp_sequences.json`，6 条） | 否 | 是 | 已执行，6/6 | `python scripts/run_mcp_sequences.py` |
| Agent L2（轨迹） | 工具选择 P/R/F1、符号覆盖、冗余率、序列合规、拒答正确性、required/optional/acceptable/forbidden 工具期望 | 否（消费轨迹） | 是 | 已有真实轨迹（本仓库 Benchmark run） | `python scripts/check_agent_trace.py benchmark/traces/<run>.json` |
| Agent E2E L3 | Baseline vs MCP 端到端任务成功率 | 是（真实 Agent） | 评分确定性 | 已执行（manual，runs=1，见 §12）；First Pass = UNAVAILABLE | `python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --prepare/--import` |
| MCP L4（稳定性） | 多轮 × 工具 + 并发 + 故障恢复 + 状态泄漏 | 否 | 是 | 已执行，GATE PASS | `python scripts/check_mcp_stability.py` |

判定原则：

1. **核心成功判定使用确定性指标（Validator + acceptance + 轨迹评分），不以 LLM Judge 为准。**
2. **Task Outcome > Prescribed Tool Path**：Tool 行为评测不覆盖任务结果。优先级为
   任务是否完成 → 最终代码/API 是否正确 → 是否幻觉 → 是否违反约束 → 工具路径是否合理 → 是否冗余调用。
   评测区分 `required_tools` / `optional_tools` / `acceptable_tool_sets` / `forbidden_tools`：
   `recall` 只考核 `required` 覆盖，`precision` 只惩罚「超出 required∪optional」的调用，
   **高效 Agent 用更少工具完成任务不应被惩罚**。不为提升 Tool Recall 而修改 Agent Prompt（避免污染实验）。
3. **NOT_RUN / UNAVAILABLE ≠ 0**：未执行标记 `NOT_RUN`，无法获取标记 `UNAVAILABLE`，绝不填 0 或估算。

# 12. CodeBuddy Benchmark（Baseline vs MCP）

## 12.1 方法与控制变量

- **Agent**：CodeBuddy（本机 CLI 存在，但无 headless 采集接口；采用 manual/import 驱动）。
  不替换为 Codex / Claude Code / Cursor。
- **实验条件**：三个条件只相差「能否访问 Plugin Dev Helper MCP」与「是否自带 SDK 上下文」；Agent / 任务集 / fixture / evaluator /
  validator / acceptance 固定。模型元数据 CodeBuddy 未提供 → `UNAVAILABLE`。
  - `baseline`（弱基线）：无 MCP、无 SDK 类型声明与文档；
  - `strong-baseline`（强基线）：无 MCP，工作区自带 SDK 类型声明与开发文档，prompt 要求完成后运行类型检查；
    代表「把 SDK 直接交给 Agent」这一更简单的替代方案，MCP 的增益必须相对它评估；
  - `mcp`：可访问 Plugin Dev Helper MCP。
- **任务**：以当前 `benchmark/tasks.json` 为准（当前 16 个），**不硬编码**。每个任务在运行前登记
  `mcp_value_hypothesis`（`gain` / `neutral` / `risk`），报告按假设分组，不根据结果反推任务。
- **重复（runs）**：支持 `--runs N`。每次 run 使用**独立 workspace**（`workspaces/<mode>/<task>-r<k>`），
  从同一 fixture 干净复制，排除预制 `dist/` / `build/` 与 `node_modules/`；目标 workspace 若已有构建产物则拒绝复用。
- **真实 Agent 结果状态**：2026-09 弱基线/MCP 仅有历史 artifacts 离线重评；2026-12-21 旧 headless / T13–T16 批次已作废。修复后 sandbox run 尝试 16 任务 × strong-baseline/MCP 共 32 次，全部 HTTP 429 provider quota error（code 6004），0 token / 0 tool calls；有效 run = 0。配额提示 2026-12-22 13:24:54 UTC+8 重置。报告见 `benchmark/results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md`。
- **结果目录**：`benchmark/results/codebuddy-<timestamp>/`；旧结果保留为 Historical Run，不覆盖、不篡改。

## 12.2 隔离（Isolation）

- **MCP 条件**：workspace 写入 `.codebuddy/mcp.json`，使 MCP 真实可用；不得含 SDK 上下文包。
- **强基线条件**：workspace 写入 `node_modules/@manycore/idp-sdk/index.d.ts` 与 `docs/`，tsconfig 的编译选项内联、
  SDK 引用改为工作区内相对路径（否则 fixture 的 `extends` 与 SDK 引用在隔离工作区中悬空）；不得含 MCP 配置。
- **弱基线条件**：workspace 既不含 MCP 配置，也不含 SDK 上下文包。
- `copy_tree` 排除 fixture 中预制 `dist/` / `build/`，目标 workspace 有旧构建产物时拒绝复用。
- **OS 隔离**：macOS runner 通过 `sandbox-exec` 拒绝当前仓库根目录的读写，仅允许当前任务 workspace；TypeScript compiler 路径只读例外。host 在子进程退出后写入 attestation，import 必须校验。
- **Trace 审计**：每个 run 必须有匹配任务的 trace；审计直接文件工具路径、Bash 父目录遍历和仓库外路径，缺 trace 或可见越界访问 → `INVALID_ENVIRONMENT`。
- 该 profile 限制仓库树，不限制网络或整个用户主目录；LLM 与 MCP 网络请求仍开放。trace audit 是 OS policy 的补充，不替代它。
- metadata 记录 `mode / mcp_expected / mcp_detected / context_pack_expected / context_pack_detected / trace_access_audit / sandbox_attestation_verified / isolation_verified`。

## 12.3 指标语义

- **Final Success**：最终验收通过（ProjectValidator + task acceptance）；任务声明 typecheck/build 时必须通过真实 TypeScript typecheck 与 emit build。未执行状态不计作成功。
- **First Pass Success**：首次候选实现**未经修复**即通过验收。
  **当前 CodeBuddy 轨迹无法可靠区分「首次候选实现」与「后续自修复」→ 标记 `UNAVAILABLE`**，
  不把 Final Success 当作 First Pass，不伪造成功率。数据模型：`first_pass ∈ {true,false,null}`，
  `first_pass_basis ∈ {trace_observed, unavailable}`。
- **工具期望**：`required_tools / optional_tools / acceptable_tool_sets / forbidden_tools`；
  Task Outcome 优先于 Tool Path（见 §11）。
- **聚合**：多次 run 报 `overall / per-task / run_count`（如 `T07: Baseline 1/3, MCP 3/3`）。
- **成本**：manual/import 仅当工作区提供操作者实测 `timing.json` 时汇总耗时与 token，并标注来源 `operator_recorded`；headless runner 可采集运行耗时与 token。First Pass 仍为 `UNAVAILABLE`。2026-12-21 headless 批次已作废，其中的 token / latency 不能用于条件成本比较。自动开销代理指标：MCP 调用次数、任务外新增文件数。
- **统计**：每个条件附 Wilson 95% 置信区间；MCP 与每个对照条件的差异附 Fisher 精确检验（双侧）p 值，
  写入 `statistics.json`。`p ≥ 0.05` 时报告写「样本量不足以区分，不能据此声称有增益，也不能声称无增益」。
  检验把每个 run 视为独立样本，同任务多 run 存在任务内相关，p 值偏乐观。

当前门禁离线重评（来源为历史 1 run/task artifacts；不是新 Agent run；没有有效的强基线对照，2026-12-21 批次已作废）：

| Metric | Baseline | MCP | Delta |
|---|---:|---:|---:|
| Task Success Rate | 0.40 (4/10) | 1.00 (10/10) | +0.60 |
| API Correctness | 0.7 | 1.0 | +0.3 |
| Hallucination Rate | 0.3 | 0.0 | -0.3 |
| Constraint Violation Rate | 0.1 | 0.0 | -0.1 |
| Abstention Correct Rate | 0.0 | 1.0 | +1.0 |
| First Pass Success Rate | UNAVAILABLE | UNAVAILABLE | — |
| Latency / Token | UNAVAILABLE | UNAVAILABLE | — |

> 历史 run `codebuddy-20260921-155307` 使用旧语义（`first_pass = final_acceptance`），
> 其 metadata 已标注为 legacy；新语义不再复用该字段，历史 JSON 不修改。

> 统计口径：Fisher 精确检验（双侧）p = 0.0108，差异在 0.05 水平显著；Wilson 95% 置信区间为
> 弱基线 [0.17, 0.69]、MCP [0.72, 1.00]。该对比**没有强基线**，不能回答「把 SDK 类型声明与文档
> 直接交给 Agent 是否已经足够」。

## 12.4 手工 vs 自动

- **自动**：`--prepare`（生成隔离工作区）/ `--import`（回灌 + 评估 + 聚合 + comparison）/ Import 时的隔离校验。
- **可自动执行（2026-12-21 起）**：`scripts/run_codebuddy_headless.py` 用 CodeBuddy Code 2.189.0 的
  `-p/--print` + `--output-format stream-json` + `--mcp-config` + `--permission-mode` 真实执行并采集：
  最终回答、工具调用（含 deferred 包装层 `DeferExecuteTool` 内的真实 MCP 工具名与参数）、
  token 用量、耗时；工作区 `trace.json` 归一化到 canonical schema 后由 `--import` 用同一 Evaluator 评分。
- **手工**：仍保留，用于需要人判断或确实无法 headless 的宿主（如 WorkBuddy 桌面版无 CLI）。

## 12.5 headless 采集的三个必要事实（否则条件会失效）

1. **MCP 工具是 deferred 工具**：默认 `acceptEdits` 下经 `DeferExecuteTool` 的调用会被拒绝，
   `mcp` 条件会退化成「配了但不可用」。必须 `--permission-mode bypassPermissions` 并显式
   `--allowedTools`；验收标准是轨迹里 MCP 调用数 > 0，而不是「配置成功」。
2. **对照组必须强制隔离**：调用方机器上可能已存在用户级同名 MCP server。
   非 MCP 条件一律 `--strict-mcp-config` + 空 MCP 表，否则 baseline / strong-baseline 被污染。
3. **权限模式对所有条件一致**：只对 mcp 条件放开权限，会把权限差异误记成 MCP 的效果。
- `codebuddy-cli` 驱动在无法采集时显式 `NOT_RUN`，不伪造。

**Reference Driver**（`scripts/agent_drivers/reference.py`）保留，仅用于 harness / evaluator 自检
（确定性 stand-in），**不是 Agent Benchmark**，其数据与真实 Agent 数据完全分开。

# 13. Observability

真实实现（`app/metrics_store.py` → `data/app.sqlite3`）：

- `request_logs`：`request_id`、session、query、intent、rewritten_query、retrieved/citation 计数、
  `retrieval_ms/llm_ms/total_ms`、status、provider/model/model_role/route_reason、
  `input/output/total_tokens`、`estimated_cost`、prompt_name/version。
- `feedback`、`badcases`（负反馈 → 人工 Review/补标准答案与正确来源 → Promote 到 `eval/regression_cases.json`）。
- `mcp_tool_logs`（MCP 调用）；`mcp_metrics()` 给出每工具 total/success/failed/avg/p50/p95/p99。
- **Langfuse 可选**（`app/observability.py`，`LANGFUSE_ENABLED` 控制，缺 SDK 时 Noop，不进关键路径）。
- 不写入 API Key / 完整系统 Prompt；答案调试输出会截断。

# 14. Security / Trust Boundary

| 项 | 状态 |
|---|---|
| Citation 由系统索引校验，不由 LLM 生成 | Implemented |
| 无证据时拒答；MCP 未命中返回 `not_found` 而不编造 | Implemented |
| MCP DNS rebinding 防护（默认仅放行 localhost Host 头） | Implemented |
| Agent artifact 写入限制在 task workspace，拒绝绝对路径、父目录跳转和符号链接越界 | Implemented |
| MCP 默认放开跨域（`*`），需显式收紧 `MCP_ALLOWED_ORIGINS` | **Known Gap / 需配置** |
| 不记录代码、Token、凭据到 MCP telemetry | Implemented |
| CORS / OPTIONS 预检静态不可判定，标记需宿主验证 | Implemented（标记）+ Known Gap（不自动判定） |
| 入口粗粒度保护：可选 Bearer 令牌（`MCP_AUTH_TOKEN`）+ 每 IP 每分钟限流（`MCP_RATE_LIMIT_PER_MINUTE`，429 + Retry-After） | Implemented（默认关闭/公网 120） |
| 多租户鉴权 / 按工具授权 / 配额计费 | **Known Gap（未实现）** |
| Prompt 注入防护 / 输出内容安全过滤 | **Known Gap（未实现）** |

# 15. Acceptance Criteria

项目级验收（当前）：

- **Knowledge build 可复现**：`python scripts/run_pipeline.py` 产出 `data/knowledge/_index.json`、
  `data/graph/dependency_graph.json`、`data/chroma/`。
- **RAG 回归门禁**：`eval/gate.json` 阈值（Recall@5 / Correctness 下降 ≤0.03，Citation Validity ≥0.90）。
- **确定性门禁 v2**：`eval/cases_v1/` 冻结集（48 条，dev/holdout 各 24，manifest 记 SHA-256）；安全切片由本地测量脚本执行，当前该脚本未纳入 GitHub Actions；pytest 检查冻结集一致性，不等于 CI 已运行完整门禁。
- **主路径 smoke**：`python scripts/smoke_local.py` 无需模型密钥，输出 PASS/SKIPPED/FAIL（7/4/0）。
- **Validator**：五类检查可运行；`validate_plugin_project` 对合法工程 `valid=true`。
- **Runtime tests**：状态机非法迁移报错、Checkpoint/Resume 可用、Repair 有界收敛。
- **Runtime Retry Tests**：瞬时错误重试成功（attempts=2）、重试耗尽 → `FAILED / RETRY_EXHAUSTED`、
  不可重试错误立即失败、Repairable 走 Repair 而非 Retry、Retry Trace 顺序正确。
- **Build Gate Tests**：build 成功 / 失败 / 超时 / 跳过（SKIPPED ≠ PASS）/「静态通过 + Build 失败 → 最终失败」。
- **Benchmark Harness Tests**：`--runs N`、独立 workspace、隔离校验、First Pass = UNAVAILABLE、
  真实 TypeScript typecheck/build、comment-stripped acceptance、T09 trace refusal evidence、NOT_RUN 排除与 required/optional/acceptable/forbidden 工具语义。
- **Benchmark harness**：`reference` 自检通过；`codebuddy-manual` 支持 prepare/import；
  `codebuddy-cli` 无法采集时显式 NOT_RUN。
- **MCP deterministic gate**：`run_mcp_eval.py` + `run_mcp_sequences.py` + `check_mcp_stability.py` GATE PASS。
- **CodeBuddy 实验**：2026-09 弱基线 artifacts 有离线重评；2026-12 headless 及 T13–T16 对照因预制答案泄漏、跨工作区访问证据与工具统计错误作废。harness 已增加拒绝旧构建产物、OS 沙箱（sandbox-exec + attestation）与 trace 路径审计。2026-12-22 完成修复后首次有效对照：2026-12-22 沙箱隔离配对试点（6 任务 × 2 条件 × 1 run，模型锁定 deepseek-v4.1-flash，本地 MCP）：成功率 6/6 vs 6/6 持平（Fisher p=1.0，样本不足以区分），平均耗时 52.7s→27.8s、平均 token 642.8K→298.0K（约减半），neutral 任务 0 次 MCP 调用。结论限于「本任务集上 MCP 未降低成功上限，显著降低时延与上下文成本」；区分性实验需更难任务（T13–T16）与更弱模型，属下一步。报告在 `benchmark/results/pilot-strong-mcp-20261222/`。
- **CI**：GitHub Actions 用 `uv sync --locked --extra dev` 安装 Python 锁定依赖，并执行 pytest、MCP gates、前端 lint/build；不依赖真实 CodeBuddy。
- **Documentation consistency**：本 SPEC 与 README 中的技术名词均可在代码中找到依据；
  README 的测试命令与 CI 一致。
- **测试全绿**：`pytest tests/ -q`。

# 16. Known Limitations

- Fixture 是最小 TypeScript 工程，不等价于真实宿主插件运行环境。
- 2026-09 CodeBuddy 数据是弱基线 artifacts 的单次离线重评；2026-12-21 headless、T13–T16 与闸门矩阵虽真实执行，但后来发现 T04 预制 `dist/` 答案被读取、跨工作区访问轨迹及 MCP 调用统计错误，已标为 `INVALID_ENVIRONMENT`，不能支持受控结论或成本结论。修复后尚未重跑。
- 任务集由本项目作者设计；`mcp_value_hypothesis` 是运行前登记的假设，不是结论。
- **First Pass Success 因 CodeBuddy 轨迹无法区分首次候选实现与自修复，标记 `UNAVAILABLE`**，不估算、不伪造。
- 旧 manual artifacts 的 token / cost / latency 不可得；headless 虽记录了新实验用量，但该批次已作废，不能引用为条件成本差异。
- `verify_isolation` 检查 MCP / 上下文配置、host-written macOS Seatbelt attestation 与 trace 越界路径；Seatbelt 限制仓库树到当前 workspace，网络及仓库外文件不在该 profile 的完整隔离范围。2026-12-21 sandbox 批次 32 次均遇 HTTP 429 quota error，所有尝试排除，未得有效 Agent 样本。
- `TaskRuntime` 的 Build Gate 仍要求配置 `build_cmd`；Coding Agent Benchmark 的任务级 typecheck/build 则执行 TypeScript 检查和 emit。Fixtures 仍不等价于真实宿主运行环境。
- Validator 不能解析的源码作用域 / 依赖以 `incomplete` 返回并令 `valid=false`；这不替代新增构建器的解析支持。
- Runtime Retry 仅覆盖 Agent / Provider 调用与 MCP 瞬时调用，未扩展为分布式任务重试。
- ADR-003 提到「连续两轮 Issue 无变化即止损」，代码中未显式实现该判定。
- 检索词法侧为自研关键字打分，非 BM25；`graph_builder/` 为空占位。
- MCP 默认放开跨域；无多租户鉴权与内容安全过滤。Compose 默认关闭历史 / 指标 / Badcase 管理 API（`ADMIN_API_ENABLED=false`），但该开关不保护聊天 API 或 MCP。

# 17. Future Work

仅列**尚未实现且确有价值**的事项（不引入无需求支撑的复杂组件）：

- 在 2026-12-22 13:24:54 UTC+8 配额重置后，使用同一 `hy4flash-free` 模型重跑 strong-baseline vs MCP；本次 macOS Seatbelt 已阻断仓库跨 workspace 读写，但 32 次调用全被 HTTP 429 quota error 拦截，未得到有效 Agent 样本。换模型需作为单独实验条件报告。
- 扩大 Benchmark 任务集与重复次数；只有通过隔离审计的新运行才能作为对照结果。
- Repair Loop 接入真实 LLM 驱动（当前默认确定性），并实现 ADR-003 的「无变化即止损」。
- 补充真实酷家乐宿主环境验收与更高信号的行为测试；本地 TypeScript 编译门禁不替代宿主运行验证。
- MCP 鉴权与内容安全过滤；`graph_builder/` 归位或删除空目录。
- 依赖图的检索侧更深度利用（当前用于 graph expansion）。
