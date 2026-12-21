"""文档锚定：流程/概念类问题，确保结果里至少有一篇最相关文档。

为什么需要
----------
语料里 SDK 声明有 1032 条、流程文档只有 3 篇。纯向量/词法排序下，API 符号几乎必然
占满 top-5，于是「UI 和 VM 怎么通信」这类问题返回一堆 API，却拿不到那份流程文档
（真实失败：F02/F05/F08）。这不是文档写得不好，而是**类别不平衡**。

规则
----
1. 只在查询呈现流程/概念意图时触发（怎么/如何/方式/流程/通信/导出/注入…）；
2. 只在结果里**还没有文档**时补一条，不替换既有结果；
3. 选择依据是可解释的词法重合（查询 2-gram 在文档正文中的出现），达不到阈值就不补；
4. 补入项带 `evidence.role = "document_anchor"`，便于调用方区分「排序命中」与「流程兜底」；
5. 预算不变：补入后仍不超过原 top_k，必要时挤掉最后一条。
"""

from __future__ import annotations

import re
from typing import Any

from mcp_server.services.common import citation, truncate

PROCESS_MARKERS = (
    "怎么", "如何", "什么方式", "哪些方式", "流程", "步骤", "通信", "消息",
    "加载", "注入", "导出", "自适应", "最小化", "权限", "为什么", "是否",
)
CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")
# 允许 2 字符的常见技术缩写（UI / VM / DB / API…）参与重合度：
# 短查询里中文 2-gram 很少，只靠中文会达不到阈值，导致该锚定的问题不锚定。
ASCII_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")
MIN_OVERLAP = 3


def _query_grams(query: str) -> set[str]:
    grams: set[str] = set()
    for run in CJK_RUN.findall(query or ""):
        for index in range(len(run) - 1):
            grams.add(run[index:index + 2])
    for token in ASCII_TOKEN.findall(query or ""):
        grams.add(token.lower())
    return grams


def _doc_score(grams: set[str], text: str) -> int:
    lowered = (text or "").lower()
    return sum(1 for gram in grams if gram and gram in lowered)


def has_process_intent(query: str) -> bool:
    text = query or ""
    return any(marker in text for marker in PROCESS_MARKERS)


def anchor_document(knowledge, query: str, items: list[dict[str, Any]],
                   *, content_chars: int = 1500) -> list[dict[str, Any]]:
    """必要时把最相关的流程文档补进结果；返回新列表。"""
    if not items or not has_process_intent(query):
        return items

    grams = _query_grams(query)
    if not grams:
        return items

    best_entry = None
    best_score = 0
    for entry in knowledge.index():
        if str(entry.get("type") or "") != "document":
            continue
        score = _doc_score(grams, knowledge.markdown(entry))
        if score > best_score:
            best_entry, best_score = entry, score
    if best_entry is None or best_score < MIN_OVERLAP:
        return items

    entry_id = str(best_entry.get("id") or "")
    # 只有「最相关的那一篇」已经在了才跳过；不能因为「有别的文档」就放弃——
    # 真实失败：问窗口最小化/位置时命中了《工具插件说明》，但答案在《代码结构》里。
    if any(str(item.get("symbol") or "") == entry_id for item in items):
        return items
    item: dict[str, Any] = {
        "symbol": entry_id,
        "title": best_entry.get("name") or entry_id,
        "type": "document",
        "namespace": "",
        "content": truncate(knowledge.markdown(best_entry), content_chars),
        "score": None,
        "retrieval": {"semantic_distance": None, "keyword_score": None,
                      "anchored_by": "process_intent", "anchor_overlap": best_score},
        "evidence": {"role": "document_anchor", "parent_symbol": "", "relation": "process", "depth": 0},
    }
    item.update(citation(best_entry))
    # 预算不变：用文档顶掉最后一条（最弱的一条），而不是追加后再截断——
    # 追加后截断会把刚补进来的这条本身切掉（真实踩过的自伤写法）。
    return items[:-1] + [item] if len(items) >= 1 else [item]
