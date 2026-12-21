# ADR-005：MCP 工具面（Tool Surface）是否删减与合并

- 状态：已采纳（保留 9 个工具，不删不并）
- 日期：2026-12-21
- 相关代码：`mcp_server/tools/*.py`、`mcp_server/server.py`、`mcp_server/config.py`
- 相关评测：`benchmark/mcp_golden.json`（58 例）、`tests/test_mcp_exposure_profile.py`

## 背景

对外暴露 9 个工具（公网 8 个 + 仅本机 `validate_plugin_project`）。问题不是「工具多不多」，
而是「每个工具是否提供了 Agent 自己拿不到、且口径一致的信息」。需要从第一性原理判断，
而不是以「越少越好」或「原先如此」为准。

## 判定标准

一个工具值得独立存在，必须同时满足：

1. **信息不可替代**：返回值是模型无法从工程内文件、SDK 声明或自身推理中同等代价获得的确定性事实。
2. **答案形状唯一**：一次调用只回答一类问题，不为「兼容多种意图」而返回多形态 payload。
3. **默认安全**：不因调用而扩大权限面（读文件系统、执行构建、联网）。
4. **可验收**：能用确定性断言锁定契约，而不是靠人工观感。

成本侧同样要算：每个工具都要付 schema token、选择歧义概率、索引/测试/文档维护面。
工具数在 5–15 区间时，主要失效模式是**描述歧义**，不是数量本身。

## 逐个结论

| 工具 | 性质 | 结论 | 依据 |
| --- | --- | --- | --- |
| `search_docs` | 自然语言检索（向量+关键词降级） | 保留，唯一入口 | 唯一能回答「未知的未知」；非确定性，不可被精确查询替代 |
| `get_api` | 符号→签名/返回值/源码行 | 保留，核心 | 确定性事实，`candidate_symbols` 承担近似枚举而不冒充精确命中 |
| `get_type` | 类型→字段/必填/枚举/依赖 | 保留 | 答案形状是字段表，与 `get_api` 的参数表不同；合并会迫使返回半空字段 |
| `get_related_symbols` | 依赖图双向遍历（depth≤3） | 保留，弱证据 | 只是 `get_type` 的可递归派生视图；价值在反向引用（影响面）。**首选合并候选**，但无调用遥测前不动 |
| `get_examples` | 官方示例片段（可空） | 保留，弱证据 | 「空列表也是合法答案」的契约无法由模糊检索保证；与 `search_docs` 的差别是出处承诺，不是内容类型 |
| `validate_api_usage` | 片段级静态校验 | 保留 | 远端安全（不触文件系统），与项目级校验构成不同权限层，非重复 |
| `get_plugin_constraints` | 规则层 Guardrail | 保留 | 规则是平台事实，模型无法推导；返回全量 26 条 + `total_count`/`truncated` |
| `get_plugin_scaffold` | 最小合法骨架 | 保留 | 与规则不同：给可运行结构，避免从零拼 manifest/page/vm 三件套 |
| `validate_plugin_project` | 工程级静态校验（仅本机） | 保留，不对外 | 需读本机路径；公网暴露等于把服务器文件系统变成探测面 |

## 决策

1. **不删除、不合并任何工具**。当前无证据支持删减：Agent 评测 trace 未采集逐工具调用（`trace_metrics` 为空），
   删除等于用直觉替换数据。
2. **真正的高优问题不在工具面，而在契约语义**。已修复的 8 类缺陷都比「工具数」重要：
   - 版本未收录仍返回成功 → 统一 `version_unavailable` + `available_versions`；
   - 超长代码截断后判通过 → `code_too_long` 直接拒绝；
   - 同一符号第二次调用漏检参数 → 保留符号级去重、按调用点逐处校验；
   - 检索运行故障不降级 → `keyword_fallback` + `fallback_reason`，30 秒退避恢复；
   - `page.js`/`dev-server.js` 误判为 VM → 按 manifest 入口与可解析引用传播，未知标 `SCOPE_UNCERTAIN`；
   - 默认约束只返回 8/26 条 → 返回全量并标注总数；
   - `postMessage` 的 `origin?` 被标必填、返回类型丢失 → 解析器保留可选性与返回类型；
   - 公网暴露本地文件校验工具 → 按监听地址决定注册，`MCP_PROJECT_VALIDATION_ENABLED` 可覆盖。
3. **边界按权限而非按功能切分**：公网 8 个只读知识工具，本机 9 个含工程校验。

## 考虑过并否决的方案

- **合并 `get_type` 进 `get_api`（加 `kind` 参数）**：一次调用两种答案形状，模型需要二次判断 payload 分支，
  选择歧义高于收益。
- **新增 `list_symbols` / `search_symbols` 枚举工具**：`get_api` 的 `candidate_symbols` 已覆盖近似枚举的主要用途；
  新增会扩大 schema 与选择面，收益未验证。
- **单一 `kujiale_knowledge` 大工具**：把检索、精确查询、校验塞进一个入口，等于把工具选择问题推给参数选择问题，
  且无法对单一契约做确定性断言。
- **为提高「工具更少」的观感删除 `get_related_symbols` / `get_examples`**：无遥测证据；两者契约已可验收。

## 已知缺口（诚实记录）

1. ~~`validate_plugin_project` 不在黄金集中~~ **已关闭（2026-12-21）**：新增 MCP-PV01–PV04
   （真实样例工程通过 / 版本拒绝 / 目录不存在 / 缺 manifest 判 invalid），黄金集 58 → 62 例；
   `run_mcp_eval.py` 支持 `{repo_root}` 占位符保持用例机器无关；`tests/test_golden_project_validation.py`
   锁定 fixture 存在性与「不得声称构建已执行」的诚实性边界。
2. ~~无逐工具调用遥测~~ **机制已就绪（2026-12-21）**：9 个工具全部经 `telemetry.guarded` 写入 SQLite
   （tool/status/duration/result_count，不记源码与凭据）；`scripts/report_mcp_telemetry.py` 输出逐工具
   调用率报表（本地与 `docker exec` 均可用）。**尚缺的是真实 Agent 会话数据**——当前库内记录主要来自
   评测自调用，不能作为删减依据；不新增公开 /metrics 端点，避免在公网 HTTP 上暴露使用模式。
3. 未做「模型在 8–9 个工具间的选择歧义」实验，描述分流指引（`search_docs` vs `get_api`、
   `validate_api_usage` vs `validate_plugin_project`）目前由人工评审确认，未经模型对照。

## 后续触发条件（可证伪）

满足全部条件才考虑合并/删除，且必须先加新接口、保留旧工具、设弃用期：

1. 累计 N≥30 次真实 Agent 会话的逐工具调用日志；
2. 目标工具调用率 <5%，且其返回值可由替代工具的多次调用 100% 复现；
3. 合并后的新契约有黄金集断言，且选择歧义实验未变差。

## 后果

- 正面：工具面稳定，契约可验收；不因主观「精简」破坏已验证能力。
- 代价：维持 9 个工具的测试与文档成本；`get_related_symbols`、`get_examples` 短期保留低价值面。
- 对外表述限定：只能称「9 个工具契约经确定性断言验收」，不能称「工具面已经最优」。

## 验证记录（2026-12-21）

本地：重建知识索引后（1032 符号 / 1035 知识单元 / 1028 向量文档），`pytest` 232 passed + 8 subtests；
`benchmark/mcp_golden.json` 58/58，Contract / Status / Determinism / Not-Found / Coverage 全 100%，GATE PASS
（`benchmark/results/mcp-regression-20261221-postindex.json`）。

线上（`http://124.223.217.62:8011/mcp`，实测 JSON-RPC 调用）：

- `tools/list` 返回 8 个工具，不含 `validate_plugin_project`；
- `get_api(IDP.DB.Methods.findWardrobeListAsync)` → `return_type = Promise<CustomModelSimple[]>`，无 `signature_warning`；
- `get_api(FrameHost.postMessage)` → `postMessage(data: any, origin?: string)`，`required = [true, false]`；
- `get_plugin_constraints` → `total_count = 26`、返回 26 条、`truncated = false`；
- `sdk_version=1.84.11` → `get_api` / `get_examples` / `validate_api_usage` 均为 `version_unavailable`；
- 85 KB 代码 → `status=error`、`error_type=code_too_long`、`valid=false`；
- `search_docs` 正常返回 3 条，无 fallback。

回滚：旧镜像保留为 `deploy-mcp:rollback-20261221`，旧知识库保留在服务器 `.backup-20261221/`。
