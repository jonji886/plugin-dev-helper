"""符号固定：查询里明确写了符号时，把它放到结果最前面。

问题
----
`search_docs("IBomPlankGroove 依赖哪些类型")` 这类查询里，符号本身就是最强的检索意图；
但 hybrid 排序是「语义分 + 词法分」的加权，完整符号并不保证排第一，
于是出现「问 X 却返回近邻 Y」，后续的证据扩展也失去了挂载点。

规则（宁可不动，也不乱动）
------------------------
1. 只认**索引内真实存在**的符号：全限定名走精确命中，裸符号名只接受「唯一后缀命中」；
   歧义或查不到就不固定，绝不用最相似的结果冒充。
2. 最多固定 2 个（`MCP_MAX_PINNED_SYMBOLS`，0 关闭），按它们在查询中出现的顺序。
3. 不新增结果数量：固定项进入原 top_k 预算，必要时挤掉最后一条。
4. 只改顺序与来源标注，不改内容；被固定项带 `pinned: true` 与 `retrieval.pinned_by`，
   便于调用方判断这是「查询里点名的符号」而不是语义命中。
"""

from __future__ import annotations

import re
from typing import Any

from mcp_server.services.common import citation, truncate

QUALIFIED_SYMBOL = re.compile(r"IDP(?:\s*\.\s*[A-Za-z_$][A-Za-z0-9_$]*)+")
BARE_SYMBOL = re.compile(r"\b[A-Za-z_$][A-Za-z0-9_$]{5,}\b")
ACCEPTED_MATCH = {"exact", "alias", "case_insensitive", "suffix"}


def find_symbol_candidates(query: str, knowledge, limit: int = 2) -> list[str]:
    """从查询中挑出「明确点名且索引内唯一」的符号，按出现顺序返回。"""
    if limit <= 0:
        return []
    picked: list[str] = []
    seen: set[str] = set()

    def consider(token: str) -> None:
        if len(picked) >= limit:
            return
        cleaned = re.sub(r"\s*\.\s*", ".", token).strip()
        if not cleaned or cleaned in seen:
            return
        resolution = knowledge.resolve(cleaned)
        if not resolution.found or resolution.match_type not in ACCEPTED_MATCH:
            return
        entry = resolution.entry or {}
        entry_id = str(entry.get("id") or "")
        if not entry_id or entry_id in seen:
            return
        seen.add(cleaned)
        seen.add(entry_id)
        picked.append(entry_id)

    for match in QUALIFIED_SYMBOL.finditer(query or ""):
        consider(match.group(0))
    if len(picked) < limit:
        for match in BARE_SYMBOL.finditer(query or ""):
            consider(match.group(0))
    return picked


def pin_symbols(knowledge, query: str, items: list[dict[str, Any]],
                *, limit: int = 2, content_chars: int = 1500) -> list[dict[str, Any]]:
    """把查询里点名的符号移到最前面；返回新列表，长度不超过原 top_k。"""
    targets = find_symbol_candidates(query, knowledge, limit=limit)
    if not targets:
        return items

    by_symbol = {
        str(item.get("symbol") or ""): item
        for item in items
        if item.get("symbol")
    }
    ordered: list[dict[str, Any]] = []
    for symbol in targets:
        existing = by_symbol.get(symbol)
        if existing is not None:
            item = dict(existing)
            item["pinned"] = True
            item["retrieval"] = {**(item.get("retrieval") or {}), "pinned_by": "query_symbol"}
            ordered.append(item)
            continue
        entry = knowledge.get_entry(symbol)
        if entry is None:
            continue
        item = {
            "symbol": symbol,
            "title": entry.get("name") or symbol,
            "type": entry.get("type", ""),
            "namespace": entry.get("namespace", ""),
            "content": truncate(knowledge.markdown(entry), content_chars),
            "score": None,
            "retrieval": {"semantic_distance": None, "keyword_score": None,
                          "pinned_by": "query_symbol"},
            "pinned": True,
        }
        item.update(citation(entry))
        ordered.append(item)

    pinned_ids = {item["symbol"] for item in ordered}
    rest = [item for item in items if str(item.get("symbol") or "") not in pinned_ids]
    combined = ordered + rest
    return combined[: len(items)] if items else combined
