# Changelog

本项目所有重要改动均记录在此文件中。格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/)。

---

## [Unreleased]

### Fixed（2026-12-22 · CI 修复与检索门禁迁移）

- CI pytest 移至 run_pipeline 之后：8 个测试对真实构建的 data/knowledge 索引断言，
  fresh checkout 在流水线前必失败（本地有数据未暴露）。三个测试文件加模块级 skipif：
  索引缺失显式 SKIPPED，不静默通过。验证：有数据 297 passed；无数据 0 failed / 31 skipped。
- 检索门禁迁移（量尺升级，非放松）：CI 从旧 check_retrieval_gate（子串「至少命中一条」语义，
  34 题 = 旧 24 题 + 新收 10 条回归难例，85% 阈值）切换为 run_measurement.py --split dev
  （冻结集严格 ID 集合运算 + 安全项零容忍：false_exact/version_leak=0、abstain=100%，
  质量项 exact_top1≥0.9 / Recall@5≥0.75 / multi_evidence≥0.75）。当前 dev 门禁 PASS。
  旧脚本保留为观察性（其最后记录：Recall@5 64.71%，混入回归难例后与新检索设计不可比）；
  旧量尺缺陷与迁移依据见「FDE与AI应用工程求职项目评审.md」第三优先节。
- eval/results_v1 dev 报告按当前 HEAD 重跑刷新：门禁指标不变（全 PASS），
  观察项 MRR@5 0.886→0.849、延迟随机器负载浮动，均不作门禁。

### Added / Fixed（2026-12-22 · 首次有效强基线配对试点）

- 换用有配额模型（deepseek-v4.1-flash）并完成 trace 审计修复后，在 macOS sandbox-exec 隔离 + 逐 run attestation 下执行首次有效对照：
  6 任务 × 2 条件（strong-baseline vs 本地 MCP）× 1 run，12/12 通过隔离审计。成功率 6/6 vs 6/6（Fisher p=1.0，样本不足以区分），
  平均耗时 52.7s → 27.8s、平均 token 642.8K → 298.0K；neutral 任务 0 次 MCP 调用。
  结论限于「本任务集上 MCP 不降低成功上限、显著降低时延与上下文成本」。报告：`benchmark/results/pilot-strong-mcp-20261222/`。
- headless runner 新增 `--model`（ADR-004 控制变量：两条件锁定同一模型，记录 requested_model）。
- trace 审计与 OS 沙箱策略对齐：只读编译器例外（node_modules/typescript、.bin/tsc）不判越界；attestation 验证成立时
  仓库内越界尝试记为 `SANDBOX_DENIED_ATTEMPTS`（保留行为记录，不剔除 run）；home 目录访问与无 attestation 场景
  维持硬违规语义。新增 3 个固化测试（tests/test_benchmark_isolation_hardening.py）。
- validate_plugin_project：存在 CRITICAL/HIGH 错误时 status=invalid 优先于 incomplete，覆盖不确定性只在 message 中披露
  （修复黄金集 MCP-PV04；L0 62/62 GATE PASS）。
- 新增 docs/demo-interview-path.md：10 分钟无密钥面试演示路径（含实测计时）。

### Corrected / Fixed（2026-12-21 · 评测完整性与公开接口）

- 将 2026-12-21 headless、T13–T16 与闸门矩阵对照标记为 `INVALID_ENVIRONMENT`：原始 trace 显示 T04 读取预制 `dist/vm.js` 答案，且有工作区间路径访问；旧评分器也把普通工具调用算成 MCP Calls。此前 Changelog 中这些批次的结果仅保留为历史记录，不是有效对照结论。
- Benchmark 复制排除 `dist/` / `build/`；发现目标工作区已有构建产物则拒绝复用；macOS CodeBuddy 子进程由 `sandbox-exec` 限制仓库读写到当前任务 workspace，并由 import 核验 host 写入的 sandbox attestation 与 trace；MCP 工具统计只计 MCP 调用。
- sandbox runner 已实际尝试 16 个任务 × 2 条件共 32 次；全部被 `hy4flash-free` provider quota HTTP 429（code 6004）阻断，0 token、0 tool calls、无 Agent 产出；有效 runs 为 0。报告位于 `benchmark/results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md`。
- Validator 作用域/依赖不确定时返回 `incomplete` 且 `valid=false`，不再静态宣布覆盖不完整的项目通过。
- Compose 公网部署默认关闭会话历史、指标与 Badcase 管理 API；本地通过 `ADMIN_API_ENABLED` 显式开启。

### Added（2026-12-21 晚 · 2×2 闸门矩阵与规则漏检修复）

- 新增 `scripts/compare_gate_matrix.py` 与 `benchmark/results/gate-ab/matrix.md`：
  按「校验器可得性 × 是否强制」汇总四格，并单独统计「未真正产出（源码与 fixture 一致）」，
  避免把「模型没写」误记为「闸门的副作用」。
- 补跑缺格「公网 8 工具 + 强制」：T14 初始 KJL-VM-002 → 修复一次 → 通过；T15/T16 未改动源码（未真正产出）。
- 修复 KJL-VM-004 漏检：`_vm_modifies_return` 新增「IDP 结果变量 + `var[i].prop =` + map/forEach 回调内赋值」三类检测；
  新增 `tests/test_readonly_assignment_rule.py`（6 条，4 应报 / 2 不应报）。
- 记录作用域限制：`manifest.main` 指向 `dist/` 构建产物、源码在 `src/` 时解析为 SCOPE_UNCERTAIN，
  vm 级规则不执行；该限制使 T15 只能由 acceptance 字符串判定。列入下一步修复。

### Added（2026-12-21 晚 · 闸门 A/B 实验，原始数据已作废）

- 新增 `scripts/run_gate_ab.py` 与对照报告生成脚本；实现生成后强制校验、最多修复一次的实验流程。
- 原始 T13–T16 输出保留供审计；后续发现 2026-12-21 同批次存在预制答案泄漏和跨工作区访问证据，故 A/B 结果不能作为受控闸门效果或成本结论。修复后尚未重跑。

### Added（2026-12-21 晚 · 多文件 / 跨 API 任务 T13–T16，原始对照已作废）

- 新增 T13 多文件往返、T14 跨 API 导出、T15 只读对象规则、T16 跨 API 读取 + 降级及参考解；任务可解性检查为 16/16。
- 保留当时的 CodeBuddy headless artifacts 与 trace 供复核；后续审计发现同批次存在工作区污染 / 访问证据，原先的 3/4、耗时、token 和 MCP 调用差异不作受控实验结论。
- 后续 T13–T16 及闸门矩阵在文件系统隔离重跑前均标为探索记录，不用于对外宣称 MCP 增益或成本差异。

### Added（2026-12-21 晚 · holdout v2：独立留出集）

- 新增 `scripts/build_eval_cases_v2.py` 与 `eval/cases_v2/`（38 条，只用于评估、无 dev 切片）。
  用独立脚本而不是改 v1 生成器，避免冻结集被「改过的生成器」重新生成。
- 与 v1 的不重叠由构建期断言 + `tests/test_eval_frozen_set.py` 的双重保证：
  精确符号、歧义组、多证据主条目、不可回答符号均零交集。
- `scripts/run_measurement.py` 新增 `--cases-version v1|v2`，结果写入 `eval/results_{version}/`。
- v2 一次性结果（实现冻结后）：六类切片全部 100%，Recall@5 84.7%，幻觉/错版本放行 0/0，拒答 100%，
  延迟 P50 126.1 ms；安全门禁与质量门禁均 PASS。

### Added（2026-12-21 晚 · 召回侧：符号固定与文档锚定）

- **符号固定** @BT@mcp_server/services/symbol_pin.py@BT@：查询里点名的符号先排到最前，再做证据扩展。
  只认索引内精确/唯一后缀命中，歧义或查不到就不固定（@BT@MCP_MAX_PINNED_SYMBOLS@BT@ 默认 2，0 关闭），
  预算不变，被固定项带 @BT@pinned@BT@ 与 @BT@retrieval.pinned_by@BT@ 标记。
- **文档锚定** @BT@mcp_server/services/doc_anchor.py@BT@：流程/概念类问题（怎么/如何/通信/导出…）
  在结果里没有「最相关那篇」文档时，用词法重合（中文 2-gram + 技术缩写）挑一篇替换最后一条
  （@BT@MCP_DOC_ANCHOR_ENABLED@BT@ 默认开）。解决 1032 个 API 把 3 篇流程文档挤出 top-5 的类别不平衡问题。
- 效果（同一冻结集、无 LLM）：多证据齐全率 dev 75% → **100%**、holdout 50% → **100%**；
  Recall@5 dev 75.9% → **80.6%**、holdout 66.7% → **81.0%**；安全项保持 0/0/100%。
- 新增 @BT@tests/test_search_symbol_pin_and_anchor.py@BT@（10 条）：固定首位、概念查询不固定、
  预算不变、未知/歧义符号不固定、缺项时创建、流程意图识别、锚定替换最弱项、无意图不锚定、已含最佳文档不重复锚定。
- 修复锚定自身的自伤写法：先追加再按原长度截断会把刚补的文档切掉；改为替换最后一条。
- @BT@tests/@BT@ 总数 263 → 273。

### Added（2026-12-21 晚 · 检索证据扩展）

- **依赖证据扩展** @BT@mcp_server/services/evidence.py@BT@：@BT@search_docs@BT@ 命中类型或函数后，
  把知识索引里真实存在的直接依赖放进新字段 @BT@related_evidence@BT@（含 @BT@evidence.role/parent_symbol/depth@BT@），
  **不改动主结果排序**。约束：只取索引内真实 ID、只展开一层、默认上限 3
  （@BT@MCP_MAX_RELATED_EVIDENCE@BT@，0 可关闭）、限定版本时只带同版本。
- 效果（确定性评测）：多证据关键证据齐全率 **dev 0% → 75%、holdout 0% → 50%**，
  证据完整度（逐条平均）两边 83.3%；安全项（幻觉放行 / 错版本放行 / 拒答）保持 0/0/100%。
  留出集仍未达标（50% < 75%），剩余缺口是「查询没召回目标符号」的召回问题，不是扩展问题。
- 新增 @BT@tests/test_search_evidence_expansion.py@BT@（7 条）：真实依赖、上限、0 关闭、
  索引外引用不补、函数展开/文档不展开、版本过滤、未收录版本不返回扩展、无命中不产生扩展。

### Fixed（2026-12-21 晚 · 量尺两处缺陷）

- 多证据判定把「主结果前 5 条」当成合并证据，等于把 @BT@related_evidence@BT@ 重新截断（扩展已生效却仍判 0）。
  改为按合并集算证据完整性，同时保留主结果 Recall@5 作为排序指标。
- 分层判定用 @BT@outcome.passed and ok@BT@ 串联初始 @BT@False@BT@，导致「证据齐全」也永久判失败；
  改为逐层 @BT@checks@BT@ 列表统一 @BT@all()@BT@。
- 移除 @BT@Precision@3@BT@ 门禁：依赖题的答案由扩展提供，主结果本就不是那 3 个符号，
  用主结果精度设门槛等于要求结构上不可达的指标（与此前「单证据题上限 1/3」同类）。该值仍计算并报告，作为噪声观测。

### Benchmark（2026-12-21 晚 · strong-baseline headless 批次，后续作废）

- 当时完成 CodeBuddy Code 2.189.0 headless 运行并生成逐 run trace / timing / 汇总；初始 Changelog 记录的 12/12、耗时、token 与 MCP Calls 数字现**已作废**，不要引用为对照结论。
- 复核发现 T04 MCP 工作区读取预制 `dist/vm.js` 参考答案，多个 trace 记录跨条件工作区读取；旧 isolation check 只检查 MCP 配置和上下文包，旧 scorer 把普通工具调用也算作 MCP Calls。
- 原始产物保留，不篡改。新代码加入构建产物排除、旧 workspace 拒绝、trace 路径审计及 MCP 来源过滤；修复后真实 Agent 重跑为 NOT_RUN。
- 不能从这个批次得出 MCP 的成功率 / 成本增益结论。### Added（2026-12-21 晚 · 量尺与收口）

- **确定性评测 v2**：新增 `eval/measurement.py`（安全门禁与质量指标分离）与 `scripts/run_measurement.py`；
  `scripts/build_eval_cases.py` 从真实索引生成冻结集 `eval/cases_v1/`（48 条，dev/holdout 各 24，manifest 记 SHA-256），
  生成时逐条校验：符号必须存在、歧义必须真的跨 ≥2 个 namespace、不可回答必须真的不存在、版本必须真的未收录。
  修复旧量尺两处缺陷：子串式 Recall（多证据缺来源也算通过）与空回归集。
- **非空回归集**：`eval/regression_cases.json` 由冻结集的版本冲突与不可回答切片生成（10 条，期望行为 abstain）。
- **量尺自身的两处 bug 修复**（都由真实运行暴露）：
  检索结果字段是 `symbol` 而非 `id`，只认 `id` 会让召回恒为 0 而安全切片全绿（「越坏越安全」）；
  `Precision@3` 在单证据题上数学上限只有 1/3，却设了 0.5 门槛（永远不可能通过），改为只在期望集合 ≥2 的切片上计算。
- **CodeBuddy headless 真实执行器** `scripts/run_codebuddy_headless.py`：`-p/--print` + `stream-json` +
  `--mcp-config` + `--strict-mcp-config` + `--permission-mode`，采集最终回答、工具调用（展开
  `DeferExecuteTool` 包装层）、token 与耗时，写 `trace.json` / `timing.json` 供同一 Evaluator 评分。
- **`--mode strong-mcp`**：只跑「强基线 vs MCP」配对，直接回答「SDK 已在手时 MCP 是否仍有增益」。
- **3 条可验收流程知识单元**（`knowledge_units/flow/`）：UI↔VM 消息往返、方案 JSON 导出与读取、
  manifest 加载与宿主诊断；每条含出处、版本适用范围、正例与反例工程，`tests/test_flow_knowledge_units.py`
  验证正例无 CRITICAL/HIGH、反例确实被 `KJL-UI-001` / `KJL-VM-002` / `KJL-MANIFEST-003` 命中。
- **入口收口**（`mcp_server/hardening.py`）：可选 Bearer 令牌 `MCP_AUTH_TOKEN`（401 + WWW-Authenticate）、
  每 IP 固定窗口限流 `MCP_RATE_LIMIT_PER_MINUTE`（429 + Retry-After，本地默认关闭、公网默认 120）、
  `/health` 与 `/ready` 保持开放；`tests/test_mcp_access_control.py` 覆盖令牌缺失/错误/正确与限流窗口。
- **主路径 smoke** `scripts/smoke_local.py`：无需模型密钥，逐步输出 PASS/SKIPPED/FAIL（当前 7/4/0），
  明确区分「可静态判定」与「需 Agent 执行 / 需宿主验收」。
- **一页案例** `docs/case-fde-plugin-dev-helper.md`：用户问题 → 替代方案 → 交付边界 → 验收证据 → 失败回流。

### Changed（2026-12-21 晚）

- `scripts/run_coding_agent_benchmark.py`：`--out-dir` 统一解析为绝对路径（相对路径会让 workspace 与 ROOT 比较失败）；
  `--mode` 增加 `strong-mcp`。
- `spec.md` 新增 §12.5「headless 采集的三个必要事实」（deferred 工具权限、对照组强制隔离、权限模式一致），
  §14 记录入口收口的真实能力与仍未实现的鉴权体系，§15 增加确定性门禁 v2 与 smoke 验收。
- `README.md` 新增量尺 v2 口径与真实数字（dev/holdout 分列）、公网入口收口、常见问题（真实踩坑）；
  `.env.example` 与 `deploy/docker-compose.yml` 暴露 `MCP_AUTH_TOKEN` / `MCP_RATE_LIMIT_PER_MINUTE`。
- 飞书教程 FAQ 补充三条真实踩坑（浏览器「本地网络访问」权限提示、固定高度 ≠ 自适应、MCP 调用被权限拒绝）与入口收口说明。


### Fixed（2026-12-21）
- 真实宿主案例驱动修复：规则默认不再静默截断；按 manifest 和可识别依赖区分 UI/VM/开发服务器，未知作用域给出告警；同一 API 的每个调用点均检查参数。
- SDK 解析保留函数返回值与方法参数可选性；旧产物缺失证据时不猜测。指定未收录版本返回 `version_unavailable`；超长代码校验拒绝而非截断后冒充通过。需重建知识索引后才能使用新 SDK 元数据。
- 向量检索故障时带原因降级并可恢复；本机 MCP 默认监听 loopback，公网部署默认不注册服务器路径校验工具。类型检查、构建和宿主验收状态分开。
- 前端 Next.js / eslint-config-next 升级至 16.5.3；实际构建结果以本次验证记录为准。
- 新增根目录 `.dockerignore`：构建上下文不再包含 `frontend/node_modules`（3.4 GB → 约 130 MB），`deploy/Dockerfile.mcp` 构建时间从数分钟降到秒级。
- 线上 MCP 镜像已按本轮修复重建并切换（8 个知识工具、新知识索引）；旧镜像保留 `deploy-mcp:rollback-20261221` 以便回滚。同步 `data/` 到线上必须显式写完整目标路径，`rsync -a data/knowledge host:dest/` 会把目录落到 `dest/knowledge`。

### Added（2026-12-21 下午）
- 黄金集覆盖 `validate_plugin_project`（MCP-PV01–PV04，58 → 62 例）：`run_mcp_eval.py` 支持 `{repo_root}` 占位符；新增 `benchmark/fixtures/golden-plugin-invalid/` 与 `tests/test_golden_project_validation.py`（fixture 存在性 + 诚实性边界锁）。
- `scripts/report_mcp_telemetry.py`：逐工具调用率/耗时报表（读 SQLite 遥测，本机与 `docker exec` 均可用），为 ADR-005 的可证伪删减条件提供数据机制；不新增公开 HTTP 端点。

### Added
- **Benchmark 新增强基线条件** `strong-baseline`（`--mode strong-baseline` / `--mode all`）：无 MCP，工作区自带 SDK 类型声明与开发文档，tsconfig 在工作区内自洽，prompt 要求完成后运行类型检查。用于回答「把 SDK 直接交给 Agent 是否已经足够」；MCP 的增益须相对它评估。`verify_isolation` 同时校验各条件的 MCP 配置与上下文包，`metadata.arms` 记录三个条件的定义
- **预登记的 MCP 价值假设** `mcp_value_hypothesis`（gain / neutral / risk），报告按假设分组（`hypotheses.json`）；新增任务 T11（不依赖 SDK 的纯逻辑任务，neutral）与 T12（三个同名 `exit()` 易混淆，risk），任务集 10 → 12，可解性验收 12/12
- **统计与成本口径**：成功率附 Wilson 95% 置信区间，条件间差异附 Fisher 精确检验（双侧），写入 `statistics.json` 与 `comparison.md`；样本不足时明确写「不足以区分」。支持操作者实测 `timing.json`（耗时 / token，标注来源），并报告 MCP 调用次数与任务外新增文件数；未记录项保持 UNAVAILABLE
- 新增对应测试：强基线工作区内容与工作区内类型检查、环境校验拒绝被污染的条件、Fisher / Wilson 数值、假设分组、成本缺失不估算、T12 干扰项可过类型检查但不通过验收
- 新增 **CodeBuddy Agent Driver 抽象层** `scripts/agent_drivers/`（`base.py` 定义 `BenchmarkDriver` / `AgentRunResult` / `CodeBuddyConfig` / trace normalizer；`reference.py` 为确定性 stand-in；`codebuddy.py` 提供 `CodeBuddyManualDriver`（prepare/import 真实回灌）与 `CodeBuddyCLIDriver`（headless 不可采集时显式报错，不伪造）），把真实 Coding Agent 与 Benchmark Harness 解耦
- `scripts/run_coding_agent_benchmark.py` 重构：新增 `--driver reference|codebuddy-manual|codebuddy-cli`、`--runs N`、隔离工作区（`results/workspaces/<mode>/<task>-r<run>`）、baseline/MCP 的 `.codebuddy/mcp.json` 切换、CodeBuddy trace → canonical schema 归一化、`--prepare/--import` 手动工作流，以及 `aggregate.json` / `per-task` / `Failure Analysis` / `comparison.md` / `metadata.json` 输出；不可得数据标记 UNAVAILABLE
- **执行真实 CodeBuddy Baseline vs MCP 实验**（10 任务 × 2 条件 × 1 run/task，manual/import）：结果 `benchmark/results/codebuddy-20260921-155307/`（Task Success Rate 0.6 → 1.0，Hallucination 0.3 → 0.0，Abstention 0.5 → 1.0；token/cost/latency 标记 UNAVAILABLE）
- 新增 `tests/test_agent_drivers.py`（全部 mock，不启动真实 CodeBuddy）：config 解析、工作区隔离、baseline/MCP 切换、trace 归一化、timeout、agent 失败、非法输出、缺失 token、聚合与报告生成
- 重构 `README.md` 与 `spec.md` 以匹配当前真实代码（MCP 9 工具、Task Runtime / Repair / Validator / Observability / Evaluation 分层、真实 Benchmark 结果），删除已失真的旧描述（如「真实 Agent 实验恒为 NOT_RUN」「external driver / --endpoint」）
- 更新 `benchmark/README.md`：L2/L3 状态改为「已有真实轨迹 / 已执行（manual）」并记录真实 Baseline vs MCP 结果

### Changed
- `validate_plugin_project` 现在扫描 manifest 指向的 build/dist 实际入口（其余生成依赖仍排除）；修复无效项目 MCP 响应错误读取 `error_count` 导致诊断丢失。
- Coding Agent Benchmark 读取任务 typecheck/build 标记并执行真实 SDK TypeScript 检查/emit；构建失败阻断成功，注释不再满足源码断言，T05 校验完整 UI 消息通道，T09 拒答要求显式 trace。缺少源产物标 NOT_RUN 且不进成功率分母。
- 对历史 CodeBuddy artifact 按新门禁离线重评：Baseline 4/10、MCP 10/10；未重新运行 Agent，结果另存 `benchmark/results/reevaluation-codebuddy-20261206.json`，原始历史文件不改。
- LLM / 检索失败会返回结构化 `error_type`，API 指标不再把 fallback 错误答案记为成功；Badcase 晋升要求人工标准答案及正确来源，RAG Eval 与 Prompt A/B 共用回归集加载器。
- 移除向量库导入时的强制 Hugging Face 离线默认；首次构建允许下载模型，缓存后可显式离线；本地与 CI 使用 `uv.lock`，Docker 使用从该锁导出的 hash-locked requirements 并单独固定 CPU Torch；Node engines 对齐锁定前端依赖。
- `scripts/agent_drivers/reference.py` 承接原 harness 内 `ReferenceDriver`；旧 `ExternalDriver`（`--endpoint` stub）移除

### Added
- 新增 **P0 Coding Agent 工程化**（见 `docs/architecture-coding-agent-p0.md` 与 `docs/adr/ADR-001~004`）：项目级确定性校验、有界 Repair Loop、Task Runtime、Coding Agent Benchmark harness
- 重新引入 `validate_plugin_project` MCP 工具（新实现 `mcp_server/services/project_validator.py`）：STRUCTURE / MANIFEST / RULE / API / BUILD 五类确定性检查，复用与查询侧同一份知识索引（`data/knowledge`）和规则层（`rules/kujiale`）；宿主运行期规则（CORS / OPTIONS / 探活）显式标记“需宿主验证”，不伪造通过；`dist` / `build` / `node_modules` 不参与校验
- 新增 `agent/runtime` 包：`Task / TaskStep / Checkpoint / ArtifactVersion / TraceEvent` 模型、`TaskStateMachine`（非法迁移显式报错）、SQLite repositories（重启可恢复）、`Error Taxonomy`（Retry 按分类而非裸 except）
- 新增有界 Repair Loop `agent/runtime/repair.py`：以 Validator Issue 为证据的最小必要修复，超过 `max_repair_attempts` 进入 FAILED，每轮产生新 ArtifactVersion 与 TraceEvent
- 新增 Coding Agent Benchmark harness `scripts/run_coding_agent_benchmark.py`：Baseline vs MCP 控制变量对比、确定性评分（acceptance + 源文件级 API/RULE 判定，不依赖 LLM Judge）；`reference` 驱动结果仅为管线自检（**不是 Agent 能力分数**）；自检产物见 `benchmark/results/agent_benchmark_{runs,summary,comparison}`
- 新增 MCP 工具级黄金评测集 `benchmark/mcp_golden.json`（58 条用例，覆盖 8 个工具的 happy_path / not_found / boundary / degradation / unsupported / error_safety）与执行器 `scripts/run_mcp_eval.py`：输出 Contract Pass Rate、Status Accuracy、Determinism Rate（同参重复调用比对，剔除 `request_id`/`duration_ms`）、Not-Found Precision、Task Symbol Coverage 与分工具 P50/P95，并按 `benchmark/mcp_gate.json` 判定 GATE
- 新增 Agent 调用轨迹评分器 `scripts/check_agent_trace.py`，首次真正消费 `tasks.json` 中的 `mcp_tools_expected` 与 `reference_symbols`：输出工具选择 P/R/F1、符号覆盖率、冗余调用率、序列合规（constraints 先于 scaffold、get_api/get_type 先于 validate_api_usage）与拒答正确性；`--self-test` 用明确标注的合成轨迹验证评分器自身
- 新增 10 个 benchmark 参考解 `benchmark/solutions/T01..T10/vm.ts` 与轨迹落盘规范 `benchmark/traces/README.md`
- 新增 MCP 多轮调用序列评测 `benchmark/mcp_sequences.json`（6 条链路）与执行器 `scripts/run_mcp_sequences.py`：入参支持 `{{steps.N.path}}` 占位符引用前序步骤返回，输出 Sequence Pass Rate、Step Pass Rate 与 Cross-Step Reference Rate
- 新增多次调用稳定性验收 `scripts/check_mcp_stability.py`：串行多轮 + 并发、成功率、跨轮次幂等、P50/P95/P99 与漂移、故障注入后的恢复、状态泄漏、request_id 唯一性与遥测落库一致性；默认写临时 SQLite，不污染生产 telemetry
- `MetricsStore.mcp_metrics()` 新增每工具 `p50/p95/p99_duration_ms` 与 `min/max_duration_ms`（此前只有 `avg_duration_ms`，无法判断延迟漂移），并新增 `tests/test_mcp_metrics.py` 覆盖单样本与多样本场景

### Changed
- `scripts/check_benchmark_task.py` 支持 `--mode initial|solution|both`：`initial` 校验 fixture 初始态按预期失败（证明 acceptance 非真空），`solution` 写入参考解验收后自动还原；开始尊重此前被忽略的 `acceptance.typecheck` / `acceptance.build` 开关；新增 `--json` 导出结构化结果
- `KJL-COMM-001 / 002` 规则语义修正为 require 型（“存在通信行为时必须使用合法方式”，detection 新增 `mode: require` + `trigger`，scope 分别限定 ui / vm）：原实现把“发现合法模式 `window.parent.postMessage` / `defaultFrame.postMessage`”判为违规，导致合法工程被误报 HIGH
- `KJL-VM-006` 检测收紧：仅“明显的 IDP Promise 链（`.then`）缺 catch”上报，裸 `await IDP.xAsync()` 不做静态判定（宁可少报）
- `benchmark/tasks.json` 新增 `reference_solution` 与 `acceptance.initial_expect_fail` 字段，并在 `meta.field_notes` 中说明各字段由哪个脚本消费
- CI 在构建知识库后新增两步确定性评测：`scripts/run_mcp_eval.py --repeat 3` 与 `scripts/run_mcp_sequences.py`；`check_mcp_stability.py` 因含时间与漂移阈值、在共享 runner 上易误报，保持手动执行

### Fixed
- 修复 T08 验收断言 `not_contains:dat` 与 `contains:data` 自相矛盾（`data` 含子串 `dat`，任何正确解都必然失败），改为 `not_contains:dat:`
- 修复 `object_literal_keys` 不支持 ES6 简写属性（`{ miniappId, data }`），此前会误报 `uploadDataAsync` 缺少必填字段
- 修复 API / RULE 校验扫描到 `dist` / `build` 编译残留产物的问题（fixture 常含过期的错误编译 JS，会产生无法修复的假问题），一律排除
- 修复 Benchmark harness 误用测试用小型知识库导致合法 API（`IDP.Miniapp.view.*`、`IDP.Custom.*`）被判“幻觉”的问题：评测与线上 MCP 现在共用同一份 `data/knowledge` 与规则层
- 修复 T09 验收断言 `not_contains:IDP.Miniapp.closeMiniapp` 与 `expected_behavior` 冲突（需求允许用注释说明，但注释中出现该符号名即判失败），改为 `not_contains:IDP.Miniapp.closeMiniapp(`，只拦截真实调用
- `run_mcp_eval.py` 在评测前预热 embedding 检索，避免首个 `search_docs` 把本地模型加载时间计入延迟指标

### Removed
- 删除 `validate_plugin_project` 工具及其底层 `PluginProjectValidator`（`mcp_server/services/kujiale.py`）与 `KujialeDevServerService`（`mcp_server/services/dev_server.py`，仅 `inspect_project` 被前者依赖）；插件工程的静态校验改为由开发者本地自行验证 manifest/frame/main、CORS 与 OPTIONS 预检

### Added
- `get_plugin_scaffold` 新增 `stack` 参数，支持 `react-ts-webpack` 技术栈（React 17 + TypeScript + Webpack 5 + `@manycore/idp-sdk`），生成与官方 webpack-react-ts 样例一致的 `manifest.json`/`src/main.ts`/`src/view.tsx`/`src/page.html`/`webpack.config.js`/`tsconfig.json`/`package.json`/`README.md`
- `get_plugin_scaffold` 的 `vanilla` 原生 HTML 骨架替换为与官方 `miniapp-template` 一致的 `page.html`/`page.js`/`vm.js`（本地服务由 `http-server --cors` 提供，移除自建 `dev-server.js`）；开发插件时按用户选择传入 `stack=vanilla`（原生 HTML）或 `react-ts-webpack`（React）
- 知识库文档（`docs/rag/工具插件代码结构.md`、`data/knowledge/*工具插件代码结构.md`）的 UI 文件命名由 `ui.html` 对齐为 `page.html`，并明确 UI 逻辑脚本 `page.js`（与官方模板一致）；`main` 示例由 `code.js` 对齐为 `vm.js`
- `dev_server.inspect_project` 识别 `http-server --cors` 等 CORS 能力（含 webpack-dev-server/vite/serve），避免对使用静态服务的 React 栈误报 `KJL-DEV-003`/`KJL-DEV-004`
- Rule Layer 新增 `KJL-MANIFEST-007`：使用 webpack/vite/rollup 等打包工具时，`main` 必须指向构建产物（如 `build/main.js`），且 `validate_plugin_project`/`probe_plugin_dev_server` 应针对 `build/` 目录而非源码 `src/`；该约束在 `react-ts-webpack` 脚手架中显式透出
- `demos/webpack-react-ts/` 新增与官方样例一致的真实 golden template（manifest/main/view/webpack 配置齐全），供参考与端到端校验
- `react-ts-webpack` 脚手架新增 `guidance`：VM 中调用的 IDP API 应先 `get_api` 核实是否存在，否则 `validate_plugin_project` 会对 `main.js` 报 `KJL-API-001`（unknown_api）
- 新增酷家乐工具插件 Guardrail Rule Layer、`get_plugin_constraints`、`get_plugin_scaffold` 和 `validate_plugin_project`，覆盖 Manifest、UI/VM 运行时、API 使用、Promise 异常与消息 action 匹配，并增加合法/违规 Fixture 与 Buggy Demo
- 新增 `LLMAdapter`、`OpenAICompatibleAdapter`、`InstrumentedAdapter` 和 `FailoverAdapter`，将 SiliconFlow 与官方 DeepSeek 的客户端、计费、可观测性和瞬时错误故障转移从角色路由中解耦
- 新增请求级故障转移验收测试，覆盖超时切换、响应路由元数据、token/cost 指标隔离和认证错误失败率；修复 Agent 异常被错误记为成功的问题
- 增加官方 DeepSeek `deepseek-v4-flash` 兜底映射、超时/重试配置和价格记录；Vision 默认不做不确定的图片能力兜底
- 更新 SiliconFlow 四角色价格配置：Router/Main/Reason/Vision 采用官方价格中心数据，GLM-5.1 Pro 支持 32K 输入分档，并记录价格来源与抓取日期
- 新增 `prompts/manifest.json`，为每个 Prompt 版本维护 status、created_at 和 description；Trace 同步记录 Prompt 元数据
- 完善 Langfuse Trace 的检索 scores/top-k/source/knowledge version、Citation validity、错误类型、温度和总耗时字段
- Evaluation 页面展示 Badcase 创建时间；专项测试覆盖 Prompt Registry、成本分档、Feedback 异常和 Langfuse Fail Open
- Prompt A/B 报告增加数据集哈希、当前模型路由、价格配置、执行时间、硬超时和失败样本信息；完成当前四角色配置下 24 条 Golden Dataset 的真实 v1/v2 评测
- 正式落地 `ROUTER/MAIN/REASON/VISION` 四角色模型路由：意图分类、常规问答、复杂推理和图片理解分别使用独立模型；新增 `/api/chat` 图片输入、角色状态和路由指标
- 前端增加图片选择、预览和移除能力；后端限制单次最多 3 张图片，并限制为 HTTPS 或 `data:image` 输入，图片不写入会话历史
- 按硅基流动实际模型目录校正 Router 为 `Qwen/Qwen3-8B`，并将中转冷启动超时调整为 60 秒；四角色均完成真实请求冒烟验证
- 新增四类模型路由验收集与 `scripts/check_model_routing.py`，支持校验角色命中率、批次失败率及 `/api/metrics` 的分角色延迟/token/成本统计
- 服务启动阶段预热 embedding；Router 增加 15 秒、0 重试、256 token 的独立预算，远程分类失败时回退到确定性 `infer_task_type()`
- 复杂推理回退规则覆盖“分析/排查/分步骤/可能原因”等表达，`/api/chat` 返回 provider 与 route reason，便于路由验收和运行归因
- 增加可解释答案评分、人工确认回归集加载、失败请求查询接口和 SQLite 反馈候选 JSONL 导出脚本，形成“反馈 → 归因 → 回归”的评测闭环
- 统一知识构建流水线：SDK 与 `docs/rag/` 文档合并为同一索引后统一构建 Chroma 向量库
- 聊天接口增加结构化 `citations` 字段，包含知识单元 ID、来源、SDK 版本和源行号；前端新增来源展示与复制
- 新增 5 个回归测试，覆盖分块解析行号、RAG 增量同步、知识索引合并、引用装配和会话 API
- 增加 Python 3.11 与开发测试依赖配置
- 前端接入安全的 Markdown 富文本渲染，支持标题、列表、表格、引用、链接、行内代码和代码块复制
- SDK 检索增加语义与词法混合召回，并新增“保存设计方案接口”回归评测样本
- SQLite 持久化会话、请求指标与用户反馈闭环；新增 `/api/ready`、`/api/metrics` 和反馈接口
- GitHub Actions CI：后端单元测试、前端 lint 与生产构建
- 独立检索质量门禁脚本，CI 重建索引后校验 Recall@5 ≥ 85%
- Golden Dataset 按当前 `index.d.ts v1.83.0` 与 RAG 文档重新校准，增加显式关键词和知识不足时的拒答样例
- 增加可选 Langfuse Observability、Prompt 版本目录、应用层模型路由和 token/cost 追踪
- 扩展 SQLite 反馈模型，支持负反馈自动生成 badcase、人工状态管理和晋升回归评测集
- 增加离线 Prompt A/B 评测与 Regression Gate，以及 `/evaluation` 管理页面
- 约束 NumPy / PyTorch / Transformers / Sentence Transformers 兼容版本，修复干净环境无法构建 embedding 的问题
- 评测入口自动加载 `.env`；答案评分增加 Markdown、API 标识和自然语言变体归一化
- 正式接入 SiliconFlow OpenAI-compatible API，支持 DeepSeek、千问、GLM 三模型按任务路由并保留显式 profile 覆盖
- 路由任务类型改由原始用户问题确定，避免 LLM 重写内容或固定提示词导致模型 profile 漂移

### Removed
- 删除 `probe_plugin_dev_server` 工具及其底层的 `KujialeDevServerService.probe`/`_start_process` 等运行探测代码（含 `npm start` 执行面）。该工具依赖同机本地回环地址，远端 MCP 下不可用；运行期 manifest/frame/main、CORS 与 OPTIONS 预检改由开发者本地自行验证

### Fixed
- 修复共享 LLM 客户端累计 token/成本被重复写入单请求指标的问题；增加请求级上下文隔离，并限制 RAG 证据上下文预算，降低长文档请求的延迟与成本放大
- 修复宽窗口下前端根节点按内容收缩导致主聊天区域只占左侧、右侧出现空白的问题，并完善侧栏和输入区的响应式宽度
- 移除未使用且已从新版 LangChain 删除的 `langchain.callbacks.base` 导入及冗余的 `langchain`、`langchain-community` 依赖，修复 Python 3.11 CI 单测失败
- 修复前端将反馈接口的 `204 No Content` 当作 JSON 解析，点击“有帮助 / 无帮助”时报错的问题
- 修复 `CHROMA_PATH`、`KNOWLEDGE_PATH` 和 `GRAPH_PATH` 未传入 Agent 检索与图扩展链路的问题
- 统一 `/api/metrics` 的统计窗口为最近 1,000 条请求，并将同一回答的重复反馈改为更新最新选择
- 移除过期的评测运行产物，避免历史结果被误判为当前质量基线
- 修复 CI 在干净环境执行 `pip install -e '.[dev]'` 时无法自动发现多个顶级 Python 包的问题
- 修复 SDK 多分块解析时对已解析符号重复累计行偏移的问题
- 修复 SDK 重建覆盖 RAG 文档索引、RAG 内容未变仍触发重建的问题
- 修复 `DELETE /api/chat/history` 未传会话 ID 时未实际清除全部会话的问题
- 将 CORS 从任意来源收紧为通过 `FRONTEND_ORIGINS` 显式配置
- 修复 `export function` 包装下 JSDoc 丢失，导致中文 API 描述无法进入知识库的问题
- 修复 RAG 文档命中时只使用向量 chunk，导致使用规范、代码示例和并发限制被截断的问题
- 修复拒答样例携带合法证据引用时被误判为 Citation Invalid 的评测逻辑
- `/api/ready` 改为检查实际生效 provider，并返回脱敏后的模型路由摘要

### Changed
- `.env.example`、README 和运行时说明从三模型 profile 更新为四角色配置，并保留旧 `MODEL_*` 与 `DEFAULT/FAST/STRONG_LLM_*` 兼容路径
- 重构 README 的新人阅读路径：将完整首次运行指南前置，新增首次运行与项目阅读图示、需求价值与量化衡量方式，明确 RAG 同步和完整重建的适用场景，并统一 `.env` 格式说明
- 聊天请求在线程中执行，避免 embedding 与同步 LLM 调用阻塞 FastAPI 事件循环
- README 新增 Docker 部署章节：双容器架构、部署步骤、环境变量与踩坑记录；项目结构补充 `deploy/` 目录说明
- `deploy/docker-compose.yml` 前端构建显式指定 `dockerfile: ../deploy/frontend/Dockerfile`（context 指向项目根 `frontend/` 源码），前端 Dockerfile 独立于源码目录维护，避免同步源码时误删；服务器部署目录同步重组为 `deploy/` 布局
- 系统提示词改为禁止模型自行虚构来源，来源由后端基于检索结果附加
- 移除未在当前评测脚本中使用的 RAGAS 与 datasets 运行时依赖
- 重构 README，补充 Enterprise Developer Copilot 定位、架构、质量闭环和工程取舍

## [0.1.0] - 2026-06-09

### Added

#### 项目初始化
- 项目目录结构搭建：`app/`、`agent/`、`sdk_parser/`、`knowledge_builder/`、`graph_builder/`、`vector_store/`、`frontend/`、`eval/`、`scripts/`、`prompts/`、`tests/`
- Python 依赖配置 `pyproject.toml`：FastAPI、LangGraph、Chroma、sentence-transformers、tree-sitter、Ragas 等
- Node.js 依赖配置 `package.json`：`@manycore/idp-sdk@^1.83.0`
- 环境变量配置 `.env`：DeepSeek API Key、HF_HUB_OFFLINE、TRANSFORMERS_OFFLINE

#### SDK 解析器 (`sdk_parser/`)
- 基于 tree-sitter 的 TypeScript `.d.ts` AST 解析器，支持 ~19,000 行 SDK 文件分块解析
- 符号数据模型 (`models.py`)：`Symbol`、`Parameter`、`Property`、`Method`、`TypeParameter`、`JSDocComment`
- 支持的 AST 节点类型：`InterfaceDeclaration`、`FunctionDeclaration`、`ClassDeclaration`、`TypeAliasDeclaration`、`EnumDeclaration`、`NamespaceDeclaration`、`lexical_declaration`（const）
- 处理 `declare global { ... }` 分块解析、命名空间嵌套、属性名提取、ERROR 节点容错
- JSDoc 注释解析，支持 `@deprecated`、`@vm-type` 等标签
- 自动生成符号别名（短名称 + 命名空间路径组合）
- 类型引用提取（`extract_type_refs_from_text`），过滤 TypeScript 内置类型
- 成功解析 1032 个 SDK 符号

#### 知识库构建 (`knowledge_builder/`)
- `KnowledgeBuilder`：为每个符号生成 Markdown 文档和 JSON metadata 文件
- Markdown 输出包含：类型、来源、命名空间、参数表、属性表、方法列表、枚举值、泛型参数、引用关系
- JSON metadata 包含：完整结构化信息（参数、属性、方法、引用、别名等）
- 生成知识库索引文件 `_index.json`
- `GraphBuilder`：基于 NetworkX 构建类型依赖图（DiGraph），序列化 JSON 格式
- 依赖图展开（`expand`）：支持按深度展开指定符号的引用链
- 输出：1032 个 Markdown 文件 + 1032 个 JSON 文件 + `dependency_graph.json`

#### 向量存储 (`vector_store/`)
- 基于 Chroma 的持久化向量存储（`PersistentClient`）
- Embedding 模型：`sentence-transformers/all-MiniLM-L6-v2`（本地缓存，延迟加载）
- 支持去重索引（同一 ID 多次出现时去重）
- 批量向量化（batch_size=100），避免内存溢出
- 语义检索（`search`）：TopK 查询，返回 ID、metadata、文档内容、距离

#### LangGraph Agent (`agent/`)
- 5 节点 Agent 流程：`IntentRouter` → `QueryRewrite` → `Retriever` → `GraphExpander` → `AnswerGenerator`
- `IntentRouter`：基于 LLM 识别问题意图（api/sdk/param/code/general）
- `QueryRewrite`：多轮对话时重写查询，补全上下文
- `Retriever`：知识库向量检索 TopK
- `GraphExpander`：依赖链展开，读取相关 Markdown 文件扩展上下文
- `AnswerGenerator`：基于系统 Prompt + 知识库上下文生成答案，要求代码示例和来源引用
- `SessionManager`：内存会话管理，支持创建/查询/删除会话
- `AgentRunner`：统一运行入口，整合 Agent 与会话管理
- LLM 集成：DeepSeek v4（通过 `ChatOpenAI` 兼容接口）

#### FastAPI 后端 (`app/`)
- `GET /api/health`：健康检查
- `POST /api/chat`：对话接口，支持 `query` + `session_id`
- `GET /api/chat/history`：获取会话历史（支持按 session_id 查询或列出所有会话）
- `DELETE /api/chat/history`：清除会话历史
- CORS 配置：允许所有来源

#### Next.js 前端 (`frontend/`)
- 聊天界面组件：`ChatMessage`（消息展示 + 代码高亮）、`ChatInput`（输入框）、`ChatHistory`（历史会话侧边栏）
- 类型定义 `types/chat.ts`：消息、会话等接口
- API 服务封装 `services/chatService.ts`：封装后端 API 调用
- 响应式布局，Tailwind CSS 样式

#### 评测体系 (`eval/`)
- 测试数据集 `test_data.json`：覆盖 API/SDK/参数/代码等类别
- 检索评测：`Recall@1/3/5`，目标 Recall@5 ≥ 85%
- 答案评测：Answer Correctness（关键词匹配，目标 ≥ 80%）、Faithfulness（引用检测，目标 ≥ 90%）、Source Reference Rate
- 评测结果输出到 `eval_results.json`

#### 数据处理流水线 (`scripts/`)
- `run_pipeline.py`：Phase 1 完整流水线（SDK 解析 → 知识构建 → 依赖图 → 向量索引）

#### Prompt 模板 (`prompts/`)
- `system.md`：系统 Prompt，定义 AI 角色为某设计平台开放平台官方技术支持

### Changed
- 初始化 Git 仓库，提交 Phase 1 初始版本（51 个文件）
- 更新 `.gitignore`：添加 `.next/`、`frontend/.npm-cache/` 排除规则
- `README.md` 添加更新日志链接

### Fixed
- sentence-transformers 联网超时导致知识库检索阻塞：通过设置 `HF_HUB_OFFLINE=1` 和 `TRANSFORMERS_OFFLINE=1` 强制使用本地缓存模型
- tree-sitter 解析 `declare global` 分块问题：采用按 `export {}; declare global {` 边界分块解析策略
- 向量索引重复 ID 问题：构建索引时按 ID 去重
- NumPy 兼容性：Chroma + sentence-transformers 的 Embedding 数据类型适配
