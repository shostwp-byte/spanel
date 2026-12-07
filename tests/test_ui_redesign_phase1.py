from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"
FONTS_DIR = SRC / "assets" / "fonts"
THEME_CSS = SRC / "theme.css"
REDESIGN_CSS = SRC / "redesign-shell.css"
NAV_META_JS = SRC / "components" / "shell" / "navMeta.js"
PINNED_HOOK_JS = SRC / "hooks" / "usePinnedTools.js"
SIDEBAR_HOOK_JS = SRC / "hooks" / "useSidebarState.js"
VI_JS = SRC / "locales" / "vi.js"
APP_JSX = SRC / "App.jsx"


def test_self_hosted_fonts_and_csp_compliance():
    expected_fonts = [
        "inter-latin.woff2",
        "inter-latin-ext.woff2",
        "inter-vietnamese.woff2",
        "jetbrains-mono-latin.woff2",
        "jetbrains-mono-vietnamese.woff2",
    ]
    for name in expected_fonts:
        path = FONTS_DIR / name
        assert path.is_file(), f"Missing self-hosted font file: {name}"
        header = path.read_bytes()[:4]
        assert header == b"wOF2", f"Invalid WOFF2 magic header in {name}: {header!r}"

    theme_src = THEME_CSS.read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in theme_src
    assert "fonts.gstatic.com" not in theme_src
    assert "cdn.tailwindcss.com" not in theme_src
    for name in expected_fonts:
        assert f"./assets/fonts/{name}" in theme_src

    # Legacy variables + new v2 tokens both present for Light & Dark
    for token in (
        "--primary:",
        "--surface:",
        "--border:",
        "--text:",
        "--nav-bg:",
        "--topbar-bg:",
        "--editor-bg:",
        "--sp2-bg-canvas:",
        "--sp2-bg-surface:",
        "--sp2-brand-primary:var(--primary);",
        "--sp2-brand-accent:",
        ':root[data-theme="dark"]',
    ):
        assert token in theme_src, f"Missing expected token in theme.css: {token}"


def test_redesign_shell_css_is_strictly_scoped_and_responsive():
    css = REDESIGN_CSS.read_text(encoding="utf-8")

    # Concept simulator artifacts & global resets must never ship to production
    for forbidden in ("#concept-bar", "data-mode", "@tailwind", "viewport-tablet", "viewport-mobile"):
        assert forbidden not in css, f"Forbidden concept-only token in redesign-shell.css: {forbidden}"

    # Standard breakpoints from UI redesign spec
    assert "@media (max-width: 1023.98px)" in css
    assert "@media (min-width: 1024px)" in css
    assert "@media (max-width: 639.98px)" in css

    # Must not style bare legacy shell selectors outside `.sp2-*`
    bare_legacy = re.findall(r"(?m)^\.(sidebar|topbar|section|dashboard|da-grid-card)\s*\{", css)
    assert not bare_legacy, f"Unscoped legacy selectors found in redesign-shell.css: {bare_legacy}"

    # All 11 concept tones defined for both Light and Dark
    for tone in ("blue", "indigo", "emerald", "violet", "purple", "cyan", "amber", "orange", "rose", "pink", "slate"):
        assert f".sp2-tone-{tone}" in css
        assert f':root[data-theme="dark"] .sp2-tone-{tone}' in css


def test_nav_meta_covers_every_app_nav_section_key():
    app_lines = APP_JSX.read_text(encoding="utf-8").splitlines()
    # Locate navSections block dynamically
    start_idx = next(i for i, line in enumerate(app_lines) if "let navSections = [];" in line)
    end_idx = next(i for i in range(start_idx, len(app_lines)) if "navSections = navSections.filter(" in app_lines[i])
    nav_block = "\n".join(app_lines[start_idx:end_idx])

    section_keys = set(re.findall(r"key:\s*'([^']+)'", nav_block))
    item_keys = set(re.findall(r"\[\s*'([^']+)',\s*'[^']+',", nav_block))

    meta_src = NAV_META_JS.read_text(encoding="utf-8")
    defined_group_keys = set(re.findall(r"^\s+['\"]?([a-z0-9_-]+)['\"]?:\s+[A-Z]\w+,", meta_src, re.M))
    defined_item_keys = set(re.findall(r"^\s+['\"]?([a-z0-9_-]+)['\"]?:\s*\{", meta_src, re.M))

    missing_groups = sorted(section_keys - defined_group_keys)
    missing_items = sorted(item_keys - defined_item_keys)
    assert not missing_groups, f"NAV_GROUP_ICONS missing section keys: {missing_groups}"
    assert not missing_items, f"NAV_ITEM_META missing nav item keys: {missing_items}"

    allowed_tones = {"blue", "indigo", "emerald", "violet", "purple", "cyan", "amber", "orange", "rose", "pink", "slate"}
    used_tones = set(re.findall(r"tone:\s*'([^']+)'", meta_src))
    assert used_tones <= allowed_tones, f"Unexpected tones in navMeta.js: {used_tones - allowed_tones}"


def test_vi_locale_covers_redesign_strings_without_new_duplicates():
    vi_src = VI_JS.read_text(encoding="utf-8")
    vi_body = vi_src.split("export const keptInEnglish", 1)[0]
    raw_keys = re.findall(r'^\s*"((?:[^"\\]|\\.)*)"\s*:', vi_body, re.M)
    counts = Counter(k.replace('\\"', '"') for k in raw_keys)

    kept_block = vi_src.split("export const keptInEnglish", 1)[1]
    kept_keys = set(re.findall(r'"((?:[^"\\]|\\.)*)"', kept_block))

    # Every key in locales/vi.js must appear exactly once, and the Redesign v2
    # translation source (tools/i18n/vi_part18.py) must stay synced into vi.js.
    import runpy

    part18_path = ROOT / "tools" / "i18n" / "vi_part18.py"
    assert part18_path.is_file(), "Missing tools/i18n/vi_part18.py"
    part18 = runpy.run_path(str(part18_path))["PART18"]
    assert len(part18) >= 140
    all_dups = [k for k, c in counts.items() if c != 1]
    assert not all_dups, f"Duplicate keys in locales/vi.js: {all_dups[:20]}"

    covered = set(counts.keys()) | kept_keys
    missing_part18 = sorted(set(part18.keys()) - covered)
    assert not missing_part18, f"vi_part18 keys missing from locales/vi.js: {missing_part18[:20]}"
    meta_src = NAV_META_JS.read_text(encoding="utf-8")
    meta_descs = re.findall(r"desc:\s*'([^']+)'", meta_src)
    meta_headers = re.findall(r"(?:title|subtitle|sideTitle):\s*'([^']+)'", meta_src)

    app_lines = APP_JSX.read_text(encoding="utf-8").splitlines()
    start_idx = next(i for i, line in enumerate(app_lines) if "let navSections = [];" in line)
    end_idx = next(i for i in range(start_idx, len(app_lines)) if "navSections = navSections.filter(" in app_lines[i])
    nav_block = "\n".join(app_lines[start_idx:end_idx])
    section_titles = re.findall(r"title:\s*'([^']+)'", nav_block)
    item_labels = re.findall(r"\[\s*'[^']+',\s*'([^']+)',", nav_block)

    missing = sorted(set(section_titles + item_labels + meta_headers + meta_descs) - covered)
    assert not missing, f"Missing Vietnamese translations in locales/vi.js: {missing}"


def test_phase1_hooks_exist_and_guard_local_storage():
    for path, expected_exports in (
        (PINNED_HOOK_JS, ("PINNED_STORAGE_KEY", "DEFAULT_PINNED_KEYS", "usePinnedTools")),
        (SIDEBAR_HOOK_JS, ("SIDEBAR_COLLAPSED_KEY", "SIDEBAR_GROUPS_KEY", "useSidebarState")),
    ):
        src = path.read_text(encoding="utf-8")
        assert "try {" in src and "catch" in src, f"localStorage must be try/catch guarded in {path.name}"
        for sym in expected_exports:
            assert f"export const {sym}" in src or f"export function {sym}" in src, f"Missing export {sym} in {path.name}"
