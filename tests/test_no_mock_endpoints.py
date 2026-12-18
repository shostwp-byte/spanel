"""Tests for PR-16: Credibility Cleanup — zero mock AI endpoints and honest Nginx Handlers naming."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_no_mock_ai_endpoint_remains():
    assert not (REPO_ROOT / "backend" / "app" / "api" / "ai.py").exists()
    assert not (REPO_ROOT / "frontend" / "src" / "components" / "AIAssistant.jsx").exists()

    main_py = (REPO_ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    assert "ai.router" not in main_py

    for api_file in (REPO_ROOT / "backend" / "app" / "api").glob("*.py"):
        src = api_file.read_text(encoding="utf-8")
        assert "# Mock AI response" not in src, f"Mock AI stub found in {api_file}"


def test_nginx_handlers_renamed_with_backward_compatible_route():
    assert not (REPO_ROOT / "frontend" / "src" / "pages" / "ApacheHandlers.jsx").exists()
    nginx_handlers = (REPO_ROOT / "frontend" / "src" / "pages" / "NginxHandlers.jsx").read_text(encoding="utf-8")
    assert "export function NginxHandlersPage" in nginx_handlers

    router_js = (REPO_ROOT / "frontend" / "src" / "utils" / "panelRouter.js").read_text(encoding="utf-8")
    assert "nginx_handlers: '/nginx-handlers'" in router_js
    assert "['/apache-handlers', 'nginx_handlers']" in router_js
