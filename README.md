# Plugin Dev Helper

[![CI](https://github.com/jonji886/plugin-dev-helper/actions/workflows/ci.yml/badge.svg)](https://github.com/jonji886/plugin-dev-helper/actions/workflows/ci.yml)

**Plugin Dev Helper 是面向设计平台插件开发场景的 Developer AI Engineering System。**
它把插件 SDK（`*.d.ts`）与开发文档构建成可检索、可引用的结构化知识，通过 **Chat Copilot** 服务开发者，
通过 **MCP Server** 把同一份能力提供给 Coding Agent，并用**不依赖 LLM 的确定性校验**判定 Agent 产出是否可交付。

它服务三类对象：**开发者**（查 API、懂参数、看源码）、**Coding Agent**（获取领域知识、做平台约束自检）、
**项目维护者**（回归评测、观测与修复闭环）。

它维护的不是「答案看起来像不像」，而是**可验证的工程事实**：每条引用可回溯到源码行号与 SDK 版本，
每个 Agent 产出都要过确定性 Validator，每个 AI 能力变化都要过分层评测。
所以它不是普通 RAG Demo，也不是只会聊天的知识库。

---

## 30 秒概览

| 维度 | 实现 |
|---|---|
| Problem | 插件 SDK/文档分散、类型复杂、API 易幻觉、Agent 缺领域上下文、产出缺确定性验证 |
| Knowledge | tree-sitter AST 解析 `*.d.ts` + 文档知识单元 + networkx 依赖图 |
| RAG | 语义检索（Chroma + `all-MiniLM-L6-v2`）+ 词法打分（hybrid），LangGraph 编排，**系统装配可验证 Citation** |
| MCP | 本机 9 个工具；公网默认 8 个知识/片段工具，项目目录校验仅在本机启用 |
| Coding Agent | Project Validator（确定性）+ Task Runtime（状态机/Checkpoint/Resume/Artifact 版本）+ 有界 Repair Loop |
| Reliability | LLM 输出不可信 → 瞬时错误 Retry + 确定性校验 + Build Gate → 通过 / 有界修复 / 拒绝，不把 Prompt 当可靠性边界 |
| Evaluation | RAG Eval、Prompt A/B + 回归门禁、MCP L0/L1/L4、Agent 轨迹 L2、端到端 Benchmark L3 |
| Observability | SQLite 请求指标（延迟 / token / 估算成本 / 模型路由）+ MCP telemetry + 可选 Langfuse |

---

## 系统架构

```mermaid
flowchart TB
  subgraph KB[知识层]
    DTS[SDK *.d.ts] --> AST[tree-sitter AST]
    MD[docs/rag] --> SYNC[sync_rag_docs]
    AST --> KBB[Knowledge Builder] --> GRAPH[Dependency Graph]
    KBB --> VS[(Chroma + Embedding)]
  end
  VS --> COPILOT[Developer Copilot\nFastAPI + LangGraph]
  VS --> MCP[MCP Server\n9 只读工具]
  COPILOT --> RAG[Answer + 系统装配 Citation]
  MCP --> VALID[Project Validator\n确定性]
  RT[Task Runtime\n状态机/Checkpoint] --> VALID
  VALID --> REPAIR[Bounded Repair Loop]
  COPILOT --> EVAL[RAG Eval / Prompt A-B]
  MCP --> MCPEV[MCP L0/L1/L4]
  VALID --> BENCH[Coding Agent Benchmark\nBaseline vs MCP]
```

Copilot 与 MCP **共享同一份知识索引与向量库**；Task Runtime 与 MCP 调用**同一个 Project Validator**；
Benchmark 复用同一 Validator 与轨迹评分器。详见 [`spec.md`](spec.md)。

---

## 核心能力

### 1. 结构化开发者知识
`*.d.ts` 经 tree-sitter 解析为符号单元（interface / type / enum / function / const），保留命名空间、
参数、必填性、别名、**源码行号**与 **SDK 版本**；networkx 构建依赖图。产物在 `data/knowledge/` 与 `data/graph/`。

### 2. Developer Copilot
LangGraph 固定节点：意图识别 → 多轮问题重写 → hybrid 检索 → 依赖图展开 → 回答生成。
**Citation 由系统确定性装配**（依据检索结果 + 知识索引），不是 LLM 生成，并做 `citation_validity` 校验。

### 3. MCP for Coding Agents
一个 MCP Server（Streamable HTTP），把 SDK 查询与校验能力暴露给宿主 IDE / Coding Agent。项目目录校验会读取**服务进程所在机器**的本地文件，因此默认只在本机开放，不可将公网服务上的路径当成客户端路径：

| 工具 | 作用 |
|---|---|
| `search_docs` | 自然语言检索 SDK/API/文档 |
| `get_api` / `get_type` | 精确查 API / 类型定义；未命中返回 `candidate_symbols`，不冒充精确结果 |
| `get_related_symbols` | 依赖 / 被引展开 |
| `get_examples` | 返回真实代码示例（不临时生成） |
| `validate_api_usage` | 单段代码 API 用法静态校验 |
| `get_plugin_constraints` | 平台结构约束（Rule Layer） |
| `get_plugin_scaffold` | 最小插件骨架（`vanilla` / `react-ts-webpack`） |
| `validate_plugin_project` | 项目级确定性校验 |

### 4. Deterministic Validation
`ProjectValidator` 做五类检查：STRUCTURE / MANIFEST / RULE / API / BUILD。
API 类检查复用与查询侧同一份知识索引，可检出**不存在的 API、错误命名空间、错误参数名、缺失必填**。
无法解析源码入口或依赖时，`SCOPE_UNCERTAIN` / `SCOPE_UNREADABLE` 令项目状态为 `incomplete` 且 `valid=false`，不能假报通过。CORS / OPTIONS 等宿主运行期行为仍显式标记「需宿主环境验证」。

### 5. Task Runtime & Repair
状态机驱动的任务生命周期（非法迁移显式报错）、SQLite 持久化、Checkpoint / Resume、Artifact 版本、
失败分类（Error Taxonomy：RETRYABLE / REPAIRABLE / NON_RETRYABLE）与根因分析。
**Runtime Retry**（仅瞬时错误退避重试，权限/配置错误不重试，耗尽 `RETRY_EXHAUSTED`）、
**Build Gate**（配置了 `build_cmd` 才真正执行构建；未配置 `BUILD_SKIPPED`）、
修复为**有界**（默认 2 次）、证据驱动、修复后**重校验**。

### 6. Evaluation & Observability
分层评测（见下方表格）+ SQLite 请求指标（延迟 / token / 估算成本 / 模型路由）+ MCP telemetry；Langfuse 可选。

---

## Why MCP（不只是 RAG Chat）

```text
Chat  → 给人答案
MCP   → 给 Agent 结构化、可调用、可验证的能力
```

RAG 回答「`IDP.Miniapp.exit` 怎么用」是靠自然语言；而 Coding Agent 在真实工程里需要的是
**可被程序调用的精确查询与校验**：`get_api` 精确命中符号、`get_type` 给出必填字段、
`validate_api_usage` / `validate_plugin_project` 直接判定代码是否违反平台约束。
MCP 把这套能力从「给人看的文本」变成「给 Agent 用的接口」，并用统一的确定性 Validator 收敛产出质量。

---

## Reliability（核心理念）

```text
Agent / LLM output（不可信）
        ↓
Retry Policy（瞬时错误退避重试，权限/配置错误不重试）
        ↓
Deterministic Validator（不依赖 LLM）
   ├─ Static Validation（结构/契约/API/RULE）
   └─ Build Gate（配置了 build 命令才真正执行；未配置=SKIPPED，不冒充通过）
        ↓
   PASS ──────── REPAIR（有界 2 次，重校验） ──────── REJECT / FAILED（记录根因）
   RETRY_EXHAUSTED ──────────────────────── FAILED（记录 last_error / attempts）
```

三条路径必须区分清楚，不可混用：

- **Retry（重试）**：针对 Agent / Provider / MCP **瞬时**错误（超时、HTTP 429/5xx、临时网络抖动）。
  依据 `ErrorTaxonomy` 分类：`RETRYABLE` 才退避重试；`NON_RETRYABLE`（401/403/权限/配置）**立即判失败，绝不重试**；
  `REPAIRABLE`（API 幻觉、代码校验失败）交给 Repair Loop，不走 Retry。`RetryPolicy` 控制
  `max_attempts`、指数退避（`backoff_base_seconds` × `backoff_factor^(attempt-1)`），耗尽后状态
  `FAILED`、原因 `RETRY_EXHAUSTED`，并保留 `last_error / attempts / taxonomy` 与完整 Trace。
- **Repair（修复）**：Agent 产物**首次生成成功但校验失败**时，依据 Validator Evidence 做有界修复，修复后**重校验**。
- **Resume（恢复）**：进程崩溃后从最新 Checkpoint 继续，不重复已完成步骤。

`Static Validation ≠ Build Verification`：Validator 的静态检查（含类型检查）通过，**不等于**构建真正通过。
配置了 `build_cmd` 时，`TaskRuntime` 用 `subprocess` 真正执行构建（捕获 exit_code / stdout / stderr / duration /
timeout），exit_code ≠ 0 即 `BUILD_FAILED` 并阻断交付；**未配置 build 命令时明确标记 `BUILD_SKIPPED`，绝不冒充编译通过**。

> 不把 Prompt 当作可靠性边界。能确定性判定的都确定性判定；不能静态判定的（CORS / OPTIONS）
> 明确标记为需宿主验证，而不是假装通过。

---

## Evaluation（分层）

| Layer | Target | Agent Required? | Status | Command |
|---|---|---|---|---|
| RAG Eval | Recall@1/3/5 + 答案正确性 + Citation Validity | 是（LLM） | 已执行（有真实报告） | `python eval/run_eval.py` |
| Prompt A/B + Gate | 两 Prompt 版本对比 + 回归门禁 | 是（LLM） | 已执行 | `python scripts/run_prompt_eval.py --baseline v1 --candidate v2` |
| MCP L0（工具级） | 契约 / 边界 / not_found / 降级 / 幂等（58 条） | 否 | 已执行，GATE PASS | `python scripts/run_mcp_eval.py` |
| MCP L1（多轮序列） | 跨步骤引用 / 指代传递（6 条） | 否 | 已执行，6/6 | `python scripts/run_mcp_sequences.py` |
| Agent L2（轨迹） | 工具选择 F1 / 符号覆盖 / 冗余率 / 序列 / 拒答 | 否 | 已有真实轨迹 | `python scripts/check_agent_trace.py benchmark/traces/<run>.json` |
| Agent E2E L3 | 弱基线 / 强基线 / MCP 端到端任务成功率 | 是（真实 Agent） | 2026-09 弱基线/MCP 为历史离线重评；2026-12 headless 对照因环境污染作废；2026-12-22 沙箱隔离配对试点（6 任务 × 2 条件 × 1 run，模型锁定 deepseek-v4.1-flash，本地 MCP）：成功率 6/6 vs 6/6 持平（Fisher p=1.0，样本不足以区分），平均耗时 52.7s→27.8s、平均 token 642.8K→298.0K（约减半），neutral 任务 0 次 MCP 调用（报告 `benchmark/results/pilot-strong-mcp-20261222/`） | `python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --prepare/--import --mode all` |
| MCP L4（稳定性） | 多轮 × 工具 + 并发 + 故障恢复 + 状态泄漏 | 否 | 已执行，GATE PASS | `python scripts/check_mcp_stability.py` |

核心成功判定使用**确定性指标**（Validator + acceptance + 轨迹评分），不以 LLM Judge 为准。

---

## Real CodeBuddy Benchmark（历史复评与 2026-12 无效对跑）

### 2026-09 历史 artifacts 的离线重评

结果：[`benchmark/results/reevaluation-codebuddy-20261206.json`](benchmark/results/reevaluation-codebuddy-20261206.json)。这是对已保存代码与 trace 的离线重评，不是重新运行 Agent；仅覆盖弱基线（无 SDK 上下文）与 MCP，10 个任务、每任务一次。

| 指标 | 弱基线 | MCP | 变化 |
|---|---:|---:|---:|
| 任务成功率 | 4/10 | 10/10 | +6/10 |
| API 正确率 | 0.7 | 1.0 | +0.3 |
| 幻觉率 | 0.3 | 0.0 | -0.3 |
| 约束违规率 | 0.1 | 0.0 | -0.1 |

这些值只描述这 10 份历史产物，**不能证明 MCP 优于“把 SDK 和文档直接交给 Agent”**，也不外推为稳定成功率。First Pass Success 无法从轨迹可靠判定，仍为 `UNAVAILABLE`；这批手动实验的 token / latency 也不可得。

### 2026-12-21 headless / T13–T16 对照：旧批次作废，sandbox 重跑被 quota 阻断

此前 README 和案例列出的强基线对跑、T13–T16 以及 2×2 闸门矩阵结果不作为正式受控对照或成本结论，原始数据保留供审计：T04 的 MCP 工作区预先带有 `dist/vm.js` 参考实现，Agent 在完成源码前读取了该答案；多条轨迹记录了跨条件 workspace 读取；旧评分器还把普通 `Bash` / `Read` 调用计入 MCP Calls。

修复后于 2026-12-21 用 macOS `sandbox-exec` 重跑 **16 个任务 × strong-baseline/MCP 两条件 = 32 次尝试**。Seatbelt attestation 证明每个 CodeBuddy 子进程的仓库读写仅开放自身 workspace（TypeScript 编译器只读例外）；模型与 MCP 网络仍开放。**但 32/32 次请求均在生成 Agent 结果前返回 CodeBuddy `hy4flash-free` provider quota HTTP 429（code 6004）**，0 token、0 agent/MCP tool calls；服务提示配额 2026-12-22 13:24:54 UTC+8 重置。

这 32 次不是 `0/32` 成功率，而是**没有有效 Agent 样本**；不计算成功率、显著性或成本差异。评测报告：[`comparison.md`](benchmark/results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md)；原始记录：[`headless_runs.json`](benchmark/results/codebuddy-isolated-20261221-1923/headless_runs.json)。当前没有新的有效强基线结论。

runner 仍保留 trace 越界审计作为 OS policy 的补充；Seatbelt 约束仓库文件访问，但不屏蔽仓库外用户文件或网络。本次只证明隔离策略能执行，并未取得 benchmark 质量结果。

---

## 评测量尺 v2：安全门禁与质量指标分开

旧量尺的缺陷是「一个数字说不清问题」：Recall 用子串匹配、引用只校验 ID 是否存在、回归集为空。
现在拆成三层，可确定性判定的才进报告：

| 层 | 判什么 | 当前做法 |
|---|---|---|
| 安全门禁 | 幻觉放行 / 错版本放行 / 拒答 | 冻结集本地评测；`run_measurement.py` 当前未纳入 GitHub Actions，不称为 CI 硬门禁 |
| 精确契约 | get_api / get_type 的 match_type 与版本 | 精确符号 Top-1 |
| 检索质量 | 严格 ID 的 Recall@5、多证据证据齐全率 | 单独报告差距，不与安全混算 |

冻结集：eval/cases_v1/（48 条，dev 24 / holdout 24，manifest 记录 SHA-256）。
由 scripts/build_eval_cases.py 从**真实索引**生成，每条期望都在生成时校验：
符号必须存在、歧义必须真的跨 ≥2 个 namespace、不可回答必须真的不存在、版本必须真的未收录。

真实结果（本机、SDK 1.83.0、无 LLM）：

| 切片 | dev（调参） | holdout（回归确认） |
|---|---:|---:|
| 精确符号 Top-1 | 100% | 100% |
| 检索 Recall@5（主结果） | 80.6% | 81.0% |
| 多证据关键证据齐全率 | 100% | 100% |
| 证据完整度（逐条平均，含扩展） | 100% | 100% |
| MRR@5 | 0.886 | 0.796 |
| Precision@3（主结果，仅观测） | 22.2% | 33.3% |
| 幻觉放行 / 错版本放行 | 0 / 0 | 0 / 0 |
| 拒答正确率 | 100% | 100% |
| 延迟 P50 / P95 | 79.0 / 103.7 ms | 95.1 / 168.3 ms |

三个检索改动，共同约束是**只补充、不虚构**：

| 机制 | 解决什么 | 硬约束 |
|---|---|---|
| 依赖证据扩展 evidence.py | 类型/函数的依赖凑不齐（多证据） | 只取索引内真实 ID、只展开一层、≤3 条、同版本 |
| 符号固定 symbol_pin.py | 查询点名了 X，却召回近邻 Y | 只认精确/唯一后缀命中；歧义或查不到就不固定；≤2 个 |
| 文档锚定 doc_anchor.py | 1032 个 API 把 3 篇流程文档挤出 top-5 | 仅流程意图触发、替换最后一条、词法重合需 ≥3 |

演进（同一冻结集，无 LLM）：

| 指标 | 初始 | +证据扩展 | +符号固定与文档锚定 |
|---|---:|---:|---:|
| 多证据齐全率（dev） | 0% | 75% | 100% |
| 多证据齐全率（holdout） | 0% | 50% | 100% |
| Recall@5（dev） | 75.9% | 75.9% | 80.6% |
| Recall@5（holdout） | 66.7% | 66.7% | 81.0% |
| 延迟 P50（dev / holdout） | 65.6 / 66.3 ms | 100.1 / 58.4 ms | 79.0 / 95.1 ms |

> **留出集的诚实边界与解决方式**：v1 的 holdout 先后被用于改动前基线、证据扩展回归和失败分析，
> 因此它只能算**看过失败的回归集**，不再是无偏估计（上面 81.0% 属于「已知失败修好之后」的成绩）。
> 为此另建了 **holdout v2**（`eval/cases_v2/`，38 条，独立脚本 `scripts/build_eval_cases_v2.py` 生成，
> 与 v1 在精确符号、歧义组、多证据主条目、不可回答符号上**零重叠**，且没有 dev 切片）。
> v2 在实现冻结后只跑一次：

| 切片（v2，未见样本） | 结果 | 目标 |
|---|---:|---:|
| 精确符号 Top-1 | 100% | ≥ 90% |
| 检索 Recall@5 | 84.7% | ≥ 75% |
| 多证据关键证据齐全率 | 100% | ≥ 75% |
| 幻觉放行 / 错版本放行 | 0 / 0 | = 0 |
| 拒答正确率 | 100% | = 100% |
| 延迟 P50 | 126.1 ms | — |

> v2 一次通过六类切片，说明前面的修法不是只对 v1 的案例过拟合；但它同样只有 38 条、单次运行，
> 不构成统计意义上的保证。

```bash
.venv/bin/python scripts/build_eval_cases.py          # 生成/校验冻结集（幂等，不会覆盖）
.venv/bin/python scripts/run_measurement.py --split dev
.venv/bin/python scripts/run_measurement.py --split holdout
```

## 公网入口收口（粗粒度，不等于权限体系）

公开部署默认给一个上限，并提供可选令牌：

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `MCP_AUTH_TOKEN` | 设置后 `/mcp` 必须带 `Authorization: Bearer <token>` | 空（不鉴权） |
| `MCP_RATE_LIMIT_PER_MINUTE` | 按 TCP 对端地址的每分钟调用上限，超限返回 429 + Retry-After | 本地 0（关闭）／公网 120 |
| `ADMIN_API_ENABLED` | 会话历史、指标、Badcase 管理路由 | `.env.example` 本地开启；Compose 公网部署强制关闭 |

**它做不到什么**：MCP 没有用户身份、没有按工具授权、没有配额计费；限流按对端地址计数，不信任 `X-Forwarded-For`，因此放在反向代理之后时全局共享一个桶；限流状态在进程内存，重启清零。

`ADMIN_API_ENABLED` 只保护后端会话历史、指标、Badcase 列表与标注接口：本地 `.env.example` 默认开启，`deploy/docker-compose.yml` 强制关闭，关闭时返回 404。它不保护 `/api/chat` 或 MCP；公开服务仍需 HTTPS 网关、网络访问控制及适当鉴权 / 限流，不能提交客户数据或凭据。

## 常见问题（真实踩坑）
## 常见问题（真实踩坑）

| 现象 | 真实原因 | 处理 |
|---|---|---|
| 注入后插件窗口不出现 | 宿主页是 HTTPS，加载 `http://localhost` 资源会触发浏览器「本地网络访问」权限提示 | 在浏览器弹窗点**允许**；这是浏览器安全机制，不是插件或 MCP 的问题 |
| 窗口高度固定、不自适应 | 样例用 `frame.resize(500, 600)`；`600` 是固定值 | 用 `IDP.UI.computeLayout()` 取 `windowHeight/windowWidth` 再 `resize`；固定值不等于自适应 |
| `loadApp` 后 404 / 菜单不出现 | 注入 URL 的端口与本地服务实际端口不一致（教程写 8080，样例 demo 在 18080） | 端口必须与 `npm start` 实际监听一致；先直接访问 `<url>/manifest.json` 确认 200 |
| Agent 说"已接入 MCP"但没调用过 | 本版 CodeBuddy 把 MCP 工具登记为 deferred 工具，默认权限下调用会被拒 | 用 `--permission-mode bypassPermissions` 并显式 `--allowedTools`；基准里已验证 `mcp_calls>0` |
| 非 MCP 条件却读到了 MCP | 用户级 `~/.codebuddy` 里已有同名 MCP server | 对照组必须 `--strict-mcp-config` + 空 MCP 表，否则条件被污染 |

## Quick Start

前置：Python 3.11+、uv、Node.js 20.19+（20.x）/22.13+（22.x）或 24+；CI 使用 Node 22。首次构建知识库需联网下载 all-MiniLM-L6-v2；模型缓存后可在 .env 中显式启用离线模式。模型 API Key 可选；无密钥时仍可检索本地知识库。

```bash
# 1) 安装
uv sync --locked --extra dev
npm ci && (cd frontend && npm ci)

# 2) 构建知识库（AST 解析 → 知识单元 → 依赖图 → 向量索引）
cp .env.example .env          # 首次构建需保持 Hugging Face 在线，缓存后再启用离线模式
.venv/bin/python scripts/run_pipeline.py

# 3) 启动后端（FastAPI，:8000）
.venv/bin/uvicorn app.main:app --reload --port 8000

# 4) 启动前端（Next.js，:3000）
cd frontend && npm run dev
```

**MCP Server**（Streamable HTTP，默认只监听 `127.0.0.1:8001`）：

本机默认启用 `validate_plugin_project`；部署到公网时 `MCP_PROJECT_VALIDATION_ENABLED=false` 禁止暴露服务器本地路径工具。`MCP_HOST=0.0.0.0` 默认关闭该工具，除非显式启用。Host/CORS 检查并非鉴权；现有公网 HTTP 不加密，勿发送源码、客户数据或凭据。项目静态校验返回 `typecheck_status`、`build_status=NOT_RUN` 和宿主验证状态，构建及 HTTP/CORS/OPTIONS 必须另行执行。指定未收录的 SDK 版本返回 `version_unavailable`。升级解析器后需重建知识索引；旧索引里缺失的参数可选性标记为未知，不应猜测。

**线上更新（`deploy/`）**：`docker compose build mcp && docker compose up -d --no-deps mcp`，只重建 MCP 服务，不动 backend/frontend 与其他项目容器。同步源码与知识库时注意两点：`rsync -a dirA dirB host:dest/` 只保留各源目录的最后一段路径（`data/knowledge` 会落成 `dest/knowledge`），需要显式写出完整目标路径；线上目录不要用 `--delete` 镜像同步。根目录 `.dockerignore` 已排除 `frontend`、`tests`、`benchmark` 等目录，避免每次构建传输数 GB 的 `node_modules`。

**真实宿主示例：** [`demos/host-flow-test-20261221/`](demos/host-flow-test-20261221/) 是一次实验样例，不是生产插件。其真实宿主曾验证读取两个模型及点击选中；嵌套模型、空方案、其他环境和自动高度未验证。本机启动样例后，还需用户自行完成酷家乐宿主验收。

**启动本机 MCP：**

```bash
.venv/bin/python -m mcp_server
curl http://127.0.0.1:8001/health
```

MCP 客户端配置示例：

```json
{ "mcpServers": { "plugin-developer-mcp": { "url": "http://127.0.0.1:8001/mcp", "transport": "streamable-http" } } }
```

**测试与评测**：

```bash
.venv/bin/python scripts/smoke_local.py                        # 主路径 smoke：无需模型密钥，逐步 PASS/SKIPPED/FAIL
.venv/bin/pytest tests/ -q                                     # 全部单元测试（含 Runtime Retry / Build Gate / Benchmark 基础设施）
.venv/bin/python scripts/run_mcp_eval.py                       # MCP L0 工具级
.venv/bin/python scripts/run_mcp_sequences.py                  # MCP L1 多轮序列
.venv/bin/python scripts/check_mcp_stability.py                # MCP L4 稳定性
.venv/bin/python scripts/check_benchmark_task.py --all --mode both   # 任务可解性
.venv/bin/python scripts/check_agent_trace.py --self-test      # 轨迹评分器自检
```

**跑真实 Coding Agent Benchmark（manual）**：

```bash
# 1) 准备隔离工作区（三个条件：baseline 不含 MCP 与 SDK 上下文；strong-baseline 自带 SDK 类型声明与文档；
#    mcp 写 .codebuddy/mcp.json）
.venv/bin/python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --prepare --runs 1 --mode all
# 2) 在真实 CodeBuddy 中逐一对每个 workspace 执行任务并保存 vm.ts（MCP 条件会真实调用 MCP）
# 3) 回灌并评估 + 生成 aggregate / statistics / hypotheses / per-task / failure analysis / comparison.md
.venv/bin/python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual --import --runs 1 --mode all
```

---

## Repository Structure

```text
app/                 FastAPI、配置、SQLite 指标、Observability、模型路由、Prompt Registry
agent/               LangGraph 节点、会话与 Citation；runtime/ 为 Task Runtime / Repair / Trace / 状态机
vector_store/        Chroma 与 hybrid 检索
sdk_parser/          tree-sitter TypeScript AST 解析
knowledge_builder/   知识单元构建 + 依赖图（GraphBuilder）
prompts/             Git-based Prompt 版本
eval/                Golden Dataset、评分、Prompt A/B 报告与 Regression Gate
mcp_server/          MCP Server（tools / services / Rule / telemetry）
rules/               酷家乐结构化 Guardrail 规则
benchmark/           tasks / fixtures / solutions / traces / results（含真实 CodeBuddy 结果）
scripts/             构建、评测入口；agent_drivers/ 为 Benchmark Driver 抽象层
frontend/            Next.js Chat UI 与反馈 UI
docs/                ADR 与架构说明
deploy/              Docker 镜像与 Compose
```

---

## Design Decisions

- [`docs/adr/ADR-001`](docs/adr) 项目级确定性 Validator 作为交付判定唯一事实来源
- [`docs/adr/ADR-002`](docs/adr) Task Runtime 与 LangGraph 内部状态解耦
- [`docs/adr/ADR-003`](docs/adr) 有界 Repair Loop（基于 Validator Evidence）
- [`docs/adr/ADR-004`](docs/adr) Coding Agent Benchmark 控制变量与诚实性原则
- 链路总览：[`docs/architecture-coding-agent-p0.md`](docs/architecture-coding-agent-p0.md)
- 完整规格：[`spec.md`](spec.md) · 评测说明：[`benchmark/README.md`](benchmark/README.md)

---

## Limitations（真实限制）

- Fixture 为最小 TypeScript 工程，不等价于真实宿主插件运行环境。
- 2026-09 的 CodeBuddy artifacts 是 1 run/task 的历史离线重评，只覆盖弱基线；2026-12-21 旧 headless / T13–T16 批次已作废。修复后的 macOS sandbox run 已尝试 16 任务 × 2 条件共 32 次，但全部遇到 CodeBuddy `hy4flash-free` quota HTTP 429；有效样本为 0，尚无新的效果或成本结论（详情见本节报告链接）。
- 任务集由本项目作者设计；MCP 价值假设是预登记假设，不是结论。First Pass Success 无法从轨迹可靠判定，标记 `UNAVAILABLE`。
- CodeBuddy runner 已用 macOS `sandbox-exec` 限制仓库访问到当前任务 workspace，import 同时核验 sandbox attestation 与 trace。网络及仓库外用户文件仍不在该 profile 的完整隔离范围内。
- `TaskRuntime` 的 Build Gate：配置 `build_cmd` 才真正执行构建；未配置时明确 `BUILD_SKIPPED`。Benchmark fixture 还执行独立 TypeScript typecheck / emit build。
- Validator 遇到 `SCOPE_UNCERTAIN` / `SCOPE_UNREADABLE` 会返回 `incomplete` 且 `valid=false`；不能据此声称未覆盖源码已通过。
- Benchmark 仍有字符串验收，不能替代所有运行期语义测试。
- 检索词法侧为自研关键字打分（非 BM25）；`graph_builder/` 为空占位。
- MCP 无多租户鉴权与内容安全过滤；`MCP_AUTH_TOKEN` 为空时 MCP 不鉴权。`ADMIN_API_ENABLED` 不保护聊天或 MCP 入口。
- 本项目为个人技术 POC，Rule Layer 不代表官方规范的完整或永久版本。

## 许可证

本项目仅供内部学习、演示和作品集展示。
