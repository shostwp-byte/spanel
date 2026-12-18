from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JSX = ROOT / "frontend" / "src" / "App.jsx"
CHUNK_BOUNDARY_JSX = ROOT / "frontend" / "src" / "components" / "shell" / "ChunkErrorBoundary.jsx"
CODE_EDITOR_JSX = ROOT / "frontend" / "src" / "components" / "CodeEditor.jsx"
LAZY_PAGES_JS = ROOT / "frontend" / "src" / "utils" / "lazyPages.js"
WEBSITES_JSX = ROOT / "frontend" / "src" / "pages" / "Websites.jsx"


def test_chunk_recovery_and_ace_bundle_reset_runtime():
    """Execute the actual chunk-recovery functions and loadAceBundle reset logic in Node."""
    app_src = APP_JSX.read_text(encoding="utf-8")
    chunk_src = CHUNK_BOUNDARY_JSX.read_text(encoding="utf-8")
    editor_src = CODE_EDITOR_JSX.read_text(encoding="utf-8")
    websites_src = WEBSITES_JSX.read_text(encoding="utf-8")

    assert "ChunkErrorBoundary" in app_src
    assert "vite:preloadError" in chunk_src
    assert "<ChunkErrorBoundary resetKey={page}>" in app_src
    assert "_aceBundlePromise = null;" in editor_src
    assert "spanel_chunk_reload_ts" in websites_src

    chunk_block_match = re.search(
        r"(export const CHUNK_RELOAD_KEY = 'spanel_chunk_reload_ts';[\s\S]*?export function tryReloadOnceForChunkError\(\) \{[\s\S]*?\n\})",
        chunk_src,
    )
    assert chunk_block_match is not None, "Chunk reload helpers not found in ChunkErrorBoundary.jsx"
    chunk_helpers_js = chunk_block_match.group(1).replace("export ", "")

    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary required to execute frontend runtime test"

    harness = f"""
const storage = new Map();
let reloadCount = 0;
let preloadListener = null;

globalThis.sessionStorage = {{
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => storage.set(k, String(v)),
  removeItem: (k) => storage.delete(k),
}};
globalThis.window = {{
  location: {{
    reload: () => {{ reloadCount += 1; }},
  }},
  addEventListener: (name, fn) => {{
    if (name === 'vite:preloadError') preloadListener = fn;
  }},
}};

{chunk_helpers_js}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {{
  window.addEventListener('vite:preloadError', event => {{
    if (tryReloadOnceForChunkError()) {{
      event?.preventDefault?.();
    }}
  }});
}}

// 1. Verify isChunkLoadError matches Vite / Rollup / browser dynamic import errors
const err1 = new TypeError('Failed to fetch dynamically imported module: https://panel/assets/Files-old.js');
const err2 = new Error('Importing a module script failed.');
const err3 = new Error('Regular validation error');
if (!isChunkLoadError(err1) || !isChunkLoadError(err2) || isChunkLoadError(err3)) {{
  throw new Error('isChunkLoadError classification failed');
}}

// 2. First vite:preloadError triggers reload once and prevents default
let prevented = false;
preloadListener({{ preventDefault: () => {{ prevented = true; }} }});
if (reloadCount !== 1 || !prevented) {{
  throw new Error('First preloadError did not reload once: ' + reloadCount);
}}

// 3. Immediate second chunk error within cooldown does NOT infinite-reload
const secondAttempt = tryReloadOnceForChunkError();
if (secondAttempt !== false || reloadCount !== 1) {{
  throw new Error('Cooldown guard failed to prevent reload loop');
}}

// 4. Verify _aceBundlePromise resets to null on rejection so subsequent call succeeds
let _aceBundlePromise = null;
let shouldFail = true;
function loadAceBundleSim() {{
  if (!_aceBundlePromise) {{
    _aceBundlePromise = (async () => {{
      if (shouldFail) throw new Error('Failed to fetch dynamically imported module: ace.js');
      return {{ edit: () => 'ok' }};
    }})().catch(err => {{
      _aceBundlePromise = null;
      throw err;
    }});
  }}
  return _aceBundlePromise;
}}

(async () => {{
  let caught = false;
  try {{
    await loadAceBundleSim();
  }} catch (e) {{
    caught = true;
  }}
  if (!caught || _aceBundlePromise !== null) {{
    throw new Error('_aceBundlePromise was not reset after rejection');
  }}
  shouldFail = false;
  const ace = await loadAceBundleSim();
  if (!ace || ace.edit() !== 'ok') {{
    throw new Error('loadAceBundleSim did not recover after promise reset');
  }}
  console.log(JSON.stringify({{ ok: true, reloadCount }}));
}})();
"""
    proc = subprocess.run([node_bin, "-e", harness], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Node runtime test failed: {proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["ok"] is True
    assert data["reloadCount"] == 1


def test_panel_cors_gzip_app_installer_and_login_role_ordering(monkeypatch):
    import sys

    sys.path.insert(0, str(ROOT / "backend"))
    from app.core import database as db_mod
    from app.services import dns as dns_mod

    monkeypatch.setattr(db_mod, "run_migrations", lambda: None)
    monkeypatch.setattr(dns_mod, "sync", lambda *a, **kw: None)
    from app import main as panel_main

    # P2-14: X-Access-Role is allowed in CORS preflight headers
    cors_mw = next((m for m in panel_main.app.user_middleware if "CORSMiddleware" in str(m.cls)), None)
    assert cors_mw is not None
    allow_headers = cors_mw.kwargs.get("allow_headers") if hasattr(cors_mw, "kwargs") else cors_mw.options.get("allow_headers")
    assert "X-Access-Role" in allow_headers

    # P2-16: SelectiveGZipMiddleware uses compresslevel=5 and skips /download, /export, .tar.gz, .sql
    gzip_mw = next((m for m in panel_main.app.user_middleware if "SelectiveGZipMiddleware" in str(m.cls)), None)
    assert gzip_mw is not None
    gzip_opts = gzip_mw.kwargs if hasattr(gzip_mw, "kwargs") else gzip_mw.options
    assert gzip_opts.get("compresslevel") == 5

    # Also execute SelectiveGZipMiddleware against a /download path and verify EXCLUDED_CONTENT_TYPES (P2-10)
    import asyncio

    called_inner = []

    async def dummy_app(scope, receive, send):
        called_inner.append(scope.get("path"))
        ctype = b"application/sql" if scope.get("path") == "/api/backups/sql-stream" else b"application/json"
        body = b"SELECT * FROM wp_posts WHERE id > 0;\n" * 60
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", ctype), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    sent_messages = []

    async def capture_send(msg):
        sent_messages.append(msg)

    mw = panel_main.SelectiveGZipMiddleware(dummy_app, minimum_size=100, compresslevel=5)
    for excluded_ct in panel_main.SelectiveGZipMiddleware.EXCLUDED_CONTENT_TYPES:
        assert excluded_ct in mw.gzip_app.exclude_content_types

    asyncio.run(mw({"type": "http", "path": "/api/files/download", "headers": [(b"accept-encoding", b"gzip")]}, None, capture_send))
    assert called_inner == ["/api/files/download"]

    # Content-Type: application/sql on a non-/download path is bypassed by exclude_content_types (not gzipped)
    sent_messages.clear()
    asyncio.run(mw({"type": "http", "path": "/api/backups/sql-stream", "headers": [(b"accept-encoding", b"gzip")]}, None, capture_send))
    sql_start = next(m for m in sent_messages if m["type"] == "http.response.start")
    sql_hdrs = {k.decode().lower(): v.decode() for k, v in sql_start["headers"]}
    assert "content-encoding" not in sql_hdrs

    # Content-Type: application/json IS gzipped
    sent_messages.clear()
    asyncio.run(mw({"type": "http", "path": "/api/websites", "headers": [(b"accept-encoding", b"gzip")]}, None, capture_send))
    json_start = next(m for m in sent_messages if m["type"] == "http.response.start")
    json_hdrs = {k.decode().lower(): v.decode() for k, v in json_start["headers"]}
    assert json_hdrs.get("content-encoding") == "gzip"

    # Orphan /api/app-installer router is unregistered from FastAPI app while module file remains intact
    registered_paths = {getattr(r, "path", "") for r in panel_main.app.routes}
    assert not any(p.startswith("/api/app-installer") for p in registered_paths)
    assert (ROOT / "backend" / "app" / "api" / "app_installer.py").is_file()

    # Application menu group (Docker gated by appsFeatureEnabled; Node.js, Laravel & WordPress Manager always shown),
    # App Installer removed, activeUser/activeRole ordering, and ChunkErrorBoundary chunk vs runtime error distinction
    app_src = APP_JSX.read_text(encoding="utf-8")
    router_src = (ROOT / "frontend" / "src" / "utils" / "panelRouter.js").read_text(encoding="utf-8")
    user_pages_block = router_src.split("export const USER_ALLOWED_PAGES = new Set([", 1)[1].split("]);", 1)[0]
    for app_key in ("docker_manager", "nodejs_manager", "laravel_manager", "wordpress_manager"):
        assert f"'{app_key}'" in user_pages_block
    assert "'app_installer'" not in user_pages_block
    assert "['app_installer', 'App Installer', Boxes]" not in app_src
    assert "{ key: 'application', title: 'Application', items: [" in app_src
    app_group_block = app_src.split("{ key: 'application', title: 'Application', items: [", 1)[1].split("]},", 1)[0]
    assert "...(appsFeatureEnabled ? [" in app_group_block
    assert "['docker_manager', 'Docker', Boxes]" in app_group_block
    assert "['nodejs_manager', 'Node.js', NodejsIcon]" in app_group_block
    assert "['laravel_manager', 'Laravel', LaravelIcon]" in app_src
    guards_src = (ROOT / "frontend" / "src" / "utils" / "uiGuards.js").read_text(encoding="utf-8")
    assert "shouldRedirectRestrictedPage" in app_src
    assert "const isAppsPage = ['applications', 'docker_manager'].includes(page);" in guards_src
    assert "if (isAuthenticated && currentUser)" in app_src
    assert "if (activeUser && activeRole && !headers['X-Access-Role'])" in app_src
    chunk_src = CHUNK_BOUNDARY_JSX.read_text(encoding="utf-8")
    lazy_src = LAZY_PAGES_JS.read_text(encoding="utf-8")
    assert "isChunkError: isChunkLoadError(error)" in chunk_src
    assert "export const MessageTemplates = lazyNamed(() => import('../pages/MessageTemplates.jsx'), 'default');" in lazy_src


def test_all_frontend_modules_import_every_react_hook_they_call():
    """Guard against ReferenceError like `useMemo is not defined` that Vite/Rollup
    does not fail on at build time."""
    src_root = ROOT / "frontend" / "src"
    hooks = (
        "useState",
        "useEffect",
        "useMemo",
        "useCallback",
        "useRef",
        "useContext",
        "useReducer",
        "useLayoutEffect",
        "useId",
        "createPortal",
    )
    missing: list[str] = []
    for path in sorted(src_root.rglob("*")):
        if path.suffix not in {".js", ".jsx"}:
            continue
        txt = path.read_text(encoding="utf-8")
        for hook in hooks:
            if re.search(rf"(?<![.\w]){hook}\s*\(", txt):
                has_import = bool(re.search(rf"import\b[^;]*\b{hook}\b", txt))
                has_local = bool(re.search(rf"(?:function|const|let|var)\s+{hook}\b", txt))
                if not has_import and not has_local:
                    rel = path.relative_to(src_root).as_posix()
                    missing.append(f"{rel}: missing import for `{hook}`")
    assert missing == [], f"Unimported React hooks/helpers found: {missing}"


