"""Regression coverage for manifest-based UI/VM scope classification."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.mcp_fixtures import build_fixture_container


@pytest.fixture
def validator(tmp_path):
    return build_fixture_container(tmp_path).project_validator


def plugin(root: Path, files: dict[str, str], main: str = "vm.js") -> Path:
    files = {
        "manifest.json": json.dumps({"name": "demo", "version": "1", "frame": "page.html", "main": main}),
        "package.json": json.dumps({"scripts": {"start": "node dev-server.js"}}),
        "page.html": '<script src="./ui.js"></script>',
        "vm.js": "",
        "ui.js": "",
        "dev-server.js": "",
        **files,
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def pairs(result):
    return {(issue.code, issue.file) for issue in result.issues}


def test_ui_vm_and_server_and_frame_alias(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "ui.js": "document.getElementById('x'); window.parent.postMessage({}, '*');",
        "vm.js": "const frame = IDP.Miniapp.view.defaultFrame; frame.postMessage({}, '*');",
        "dev-server.js": "setTimeout(() => console.log('server'), 1);",
    })
    result = validator.validate_project(root)
    assert not any(issue.code.startswith(("KJL-VM-", "KJL-COMM-")) for issue in result.issues)
    assert not any(issue.code == "SCOPE_UNCERTAIN" for issue in result.issues)


def test_transitive_imports_detect_actual_violations(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "ui.js": "import './ui-child.js';",
        "ui-child.js": "const x = IDP.Miniapp.exit();",
        "vm.js": "import './vm-child.js';",
        "vm-child.js": "const x = document.querySelector('p'); fetch('/data');",
    })
    found = pairs(validator.validate_project(root))
    assert ("KJL-UI-001", "ui-child.js") in found
    assert ("KJL-VM-001", "vm-child.js") in found
    assert ("KJL-VM-002", "vm-child.js") in found


def test_communication_checks_every_file_and_receiver(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "vm.js": "import './bad.js'; const frame = IDP.Miniapp.view.defaultFrame; frame.postMessage({}); other.postMessage({});",
        "bad.js": "other.postMessage({});",
        "ui.js": "window.parent.postMessage({}); other.postMessage({});",
    })
    found = pairs(validator.validate_project(root))
    assert ("KJL-COMM-002", "vm.js") in found
    assert ("KJL-COMM-002", "bad.js") in found
    assert ("KJL-COMM-001", "ui.js") in found


def test_shadowed_frame_alias_is_not_accepted(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "vm.js": "const frame = IDP.Miniapp.view.defaultFrame; function send(frame) { frame.postMessage({}); }",
    })
    assert ("KJL-COMM-002", "vm.js") in pairs(validator.validate_project(root))


def test_unknown_and_unresolved_and_shared_scopes_reported(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "page.html": '<script src="./shared.js"></script><script src="./missing.js"></script>',
        "vm.js": "require('./shared.js'); import(variable);",
        "shared.js": "document.querySelector('x'); IDP.Miniapp.exit();",
        "mystery.js": "document.querySelector('x');",
    })
    result = validator.validate_project(root)
    found = pairs(result)
    assert ("KJL-UI-001", "shared.js") in found
    assert ("KJL-VM-001", "shared.js") in found
    assert ("SCOPE_UNCERTAIN", "mystery.js") in found
    assert ("SCOPE_UNCERTAIN", "shared.js") in found
    assert ("SCOPE_UNCERTAIN", "page.html") in found
    assert ("SCOPE_UNCERTAIN", "vm.js") in found
    assert ("KJL-VM-001", "mystery.js") not in found


def test_referenced_build_files_and_webpack_entries(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "page.html": '<script src="./build/view.js"></script>',
        "webpack.config.js": "module.exports = { entry: { main: ['./src/main.ts'], view: ['./src/view.tsx'] }, output: { path: path.resolve(__dirname, 'build'), filename: '[name].js' } };",
        "src/main.ts": "fetch('/data');",
        "src/view.tsx": "IDP.Miniapp.exit();",
        "build/main.js": "import './part.js';",
        "build/part.js": "document.querySelector('x'); IDP.Miniapp.exitMiniapp();",
        "build/view.js": "document.querySelector('x');",
    }, main="build/main.js")
    found = pairs(validator.validate_project(root))
    assert ("KJL-VM-002", "src/main.ts") in found
    assert ("KJL-UI-001", "src/view.tsx") in found
    assert ("KJL-VM-001", "build/part.js") in found
    assert ("API_UNKNOWN_API", "build/part.js") in found
    assert ("KJL-VM-001", "build/view.js") not in found


def test_ambiguous_extensionless_import_is_reported(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "vm.js": "import './ambiguous';",
        "ambiguous.js": "document.querySelector('x');",
        "ambiguous.ts": "fetch('/data');",
    })
    found = pairs(validator.validate_project(root))
    assert ("SCOPE_UNCERTAIN", "vm.js") in found
    assert ("SCOPE_UNCERTAIN", "ambiguous.js") in found
    assert ("SCOPE_UNCERTAIN", "ambiguous.ts") in found


def test_unreadable_source_is_not_silently_passed(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {})
    (root / "ui.js").write_bytes(b"\xff")
    result = validator.validate_project(root)
    assert result.valid is False
    assert ("SCOPE_UNREADABLE", "ui.js") in pairs(result)


def test_unknown_bundle_mapping_is_not_guessed(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {
        "webpack.config.js": "module.exports = { entry: { main: './src/main.ts' } };",
        "build/main.js": "",
        "src/main.ts": "document.querySelector('x');",
    }, main="build/main.js")
    result = validator.validate_project(root)
    found = pairs(result)
    assert ("SCOPE_UNCERTAIN", "src/main.ts") in found
    assert ("KJL-VM-001", "src/main.ts") not in found
    assert result.valid is False
    assert result.as_dict()["validation_complete"] is False
    assert result.as_dict()["incomplete_count"] >= 1


def test_escape_and_symlink_references_are_not_read(validator, tmp_path):
    root = plugin(tmp_path / "plugin", {"page.html": '<script src="../outside.js"></script>'})
    (tmp_path / "outside.js").write_text("IDP.Miniapp.exit();", encoding="utf-8")
    (root / "linked.js").symlink_to(tmp_path / "outside.js")
    (root / "vm.js").write_text("import './linked.js';", encoding="utf-8")
    result = validator.validate_project(root)
    found = pairs(result)
    assert ("SCOPE_UNCERTAIN", "page.html") in found
    assert ("SCOPE_UNCERTAIN", "vm.js") in found
    assert not any(issue.file.endswith("outside.js") for issue in result.issues)
