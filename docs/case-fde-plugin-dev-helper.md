# 一页案例：给 Coding Agent 装一套插件开发护栏

> 宿主与确定性评测数字来自本仓库记录；2026-12-21 CodeBuddy 对照批次已发现污染并作废，下面明确区分可用记录与无效实验。

## 1. 用户问题

设计平台的工具插件不是普通网页：UI 跑在 iframe 里不能直接调插件 API，VM 跑在沙箱里不能发网络请求、不能 setTimeout、生产环境 console 被替换为空实现；SDK 有 1000+ 个声明级符号，平台还有 26 条硬性结构约束（manifest 必须声明 frame/main、UI 不得直连 API、VM 不得 DOM/fetch 等）。

Coding Agent 在没有领域证据时会做三件事：编造 namespace、写错通信通道、写完就宣布完成。真正贵的不是写代码，是「错在第几步才发现」。

## 2. 替代方案（为什么不是直接丢 SDK）

把 SDK 类型声明和文档放进工程、让 Agent 自己读并跑 tsc，是一个**免费且有效**的替代方案。本项目的立场不是「必须有 MCP」，而是：**先用同一批任务、同一编译器，证明结构化 MCP 是否比它更好。**

因此基准固定三种条件，只差「能否访问 MCP」与「是否自带 SDK 上下文」：

| 条件 | 有 MCP | 自带 SDK 类型与文档 |
|---|---|---|
| baseline | 否 | 否 |
| strong-baseline | 否 | 是（并要求跑类型检查） |
| mcp | 是 | 否 |

结论只在 strong-baseline 与 mcp 之间成立才算数——这一点写在 README 与 ADR-004 里，不允许用「vs 弱基线」的漂亮差值代替。

## 3. 交付边界

| 谁 | 做什么 | 不做什么 |
|---|---|---|
| MCP | SDK/API/类型/规则查询，脚手架，静态校验 | 不托管编译、不读调用方本机路径（公网默认关闭项目校验） |
| Coding Agent | 查证、改代码、跑 build、起本地服务、验 CORS/OPTIONS | 不宣称宿主内功能通过 |
| 人 | 酷家乐宿主 loadApp 注入、方案内功能与视觉验收 | 不为「看起来对」背书 |

静态可判定的与需要宿主的必须分开记：typecheck_status / build_status / 宿主验收三列各自 PASS、FAIL 或 SKIPPED，未执行不得写 PASS。

## 4. 验收证据

**宿主闭环（真机，2026-12-21）**：登录态账号 → 方案「梦琴湾 - 副本」→ 全屋家具定制环境 → `__miniappUtils.enableDev()` + `loadApp('test', 'http://localhost:18080/manifest.json')` → 插件窗口加载 → 读取到 2 个真实定制模型（框式单元柜 / 框式高柜）→ 点击节点发出选中请求 → 展开/收起生效 → 控制台 42 条事件 0 错误。

**确定性评测（无 LLM，冻结集 48 条，dev/holdout 各 24）**：

| 指标 | dev | holdout |
|---|---:|---:|
| 精确符号 Top-1（match_type=exact） | 100% | 100% |
| 检索 Recall@5 | 80.6% | 81.0% |
| 多证据关键证据齐全 | 100% | 100% |
| 幻觉放行 / 错版本放行 | 0 / 0 | 0 / 0 |
| 拒答正确率 | 100% | 100% |

读法：这些是确定性检索 / 契约评测结果，不代表自然语言回答质量。v1 holdout 已用于失败分析，不再是无偏估计；表中 Recall@5 dev/holdout 为 80.6% / 81.0%，不应将其解释为“dev 高 9 个百分点”。v2 冻结集另行报告。

## 4.1 2026-12-21 强基线对照：已作废，不引用结果

此前曾用 CodeBuddy headless 运行 `strong-baseline` 与 MCP 条件，并记录 12/12、耗时和 token 等数字。复核原始工作区与 trace 后发现：

- T04 的 MCP 初始工作区含 `dist/vm.js` 参考实现，Agent 在修改源码前读取了它。
- 多条轨迹直接读取同一批次其他条件工作区中的 SDK / 代码；旧 `verify_isolation` 只检查 MCP 配置与上下文包，未检查文件路径。
- 旧工具评分把普通 Bash / Read 调用也记为 MCP Calls。

因此本节旧数字和 T13–T16 / 2×2 闸门实验结果均不再作为受控对照、成本或 MCP 增益证据；原始 artifacts 保留审计。修复后的 macOS `sandbox-exec` run 已完成 32 次尝试，但全部遇到 `hy4flash-free` quota HTTP 429（0 token、0 tool calls），有效样本为 0。详细报告见 `benchmark/results/codebuddy-isolated-20261221-1923/codebuddy-20261221-205729/comparison.md`。

## 4.2 首次有效强基线对照（sandbox 隔离，2026-12-22）

换用有配额的模型（deepseek-v4.1-flash，两条件锁定同一模型）并修复 trace 审计后，在 macOS `sandbox-exec` 隔离 + attestation 验证下完成首次有效配对试点：

- **条件**：strong-baseline（工作区自带 SDK 类型与文档、要求跑仓库内 tsc）vs MCP（本地 127.0.0.1:8001，当前工作区代码）；同一 Agent（CodeBuddy 2.189.0）、同一 fixture、同一确定性 Evaluator；6 任务（T01/T04/T07/T09 gain，T11 neutral，T12 risk）× 1 run，12/12 通过隔离审计。
- **结果**：成功率 6/6 vs 6/6（Fisher p=1.0，样本量不足以区分）；平均耗时 52.7s → 27.8s，平均 token 642.8K → 298.0K；T11 neutral 任务 0 次 MCP 调用（无额外开销）；T09 两条件均正确拒答不存在的 API。
- **诚实结论**：本任务集上 MCP **没有提高成功上限**——强模型 + SDK 在手本就不幻觉；它改变的是**成本曲线**：把「反复读入约 64 万 token 的上下文」换成「3–7 次精确查询」。要证明正确性增益，需要更难任务（T13–T16 多文件/跨 API）与更易幻觉的模型，这是下一步而非本批结论。
- **审计说明**：9/12 run 留有 `SANDBOX_DENIED_ATTEMPTS` 行为记录（Agent 尝试读取仓库内其他路径，被 OS 拒绝，未获得信息，不剔除）；仓库内 tsc 为两条件对称的只读编译器例外。与 12-21 作废批次的本质区别：那批发生在无 OS 沙箱环境且存在预制答案泄漏，本批由内核强制隔离并有逐 run attestation。
- **报告**：`benchmark/results/pilot-strong-mcp-20261222/codebuddy-20261222-010257/comparison.md`

## 5. 失败回流（本项目自己踩的坑）

| 失败 | 根因 | 现在的做法 |
|---|---|---|
| 「MCP 已接入」但 Agent 从未调用 | 这版 CodeBuddy 把 MCP 工具登记为 deferred，默认权限下调用被拒 | 显式 --permission-mode bypassPermissions + --allowedTools，并校验轨迹里 MCP 调用数 > 0 |
| 对照组被污染 | 用户级同名 MCP 配置，以及一次 headless 批次中的预制 `dist/` 答案 / 跨工作区路径访问 | 清洁复制排除 `dist/` / `build/`；拒绝复用旧产物工作区；import 对 trace 越界路径作事后审计并剔除 run；仍需 OS 级隔离才能避免未记录访问 |
| 量尺「越坏越安全」 | 检索结果字段是 symbol 不是 id，召回恒为 0，而期望 not_found 的切片反而全绿 | 量尺改为严格 ID 集合运算；安全项与质量项分开报告 |
| 门禁永远不可能通过 | Precision@3 用单证据题计算，数学上限只有 1/3，却设了 0.5 门槛 | 只在期望集合 ≥2 的切片上算 Precision@3，并单独报告多证据全命中率 |
| 静态规则漏报 | 正例工程真实处理了 CORS/OPTIONS，仍出现 4 条 dev_server WARNING | 明确这是静态检测的已知限制，只阻断 CRITICAL/HIGH；CORS/OPTIONS 记为需实测 |

## 6. 可迁移到客户现场的部分

- **先定验收，再谈效果**：可确定性判定的进 CI，需要人/宿主的显式标 SKIPPED。
- **对照组要能失败**：能证明「更简单的方案已经够用」并据此砍掉复杂度，本身就是交付能力。
- **量尺先于调优**：量不准的时候任何「提升」都是噪声。
- **边界写进文档**：公网只读知识、本地才做项目校验，避免把服务器文件系统当成客户工程。
