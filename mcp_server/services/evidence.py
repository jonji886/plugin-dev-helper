"""检索证据扩展：命中类型时，把它引用的关键证据一并带回。

为什么需要
----------
评测里多证据切片（问「某类型依赖哪些符号」）严格召回是 0%：类型本体能召回，
但它引用的 3 个类型/符号挤不进 top-5。Agent 因此拿不到完整证据，只能猜。

设计约束（避免把检索变成「什么都塞」）
------------------------------------
1. **只扩展直接依赖**（depth=1），不递归展开，不做图遍历；
2. **只扩展真实存在的 ID**：一律以知识索引 `references` 为准，索引里没有就不出现，
   绝不根据模型或图去「推断」一个新符号；
3. **不改动主结果排序**：主结果仍是 top_k 条，扩展项放在独立字段并标注来源，
   避免为了多证据把正常查询的首条结果挤掉；
4. **版本一致**：限定版本时，扩展项必须同版本；
5. **有上限**：默认最多 3 条，可配置为 0 关闭。
"""

from __future__ import annotations

from typing import Any

from mcp_server.services.common import citation, truncate

# 有依赖语义的单元才扩展：类型给出字段依赖，函数给出参数/返回类型（怎么调用）。
# 文档（document）不展开：它不是可核对的符号。
EXPANDABLE_TYPES = {"interface", "type_alias", "class", "enum", "function"}


def expand_evidence(
    knowledge,
    results: list[dict[str, Any]],
    *,
    limit: int = 3,
    content_chars: int = 600,
    sdk_version: str = "",
) -> list[dict[str, Any]]:
    """按主结果的类型引用补充依赖证据；返回带 parent/role 标注的新条目。"""
    if limit <= 0 or not results:
        return []

    present = {
        str(item.get("symbol") or item.get("id") or "")
        for item in results
        if item.get("symbol") or item.get("id")
    }
    expanded: list[dict[str, Any]] = []

    for result in results:
        if len(expanded) >= limit:
            break
        symbol = str(result.get("symbol") or "")
        if not symbol:
            continue
        entry = knowledge.get_entry(symbol)
        if entry is None:
            continue
        if str(entry.get("type") or "") not in EXPANDABLE_TYPES:
            continue
        for reference in entry.get("references") or []:
            if len(expanded) >= limit:
                break
            reference_id = str(reference or "").strip()
            if not reference_id or reference_id in present:
                continue
            related = knowledge.get_entry(reference_id)
            if related is None:
                # 索引里没有的引用不猜、不补：宁可少给，也不给错。
                continue
            related_version = str(related.get("sdkVersion") or "")
            if sdk_version and related_version != sdk_version:
                continue
            present.add(reference_id)
            item: dict[str, Any] = {
                "symbol": reference_id,
                "title": related.get("name") or reference_id,
                "type": related.get("type", ""),
                "namespace": related.get("namespace", ""),
                "content": truncate(knowledge.markdown(related), content_chars),
                "score": None,
                "retrieval": {"semantic_distance": None, "keyword_score": None},
                "evidence": {
                    "role": "dependency",
                    "parent_symbol": symbol,
                    "relation": "references",
                    "depth": 1,
                },
            }
            item.update(citation(related))
            expanded.append(item)

    return expanded
