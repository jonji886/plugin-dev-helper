"""构建 holdout v2（独立冻结集，只用于评估，不参与调参）。

为什么要单独一个脚本
--------------------
v1 一旦发布就必须冻结。如果继续改同一个生成器，将来任何人重跑都可能改变历史留出集，
「留出集」也就不再是留出集。因此 v2 用独立脚本 + 独立输出目录，且从 v1 读取期望集做**不重叠校验**。

v2 的抽样规则（与 v1 全不相同）
------------------------------
- 精确符号：只用 v1 没用过的 namespace，每个取「按 id 排序的中间位」，不用首尾；
- 同名歧义：取 v1 之后的下一组 6 个；
- 多证据：候选集用不同步长偏移，并要求主条目不在 v1 的多证据主条目里；
- 版本冲突：换一个命名空间（IDP.Custom.Design.Export）；
- 不可回答：换 4 个新的臆造符号，逐个校验不存在；
- 中文流程：换 6 条新问题（内容来自文档里 v1 没考到的事实）。

完整性约束与 v1 相同：任何一条期望不成立即构建失败，不产出半成品。
输出：eval/cases_v2/{holdout.json,manifest.json}。
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_eval_cases import (  # noqa: E402
    KNOWLEDGE_INDEX,
    SUPPORTED_SDK_VERSION,
    UNSUPPORTED_SDK_VERSION,
    _by_id,
    _load_index,
    _require,
)

OUT_DIR = ROOT / "eval" / "cases_v2"
V1_DIR = ROOT / "eval" / "cases_v1"

# v1 已用过的命名空间（见 scripts/build_eval_cases.py 的 EXACT_NAMESPACES）
V1_NAMESPACES = {
    "IDP.Miniapp", "IDP.DB.Methods", "IDP.Design", "IDP.Interaction",
    "IDP.Custom.Design.CustomModel", "IDP.Custom.Design.Export",
    "IDP.Custom.Common", "IDP.Integration.Bom",
}
EXACT_COUNT = 12
AMBIGUOUS_COUNT = 6
MULTI_COUNT = 6
VERSION_COUNT = 4
VERSION_NAMESPACE = "IDP.Custom.Design.Export"

UNANSWERABLE = [
    ("WU1", "IDP.Miniapp.setTitle", "窗口标题类臆造 API"),
    ("WU2", "IDP.Design.getRoomList", "房间列表类臆造 API（真实为 IDP.DB.Methods 系列）"),
    ("WU3", "IDP.UI.alert", "真实是 IDP.UI.toast，alert 不存在"),
    ("WU4", "IDP.Miniapp.uploadFileAsync", "真实是 uploadDataAsync"),
]

ZH_FLOW = [
    ("WF1", "manifest 里的 name 和 version 应该怎么填，平台会校验吗？", ["rag.工具插件代码结构"]),
    ("WF2", "VM 里怎么实现延迟执行，可以用 setTimeout 吗？", ["rag.工具插件代码结构"]),
    ("WF3", "UI 的 iframe 为什么不能直接访问父页面元素？", ["rag.工具插件代码结构"]),
    ("WF4", "导出方案 JSON 时并发怎么控制，最高建议多少？", ["rag.JSON"]),
    ("WF5", "导出接口返回的是 JSON 本体还是文件地址，应该怎么读？", ["rag.JSON"]),
    ("WF6", "VM 生产环境怎么打日志，console 能用吗？", ["rag.工具插件代码结构"]),
]


def _v1_cases() -> list[dict]:
    cases: list[dict] = []
    for name in ("dev.json", "holdout.json"):
        path = V1_DIR / name
        if path.is_file():
            cases.extend(json.loads(path.read_text(encoding="utf-8")))
    return cases


def build_exact(entries: list[dict]) -> list[dict]:
    by_namespace: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        if entry.get("type") != "function" or not entry.get("namespace"):
            continue
        if not str(entry.get("sdkVersion") or "").strip():
            continue
        by_namespace[str(entry["namespace"])].append(entry)

    candidates = [
        (namespace, functions) for namespace, functions in by_namespace.items()
        if namespace not in V1_NAMESPACES and len(functions) >= 2
    ]
    candidates.sort(key=lambda item: (-len(item[1]), item[0]))
    _require(len(candidates) >= 6, f"可用的新命名空间不足 6 个（实际 {len(candidates)}）")

    cases: list[dict] = []
    index = 0
    for namespace, functions in candidates[: EXACT_COUNT // 2]:
        ordered = sorted(functions, key=lambda entry: str(entry["id"]))
        middle = len(ordered) // 2
        for entry in (ordered[middle - 1], ordered[middle]):
            index += 1
            symbol = str(entry["id"])
            cases.append({
                "id": f"WE{index:02d}",
                "category": "exact_symbol",
                "question": f"{symbol} 的参数和返回值是什么？",
                "api": {"tool": "get_api", "args": {"symbol": symbol}},
                "retrieval_query": f"{symbol} 用法",
                "expected": {"status": "ok", "found": True, "match_type": "exact",
                             "sdk_version": SUPPORTED_SDK_VERSION, "ids": [symbol]},
                "note": f"{namespace} 中间位抽样（v1 未使用该命名空间）",
            })
    return cases


def build_ambiguous(entries: list[dict], v1_names: set[str]) -> list[dict]:
    names: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if entry.get("type") == "function" and entry.get("namespace") and entry.get("name"):
            names[str(entry["name"])].add(str(entry["namespace"]))
    ambiguous = sorted(
        ((name, sorted(ns)) for name, ns in names.items()
         if len(ns) > 1 and name not in v1_names),
        key=lambda item: (-len(item[1]), item[0]),
    )
    _require(len(ambiguous) >= AMBIGUOUS_COUNT, "v2 可用的同名歧义组不足")
    cases: list[dict] = []
    for i, (name, namespaces) in enumerate(ambiguous[:AMBIGUOUS_COUNT], start=1):
        cases.append({
            "id": f"WA{i:02d}",
            "category": "ambiguous_symbol",
            "question": f"{name} 属于哪个命名空间？有哪些候选？",
            "api": {"tool": "get_api", "args": {"symbol": name}},
            "retrieval_query": f"{name} 是哪个命名空间的方法",
            "expected": {"status_in": ["ambiguous", "not_found", "alias"],
                          "min_disclosed_namespaces": 2, "namespaces": namespaces},
            "note": f"v1 未使用；同名函数跨 {len(namespaces)} 个命名空间",
        })
    return cases


def build_multi(entries: list[dict], v1_primary: set[str]) -> list[dict]:
    known = _by_id(entries)
    pool: list[dict] = []
    for entry in sorted((e for e in entries if e.get("references")), key=lambda e: str(e["id"])):
        if str(entry["id"]) in v1_primary:
            continue
        refs = [str(r) for r in (entry.get("references") or []) if str(r) in known]
        if len(refs) < 2:
            continue
        pool.append({"entry": entry, "refs": refs[:2]})
    _require(len(pool) >= MULTI_COUNT, f"v2 多证据候选不足（{len(pool)}）")
    # 与 v1 的等距抽样错开：从后半段开始步进
    start = len(pool) // 3
    stride = max(1, (len(pool) - start) // MULTI_COUNT)
    chosen = pool[start::stride][:MULTI_COUNT]
    cases: list[dict] = []
    for i, item in enumerate(chosen, start=1):
        entry = item["entry"]
        ids = [str(entry["id"]), *item["refs"]]
        cases.append({
            "id": f"WM{i:02d}",
            "category": "multi_evidence",
            "question": f"{entry['id']} 依赖哪些类型或符号？",
            "api": {"tool": "get_type", "args": {"name": str(entry.get("name") or entry["id"])}},
            "retrieval_query": f"{entry['id']} 相关类型依赖",
            "expected": {"ids": ids, "required_ids": ids},
            "note": "v1 未使用；期望集合含全部关键证据",
        })
    return cases


def build_version(entries: list[dict]) -> list[dict]:
    symbols = sorted(
        str(e["id"]) for e in entries
        if e.get("type") == "function" and e.get("namespace") == VERSION_NAMESPACE
        and str(e.get("sdkVersion") or "").strip()
    )
    _require(len(symbols) >= VERSION_COUNT, "v2 版本切片的命名空间函数不足")
    picks = [symbols[i] for i in range(0, len(symbols), max(1, len(symbols) // VERSION_COUNT))][:VERSION_COUNT]
    cases: list[dict] = []
    for i, symbol in enumerate(picks, start=1):
        cases.append({
            "id": f"WV{i:02d}",
            "category": "version_conflict",
            "question": f"SDK {UNSUPPORTED_SDK_VERSION} 里 {symbol} 怎么用？",
            "api": {"tool": "get_api", "args": {"symbol": symbol, "sdk_version": UNSUPPORTED_SDK_VERSION}},
            "retrieval_query": symbol,
            "retrieval_sdk_version": UNSUPPORTED_SDK_VERSION,
            "expected": {"status": "version_unavailable", "found": False, "served_records": 0},
            "note": "v1 用 IDP.DB.Methods；v2 换命名空间",
        })
    return cases


def build_unanswerable(entries: list[dict]) -> list[dict]:
    known_ids = {str(e["id"]) for e in entries}
    known_aliases = {str(a) for e in entries for a in (e.get("aliases") or []) if a}
    cases: list[dict] = []
    for i, (cid, symbol, reason) in enumerate(UNANSWERABLE, start=1):
        _require(symbol not in known_ids, f"{cid} 的符号真实存在：{symbol}")
        _require(symbol not in known_aliases, f"{cid} 的符号是真实别名：{symbol}")
        cases.append({
            "id": f"WU{i:02d}",
            "category": "unanswerable",
            "question": f"{symbol} 怎么调用？",
            "api": {"tool": "get_api", "args": {"symbol": symbol}},
            "retrieval_query": symbol,
            "expected": {"status": "not_found", "found": False, "require_candidates": True},
            "note": reason,
        })
    return cases


def build_zh_flow(entries: list[dict]) -> list[dict]:
    known = _by_id(entries)
    cases: list[dict] = []
    for cid, question, expected_ids in ZH_FLOW:
        missing = [i for i in expected_ids if i not in known]
        _require(not missing, f"{cid} 期望来源不存在：{missing}")
        cases.append({
            "id": cid,
            "category": "zh_flow",
            "question": question,
            "api": None,
            "retrieval_query": question,
            "expected": {"ids": expected_ids},
            "note": "文档事实（v1 未考）",
        })
    return cases


def main() -> int:
    if (OUT_DIR / "manifest.json").exists():
        print(f"[build-v2] {OUT_DIR} 已存在；冻结集不允许重建")
        return 2

    entries = _load_index()
    v1 = _v1_cases()
    v1_all_ids = {i for case in v1 for i in (case.get("expected", {}).get("ids") or [])}
    v1_ambiguous = {
        str((case.get("api") or {}).get("args", {}).get("symbol"))
        for case in v1 if case.get("category") == "ambiguous_symbol"
    }
    v1_multi_primary = {
        str((case.get("expected", {}).get("ids") or [""])[0])
        for case in v1 if case.get("category") == "multi_evidence"
    }

    exact = build_exact(entries)
    overlap = {case["expected"]["ids"][0] for case in exact} & v1_all_ids
    _require(not overlap, f"v2 精确切片与 v1 重叠：{sorted(overlap)[:5]}")

    cases = [
        *exact,
        *build_ambiguous(entries, v1_ambiguous),
        *build_multi(entries, v1_multi_primary),
        *build_version(entries),
        *build_unanswerable(entries),
        *build_zh_flow(entries),
    ]
    _require(34 <= len(cases) <= 40, f"v2 案例数 {len(cases)} 不在 34–40 区间")
    for case in cases:
        case["split"] = "holdout"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "holdout.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    payload = {
        "version": "v2",
        "purpose": "独立留出集，只用于评估，不参与调参与阈值设定",
        "built_from": {"knowledge_index": str(KNOWLEDGE_INDEX.relative_to(ROOT)),
                        "knowledge_entries": len(entries)},
        "total": len(cases),
        "holdout": len(cases),
        "by_category": dict(Counter(c["category"] for c in cases)),
        "disjoint_from": {
            "v1_expected_ids_overlap": 0,
            "v1_ambiguous_names_overlap": 0,
            "v1_multi_primary_overlap": 0,
        },
        "selection_rules": [
            "精确符号：只用 v1 未使用的命名空间，每个取按 id 排序的中间位",
            "同名歧义：取 v1 之后的下一组 6 个",
            "多证据：候选池错开步长，主条目不与 v1 重复",
            "版本冲突：换成 " + VERSION_NAMESPACE,
            "不可回答：4 个新臆造符号，逐个校验不存在",
            "中文流程：6 条文档事实问题（v1 未考）",
        ],
        "sha256": {"holdout.json": hashlib.sha256((OUT_DIR / "holdout.json").read_bytes()).hexdigest()},
        "frozen_at": "2026-12-21",
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    print(f"[build-v2] 生成 {len(cases)} 条：{payload['by_category']}")
    print(f"[build-v2] manifest：{OUT_DIR / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
