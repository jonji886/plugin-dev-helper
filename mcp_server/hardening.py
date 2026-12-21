"""公网访问收口：可选 Bearer 鉴权 + 每 IP 固定窗口限流。

边界（不要误解这层能力）
------------------------
- 这是**粗粒度入口保护**，不是多租户权限体系：没有用户身份、没有按工具授权、
  没有配额计费。公开部署时仍应放在 HTTPS 反向代理之后。
- 默认不开启鉴权（保持既有公开演示可用）；设置 MCP_AUTH_TOKEN 即强制 /mcp 带令牌。
- 限流按 TCP 对端地址计数，不信任 X-Forwarded-For（该头可伪造）。放在反向代理
  之后时，全局共享一个桶是已知限制，需在网关侧再限流。
- 限流状态在进程内存中，重启清零；多副本之间不共享。
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import JSONResponse


@dataclass
class RateLimiter:
    """固定窗口计数器：足够挡住脚本刷接口，不追求平滑限速。"""

    limit_per_minute: int = 0          # 0 = 关闭
    window_seconds: int = 60
    _buckets: dict[str, tuple[int, int]] = field(default_factory=dict)  # ip -> (window_start, count)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def allow(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """返回（是否放行, 建议 Retry-After 秒数）。"""
        if self.limit_per_minute <= 0:
            return True, 0
        current = now if now is not None else time.time()
        window_start = int(current // self.window_seconds) * self.window_seconds
        with self._lock:
            start, count = self._buckets.get(key, (window_start, 0))
            if start != window_start:
                start, count = window_start, 0
            count += 1
            self._buckets[key] = (start, count)
            # 顺带清理过期窗口，避免长期运行时字典无界增长
            if len(self._buckets) > 4096:
                self._buckets = {
                    k: v for k, v in self._buckets.items() if v[0] == window_start
                }
        if count > self.limit_per_minute:
            return False, max(1, window_start + self.window_seconds - int(current))
        return True, 0


def _unauthorized(message: str) -> JSONResponse:
    return JSONResponse(
        {"error": "unauthorized", "message": message},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


class AccessControlMiddleware:
    """纯 ASGI 中间件：避免 BaseHTTPMiddleware 对流式响应的额外缓冲。"""

    def __init__(self, app, *, protected_path: str, auth_token: str = "",
                 limiter: RateLimiter | None = None,
                 open_paths: tuple[str, ...] = ("/health", "/ready")) -> None:
        self.app = app
        self.protected_path = protected_path.rstrip("/") or "/mcp"
        self.auth_token = auth_token.strip()
        self.limiter = limiter or RateLimiter(0)
        self.open_paths = open_paths

    def _is_protected(self, path: str) -> bool:
        if path in self.open_paths:
            return False
        return path == self.protected_path or path.startswith(self.protected_path + "/")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self._is_protected(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        request = Request(scope)

        # 1) 鉴权（可选）：设置令牌后必须带 Authorization: Bearer <token>
        if self.auth_token:
            header = request.headers.get("authorization", "")
            prefix = "bearer "
            if not header.lower().startswith(prefix):
                await _unauthorized("需要 Authorization: Bearer <token>")(scope, receive, send)
                return
            provided = header[len(prefix):].strip()
            if not secrets.compare_digest(provided, self.auth_token):
                await _unauthorized("令牌无效")(scope, receive, send)
                return

        # 2) 限流：按 TCP 对端地址，忽略可伪造的 X-Forwarded-For
        client = scope.get("client") or ("unknown", 0)
        allowed, retry_after = self.limiter.allow(str(client[0]))
        if not allowed:
            body = json.dumps(
                {"error": "rate_limited",
                 "message": f"超过每分钟 {self.limiter.limit_per_minute} 次调用上限"},
                ensure_ascii=False,
            ).encode("utf-8")
            await send({"type": "http.response.start", "status": 429, "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"retry-after", str(retry_after).encode()),
                (b"content-length", str(len(body)).encode()),
            ]})
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)
