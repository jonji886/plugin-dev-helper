# 10 分钟面试演示路径（无模型密钥）

> 目标：面试官在**干净环境、不配置任何 LLM 密钥**的前提下，10 分钟内看到这个系统的
> 核心主张——「可验证的工程事实」：精确查询可回溯、幻觉被确定性拒绝、产出由不依赖 LLM 的
> Validator 判定、效果由受控对照实验度量。
>
> 计时数据为 2026-12-21/22 在 MacBook（i5 双核 / 16GB）上的实测值；更快的机器只会更好。

---

## 前置准备（演示前完成，不占 10 分钟）

```bash
git clone https://github.com/jonji886/plugin-dev-helper.git && cd plugin-dev-helper
uv sync --extra dev          # Python 3.11+
npm ci                       # 仓库根：SDK 类型包 + TypeScript（对照实验的编译器）

# 构建知识索引（首次需联网下载 embedding 模型 all-MiniLM-L6-v2）
.venv/bin/python scripts/run_pipeline.py
# 国内网络 HF 不可达时二选一：
#   HF_ENDPOINT=https://hf-mirror.com .venv/bin/python scripts/run_pipeline.py
#   （模型已缓存后）HF_HUB_OFFLINE=1 运行后续所有命令
```

**常见卡点**：embedding 模型未缓存且 huggingface.co 不可达时，后续命令会在联网校验上
长时间重试。解法：先缓存模型，然后所有命令带 `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1`。

---

## 演示时间线

### 0:00–1:00 · 一句话定位

> 「设计平台插件 SDK 有 1000+ 个声明级符号、26 条硬性平台约束。Coding Agent 在这个领域会
> 编造 API、写错通信通道、写完就宣布完成。这个系统把 SDK 变成 Agent 可查证的结构化证据，
> 并用**不依赖 LLM 的确定性校验**判定产出是否可交付。」

指着 README「30 秒概览」表格过一遍八行，不展开。

### 1:00–2:30 · 主路径 smoke（实测 ~10s）

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python scripts/smoke_local.py
```

预期输出：`PASS 7 / SKIPPED 4 / FAIL 0`。

**讲解重点（SKIPPED 语义）**：4 个 SKIPPED 不是缺陷，是设计——typecheck/build 需要真实
工程环境、CORS/OPTIONS 与宿主行为无法静态判定，系统**明确标记不冒充通过**。这是整个项目
的可靠性哲学：能确定性判定的都确定性判定，不能的绝不假装。

### 2:30–4:00 · 幻觉治理三拍 + 真实校验

smoke 输出里直接指三行：

1. `get_api_exact`：`IDP.Miniapp.exit @ index.d.ts:4062` —— 精确命中带**源码行号**，可回溯。
2. `get_api_rejects_hallucination`：不存在的 `IDP.Miniapp.exportDesignJson` 返回 not_found
   + 5 个真实候选 —— **拒答且给替代**，不冒充精确结果。
3. `version_refusal`：要求未收录的 SDK 版本时明确拒绝 —— 版本语义严格。

然后现场跑一次项目级校验（实测 ~1s）：

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -c "
from mcp_server.config import get_mcp_settings
from mcp_server.runtime import build_container
c = build_container(get_mcp_settings())
d = c.project_validator.validate_project('demos/buggy_kujiale_plugin').as_dict()
print('valid =', d['valid'], '| errors =', d['error_count'], '| issues =', d['issue_count'])
[print(' -', i['severity'], i['code'], i['message'][:60]) for i in d['issues'][:6]]"
```

预期：`valid = False | errors = 8 | issues = 13`，CRITICAL（KJL-DEV-001 缺 package.json）
阻断交付，WARNING 明确写「需宿主环境验证」。

### 4:00–5:30 · 量尺：黄金集与冻结集

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python scripts/run_mcp_eval.py   # 实测 ~12s
```

预期：62 条黄金用例，`GATE PASS`（contract/status/determinism/not_found/coverage 全 100%）。

口头补充冻结集数字（`docs/case-fde-plugin-dev-helper.md` §4 表格，不现场跑 LLM）：
精确符号 Top-1 100%、Recall@5 ~81%、幻觉/错版本放行 0、拒答正确率 100%（dev/holdout 各 24，
holdout 已用于失败分析故不再是无偏估计——**主动说出这个限制**）。

### 5:30–8:00 · 受控实验故事（本项目最强差异化）

按 `docs/case-fde-plugin-dev-helper.md` §2 → §4.1 → §4.2 讲三幕：

1. **立场（§2）**：「把 SDK 直接丢给 Agent + 跑 tsc」是免费且有效的替代方案。本项目不预设
   「必须有 MCP」，而是用同一批任务、同一编译器、同一模型做对照——结论只在 strong-baseline
   与 mcp 之间成立才算数（ADR-004）。
2. **作废（§4.1）**：12-21 批次发现对照组污染（预制 dist 答案泄漏、跨工作区访问），**主动
   作废全部数字**并留档审计，随后加 OS 级 sandbox-exec 隔离 + 逐 run attestation。
3. **有效试点（§4.2）**：12-22 首次有效对照，6 任务 × 2 条件，12/12 过隔离审计：
   成功率 6/6 vs 6/6 持平（Fisher p=1.0，样本不足以区分）；**平均耗时 52.7s→27.8s、
   token 642.8K→298.0K（约减半）**；neutral 任务 0 次 MCP 调用（无开销）。
   诚实结论：本任务集上 MCP 不提高成功上限（强模型+SDK 在手本就不幻觉），它改变的是成本
   曲线；区分性实验需要更难任务（T13–T16）与更易幻觉的模型——这是下一步，不是结论。

**这一段展示的是 FDE 最稀缺的能力：让对照组能失败，用量尺而不是立场说话。**

### 8:00–9:30 · 真机宿主闭环

`docs/case-fde-plugin-dev-helper.md` §4 宿主闭环记录（2026-12-21 真机）：登录态账号 →
方案内 `enableDev()` + `loadApp` 加载本地插件 → 读取 2 个真实定制模型 → 节点选中/展开收起
生效 → 控制台 42 条事件 0 错误。演示工程源码在 `demos/host-flow-test-20261221/`（可现场
起 `node dev-server.js` 看 UI/VM 通信代码）。

> ⚠️ 录屏素材暂缺（需登录酷家乐账号补录 loadApp 全流程，约 3 分钟）。

### 9:30–10:00 · 收尾

> 「这个项目维护的不是『答案看起来像不像』，而是可验证的工程事实：每条引用回溯到源码行号，
> 每个产出过确定性 Validator，每个 AI 能力变化过分层评测，连对照实验的失败都留档可审计。
> 这套方法论可以直接迁移到客户现场：先定验收，再谈效果。」

---

## 追问应答（三层口径）

| 追问 | 应答 |
|---|---|
| MCP 效果到底怎么样？ | 分层：确定性评测数字可讲（L0 62/62、幻觉放行 0）；端到端增益讲 12-22 试点（成功率持平、成本减半、n=6 样本不足以下强结论）；主动讲 12-21 作废处理 |
| 为什么不直接把 SDK 丢给 Agent？ | 这正是 strong-baseline 条件的设计（case §2）；试点显示强模型下成功率确实持平，但耗时/token 减半——MCP 的价值主张是成本与规模化上下文管理，不是魔法 |
| 评测数据怎么保证不掺水？ | 冻结集构建期断言防重叠、holdout 消费后标记、黄金集进 CI（--repeat 3）、隔离审计剔除失效 run、报告记录 HEAD 与脏文件数 |
| 怎么迁移到我们客户场景？ | case §6 四条方法论 + badcase 回流表（量尺「越坏越安全」、门禁数学上不可过等自踩的坑） |

## 已知缺口（如实告知，勿掩饰）

1. 真机宿主**录屏**缺失（需用户登录补录）。
2. 试点仅 6 任务 × 1 run；全量 16 任务 × 2–3 run 待跑（配额允许时）。
3. 知识索引 7 条重复记录未分类；SDK 版本停在 1.83.0（npm 已 1.84.11）。
4. First Pass Success Rate 因 trace 无法区分首次实现与自修复，保持 UNAVAILABLE。
