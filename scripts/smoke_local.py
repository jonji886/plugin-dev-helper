"""本地主路径 smoke：不依赖任何模型密钥，逐步验证「安装 → 查询 → 校验 → 门禁」。

为什么单独有这个脚本
--------------------
README 的 Quick Start 依赖联网装依赖、下载 embedding、启动两个服务。面试官或同事
在干净环境里最常卡住的不是功能，而是「哪一步该 PASS、哪一步本来就没做」。
本脚本把可确定判定的步骤做成可执行检查，并对无法静态判定的步骤明确输出 SKIPPED。

用法：
    python scripts/smoke_local.py            # 全部检查
    python scripts/smoke_local.py --json     # 机器可读输出
退出码：0 = 全部 PASS/SKIPPED；1 = 有 FAIL。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS: list[dict] = []


def record(step: str, status: str, detail: str = "") -> None:
    RESULTS.append({"step": step, "status": status, "detail": detail})


def check_knowledge() -> None:
    index = ROOT / "data" / "knowledge" / "_index.json"
    if not index.is_file():
        record("knowledge_index", "FAIL", f"缺少 {index}，先运行 scripts/run_pipeline.py")
        return
    entries = json.loads(index.read_text(encoding="utf-8"))
    versions = sorted({str(e.get("sdkVersion")) for e in entries if str(e.get("sdkVersion") or "").strip()})
    if not entries:
        record("knowledge_index", "FAIL", "索引为空")
        return
    record("knowledge_index", "PASS", f"{len(entries)} 条，SDK 版本 {versions}")


async def check_tools() -> None:
    from dataclasses import replace

    from mcp_server.config import get_mcp_settings
    from mcp_server.server import create_mcp_server

    settings = replace(get_mcp_settings(), telemetry_enabled=False)
    mcp = create_mcp_server(settings)
    tools = mcp._tool_manager._tools  # type: ignore[attr-defined]

    async def call(name: str, **kwargs):
        result = tools[name].fn(**kwargs)
        if asyncio.iscoroutine(result):
            result = await result
        return result

    api = await call("get_api", symbol="IDP.Miniapp.exit")
    if api.get("status") == "ok" and api.get("match_type") == "exact":
        record("get_api_exact", "PASS", f"{api.get('symbol')} @ {api.get('location')}")
    else:
        record("get_api_exact", "FAIL", f"未精确命中：{api.get('status')}")

    missing = await call("get_api", symbol="IDP.Miniapp.exportDesignJson")
    if missing.get("found") is False and missing.get("status") == "not_found":
        record("get_api_rejects_hallucination", "PASS",
               f"候选 {len(missing.get('candidate_symbols') or [])} 个，未冒充精确结果")
    else:
        record("get_api_rejects_hallucination", "FAIL", "对不存在的符号返回了结果")

    versioned = await call("get_api", symbol="IDP.Miniapp.exit", sdk_version="1.84.11")
    if versioned.get("status") == "version_unavailable":
        record("version_refusal", "PASS", f"已收录 {versioned.get('available_versions')}")
    else:
        record("version_refusal", "FAIL", f"未拒绝未收录版本：{versioned.get('status')}")

    search = await call("search_docs", query="UI 和 VM 怎么通信", top_k=5)
    ids = [item.get("symbol") or item.get("id") for item in (search.get("results") or [])]
    record("search_docs", "PASS" if ids else "FAIL", f"模式 {search.get('mode')}，返回 {len(ids)} 条")

    constraints = await call("get_plugin_constraints", platform="kujiale")
    rules = (constraints.get("data") or {}).get("constraints") or []
    critical = [r for r in rules if str(r.get("severity")).lower() == "critical"]
    record("get_plugin_constraints", "PASS" if rules else "FAIL",
           f"{len(rules)} 条规则（critical {len(critical)}）")


def check_validator() -> None:
    from mcp_server.config import get_mcp_settings
    from mcp_server.runtime import build_container

    container = build_container(get_mcp_settings())
    root = Path(tempfile.mkdtemp(prefix="smoke-plugin-"))
    (root / "manifest.json").write_text(
        json.dumps({"name": "smoke", "version": "0.1.0", "frame": "page.html", "main": "vm.js"}),
        encoding="utf-8",
    )
    (root / "page.html").write_text(
        "<!DOCTYPE html><html><body><script src=\"page.js\"></script></body></html>", encoding="utf-8"
    )
    (root / "page.js").write_text(
        "window.parent.postMessage({ type: 'ping' }, '*');\n"
        "window.addEventListener('message', () => {});\n",
        encoding="utf-8",
    )
    (root / "vm.js").write_text(
        "const frame = IDP.Miniapp.view.defaultFrame;\n"
        "frame.mount(IDP.Miniapp.view.mountPoints.main);\n"
        "frame.onMessageReceive(() => { frame.postMessage({ action: 'pong' }, '*'); });\n",
        encoding="utf-8",
    )
    # KJL-DEV-001/002 是 CRITICAL：最小工程必须声明本地 HTTP Server 与 npm start。
    # 缺了它们会真实阻断交付，所以 smoke 工程必须包含，否则会误报「产品坏了」。
    (root / "package.json").write_text(
        json.dumps({"name": "smoke", "version": "0.1.0", "private": True,
                    "scripts": {"start": "node dev-server.js"}}),
        encoding="utf-8",
    )
    (root / "dev-server.js").write_text(
        "\"use strict\";\n"
        "const http = require('node:http');\n"
        "http.createServer((req, res) => {\n"
        "  res.setHeader('Access-Control-Allow-Origin', '*');\n"
        "  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');\n"
        "  if (req.method === 'OPTIONS') { res.writeHead(204); return res.end(); }\n"
        "  res.writeHead(200); res.end('ok');\n"
        "}).listen(8080);\n",
        encoding="utf-8",
    )
    result = container.project_validator.validate_project(root)
    critical = [i for i in result.issues if i.severity == "CRITICAL"]
    record("project_validator", "PASS" if not critical else "FAIL",
           f"{len(result.issues)} 条 finding，CRITICAL {len(critical)}")


def check_non_static_steps() -> None:
    record("typescript_typecheck", "SKIPPED", "需要工程内 npm install 与 tsc；本脚本不代替 Agent 执行")
    record("npm_build", "SKIPPED", "按条件执行；未配置构建命令时不应记为通过")
    record("http_cors_options", "SKIPPED", "需实际启动本地 HTTP Server 并用浏览器/HTTP 客户端验证")
    record("kujiale_host", "SKIPPED", "需真人登录宿主与测试方案，无法静态判定")


async def main_async(args) -> int:
    check_knowledge()
    if not any(r["step"] == "knowledge_index" and r["status"] == "FAIL" for r in RESULTS):
        await check_tools()
        check_validator()
    check_non_static_steps()

    if args.json:
        print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    else:
        for item in RESULTS:
            print(f"[{item['status']:7}] {item['step']}: {item['detail']}")
    failed = [r for r in RESULTS if r["status"] == "FAIL"]
    print(f"\n结果：PASS {sum(r['status'] == 'PASS' for r in RESULTS)} / "
          f"SKIPPED {sum(r['status'] == 'SKIPPED' for r in RESULTS)} / FAIL {len(failed)}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
