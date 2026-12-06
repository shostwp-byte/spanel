from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"
DASH_DIR = SRC / "components" / "dashboard"
APP_JSX = SRC / "App.jsx"
PACKAGE_JSON = ROOT / "frontend" / "package.json"


def test_phase3_dashboard_components_exist_and_wired_in_app():
    expected = [
        "DashboardView.jsx",
        "KpiStatsGrid.jsx",
        "TelemetryChart.jsx",
        "SideHealthPanel.jsx",
        "PinnedShortcutsStrip.jsx",
        "FeatureGroupsGrid.jsx",
    ]
    for fname in expected:
        assert (DASH_DIR / fname).is_file(), f"Missing Phase 3 component: {fname}"

    app_src = APP_JSX.read_text(encoding="utf-8")
    assert "import { DashboardView } from './components/dashboard/DashboardView.jsx';" in app_src
    assert "<DashboardView" in app_src
    assert "telemetryHistory" in app_src
    assert "if (isAdmin) loadResourceUsage();" in app_src
    # Zero new npm dependencies added (no chart.js / tailwindcss)
    pkg = PACKAGE_JSON.read_text(encoding="utf-8")
    assert '"chart.js"' not in pkg
    assert '"tailwindcss"' not in pkg


def test_kpi_grid_supports_all_three_roles_and_responsive_ring_and_bar():
    src = (DASH_DIR / "KpiStatsGrid.jsx").read_text(encoding="utf-8")
    assert "if (isAdmin)" in src
    assert "else if (isReseller)" in src
    assert "sp2-stat-ring" in src
    assert "sp2-stat-bar-wrap" in src
    assert "strokeDashoffset" in src
    for stat_id in ("'cpu'", "'ram'", "'disk'", "'net'", "'r_users'", "'r_storage'", "'u_storage'", "'u_ssl'"):
        assert stat_id in src


def test_telemetry_chart_is_pure_svg_theme_reactive_and_rbac_safe():
    src = (DASH_DIR / "TelemetryChart.jsx").read_text(encoding="utf-8")
    assert "if (!isAdmin)" in src
    assert "/services/resource-usage" not in src
    assert "var(--sp2-border-default)" in src
    assert "var(--sp2-text-secondary)" in src
    assert "sp2CpuGrad" in src
    assert "sp2RamGrad" in src
    assert "buildMonotonePath" in src
    assert "requestAnimationFrame" in src
    assert "ResizeObserver" in src
    assert 'preserveAspectRatio="none"' not in src


def test_side_health_panel_pinned_strip_and_feature_grid_contracts():
    side_src = (DASH_DIR / "SideHealthPanel.jsx").read_text(encoding="utf-8")
    assert "t('System Services')" in side_src
    assert "t('Reseller Quotas')" in side_src
    assert "t('Active Sites & Apps')" in side_src
    assert "onRefresh" in side_src

    pin_src = (DASH_DIR / "PinnedShortcutsStrip.jsx").read_text(encoding="utf-8")
    assert "pinnedKeys.includes(key)" in pin_src
    assert "onSelectNav(key)" in pin_src
    assert "sp2-pinned-list sp2-no-scrollbar" in pin_src

    grid_src = (DASH_DIR / "FeatureGroupsGrid.jsx").read_text(encoding="utf-8")
    assert "feature-modal" not in grid_src
    assert "sp2-pills-row sp2-no-scrollbar" in grid_src
    assert "sp2-feature-desc" in grid_src
    assert "e.stopPropagation()" in grid_src
    assert "create_ticket" in grid_src
    assert "onUnconfiguredTicket" in grid_src
    assert "onSelectNav(key)" in grid_src
