from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.main import app, require_admin_api_enabled


ADMIN_ROUTES = {
    ("/api/metrics", "GET"),
    ("/api/metrics/failures", "GET"),
    ("/api/chat/history", "GET"),
    ("/api/chat/history", "DELETE"),
    ("/api/badcases", "GET"),
    ("/api/badcases/{badcase_id}/promote", "POST"),
    ("/api/badcases/{badcase_id}", "PATCH"),
}


def test_admin_api_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADMIN_API_ENABLED", raising=False)
    with pytest.raises(HTTPException) as error:
        require_admin_api_enabled()
    assert error.value.status_code == 404


def test_admin_api_can_be_enabled_for_local_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_API_ENABLED", "true")
    require_admin_api_enabled()


def test_sensitive_management_routes_use_admin_guard() -> None:
    found = set()
    for route in app.routes:
        methods = getattr(route, "methods", set()) or set()
        if (getattr(route, "path", ""), "GET") in ADMIN_ROUTES and "GET" in methods:
            if any(dependency.call is require_admin_api_enabled for dependency in route.dependant.dependencies):
                found.add((route.path, "GET"))
        for method in ("DELETE", "POST", "PATCH"):
            if (getattr(route, "path", ""), method) in ADMIN_ROUTES and method in methods:
                if any(dependency.call is require_admin_api_enabled for dependency in route.dependant.dependencies):
                    found.add((route.path, method))
    assert found == ADMIN_ROUTES
