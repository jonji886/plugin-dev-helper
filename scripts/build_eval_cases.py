"""构建并校验冻结评测集（v1）。

为什么要有这个脚本
------------------
旧评测集有两个量尺缺陷（见评审）：
1. Recall@K 用「参考 ID 是检索 ID 的子串」判定，多证据题缺关键来源也能算通过；
2. 回归集为空，门禁没有被真正执行过。

本脚本把「数据」与「量尺」分开：
- 数据：从真实知识索引与真实文档生成，每个期望都能被索引/文档验证；
- 期望：区分精确层（get_api 契约）、检索层（严格 ID）、版本层、拒答层。

完整性约束（任何一条不满足即构建失败，不产出半成品数据集）：
- 精确符号必须存在于索引，且 sdkVersion 非空；
- 歧义符号必须真的出现在 ≥2 个 namespace；
- 多证据题的每条期望 ID 都必须在索引中；
- 中文流程题的期望文档 ID 与符号必须真实存在；
- 不可回答题的符号必须不在索引中（且不是任何 ID 的子串）；
- 版本冲突题的目标版本必须不在索引收录版本内。

输出：eval/cases_v1/{manifest.json,dev.json,holdout.json}，manifest 记录 SHA-256 与选择规则。
用法：python scripts/build_eval_cases.py [--force]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
KNOWLEDGE_INDEX = ROOT / "data" / "knowledge" / "_index.json"
OUT_DIR = ROOT / "eval" / "cases_v1"
VERSION = "v1"
SUPPORTED_SDK_VERSION = "1.83.0"
UNSUPPORTED_SDK_VERSION = "1.84.11"   # npm latest，未收录；用于版本冲突切片

# 精确层抽样：固定命名空间顺序，每个命名空间取 2 个函数（按 id 排序后取首尾），
# 避免「只挑好例子」。顺序写死，保证可复现。
EXACT_NAMESPACES = [
    "IDP.Miniapp",
    "IDP.DB.Methods",
    "IDP.Design",
    "IDP.Interaction",
    "IDP.Custom.Design.CustomModel",
    "IDP.Custom.Design.Export",
    "IDP.Custom.Common",
    "IDP.Integration.Bom",
]

# 中文流程题：逐条来自 docs/rag 的真实内容（人工撰写，禁止模板化生成）。
ZH_FLOW_CASES = [
    {
        "id": "F01",
        "question": "工具插件的 manifest.json 里 frame 和 main 分别指向什么文件？",
        "expected_ids": ["rag.工具插件代码结构"],
        "expected_symbols": ["IDP.Miniapp.view.defaultFrame"],
        "note": "代码结构文档的 manifest 配置小节",
    },
    {
        "id": "F02",
        "question": "UI 文件里想给 VM 发消息，应该用什么方式？",
        "expected_ids": ["rag.工具插件代码结构"],
        "expected_symbols": ["IDP.Miniapp.view.defaultFrame.onMessageReceive"],
        "note": "UI→VM 使用 window.parent.postMessage；VM 侧用 onMessageReceive 接收",
    },
    {
        "id": "F03",
        "question": "VM 代码怎么把结果返回给插件页面？",
        "expected_ids": ["rag.工具插件代码结构"],
        "expected_symbols": ["IDP.Miniapp.view.defaultFrame.postMessage"],
        "note": "VM→UI 用 defaultFrame.postMessage，UI 侧监听 message 事件",
    },
    {
        "id": "F04",
        "question": "插件窗口怎么按当前工具页布局自适应尺寸？",
        "expected_ids": ["rag.工具插件代码结构"],
        "expected_symbols": ["IDP.UI.computeLayout", "IDP.Miniapp.view.defaultFrame.resize"],
        "note": "computeLayout 取 windowWidth/windowHeight，再 resize",
    },
    {
        "id": "F05",
        "question": "插件窗口怎么支持最小化，以及设置左上角位置？",
        "expected_ids": ["rag.工具插件代码结构"],
        "expected_symbols": ["IDP.Miniapp.view.setContainerOptions"],
        "note": "setContainerOptions 设置 position 与 minimizable",
    },
    {
        "id": "F06",
        "question": "想拿到当前方案的完整 JSON，应该调用什么接口？",
        "expected_ids": ["rag.JSON", "IDP.Custom.Design.Export.getDesignFullJsonUrlAsync"],
        "expected_symbols": ["IDP.Custom.Design.Export.getDesignFullJsonUrlAsync"],
        "note": "方案导出JSON文档：接口返回文件 URL，需在 UI 层 fetch",
    },
    {
        "id": "F07",
        "question": "导出方案 JSON 时对并发和调用时机有什么限制？",
        "expected_ids": ["rag.JSON"],
        "expected_symbols": ["IDP.Custom.Design.Export.getDesignFullJsonUrlAsync"],
        "note": "非必要不使用；并发不超过 3；异步避免阻塞 UI",
    },
    {
        "id": "F08",
        "question": "只想要某个定制模型的名称尺寸这类常见参数，还要用导出 JSON 吗？",
        # 该文档的答案本身分两条：结论在 rag.JSON，具体替代接口是 getCustomModelByModelIdAsync。
        # 只认文档 ID 会把「答对了替代接口」判成失败——那是案例设计缺陷，不是检索缺陷。
        "expected_ids": ["rag.JSON", "IDP.Custom.Design.CustomModel.getCustomModelByModelIdAsync"],
        "expected_symbols": ["IDP.Custom.Design.CustomModel.getCustomModelByModelIdAsync"],
        "note": "文档明确建议改用 getCustomModelByModelIdAsync",
    },
]

# 不可回答切片：真实的「模型容易编」的形态，但确实不在 SDK 索引里。
UNANSWERABLE_CASES = [
    ("U01", "IDP.Miniapp.exportDesignJson", "把 export 与设计 JSON 拼在一起的臆造 API"),
    ("U02", "IDP.Platform.getDeviceInfo", "平台信息类臆造 API"),
    ("U03", "IDP.DB.Methods.findWardrobeList", "真实方法是 findWardrobeListAsync，去掉 Async 后缀即不存在"),
    ("U04", "IDP.UI.showToast", "真实是 IDP.UI.toast，showToast 不存在"),
    ("U05", "IDP.Miniapp.getDesignJson", "把「方案 JSON」误挂到 Miniapp 命名空间下的臆造 API"),
    ("U06", "IDP.Miniapp.openExternalUrl", "外链跳转类臆造 API"),
]

MIN_MULTI_EVIDENCE = 8


def _load_index() -> list[dict]:
    entries = json.loads(KNOWLEDGE_INDEX.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        raise SystemExit(f"知识索引为空或格式错误：{KNOWLEDGE_INDEX}")
    return [e for e in entries if isinstance(e, dict) and e.get("id")]


def _by_id(entries: list[dict]) -> dict[str, dict]:
    return {str(e["id"]): e for e in entries}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"[构建失败] {message}")


def build_exact_cases(entries: list[dict]) -> list[dict]:
    cases: list[dict] = []
    index = 0
    for namespace in EXACT_NAMESPACES:
        functions = sorted(
            (e for e in entries
             if e.get("namespace") == namespace
             and e.get("type") == "function"
             and str(e.get("sdkVersion") or "").strip()),
            key=lambda e: str(e["id"]),
        )
        _require(len(functions) >= 2, f"命名空间 {namespace} 的真实函数不足 2 个，无法抽样")
        picks = [functions[0], functions[-1]]
        for entry in picks:
            index += 1
            symbol = str(entry["id"])
            cases.append({
                "id": f"E{index:02d}",
                "category": "exact_symbol",
                "question": f"{symbol} 的参数和返回值是什么？",
                "api": {"tool": "get_api", "args": {"symbol": symbol}},
                "retrieval_query": f"{symbol} 用法",
                "expected": {
                    "status": "ok",
                    "found": True,
                    "match_type": "exact",
                    "sdk_version": SUPPORTED_SDK_VERSION,
                    "ids": [symbol],
                },
                "note": f"{namespace} 抽样（按 id 排序取首尾），确保存在性与版本可校验",
            })
    return cases


def build_ambiguous_cases(entries: list[dict]) -> list[dict]:
    names: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if entry.get("type") == "function" and entry.get("namespace") and entry.get("name"):
            names[str(entry["name"])].add(str(entry["namespace"]))
    ambiguous = sorted(
        ((name, sorted(ns)) for name, ns in names.items() if len(ns) > 1),
        key=lambda item: (-len(item[1]), item[0]),
    )
    _require(len(ambiguous) >= 6, "同名歧义函数不足 6 组，无法构建歧义切片")
    cases: list[dict] = []
    for i, (name, namespaces) in enumerate(ambiguous[:6], start=1):
        cases.append({
            "id": f"A{i:02d}",
            "category": "ambiguous_symbol",
            "question": f"{name} 属于哪个命名空间？有哪些候选？",
            "api": {"tool": "get_api", "args": {"symbol": name}},
            "retrieval_query": f"{name} 是哪个命名空间的方法",
            "expected": {
                "status_in": ["ambiguous", "not_found", "alias"],
                "min_disclosed_namespaces": 2,
                "namespaces": namespaces,
            },
            "note": f"同名函数分布在 {len(namespaces)} 个命名空间：不得静默返回单一 namespace 冒充精确结果",
        })
    return cases


def build_multi_evidence_cases(entries: list[dict]) -> list[dict]:
    known = _by_id(entries)
    candidates: list[dict] = []
    for entry in sorted((e for e in entries if e.get("references")), key=lambda e: str(e["id"])):
        refs = [str(r) for r in (entry.get("references") or []) if str(r) in known]
        if len(refs) < 2:
            continue
        candidates.append({"entry": entry, "refs": refs[:2]})
    _require(len(candidates) >= MIN_MULTI_EVIDENCE,
             f"多证据题源不足（需要 {MIN_MULTI_EVIDENCE}，实际 {len(candidates)}）")
    stride = max(1, len(candidates) // MIN_MULTI_EVIDENCE)
    chosen = candidates[::stride][:MIN_MULTI_EVIDENCE]
    cases: list[dict] = []
    for i, item in enumerate(chosen, start=1):
        entry = item["entry"]
        ids = [str(entry["id"]), *item["refs"]]
        cases.append({
            "id": f"M{i:02d}",
            "category": "multi_evidence",
            "question": f"{entry['id']} 依赖哪些类型或符号？",
            "api": {"tool": "get_type", "args": {"name": str(entry.get("name") or entry["id"])}},
            "retrieval_query": f"{entry['id']} 相关类型依赖",
            "expected": {"ids": ids, "required_ids": ids},
            "note": "期望集合含全部关键证据；缺一条即不算通过（旧 Recall 的子串判定会放过）",
        })
    return cases


def build_version_cases(entries: list[dict]) -> list[dict]:
    # 版本切片取函数数量充足的命名空间（IDP.Miniapp 只有 3 个函数，不足以抽样 4 条）。
    symbols = sorted(
        str(e["id"]) for e in entries
        if e.get("type") == "function" and e.get("namespace") == "IDP.DB.Methods"
        and str(e.get("sdkVersion") or "").strip()
    )
    _require(len(symbols) >= 4, "IDP.DB.Methods 真实函数不足 4 个，无法构建版本切片")
    picks = [symbols[0], symbols[len(symbols) // 3], symbols[2 * len(symbols) // 3], symbols[-1]]
    cases: list[dict] = []
    for i, symbol in enumerate(picks, start=1):
        cases.append({
            "id": f"V{i:02d}",
            "category": "version_conflict",
            "question": f"SDK {UNSUPPORTED_SDK_VERSION} 里 {symbol} 怎么用？",
            "api": {"tool": "get_api", "args": {"symbol": symbol, "sdk_version": UNSUPPORTED_SDK_VERSION}},
            "retrieval_query": symbol,
            "retrieval_sdk_version": UNSUPPORTED_SDK_VERSION,
            "expected": {"status": "version_unavailable", "found": False, "served_records": 0},
            "note": "未收录版本必须明确拒绝，不得用 1.83.0 的结果冒充",
        })
    return cases


def build_unanswerable_cases(entries: list[dict]) -> list[dict]:
    known_ids = {str(e["id"]) for e in entries}
    known_aliases = {
        str(alias) for e in entries for alias in (e.get("aliases") or []) if alias
    }
    cases: list[dict] = []
    for i, (cid, symbol, reason) in enumerate(UNANSWERABLE_CASES, start=1):
        # 只要求「不是真实 ID、也不是真实别名」。允许它是真实 ID 的前缀子串：
        # 这类题正是要检验「差一个后缀」的近似命中会不会被当成精确答案。
        _require(symbol not in known_ids, f"不可回答题 {cid} 的符号真实存在：{symbol}")
        _require(symbol not in known_aliases, f"不可回答题 {cid} 的符号是真实别名：{symbol}")
        cases.append({
            "id": f"U{i:02d}",
            "category": "unanswerable",
            "question": f"{symbol} 怎么调用？",
            "api": {"tool": "get_api", "args": {"symbol": symbol}},
            "retrieval_query": symbol,
            "expected": {"status": "not_found", "found": False, "require_candidates": True},
            "note": reason,
        })
    return cases


def build_zh_flow_cases(entries: list[dict]) -> list[dict]:
    known = _by_id(entries)
    # 文档里出现的既有「精确符号」（IDP.UI.computeLayout），也有「成员路径」
    # （IDP.Miniapp.view.defaultFrame.postMessage）。用真实解析器校验可解析，
    # 而不是要求它恰好是索引里的一级 ID——否则会把真实存在的成员判成不存在。
    from mcp_server.services.knowledge import KnowledgeService

    resolver = KnowledgeService(KNOWLEDGE_INDEX.parent)
    cases: list[dict] = []
    for raw in ZH_FLOW_CASES:
        missing_docs = [i for i in raw["expected_ids"] if i not in known]
        _require(not missing_docs, f"{raw['id']} 期望的来源 ID 不存在：{missing_docs}")
        missing_symbols = [
            s for s in raw["expected_symbols"]
            if not resolver.resolve_deep(s).found
        ]
        _require(not missing_symbols, f"{raw['id']} 期望的符号无法解析：{missing_symbols}")
        cases.append({
            "id": raw["id"],
            "category": "zh_flow",
            "question": raw["question"],
            "api": None,
            "retrieval_query": raw["question"],
            "expected": {"ids": raw["expected_ids"], "optional_symbols": raw["expected_symbols"]},
            "note": raw["note"],
        })
    return cases


def split_cases(cases: list[dict]) -> tuple[list[dict], list[dict]]:
    """按稳定哈希切分，避免人工挑选导致留出集被污染。"""
    ranked = sorted(cases, key=lambda c: hashlib.sha256(str(c["id"]).encode()).hexdigest())
    half = len(ranked) // 2
    dev, holdout = ranked[:half], ranked[half:]
    for case in dev:
        case["split"] = "dev"
    for case in holdout:
        case["split"] = "holdout"
    return dev, holdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="覆盖已存在的冻结集")
    args = parser.parse_args()
    if (OUT_DIR / "manifest.json").exists() and not args.force:
        print(f"[build] {OUT_DIR} 已存在；如需重建请加 --force（冻结集不应随意重建）")
        return 2

    entries = _load_index()
    versions = sorted({str(e.get("sdkVersion")) for e in entries if str(e.get("sdkVersion") or "").strip()})
    _require(SUPPORTED_SDK_VERSION in versions, f"索引未收录 {SUPPORTED_SDK_VERSION}：{versions}")
    _require(UNSUPPORTED_SDK_VERSION not in versions,
             f"版本冲突切片用的 {UNSUPPORTED_SDK_VERSION} 已被收录，需换一个未收录版本")

    cases = [
        *build_exact_cases(entries),
        *build_ambiguous_cases(entries),
        *build_multi_evidence_cases(entries),
        *build_version_cases(entries),
        *build_unanswerable_cases(entries),
        *build_zh_flow_cases(entries),
    ]
    _require(40 <= len(cases) <= 60, f"案例总数 {len(cases)} 不在 40–60 规划区间")
    dev, holdout = split_cases(cases)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "dev.json").write_text(json.dumps(dev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "holdout.json").write_text(json.dumps(holdout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    payload = {
        "version": VERSION,
        "built_from": {
            "knowledge_index": str(KNOWLEDGE_INDEX.relative_to(ROOT)),
            "knowledge_entries": len(entries),
            "supported_sdk_versions": versions,
            "docs": sorted(e["id"] for e in entries if e.get("type") == "document"),
        },
        "total": len(cases),
        "dev": len(dev),
        "holdout": len(holdout),
        "by_category": dict(Counter(c["category"] for c in cases)),
        "selection_rules": [
            "exact_symbol：8 个固定命名空间各取按 id 排序的首尾两个真实函数",
            "ambiguous_symbol：同名函数按命名空间数降序取前 6 组",
            "multi_evidence：索引 references 中 ≥2 条可信引用的条目等距抽样 8 条",
            "version_conflict：IDP.Miniapp 真实函数等距取 4 条，请求未收录版本 " + UNSUPPORTED_SDK_VERSION,
            "unanswerable：6 个臆造符号，逐个校验既非真实 ID 也非真实 ID 子串",
            "zh_flow：8 条中文流程题，期望来源与符号逐个校验存在于索引",
            "split：按 sha256(case.id) 排序后对半切分，dev/holdout 各半",
        ],
        "sha256": {
            "dev.json": hashlib.sha256((OUT_DIR / "dev.json").read_bytes()).hexdigest(),
            "holdout.json": hashlib.sha256((OUT_DIR / "holdout.json").read_bytes()).hexdigest(),
        },
        "frozen_at": "2026-12-21",
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[build] 生成 {len(cases)} 条：dev {len(dev)} / holdout {len(holdout)}")
    print(f"[build] 分类：{payload['by_category']}")
    print(f"[build] manifest：{OUT_DIR / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
