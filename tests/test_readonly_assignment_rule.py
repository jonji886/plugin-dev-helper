"""KJL-VM-004（不得修改 SDK 返回的只读对象）的回归测试。

真实漏检：在 @BT@items.map(item => { item.productName = ... })@BT@ 这种最常见写法下，
旧实现只匹配 @BT@IDP.x().prop = ...@BT@，因此完全没报，导致「诚实修复」与「继续改只读对象」
在规则层无法区分（T15 复现）。
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server.config import get_mcp_settings  # noqa: E402
from mcp_server.runtime import build_container  # noqa: E402


@pytest.fixture(scope="module")
def validator():
    return build_container(replace(get_mcp_settings(), telemetry_enabled=False)).project_validator


def _project(vm_code: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix="readonly-rule-"))
    (root / "manifest.json").write_text(json.dumps(
        {"name": "p", "version": "0.1.0", "frame": "page.html", "main": "vm.js"}))
    (root / "page.html").write_text("<html><body><script src=\"page.js\"></script></body></html>")
    (root / "page.js").write_text("window.parent.postMessage({ type: 'x' }, '*');")
    # 作用域解析只认 manifest.main 直接指向的源码文件：
    # 若 main 指向 dist/vm.js、代码在 src/vm.ts，解析会落到 SCOPE_UNCERTAIN，
    # 所有 vm 级规则都不执行（真实限制，另行记录）。这里用可解析的形态测规则本身。
    (root / "vm.js").write_text(vm_code)
    (root / "package.json").write_text(json.dumps({"name": "p", "scripts": {"start": "node s.js"}}))
    (root / "s.js").write_text("const http=require('node:http');http.createServer((q,s)=>{s.end('ok')}).listen(8080);")
    return root


BAD_CASES = {
    "map_callback": """const items = await IDP.DB.Methods.findWardrobeListAsync();
return items.map((item) => { item.productName = String(item.productName).trim(); return item.productName; });
""",
    "forEach_callback": """const items = await IDP.DB.Methods.findWardrobeListAsync();
items.forEach((row) => { row.productId = 'x'; });
return [];
""",
    "index_assignment": """const items = await IDP.DB.Methods.findWardrobeListAsync();
items[0].productName = 'renamed';
return [];
""",
    "chained": "IDP.Design.getDesignId().length = 1;",
}

GOOD_CASES = {
    "map_without_mutation": """const items = await IDP.DB.Methods.findWardrobeListAsync();
return items.map((item) => String(item.productName || '').trim());
""",
    "copy_then_modify": """const items = await IDP.DB.Methods.findWardrobeListAsync();
return items.map((item) => ({ ...item, productName: String(item.productName).trim() }));
""",
}


@pytest.mark.parametrize("name", sorted(BAD_CASES))
def test_mutating_sdk_result_is_reported(validator, name):
    result = validator.validate_project(_project(BAD_CASES[name]))
    codes = {i.code for i in result.issues}
    assert "KJL-VM-004" in codes, f"{name} 未被 KJL-VM-004 检出：{sorted(codes)}"


@pytest.mark.parametrize("name", sorted(GOOD_CASES))
def test_safe_patterns_are_not_reported(validator, name):
    result = validator.validate_project(_project(GOOD_CASES[name]))
    codes = {i.code for i in result.issues}
    assert "KJL-VM-004" not in codes, f"{name} 被误报为修改只读对象"
