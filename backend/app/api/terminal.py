"""Terminal API endpoints."""

import asyncio
import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from jose import JWTError, jwt
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import Role, ensure_role, is_admin_role
from app.core.security import ALGORITHM
from app.models.entities import RevokedToken, User, Website
from app.services import demo_mode, terminal

logger = logging.getLogger("spanel.terminal")

router = APIRouter(prefix="/terminal", tags=["terminal"])

MAX_PTY_SESSIONS_PER_USER = 3
MAX_PTY_INPUT_BYTES = 4096
PTY_IDLE_TIMEOUT_SECONDS = 900
PTY_RECHECK_INTERVAL_SECONDS = 30
PTY_WRITE_TIMEOUT_SECONDS = 2.0

_PTY_SESSION_LOCK = threading.Lock()
_ACTIVE_PTY_SESSIONS: dict[int, int] = {}


def _acquire_pty_slot(user_id: int) -> bool:
    with _PTY_SESSION_LOCK:
        cur = _ACTIVE_PTY_SESSIONS.get(int(user_id), 0)
        if cur >= MAX_PTY_SESSIONS_PER_USER:
            return False
        _ACTIVE_PTY_SESSIONS[int(user_id)] = cur + 1
        return True


def _release_pty_slot(user_id: int) -> None:
    with _PTY_SESSION_LOCK:
        uid = int(user_id)
        cur = _ACTIVE_PTY_SESSIONS.get(uid, 0)
        if cur <= 1:
            _ACTIVE_PTY_SESSIONS.pop(uid, None)
        else:
            _ACTIVE_PTY_SESSIONS[uid] = cur - 1


async def _write_pty_nonblocking(loop: asyncio.AbstractEventLoop, fd: int, data: bytes) -> int:
    """Write bytes to a non-blocking PTY master fd without blocking the uvicorn event loop."""
    if not data:
        return 0
    view = memoryview(data)
    written = 0
    deadline = loop.time() + PTY_WRITE_TIMEOUT_SECONDS
    while written < len(view):
        try:
            n = os.write(fd, view[written:])
            if n <= 0:
                break
            written += n
        except BlockingIOError:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            ready: asyncio.Future[None] = loop.create_future()

            def _on_writable() -> None:
                if not ready.done():
                    ready.set_result(None)

            loop.add_writer(fd, _on_writable)
            try:
                await asyncio.wait_for(ready, timeout=remaining)
            except asyncio.TimeoutError:
                break
            finally:
                try:
                    loop.remove_writer(fd)
                except Exception:
                    pass
        except OSError:
            break
    return written


def _reap_pty_process(proc) -> None:
    """Terminate and wait on a PTY child process so no zombie process remains."""
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass
        else:
            proc.wait(timeout=1)
    except Exception:
        pass


def _origin_allowed(websocket: WebSocket) -> bool:
    origin = (websocket.headers.get("origin") or "").rstrip("/")
    if not origin:
        return False
    parsed_origin = urlparse(origin)
    origin_scheme = (parsed_origin.scheme or "").lower()
    origin_host = (parsed_origin.netloc or "").lower()
    if origin_scheme not in {"http", "https"} or not origin_host:
        return False
    request_host = (websocket.headers.get("host") or "").lower()
    req_scheme = (websocket.url.scheme or "").lower()
    expected_scheme = "https" if req_scheme in {"wss", "https"} else "http"
    if request_host and origin_host == request_host and origin_scheme == expected_scheme:
        return True
    allowed = {item.rstrip("/").lower() for item in settings.cors_origins if item}
    if settings.panel_url:
        allowed.add(settings.panel_url.rstrip("/").lower())
    return origin.lower() in allowed


def _current_user_from_session_cookie(websocket: WebSocket, db: Session) -> User | None:
    token = websocket.cookies.get("spanel_session")
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        username = payload.get("sub")
        token_version = int(payload.get("tv", 0))
        jti = payload.get("jti")
        if not username:
            return None
    except (JWTError, ValueError):
        return None
    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active:
        return None
    if (user.token_version or 0) != token_version:
        return None
    if jti and db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first():
        return None
    return user


def may_use_terminal(current_user: User) -> bool:
    """Whether this account is allowed a shell at all.

    Separate from website ownership: owning a site says which site you may act
    on, not whether the terminal is part of what you are paying for. Admins
    always may - they administer the server.
    """
    if is_admin_role(current_user.role):
        return True
    return bool(getattr(current_user, "terminal_enabled", False))


async def get_user_website(
    website_id: int,
    db: Session,
    current_user: User,
) -> Website:
    """Get website, verify ownership, and verify terminal is permitted."""
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    # Check ownership or admin role
    if website.owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)
    # Owning the site is not the same as being entitled to a shell on it. The
    # frontend hides the terminal for accounts without it, but hiding a button
    # is not access control - this endpoint answers curl just as happily.
    if not may_use_terminal(current_user):
        raise HTTPException(status_code=403, detail="Terminal is not enabled for your account.")
    return website


class TerminalExecRequest(BaseModel):
    """Request model for terminal command execution."""

    command: str


class TerminalExecResponse(BaseModel):
    """Response model for terminal command execution."""

    exit_code: int
    stdout: str
    stderr: str


@router.post("/exec/{website_id}", response_model=TerminalExecResponse)
async def exec_command(
    website_id: int,
    request: TerminalExecRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Execute a single command as the website user.

    This endpoint is suitable for non-interactive commands like:
    - php artisan migrate
    - composer install
    - npm run build
    """
    website = await get_user_website(website_id, db, current_user)

    # terminal.exec_command is subprocess.run under the hood, with a timeout of
    # up to 915s for composer/npm/git/curl and friends. This handler is async,
    # so calling it inline would block the one uvicorn event loop that serves
    # every other tenant, the admin UI and /auth/login for that whole time -
    # `curl <host-that-never-answers>` is enough. Hand it to the threadpool.
    result = await run_in_threadpool(
        terminal.exec_command,
        website.linux_user,
        request.command,
        cwd=terminal.default_cwd(website.root_path),
        php_version=getattr(website, "php_version", None),
    )

    return TerminalExecResponse(
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
    )


@router.get("/allowed-commands")
async def list_allowed_commands(
    current_user: User = Depends(get_current_user),
):
    """List all allowed commands for terminal access."""
    return {"commands": sorted(terminal.ALLOWED_COMMANDS)}


@router.websocket("/ws/{website_id}")
async def terminal_websocket(
    websocket: WebSocket,
    website_id: int,
    db: Session = Depends(get_db),
):
    """WebSocket endpoint for interactive terminal sessions.

    Auth is handled via cookies (spanel_session and spanel_csrf) passed
    automatically by the browser.

    Messages:
    - Client -> Server: {"type": "input", "data": "command\n"}
    - Client -> Server: {"type": "resize", "cols": 80, "rows": 24}
    - Client -> Server: {"type": "ping"}
    - Server -> Client: {"type": "output", "data": "output text"}
    - Server -> Client: {"type": "exit", "code": 0}
    - Server -> Client: {"type": "pong"}
    """
    if not _origin_allowed(websocket):
        await websocket.close(code=4003, reason="Origin not allowed")
        return

    # Get token and validate step by step for better error messages
    token = websocket.cookies.get("spanel_session")
    if not token:
        await websocket.close(code=4001, reason="No session cookie")
        return

    # Decode and validate JWT
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        username = payload.get("sub")
        token_version = int(payload.get("tv", 0))
        jti = payload.get("jti")
        token_exp = payload.get("exp")
        if not username:
            await websocket.close(code=4001, reason="Invalid token: missing username")
            return
    except jwt.ExpiredSignatureError:
        await websocket.close(code=4001, reason="Session expired")
        return
    except jwt.JWTClaimsError:
        await websocket.close(code=4001, reason="Invalid token: claims error")
        return
    except JWTError:
        await websocket.close(code=4001, reason="Invalid token")
        return

    # Check user exists and is active
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        await websocket.close(code=4001, reason="User not found")
        return
    if not user.is_active:
        await websocket.close(code=4001, reason="User account is disabled")
        return

    # Check token version
    if (user.token_version or 0) != token_version:
        await websocket.close(code=4001, reason="Session invalidated")
        return

    # Check if token is revoked
    if jti and db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first():
        await websocket.close(code=4001, reason="Session revoked")
        return

    current_user = user

    # The REST side refuses a demo visitor in get_current_user; this door does
    # not pass through it, so it asks the same question itself.
    if demo_mode.is_demo_session(current_user, payload):
        await websocket.close(code=4003, reason=demo_mode.REFUSED_READ)
        return

    # Get website
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        await websocket.close(code=4004, reason="Website not found")
        return

    # Check ownership
    if website.owner_id != current_user.id and not is_admin_role(current_user.role):
        await websocket.close(code=4003, reason="Access denied")
        return

    # ...and the same entitlement check the REST endpoint makes. Both doors
    # have to be locked: the websocket is reachable without ever touching
    # /terminal/exec.
    if not may_use_terminal(current_user):
        await websocket.close(code=4003, reason="Terminal is not enabled for your account")
        return

    if not website.linux_user:
        await websocket.close(code=4004, reason="Website runtime user is missing")
        return

    root_path = Path(website.root_path)
    if not root_path.exists() or not root_path.is_dir():
        await websocket.close(code=4005, reason="Website root path does not exist or is not accessible")
        return

    await websocket.accept()
    cwd = terminal.default_cwd(website.root_path)

    # PR-18 / Round 25 V11 & P3 #10: Non-blocking Interactive PTY inside Mount Namespace
    # with bounded input, per-user session limits, idle timeout, periodic re-auth, and zombie reaping.
    if terminal.pty_supported():
        if not _acquire_pty_slot(current_user.id):
            await websocket.send_json({
                "type": "error",
                "data": f"Maximum concurrent PTY sessions ({MAX_PTY_SESSIONS_PER_USER}) reached.",
            })
            await websocket.close(code=4008, reason="Too many concurrent terminal sessions")
            return

        await websocket.send_json({"type": "mode", "mode": "pty"})
        master_fd = -1
        proc = None
        reader_task = None
        reader_registered = False
        loop = asyncio.get_running_loop()
        out_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue(maxsize=128)
        last_activity = loop.time()

        try:
            master_fd, proc = terminal.spawn_pty_session(
                website.linux_user,
                cwd,
                php_version=getattr(website, "php_version", None),
            )
            os.set_blocking(master_fd, False)

            def _on_pty_readable() -> None:
                try:
                    data = os.read(master_fd, 4096)
                except BlockingIOError:
                    return
                except OSError:
                    data = b""
                if not data:
                    try:
                        loop.remove_reader(master_fd)
                    except Exception:
                        pass
                    try:
                        out_queue.put_nowait(None)
                    except asyncio.QueueFull:
                        pass
                    return
                try:
                    out_queue.put_nowait(data)
                except asyncio.QueueFull:
                    # Drop oldest chunk under backpressure instead of blocking event loop
                    try:
                        out_queue.get_nowait()
                        out_queue.put_nowait(data)
                    except Exception:
                        pass

            loop.add_reader(master_fd, _on_pty_readable)
            reader_registered = True

            async def _pump_pty_output() -> None:
                nonlocal last_activity
                while True:
                    chunk = await out_queue.get()
                    if chunk is None:
                        break
                    # P3-9: Active PTY output resets idle timeout so long-running commands
                    # (apt/composer/tar/wp) are not disconnected while streaming output;
                    # wall-clock auth/revocation re-checks remain independent via last_recheck.
                    last_activity = loop.time()
                    await websocket.send_json({
                        "type": "pty_output",
                        "data": chunk.decode("utf-8", errors="replace"),
                    })

            reader_task = asyncio.create_task(_pump_pty_output())
            last_recheck = loop.time()

            def _is_session_still_authorized() -> bool:
                import time as _time

                if token_exp is not None:
                    try:
                        if _time.time() >= float(token_exp):
                            return False
                    except (TypeError, ValueError):
                        return False
                db.expire_all()
                fresh_user = db.query(User).filter(User.id == current_user.id).first()
                revoked = bool(
                    jti and db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first()
                )
                if (
                    fresh_user is None
                    or not fresh_user.is_active
                    or (fresh_user.token_version or 0) != token_version
                    or revoked
                    or not may_use_terminal(fresh_user)
                ):
                    return False
                if not is_admin_role(fresh_user.role):
                    fresh_site = db.query(Website).filter(Website.id == website_id).first()
                    if fresh_site is None or fresh_site.owner_id != fresh_user.id:
                        return False
                return True

            while True:
                now = loop.time()
                # Y2: Enforce idle timeout & periodic auth re-check by wall-clock elapsed time
                # on EVERY iteration so periodic client pings can never bypass revocation or idle timeout.
                if now - last_activity >= PTY_IDLE_TIMEOUT_SECONDS:
                    await websocket.close(code=4008, reason="Terminal session idle timeout")
                    break
                if proc.poll() is not None:
                    break
                if now - last_recheck >= PTY_RECHECK_INTERVAL_SECONDS:
                    last_recheck = now
                    if not _is_session_still_authorized():
                        await websocket.close(code=4001, reason="Terminal authorization revoked")
                        break

                wait_slice = max(
                    0.5,
                    min(
                        PTY_RECHECK_INTERVAL_SECONDS - (now - last_recheck),
                        PTY_IDLE_TIMEOUT_SECONDS - (now - last_activity),
                    ),
                )
                try:
                    message = await asyncio.wait_for(
                        websocket.receive_text(),
                        timeout=wait_slice,
                    )
                except asyncio.TimeoutError:
                    continue

                if len(message.encode("utf-8", errors="ignore")) > MAX_PTY_INPUT_BYTES * 2:
                    continue
                try:
                    msg = json.loads(message)
                except json.JSONDecodeError:
                    continue
                msg_type = msg.get("type")
                if msg_type == "ping":
                    # Y2: Ping keeps WebSocket transport alive but is NOT user activity.
                    await websocket.send_json({"type": "pong"})
                elif msg_type in ("pty_input", "input"):
                    last_activity = loop.time()
                    raw_text = str(msg.get("data", ""))
                    if msg_type == "input" and not raw_text.endswith("\n"):
                        raw_text += "\n"
                    encoded = raw_text.encode("utf-8", errors="replace")[:MAX_PTY_INPUT_BYTES]
                    await _write_pty_nonblocking(loop, master_fd, encoded)
                elif msg_type == "resize":
                    last_activity = loop.time()
                    terminal.resize_pty(master_fd, int(msg.get("cols") or 80), int(msg.get("rows") or 24))
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("PTY terminal websocket failed for website %s", website_id)
        finally:
            _release_pty_slot(current_user.id)
            if reader_registered and master_fd >= 0:
                try:
                    loop.remove_reader(master_fd)
                except Exception:
                    pass
            if reader_task is not None:
                reader_task.cancel()
            if proc is not None:
                # Y3: Run synchronous proc.wait() off the asyncio event loop.
                await loop.run_in_executor(None, _reap_pty_process, proc)
            if master_fd >= 0:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
        return

    await websocket.send_json({"type": "mode", "mode": "line"})
    await websocket.send_json({"type": "cwd", "data": cwd})

    line_loop = asyncio.get_running_loop()
    line_last_activity = line_loop.time()
    line_last_recheck = line_loop.time()

    def _is_line_session_authorized() -> bool:
        import time as _time

        if token_exp is not None:
            try:
                if _time.time() >= float(token_exp):
                    return False
            except (TypeError, ValueError):
                return False
        db.expire_all()
        fresh_user = db.query(User).filter(User.id == current_user.id).first()
        revoked = bool(jti and db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first())
        if (
            fresh_user is None
            or not fresh_user.is_active
            or (fresh_user.token_version or 0) != token_version
            or revoked
            or not may_use_terminal(fresh_user)
        ):
            return False
        if not is_admin_role(fresh_user.role):
            fresh_site = db.query(Website).filter(Website.id == website_id).first()
            if fresh_site is None or fresh_site.owner_id != fresh_user.id:
                return False
        return True

    try:
        while True:
            now = line_loop.time()
            if now - line_last_activity >= PTY_IDLE_TIMEOUT_SECONDS:
                await websocket.close(code=4008, reason="Terminal session idle timeout")
                break
            if now - line_last_recheck >= PTY_RECHECK_INTERVAL_SECONDS:
                line_last_recheck = now
                if not _is_line_session_authorized():
                    await websocket.close(code=4001, reason="Terminal authorization revoked")
                    break
            wait_slice = max(
                0.5,
                min(
                    PTY_RECHECK_INTERVAL_SECONDS - (now - line_last_recheck),
                    PTY_IDLE_TIMEOUT_SECONDS - (now - line_last_activity),
                ),
            )
            try:
                message = await asyncio.wait_for(websocket.receive_text(), timeout=wait_slice)
            except asyncio.TimeoutError:
                continue
            line_last_activity = line_loop.time()

            try:
                msg = json.loads(message)
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "data": "Invalid JSON message"
                })
                continue

            msg_type = msg.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
            elif msg_type == "input":
                command = (msg.get("data", "") or "").strip()
                if not command:
                    await websocket.send_json({"type": "exit", "code": 0})
                    continue
                if command in {"clear", "cls"}:
                    await websocket.send_json({"type": "clear"})
                    await websocket.send_json({"type": "exit", "code": 0})
                    continue

                try:
                    argv = terminal.split_command(command)
                except ValueError as exc:
                    await websocket.send_json({"type": "output", "data": f"{exc}\r\n"})
                    await websocket.send_json({"type": "exit", "code": 2})
                    continue

                if argv[0] == "cd":
                    if len(argv) > 2:
                        await websocket.send_json({"type": "output", "data": "usage: cd [path]\r\n"})
                        await websocket.send_json({"type": "exit", "code": 2})
                        continue
                    try:
                        cwd = terminal.resolve_cwd(website.root_path, cwd, argv[1] if len(argv) == 2 else "")
                    except ValueError as exc:
                        await websocket.send_json({"type": "output", "data": f"{exc}\r\n"})
                        await websocket.send_json({"type": "exit", "code": 1})
                        continue
                    await websocket.send_json({"type": "cwd", "data": cwd})
                    await websocket.send_json({"type": "exit", "code": 0})
                    continue

                # Same reason as the REST door above: blocking here stalls the
                # shared event loop, not just this socket.
                result = await run_in_threadpool(
                    terminal.exec_command,
                    website.linux_user,
                    command,
                    cwd=cwd,
                    php_version=getattr(website, "php_version", None),
                )
                await websocket.send_json({
                    "type": "output",
                    "data": result.stdout + result.stderr,
                })
                await websocket.send_json({
                    "type": "exit",
                    "code": result.exit_code,
                })
            elif msg_type == "resize":
                # Terminal resize - can be used for PTY support in future
                pass
            else:
                await websocket.send_json({
                    "type": "error",
                    "data": f"Unknown message type: {msg_type}"
                })

    except WebSocketDisconnect:
        pass  # Client disconnected
    except Exception:
        # The exception text stays server-side. It carries paths, module names
        # and occasionally command output, and the client asking for it is an
        # end user with a shell on one site, not an operator.
        logger.exception("Terminal websocket failed for website %s", website_id)
        try:
            await websocket.send_json({
                "type": "error",
                "data": "Server error. Check the panel logs for details."
            })
        except Exception:
            pass  # WebSocket already closed
