"""Plugin Developer MCP 运行配置。

路径相关配置复用 `app.config.get_settings()`，保证 MCP 与既有 Chat/RAG
服务读取同一份知识库（data/knowledge、data/graph、data/chroma）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _non_negative_int(name: str, default: int) -> int:
    """允许 0 的整数配置（0 常用来显式关闭某项能力）。"""
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def _positive_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _csv_list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = ("127.0.0.1:*", "localhost:*", "[::1]:*")


@dataclass(frozen=True)
class MCPSettings:
    host: str
    port: int
    streamable_http_path: str
    stateless_http: bool
    knowledge_path: Path
    graph_path: Path
    chroma_path: Path
    database_path: Path
    rag_docs_path: Path
    search_top_k: int
    max_search_top_k: int
    max_search_content_chars: int
    max_graph_depth: int
    max_graph_nodes: int
    max_examples: int
    max_example_chars: int
    max_code_chars: int
    max_candidates: int
    # 检索证据扩展：命中类型时带回其引用的关键证据（0 = 关闭）
    max_related_evidence: int
    # 符号固定：查询里点名且索引内唯一的符号优先排序（0 = 关闭）
    max_pinned_symbols: int
    # 文档锚定：流程/概念类问题补一篇最相关文档（0 = 关闭）
    doc_anchor_enabled: int
    telemetry_enabled: bool
    tool_timeout_seconds: float
    default_sdk_version: str
    allowed_hosts: tuple[str, ...]
    allowed_origins: tuple[str, ...]
    # 公网入口保护：auth_token 为空表示不启用鉴权（保持既有公开演示可用）；
    # rate_limit_per_minute 为 0 表示关闭限流。两者都不是多租户权限体系。
    auth_token: str = ""
    rate_limit_per_minute: int = 0
    # 本地实例可校验本机工程；公网实例应显式禁用路径读取工具。
    project_validation_enabled: bool = True
    # 放在新增字段尾部并提供默认值，兼容旧的直接构造调用方。
    rules_path: Path = field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "rules" / "kujiale"
    )


def get_mcp_settings() -> MCPSettings:
    """从环境变量读取 MCP 配置；知识库路径与既有应用保持一致。"""
    from app.config import get_settings

    settings = get_settings()
    project_root = Path(__file__).resolve().parent.parent
    host = os.getenv("MCP_HOST", "127.0.0.1")
    local_host = host.strip().lower() in {"127.0.0.1", "localhost", "::1"}
    return MCPSettings(
        host=host,
        port=_positive_int("MCP_PORT", 8001),
        streamable_http_path=os.getenv("MCP_STREAMABLE_HTTP_PATH", "/mcp"),
        stateless_http=_env_flag("MCP_STATELESS_HTTP", True),
        knowledge_path=settings.knowledge_path,
        graph_path=settings.graph_path,
        chroma_path=settings.chroma_path,
        database_path=settings.database_path,
        rag_docs_path=Path(os.getenv("RAG_DOCS_PATH", str(project_root / "docs" / "rag"))),
        search_top_k=_positive_int("MCP_SEARCH_TOP_K", 5),
        max_search_top_k=_positive_int("MCP_MAX_SEARCH_TOP_K", 20),
        max_search_content_chars=_positive_int("MCP_SEARCH_CONTENT_CHARS", 1500),
        max_graph_depth=_positive_int("MCP_MAX_GRAPH_DEPTH", 3),
        max_graph_nodes=_positive_int("MCP_MAX_GRAPH_NODES", 50),
        max_examples=_positive_int("MCP_MAX_EXAMPLES", 5),
        max_example_chars=_positive_int("MCP_MAX_EXAMPLE_CHARS", 4000),
        max_code_chars=_positive_int("MCP_MAX_CODE_CHARS", 20000),
        max_candidates=_positive_int("MCP_MAX_CANDIDATES", 5),
        # 0 是合法取值（关闭），因此不能用 _positive_int 的「<=0 取默认」语义。
        max_related_evidence=_non_negative_int("MCP_MAX_RELATED_EVIDENCE", 3),
        max_pinned_symbols=_non_negative_int("MCP_MAX_PINNED_SYMBOLS", 2),
        doc_anchor_enabled=_non_negative_int("MCP_DOC_ANCHOR_ENABLED", 1),
        rules_path=Path(os.getenv("MCP_RULES_PATH", str(project_root / "rules" / "kujiale"))),
        telemetry_enabled=_env_flag("MCP_TELEMETRY_ENABLED", True),
        tool_timeout_seconds=_positive_float("MCP_TOOL_TIMEOUT_SECONDS", 30.0),
        default_sdk_version=os.getenv("MCP_DEFAULT_SDK_VERSION", ""),
        project_validation_enabled=_env_flag("MCP_PROJECT_VALIDATION_ENABLED", local_host),
        allowed_hosts=_csv_list("MCP_ALLOWED_HOSTS", DEFAULT_ALLOWED_HOSTS),
        allowed_origins=_csv_list("MCP_ALLOWED_ORIGINS", ()),
        # 公网默认给一个宽松上限，避免脚本刷接口；本地默认不限流。
        auth_token=os.getenv("MCP_AUTH_TOKEN", "").strip(),
        rate_limit_per_minute=_positive_int(
            "MCP_RATE_LIMIT_PER_MINUTE", 0 if local_host else 120
        ),
    )
