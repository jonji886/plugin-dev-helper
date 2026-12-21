"""search_docs：自然语言插件开发问题检索（复用 Hybrid Retrieval）。"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from mcp_server.services.common import truncate
from mcp_server.services.retrieval import RetrievalUnavailable


def register(mcp, container) -> None:
    settings = container.settings

    @mcp.tool(
        name="search_docs",
        description=(
            "用自然语言检索插件 SDK/API/开发文档。适合「工具插件 UI 和 VM 怎么通信」"
            "「如何获取方案 JSON」这类问题。返回带 source/source_lines/sdk_version 的"
            "结构化片段，不生成总结。需要精确查某个 API 定义时请改用 get_api。"
        ),
    )
    async def search_docs(
        query: Annotated[str, Field(description="自然语言问题或关键词", min_length=1, max_length=500)],
        top_k: Annotated[int, Field(description="返回结果数量", ge=1, le=20)] = 5,
        sdk_version: Annotated[str, Field(description="限定 SDK 版本，例如 1.83.0；留空表示不限")] = "",
    ) -> dict[str, Any]:
        def build() -> dict:
            if sdk_version:
                available = container.knowledge.sdk_versions()
                if sdk_version not in available:
                    return {"status": "version_unavailable", "query": query,
                            "sdk_version": sdk_version, "available_versions": available,
                            "result_count": 0, "results": [],
                            "message": "目标 SDK 版本未收录，无法限定检索结果。"}
            limit = max(1, min(int(top_k), settings.max_search_top_k))
            used_top_k = min(limit, settings.max_search_top_k)
            mode = "hybrid"
            results: list[dict] = []
            fallback_reason = ""
            if container.retrieval.is_available():
                try:
                    raw = container.retrieval.search(query, top_k=used_top_k)
                except RetrievalUnavailable as error:
                    fallback_reason = error.reason
                else:
                    results = container.retrieval.enrich(raw, container.knowledge, settings.max_search_content_chars)
            else:
                fallback_reason = container.retrieval.unavailable_reason

            if fallback_reason:
                # 向量库不可用时的降级：只做知识索引词法匹配，并明确标记 mode
                mode = "keyword_fallback"
                for item in container.knowledge.candidates(query, limit=used_top_k):
                    entry = container.knowledge.get_entry(item["symbol"])
                    if entry is None:
                        continue
                    from mcp_server.services.common import citation

                    payload = dict(item)
                    payload.update(citation(entry))
                    payload["title"] = entry.get("name", item["symbol"])
                    payload["content"] = truncate(container.knowledge.markdown(entry), settings.max_search_content_chars)
                    payload["retrieval"] = {"semantic_distance": None, "keyword_score": item.get("score")}
                    results.append(payload)

            if sdk_version:
                results = [
                    {**item, "version_verified": bool(item.get("sdk_version") == sdk_version)}
                    for item in results
                    if not item.get("sdk_version") or item.get("sdk_version") == sdk_version
                ]

            # 符号固定：查询里点名的符号先排到最前，再做证据扩展。
            # 顺序很重要：先固定，扩展才有正确的挂载点（问 X 的依赖，得先有 X）。
            from mcp_server.services.symbol_pin import pin_symbols

            results = pin_symbols(
                container.knowledge,
                query,
                results,
                limit=settings.max_pinned_symbols,
                content_chars=settings.max_search_content_chars,
            )

            # 文档锚定：流程/概念类问题确保带回最相关的一篇文档（仅在结果里没有文档时）。
            from mcp_server.services.doc_anchor import anchor_document

            if settings.doc_anchor_enabled:
                results = anchor_document(
                    container.knowledge,
                    query,
                    results,
                    content_chars=settings.max_search_content_chars,
                )

            # 证据扩展：命中类型时把它引用的关键证据一并带回。
            # 主结果与排序不变，扩展项放在 related_evidence 并标注来源与角色，
            # 便于调用方区分「检索命中」与「依赖补充」，也避免挤掉正常首条结果。
            from mcp_server.services.evidence import expand_evidence

            related = expand_evidence(
                container.knowledge,
                results,
                limit=settings.max_related_evidence,
                sdk_version=sdk_version,
            )

            status = "ok" if results else "not_found"
            return {
                "query": query,
                "sdk_version": sdk_version,
                "mode": mode,
                **({"fallback_reason": fallback_reason} if fallback_reason else {}),
                "related_evidence": related,
                "related_count": len(related),
                "status": status,
                "result_count": len(results),
                "results": results,
                "message": "" if results else "没有检索到可信证据，请换用更具体的关键词或改用 get_api 精确查询。",
            }

        def safe_build() -> dict:
            try:
                return build()
            except Exception:
                # 数据及装配错误仍是错误，但不暴露路径、凭据或底层异常内容。
                return {"status": "error", "error_type": "processing_error",
                        "message": "search_docs 执行失败。", "results": []}

        return container.telemetry.guarded("search_docs", safe_build, query=query, sdk_version=sdk_version)
