from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"
SHELL_DIR = SRC / "components" / "shell"
APP_JSX = SRC / "App.jsx"
REDESIGN_CSS = SRC / "redesign-shell.css"


def test_phase2_shell_components_exist_and_wired_in_app():
    expected_files = [
        "SidebarShell.jsx",
        "TopHeader.jsx",
        "MobileBottomNav.jsx",
        "ShellBanners.jsx",
        "CommandPaletteModal.jsx",
    ]
    app_src = APP_JSX.read_text(encoding="utf-8")
    for fname in expected_files:
        path = SHELL_DIR / fname
        assert path.is_file(), f"Missing Phase 2 component: {fname}"
        comp = fname.replace(".jsx", "")
        assert f"<{comp}" in app_src, f"Component {comp} is not wired in App.jsx"

    # Existing core safety mechanisms remain intact
    for token in (
        "<ChunkErrorBoundary resetKey={page}>",
        "renderPage()",
        "donateModalOpen",
        "standaloneEditor",
        "cmdPaletteOpen",
        "Ctrl+K",
        ".sp2-sidebar, .sp2-header, .sp2-role-strip-mobile, .sp2-bottom-nav",
        "sp2-demo-strip",
    ):
        assert token in app_src, f"Missing expected App.jsx contract token: {token}"


def test_sidebar_shell_separates_pin_star_and_donate_heart_and_preserves_ticket():
    src = (SHELL_DIR / "SidebarShell.jsx").read_text(encoding="utf-8")
    assert "sp2-pin-filter-btn" in src
    assert "sp2-donate-pill-btn" in src
    assert "<Star " in src
    assert "<Heart " in src
    assert "create_ticket" in src
    assert "onUnconfiguredTicket" in src
    assert "sp2-sidebar-filter-input" in src
    assert "is-collapsed" in src
    assert "is-drawer-open" in src
    assert "sp2-drawer-backdrop" in src
    assert "expandedGroups" in src
    assert "hasActiveChild" in src
    assert "sp2-nav-group-label" in src
    assert "sp2-nav-overview" in src
    hook_src = (SRC / "hooks" / "useSidebarState.js").read_text(encoding="utf-8")
    assert "expandedGroups" in hook_src
    assert "expandGroup" in hook_src


def test_top_header_enforces_rbac_role_switcher_and_mobile_language_access():
    src = (SHELL_DIR / "TopHeader.jsx").read_text(encoding="utf-8")
    assert "canSwitchToAdmin" in src
    assert "canSwitchToReseller" in src
    assert "sp2-role-switcher-desktop" in src
    assert "sp2-role-strip-mobile" in src
    assert "sp2-lang-desktop" in src
    assert "sp2-profile-lang-row" in src
    assert "Mark all read" in src
    assert "onExitImpersonation" in src
    assert "onOpenDonate" in src
    assert "onLogout" in src


def test_shell_banners_preserve_impersonation_and_ui_preview_mode():
    src = (SHELL_DIR / "ShellBanners.jsx").read_text(encoding="utf-8")
    assert "currentUser?.impersonated && currentUser?.impersonated_by" in src
    assert "onExitImpersonation" in src
    assert "effectiveRole !== actualRole" in src
    assert "UI Preview Mode" in src
    assert "Return to Admin" in src


def test_mobile_bottom_nav_and_command_palette_contracts():
    bottom_src = (SHELL_DIR / "MobileBottomNav.jsx").read_text(encoding="utf-8")
    for label in ("Overview", "Search", "Pinned", "Menu"):
        assert f"t('{label}')" in bottom_src

    cmd_src = (SHELL_DIR / "CommandPaletteModal.jsx").read_text(encoding="utf-8")
    for key in ("ArrowDown", "ArrowUp", "Enter", "Escape"):
        assert f"'{key}'" in cmd_src
    assert "sp2-cmd-modal" in cmd_src

    css = REDESIGN_CSS.read_text(encoding="utf-8")
    assert ".sp2-content-scroll > .content-body" in css
    assert "button.sp2-icon-btn:hover:not(:disabled)" in css
    assert "button.sp2-nav-item.is-active" in css


def test_menu_routing_and_architecture_consolidation():
    app_src = APP_JSX.read_text(encoding="utf-8")
    router_src = (SRC / "utils" / "panelRouter.js").read_text(encoding="utf-8")
    guards_src = (SRC / "utils" / "uiGuards.js").read_text(encoding="utf-8")
    # Package 1: scroll-to-top on .sp2-content-scroll, mail_spam/suspend routes, nodejs guard, Ctrl+K keywords
    assert "mainScrollRef.current?.scrollTo({ top: 0, left: 0, behavior: 'instant' })" in app_src
    assert "mail_spam: '/mail-spam'" in router_src
    assert "suspend: '/suspend'" in router_src
    assert "shouldRedirectRestrictedPage" in app_src
    assert "page === 'nodejs_manager' && !nodejsManagerEnabled" in guards_src
    assert "getNavItemMeta(key)" in app_src
    assert "id: 'nav-security'" in app_src
    assert "document.getElementById('pinned-section')?.scrollIntoView" in app_src

    # Package 2: streamlined Admin groups, accurate naming, consolidated Users/Packages tabs
    assert "key: 'security_center'" in app_src
    assert "key: 'monitoring'" in app_src
    assert "'Firewall Manager'" in app_src
    assert "'Malware Scanner'" in app_src
    assert "'Panel Migration & Import'" in app_src
    assert "hasTicketUrl" in app_src

    mail_src = (SRC / "pages" / "Mail.jsx").read_text(encoding="utf-8")
    assert "mailTab: contextMailTab" in mail_src

    users_src = (SRC / "pages" / "Users.jsx").read_text(encoding="utf-8")
    assert "sp2-submode-bar" in users_src
    assert "statusFilter" in users_src

    pkg_src = (SRC / "pages" / "Packages.jsx").read_text(encoding="utf-8")
    assert "sp2-submode-bar" in pkg_src
    assert "reseller_packages" in pkg_src


def test_login_view_concept_redesign_preserves_real_auth_flows():
    login_path = SRC / "components" / "auth" / "LoginView.jsx"
    assert login_path.is_file(), "Missing LoginView.jsx component"
    src = login_path.read_text(encoding="utf-8")
    app_src = APP_JSX.read_text(encoding="utf-8")
    css = REDESIGN_CSS.read_text(encoding="utf-8")

    assert "<LoginView" in app_src
    for token in (
        "sp2-login-shell",
        "sp2-login-brand-panel",
        "sp2-login-compact-bar",
        "sp2-login-otp-grid",
        "passkeyPrompt",
        "needsTwoFactor",
        "justChangedLoginCreds",
        "demoAccess",
        "CapsLock",
        "Keep me signed in for 30 days",
    ):
        assert token in src, f"Missing LoginView contract token: {token}"

    for selector in (
        ".sp2-login-shell",
        ".sp2-login-brand-panel",
        ".sp2-login-compact-bar",
        ".sp2-login-otp-grid",
    ):
        assert selector in css, f"Missing login CSS selector: {selector}"
