"""
Shell execution layer.

Two trust levels:
- shell.run([...]):  runs as the current API user (non-root after install).
- shell.privileged([...]): runs the spanel-helper trampoline through sudo
  (or directly with SUDO_USER=spanel when the API process is already root),
  so only whitelisted operations (defined in /usr/local/sbin/spanel-helper)
  can ever execute as root.

Setting SPANEL_USE_HELPER=false in dev/test makes privileged() fall back to
direct execution, so local development without the helper still works.
"""

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from app.core.config import settings


HELPER_PATH = "/usr/local/sbin/spanel-helper"
REPO_HELPER_PATH = Path(__file__).resolve().parents[3] / "installer" / "files" / "spanel-helper.sh"


def _sync_helper_if_root() -> None:
    """When running as root on Linux, keep /usr/local/sbin/spanel-helper in sync with repo."""
    geteuid = getattr(os, "geteuid", None)
    if not geteuid or geteuid() != 0:
        return
    try:
        if REPO_HELPER_PATH.is_file():
            target = Path(HELPER_PATH)
            if not target.exists() or target.stat().st_mtime < REPO_HELPER_PATH.stat().st_mtime or target.stat().st_size != REPO_HELPER_PATH.stat().st_size:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(REPO_HELPER_PATH), str(target))
                os.chmod(str(target), 0o750)
    except Exception:
        pass


_sync_helper_if_root()


def _use_helper() -> bool:
    flag = os.environ.get("SPANEL_USE_HELPER")
    if flag is None:
        flag = os.environ.get("spanel_USE_HELPER")
    if flag is not None:
        if flag.lower() in {"0", "false", "no", "off"}:
            return False
        if flag.lower() in {"1", "true", "yes", "on"} and os.path.exists(HELPER_PATH):
            return True
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid is not None and os.path.exists(HELPER_PATH))


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str


def _redact_output(value: str) -> str:
    if not value:
        return ""
    blocked = ("password", "identified by", "user_pass", "db_password")
    return "\n".join(line for line in value.splitlines() if not any(token in line.lower() for token in blocked))


def _decode_stream(value) -> str:
    """TimeoutExpired carries whatever was captured before the kill."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


class ShellRunner:
    def run(
        self,
        args: List[str],
        check: bool = True,
        input: Optional[str] = None,
        sensitive: bool = False,
        timeout: Optional[float] = None,
        max_output_bytes: Optional[int] = None,
    ) -> CommandResult:
        """Run a subprocess as the current API user (non-root in production)."""
        return self._exec(
            list(args),
            check=check,
            input=input,
            sensitive=sensitive,
            timeout=timeout,
            max_output_bytes=max_output_bytes,
        )

    def privileged(
        self,
        helper_command: str,
        helper_args: Optional[List[str]] = None,
        check: bool = True,
        input: Optional[str] = None,
        stdin_file=None,
        sensitive: bool = False,
        fallback: Optional[List[str]] = None,
        timeout: Optional[float] = None,
        max_output_bytes: Optional[int] = None,
    ) -> CommandResult:
        """Run a privileged operation through the spanel-helper sudo trampoline."""
        helper_args = list(helper_args or [])
        if _use_helper():
            geteuid = getattr(os, "geteuid", None)
            if geteuid is not None and geteuid() == 0:
                _sync_helper_if_root()
                argv = ["env", "SUDO_USER=spanel", HELPER_PATH, helper_command, *helper_args]
            else:
                argv = ["sudo", "-n", HELPER_PATH, helper_command, *helper_args]
        elif fallback is not None:
            argv = list(fallback)
        else:
            raise RuntimeError(
                f"spanel-helper is not available and no fallback was provided "
                f"for privileged operation '{helper_command}'"
            )
        return self._exec(
            argv,
            check=check,
            input=input,
            stdin_file=stdin_file,
            sensitive=sensitive,
            timeout=timeout,
            max_output_bytes=max_output_bytes,
        )

    def _exec_bounded(
        self,
        argv: List[str],
        *,
        log_command: str,
        check: bool,
        input: Optional[str],
        stdin_file,
        sensitive: bool,
        timeout: Optional[float],
        max_output_bytes: int,
    ) -> CommandResult:
        """Stream stdout/stderr with a hard byte ceiling so a noisy command cannot OOM the panel."""
        import threading

        stdin_arg = stdin_file if stdin_file is not None else (subprocess.PIPE if input is not None else subprocess.DEVNULL)
        proc = subprocess.Popen(argv, stdin=stdin_arg, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if stdin_file is None and input is not None and proc.stdin is not None:
            try:
                proc.stdin.write(input.encode("utf-8", errors="replace"))
            except OSError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        state = {"total": 0, "truncated": False}
        lock = threading.Lock()

        def _reader(pipe, dest: list[bytes]) -> None:
            if pipe is None:
                return
            try:
                while True:
                    chunk = pipe.read(16384)
                    if not chunk:
                        break
                    with lock:
                        remaining = max_output_bytes - state["total"]
                        if remaining > 0:
                            dest.append(chunk[:remaining])
                            state["total"] += min(len(chunk), remaining)
                        if len(chunk) > remaining or state["total"] >= max_output_bytes:
                            state["truncated"] = True
                            try:
                                proc.kill()
                            except OSError:
                                pass
                            break
            except OSError:
                pass
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass

        t_out = threading.Thread(target=_reader, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_reader, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        t_out.join(timeout=2)
        t_err.join(timeout=2)

        stdout = b"".join(out_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(err_chunks).decode("utf-8", errors="replace")
        if sensitive:
            stdout = _redact_output(stdout)
            stderr = _redact_output(stderr)

        if state["truncated"]:
            notice = f"\n[Output truncated: exceeded {max_output_bytes // 1024} KB limit; command stopped]"
            stderr = (stderr + notice).strip()
            rc = 137
        elif timed_out:
            message = f"Command timed out after {timeout:g}s"
            stderr = (stderr + f"\n{message}").strip()
            rc = 124
        else:
            rc = int(proc.returncode or 0)

        result = CommandResult(log_command, rc, stdout, stderr)
        if check and rc != 0:
            raise RuntimeError(f"Command failed: {log_command}\n{stderr}")
        return result

    def _exec(
        self,
        argv: List[str],
        *,
        check: bool,
        input: Optional[str],
        stdin_file=None,
        sensitive: bool,
        timeout: Optional[float] = None,
        max_output_bytes: Optional[int] = None,
    ) -> CommandResult:
        quoted = " ".join(shlex.quote(arg) for arg in argv)
        log_command = "[redacted]" if sensitive else quoted
        if settings.command_dry_run:
            return CommandResult(command=log_command, returncode=0, stdout=f"DRY RUN: {log_command}", stderr="")
        if max_output_bytes is not None and max_output_bytes > 0:
            return self._exec_bounded(
                argv,
                log_command=log_command,
                check=check,
                input=input,
                stdin_file=stdin_file,
                sensitive=sensitive,
                timeout=timeout,
                max_output_bytes=int(max_output_bytes),
            )
        try:
            run_kwargs = {
                "capture_output": True,
                "text": True,
                "check": False,
                "timeout": timeout,
            }
            if stdin_file is not None:
                run_kwargs["stdin"] = stdin_file
            else:
                run_kwargs["input"] = input
            completed = subprocess.run(argv, **run_kwargs)
        except subprocess.TimeoutExpired as exc:
            stdout = _decode_stream(exc.stdout)
            stderr = _decode_stream(exc.stderr)
            message = f"Command timed out after {timeout:g}s"
            result = CommandResult(
                log_command,
                124,
                _redact_output(stdout) if sensitive else stdout,
                (_redact_output(stderr) if sensitive else stderr) + f"\n{message}",
            )
            if check:
                raise RuntimeError(f"{message}: {log_command}") from exc
            return result
        stdout = _redact_output(completed.stdout) if sensitive else completed.stdout
        stderr = _redact_output(completed.stderr) if sensitive else completed.stderr
        result = CommandResult(log_command, completed.returncode, stdout, stderr)
        if check and completed.returncode != 0:
            raise RuntimeError(f"Command failed: {log_command}\n{stderr}")
        return result


shell = ShellRunner()
