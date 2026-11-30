"""Shell tools: synchronous and background shell, Python REPL, and process control."""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import queue
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, Protocol

from langchain_core.callbacks.manager import (
    AsyncCallbackManagerForToolRun,
    CallbackManagerForToolRun,
)
from langchain_core.runnables.config import run_in_executor
from langchain_core.tools import BaseTool
from langchain_core.tools.base import InjectedToolArg

from soothe_nano.config.middleware_access import agent_middleware_config

try:
    from langchain.tools import ToolRuntime
except ImportError:  # pragma: no cover - optional at static analysis time
    ToolRuntime = Any  # type: ignore[misc,assignment]
from pydantic import BaseModel, Field

from soothe_nano.config.constants import (
    DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS,
    DEFAULT_EXECUTE_TIMEOUT,
    clamp_execute_timeout,
)
from soothe_nano.plugin import plugin
from soothe_nano.protocols.operation_security import (
    OperationSecurityContext,
    OperationSecurityRequest,
)
from soothe_nano.security.operation_guard import (
    WorkspaceToolOperationSecurity,
    command_approved_by_allowlist,
)
from soothe_nano.utils import expand_path

logger = logging.getLogger(__name__)

_ANSI_ESCAPE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

_GNU_TIMEOUT_CMD = re.compile(r"(?:^|[;&|]\s*)timeout\s+\d")


def macos_shell_compatibility_error(command: str) -> str | None:
    """Return an error message when *command* uses macOS-incompatible shell features.

    Args:
        command: Shell command string from run_command.

    Returns:
        Error text when the command should be rejected, else None.
    """
    if sys.platform != "darwin":
        return None

    if _GNU_TIMEOUT_CMD.search(command.strip()):
        return (
            "Error: GNU `timeout` is not available on macOS by default. "
            "Use the target tool's native timeout flags (e.g. `go test -timeout 300s`), "
            "call run_command without wrapping in `timeout`, or use run_background for long jobs."
        )

    return None


# Match a leading-'/' path token bounded by shell separators. Excludes matches
# that are followed by a quote (likely inside a string literal) and matches
# that are preceded by anything other than the start of the command or a shell
# separator (which would indicate it is part of a larger token like a URL).
_VIRTUAL_PATH_TOKEN_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s;&|<>()=]))"
    r"/(?:[A-Za-z0-9_.\-][A-Za-z0-9_./\-]*)?"
    r"(?=$|[\s;&|<>():])"
)


def _resolve_workspace(workspace_root: str, tool_runtime: Any = None) -> str | None:
    """Resolve effective workspace for shell tools."""
    from soothe_nano.workspace.workspace_policy import WorkspaceResolver

    resolved = WorkspaceResolver.resolve_tool_execution(
        runtime=tool_runtime,
        fallback=workspace_root or None,
    )
    return str(resolved) if resolved is not None else None


def _resolve_background_log_dir(
    *,
    configured_dir: str | None,
    workspace: str | None,
    tool_runtime: Any = None,
) -> Path:
    """Resolve the directory for ``run_background`` stdout/stderr log files."""
    if configured_dir and str(configured_dir).strip():
        target = expand_path(str(configured_dir).strip())
        target.mkdir(parents=True, exist_ok=True)
        return target

    effective_workspace = _resolve_workspace(workspace or "", tool_runtime)
    if effective_workspace:
        target = expand_path(str(effective_workspace)) / ".soothe" / "background"
        target.mkdir(parents=True, exist_ok=True)
        return target

    from soothe_nano.workspace import WorkspaceRuntime

    target = WorkspaceRuntime.virtual_home() / "background"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _background_run_error(message: str) -> dict[str, Any]:
    """Standard error payload for ``run_background``."""
    return {"pid": None, "status": "error", "message": message, "log_path": None}


def _format_background_log_header(command: str) -> str:
    """Return a synchronous log preamble written before the shell starts."""
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"[soothe] background started {ts}\n[soothe] command: {command}\n"


def _background_log_path_for_pid(pid: int, log_dir: Path) -> Path:
    """Standard log file path for a background PID under ``log_dir``."""
    return log_dir / f"bg-{pid}.log"


PROCESS_META_SCHEMA = 1
"""Ownership-sidecar schema version for spawn markers (``<marker>.meta``)."""


def marker_meta_path(marker: Path) -> Path:
    """Ownership-sidecar path for a spawn marker (``<marker>.meta``)."""
    return marker.with_name(marker.name + ".meta")


def process_start_token(pid: int) -> str | None:
    """Best-effort OS start-time token for ``pid``, or ``None``.

    Linux: the jiffies-since-boot field of ``/proc/<pid>/stat``. macOS: the
    ``ps -o lstart=`` timestamp. A recycled PID gets a different token, so
    the host drain can verify the PID behind a marker is still the process
    the marker was written for.
    """
    if sys.platform.startswith("linux"):
        try:
            data = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            # Field 22 overall: index 19 after the ``(comm)`` split, because
            # ``comm`` may itself contain spaces.
            return data.rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError, ValueError):
            return None
    if sys.platform == "darwin":
        try:
            out = subprocess.run(  # noqa: S603 — fixed argv, no shell
                ["ps", "-o", "lstart=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            return out.stdout.strip() or None
        except Exception:  # noqa: BLE001 — best-effort probe must never break spawn
            return None
    return None


def _write_process_meta(pid: int, *, marker: Path) -> None:
    """Write the ownership sidecar for a spawn marker (best-effort).

    The marker filename carries the PID; this sidecar carries the
    spawn-time identity (pgid + start-time token) the host drain validates
    before killing a process group — marker names live in the
    agent-writable workspace, so a name alone must never authorize a kill.
    """
    try:
        pgid = os.getpgid(pid)
    except OSError:
        pgid = None
    meta = {
        "schema": PROCESS_META_SCHEMA,
        "pid": pid,
        "pgid": pgid,
        "start_time": process_start_token(pid),
    }
    with contextlib.suppress(OSError):
        marker_meta_path(marker).write_text(
            json.dumps(meta, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def _remove_process_meta(marker: Path | None) -> None:
    """Remove the ownership sidecar next to a spawn marker."""
    if marker is None:
        return
    with contextlib.suppress(OSError):
        marker_meta_path(marker).unlink(missing_ok=True)


def _append_background_log_footer(
    pid: int,
    *,
    configured_dir: str | None,
    workspace: str | None,
    tool_runtime: Any = None,
    note: str,
) -> None:
    """Append a footer line to ``bg-{pid}.log`` when the file exists."""
    log_dir = _resolve_background_log_dir(
        configured_dir=configured_dir,
        workspace=workspace,
        tool_runtime=tool_runtime,
    )
    log_path = _background_log_path_for_pid(pid, log_dir)
    if not log_path.is_file():
        return
    with open(log_path, "a", encoding="utf-8") as log_file:
        log_file.write(f"\n[soothe] {note}\n")


def _background_log_dir_from_config(config: Any | None) -> str | None:
    if config is None:
        return None
    try:
        raw = config.tools.shell.background_log_dir
    except AttributeError:
        return None
    return str(raw) if raw else None


def _background_log_retention_from_config(config: Any | None) -> int:
    if config is None:
        return 7
    try:
        return max(0, int(config.tools.shell.background_log_retention_days))
    except (AttributeError, TypeError, ValueError):
        return 7


def _cleanup_stale_background_logs(log_dir: Path, retention_days: int) -> None:
    """Remove ``bg-*.log`` files older than ``retention_days`` (no-op when 0)."""
    if retention_days <= 0:
        return
    cutoff = time.time() - (retention_days * 86400)
    for path in log_dir.glob("bg-*.log"):
        with contextlib.suppress(OSError):
            if path.stat().st_mtime < cutoff:
                path.unlink()
                marker_meta_path(path).unlink(missing_ok=True)


def _resolve_foreground_session_dir(cwd: str | None) -> Path | None:
    """Directory for in-flight ``run_command`` session markers under a workspace.

    Host cancel drains ``{workspace}/.soothe/foreground/fg-{pid}.session`` the
    same way ``run_background`` is tracked via ``background/bg-{pid}.log``.
    """
    if cwd and str(cwd).strip():
        target = expand_path(str(cwd).strip()) / ".soothe" / "foreground"
        with contextlib.suppress(OSError):
            target.mkdir(parents=True, exist_ok=True)
            return target
        return None
    try:
        from soothe_nano.workspace import WorkspaceRuntime

        target = WorkspaceRuntime.virtual_home() / "foreground"
        target.mkdir(parents=True, exist_ok=True)
        return target
    except OSError:
        return None


def _foreground_session_path(pid: int, cwd: str | None) -> Path | None:
    """Return ``fg-{pid}.session`` path for an in-flight ``run_command``, or None."""
    if pid <= 0:
        return None
    session_dir = _resolve_foreground_session_dir(cwd)
    if session_dir is None:
        return None
    return session_dir / f"fg-{pid}.session"


def _register_foreground_session(pid: int, *, cwd: str | None, command: str) -> Path | None:
    """Record an in-flight ``run_command`` so goal cancel can reap its process group."""
    path = _foreground_session_path(pid, cwd)
    if path is None:
        return None
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with contextlib.suppress(OSError):
        path.write_text(
            f"[soothe] run_command started {ts}\n[soothe] command: {command}\n",
            encoding="utf-8",
        )
        _write_process_meta(pid, marker=path)
        return path
    return None


def _unregister_foreground_session(path: Path | None) -> None:
    """Remove a foreground session marker after ``run_command`` exits."""
    if path is None:
        return
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
        _remove_process_meta(path)


def _tail_text_file(path: Path, *, max_lines: int) -> str:
    """Return up to the last ``max_lines`` lines from a text file."""
    if not path.is_file():
        return f"Error: log file not found: {path}"
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Error reading log file: {exc}"
    lines = content.splitlines()
    if len(lines) <= max_lines:
        return content if content.endswith("\n") or not content else content + "\n"
    tail = "\n".join(lines[-max_lines:])
    return f"{tail}\n"


def _virtual_mode_from_security(security_config: Any) -> bool:
    """Return True when the workspace is sandboxed (paths outside denied)."""
    if security_config is None:
        return False
    return not bool(getattr(security_config, "allow_paths_outside_workspace", True))


def _tool_approval_allowlist_from_config() -> list[Any] | None:
    """Read the loop-scoped tool-approval allowlist from the LangGraph runtime.

    The executor plumbs human-approved ``(tool, signature)`` / ``{rule: ...}``
    records into ``configurable["tool_approval_allowlist"]`` so the
    pre-execution ``interrupt_on`` predicate can skip re-interrupting. The
    tool's own security gate must read the same source to avoid re-denying a
    command the operator just approved. Returns ``None`` outside a LangGraph
    task (direct nano usage, unit tests) so the standard banned-rule path runs.
    """
    try:
        from langgraph.config import get_config
    except ImportError:  # pragma: no cover - langgraph is a hard dep
        return None
    try:
        cfg = get_config()
    except Exception:  # no active runtime context
        return None
    if not isinstance(cfg, dict):
        return None
    conf = cfg.get("configurable")
    if not isinstance(conf, dict):
        return None
    allowlist = conf.get("tool_approval_allowlist")
    return allowlist if isinstance(allowlist, list) else None


def _translate_virtual_paths_in_command(
    command: str, workspace: str | None, *, virtual_mode: bool
) -> str:
    """Rewrite virtual-workspace `/path` tokens to host-absolute paths.

    Filesystem tools treat a leading '/' as the workspace root; shell commands
    do not. When the LLM borrows a virtual path (e.g. `/CHANGELOG.md`) into a
    shell command, the host shell would walk the real filesystem root instead.
    This translator rewrites only path-shaped tokens whose first segment is not
    a known host root (e.g. /etc, /tmp, /Users), leaving real host paths alone.

    Args:
        command: Raw shell command from the LLM.
        workspace: Effective workspace root (host-absolute path) or None.
        virtual_mode: True when paths-outside-workspace are denied.

    Returns:
        Command string with virtual workspace paths rewritten to host paths.
    """
    if not virtual_mode or not workspace or not command:
        return command

    from soothe_nano.workspace.workspace_paths import WorkspacePaths

    workspace_path = Path(workspace).expanduser()
    workspace_str = str(workspace_path).rstrip("/")
    if not workspace_str:
        return command

    paths = WorkspacePaths(workspace_path)

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if not paths.should_use_virtual_path_resolution(token):
            return token
        suffix = token[1:]  # strip leading '/'
        rewritten = workspace_str if not suffix else f"{workspace_str}/{suffix}"
        logger.debug("Rewrote virtual shell path %r → %r", token, rewritten)
        return rewritten

    return _VIRTUAL_PATH_TOKEN_RE.sub(_replace, command)


class RunCommandInput(BaseModel):
    """Arguments for ``run_command``."""

    command: str = Field(..., description="The shell command to execute.")
    timeout: int | None = Field(
        default=None,
        description=(
            "Optional timeout in seconds (defaults to toolkit timeout, max 5h). "
            "Pass for bounded jobs longer than 60s; use run_background for daemons."
        ),
    )


def _process_is_alive(pid: int) -> bool:
    """Return whether ``pid`` still exists (signal 0 probe)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        # Permission denied or similar — treat as alive so callers can escalate.
        return True
    return True


def _protected_kill_refusal(pid: int) -> str | None:
    """Return an error message when ``pid`` must not be killed by agent tools.

    Built-in guards protect the current agent process and its parent. Host
    packages may inject additional refusals via :func:`register_protected_kill_hook`
    (e.g. daemon pidfile / production WebSocket listener).
    """
    if pid == os.getpid():
        return (
            f"Error: refusing to kill PID {pid} — that is the current agent process. "
            "kill_process is only for PIDs returned by run_background."
        )
    with contextlib.suppress(OSError):
        if pid == os.getppid():
            return (
                f"Error: refusing to kill parent PID {pid}. "
                "kill_process is only for PIDs returned by run_background."
            )

    with _protected_kill_hooks_lock:
        hooks = list(_protected_kill_hooks)
    for hook in hooks:
        try:
            message = hook(pid)
        except Exception:
            logger.exception("protected kill hook failed for pid=%s", pid)
            continue
        if message:
            return message
    return None


# Host-injectable kill refusal hooks (process-local). Nano stays free of
# daemon/pidfile/port knowledge; soothe registers host guards at startup.
ProtectedKillHook = Callable[[int], str | None]
_protected_kill_hooks: list[ProtectedKillHook] = []
_protected_kill_hooks_lock = threading.Lock()


def register_protected_kill_hook(hook: ProtectedKillHook) -> Callable[[], None]:
    """Register a host-side kill refusal check.

    Hooks run after built-in self/parent guards. The first non-``None`` message
    wins. Duplicate registration of the same callable is ignored.

    Args:
        hook: ``(pid) -> refusal_message | None``.

    Returns:
        Unregister callback for the hook.
    """
    with _protected_kill_hooks_lock:
        if hook not in _protected_kill_hooks:
            _protected_kill_hooks.append(hook)

    def _unregister() -> None:
        with _protected_kill_hooks_lock:
            with contextlib.suppress(ValueError):
                _protected_kill_hooks.remove(hook)

    return _unregister


def clear_protected_kill_hooks() -> None:
    """Remove all host-injected protected-kill hooks (tests / process reset)."""
    with _protected_kill_hooks_lock:
        _protected_kill_hooks.clear()


def _kill_process_tree(pid: int, *, sig: int = signal.SIGKILL) -> None:
    """Terminate ``pid`` and its descendants (process group on Unix).

    Never ``killpg`` the caller's own process group — that would take down the
    agent process when a child somehow shares the agent PGID.
    """
    if pid <= 0:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            check=False,
            capture_output=True,
        )
        return
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        with contextlib.suppress(OSError):
            os.kill(pid, sig)
        return
    try:
        self_pgid = os.getpgid(0)
    except OSError:
        self_pgid = None
    if self_pgid is not None and pgid == self_pgid:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _terminate_shell_process(proc: subprocess.Popen[str]) -> None:
    """Kill ``proc`` and its process group, then drain pipes."""
    with contextlib.suppress(OSError):
        proc.kill()
    _kill_process_tree(proc.pid)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=5)


def _collect_capped_stdout(
    proc: subprocess.Popen[str],
    *,
    command: str,
    timeout: int,
    max_output_chars: int,
) -> subprocess.CompletedProcess[str]:
    """Read stdout with an output cap while honoring ``timeout`` for silent processes.

    A blocking ``stdout.read()`` in the main thread can stall past the deadline when
    the child produces no output (common for long-running servers). A daemon reader
    thread performs blocking reads; the main loop enforces the deadline via timed
    queue reads.
    """
    chunk_queue: queue.Queue[str | None] = queue.Queue()
    reader_errors: list[BaseException] = []

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(4096)
                if chunk == "":
                    break
                chunk_queue.put(chunk)
        except BaseException as exc:
            reader_errors.append(exc)
        finally:
            chunk_queue.put(None)

    reader = threading.Thread(target=_reader, daemon=True, name="run_command-stdout")
    reader.start()

    stdout_parts: list[str] = []
    total = 0
    truncated = False
    deadline = time.monotonic() + timeout

    while True:
        if reader_errors:
            raise reader_errors[0]

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _terminate_shell_process(proc)
            reader.join(timeout=1)
            raise subprocess.TimeoutExpired(cmd=command, timeout=timeout)

        try:
            chunk = chunk_queue.get(timeout=min(remaining, 0.05))
        except queue.Empty:
            if proc.poll() is not None and chunk_queue.empty():
                break
            continue

        if chunk is None:
            break

        if total + len(chunk) > max_output_chars:
            stdout_parts.append(chunk[: max_output_chars - total])
            truncated = True
            _terminate_shell_process(proc)
            reader.join(timeout=1)
            break

        stdout_parts.append(chunk)
        total += len(chunk)

    if not truncated:
        try:
            proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _terminate_shell_process(proc)
            reader.join(timeout=1)
            raise
        reader.join(timeout=1)

    stdout = "".join(stdout_parts)
    if truncated:
        stdout = stdout + "\n... (output truncated)"
    return subprocess.CompletedProcess(
        args=command,
        returncode=proc.returncode if proc.returncode is not None else -1,
        stdout=stdout,
        stderr="",
    )


# ---------------------------------------------------------------------------
# Command executor seam (host subprocess vs. sandbox backend, single path)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExecutorOutcome:
    """Outcome of one command via a :class:`CommandExecutor`.

    Errors and timeouts surface as data so the tool layer can format the
    model-visible messages in one place, identical for host and sandbox.
    """

    stdout: str = ""
    exit_code: int | None = None
    timed_out: bool = False
    error: str | None = None


class CommandExecutor(Protocol):
    """Seam between the shell toolkit and command execution.

    Host mode uses the existing subprocess implementation unchanged
    (:class:`HostShellExecutor`); sandbox mode injects the backend
    (:class:`BackendShellExecutor`). ``workspace_root`` distinguishes the
    two: ``None`` means host paths, a guest path means sandbox execution.
    """

    workspace_root: str | None

    def run(self, command: str, *, cwd: str | None, timeout: int) -> ExecutorOutcome:
        """Run one command and return its outcome (never raises for timeouts)."""
        ...


class HostShellExecutor:
    """Host subprocess executor — identical semantics to the pre-seam path."""

    workspace_root: str | None = None

    def __init__(self, *, max_output_chars: int | None = None) -> None:
        self._max_output_chars = max_output_chars

    def run(self, command: str, *, cwd: str | None, timeout: int) -> ExecutorOutcome:
        try:
            completed = _run_shell_command_sync(
                command,
                cwd=cwd,
                timeout=timeout,
                max_output_chars=self._max_output_chars,
            )
        except (subprocess.TimeoutExpired, TimeoutError):
            return ExecutorOutcome(stdout="", exit_code=None, timed_out=True)
        except OSError as e:
            return ExecutorOutcome(stdout="", exit_code=None, error=str(e))
        return ExecutorOutcome(stdout=completed.stdout or "", exit_code=completed.returncode)


class BackendShellExecutor:
    """Route shell commands to an injected ``SandboxBackendProtocol`` backend.

    Commands run inside the sandbox guest; ``cwd`` is the guest workspace
    root. Uses ``execute_with_offload`` when the backend opts into capture
    offload (large output stays in the guest with a head/tail preview,
    preserving the exit code), plain ``execute`` otherwise.
    """

    def __init__(self, backend: Any, *, workspace_root: str | None = None) -> None:
        self._backend = backend
        self.workspace_root = workspace_root or getattr(backend, "workspace_root", "/workspace")

    def run(self, command: str, *, cwd: str | None, timeout: int) -> ExecutorOutcome:
        target = cwd or self.workspace_root
        wrapped = f"cd {shlex.quote(target)} && {command}" if target else command
        effective = int(timeout)
        if getattr(self._backend, "enable_capture_offload", False):
            capture_path = f"{self.workspace_root}/.soothe/captures/cmd-{uuid.uuid4().hex[:16]}.log"
            offloaded = self._backend.execute_with_offload(
                wrapped,
                capture_path,
                max_inline_bytes=_EXECUTOR_MAX_INLINE_BYTES,
                timeout=effective,
            )
            response = offloaded.response
        else:
            response = self._backend.execute(wrapped, timeout=effective)
        if response.exit_code is None and response.output.startswith("Error:"):
            return ExecutorOutcome(stdout="", exit_code=None, error=response.output)
        # Backend timeout convention (docs/arcbox-backend.md §8): exit_code=124 + note text.
        timed_out = response.exit_code == 124
        return ExecutorOutcome(
            stdout=response.output, exit_code=response.exit_code, timed_out=timed_out
        )


_EXECUTOR_MAX_INLINE_BYTES = 100_000
"""Inline byte budget for capture-offloaded sandbox commands."""


def _run_shell_command_sync(
    command: str,
    *,
    cwd: str | None,
    timeout: int,
    max_output_chars: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a shell command with timeout and optional streaming stdout cap."""
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=sys.platform != "win32",
    )
    session_path = _register_foreground_session(proc.pid, cwd=cwd, command=command)
    try:
        if max_output_chars is None or proc.stdout is None:
            try:
                stdout, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _terminate_shell_process(proc)
                raise
            return subprocess.CompletedProcess(
                args=command,
                returncode=proc.returncode if proc.returncode is not None else -1,
                stdout=stdout or "",
                stderr="",
            )

        return _collect_capped_stdout(
            proc,
            command=command,
            timeout=timeout,
            max_output_chars=max_output_chars,
        )
    finally:
        _unregister_foreground_session(session_path)


class RunCommandShellTool(BaseTool):
    """Synchronous shell ``run_command`` tool.

    Adds operation security, workspace-aware ``cwd``, LangGraph ``ToolRuntime``
    injection, and subprocess execution.
    """

    name: str = "run_command"
    description: str = (
        "Run a shell command synchronously and return stdout+stderr when it finishes. "
        "Use for: quick CLI checks, short scripts, bounded builds/tests you can wait for. "
        "Not for repo/content search — use the grep tool (content) or glob (paths) instead. "
        "Parameters: command (required); optional timeout in seconds (default 60). "
        "Pass timeout for longer sync work (e.g. timeout=3600 for a 1h build; max 5h). "
        "Do NOT use for servers/daemons, foreground services, or jobs with no end — "
        "use run_background instead. "
        "On macOS do not use GNU `timeout`; use native tool flags (e.g. go test -timeout) "
        "or run_background for open-ended jobs."
    )
    args_schema: type[BaseModel] = RunCommandInput

    workspace_root: str = Field(default="", description="Working directory fallback")
    timeout: int = Field(default=DEFAULT_EXECUTE_TIMEOUT, description="Command timeout in seconds")
    max_output_length: int = Field(default=DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS)
    security_config: Any = Field(default=None, description="Security configuration object")
    executor: Any = Field(
        default=None,
        description="CommandExecutor; defaults to host subprocess executor",
    )

    def _get_effective_workspace(self, tool_runtime: Any = None) -> str | None:
        """Expose workspace resolution for tests."""
        return _resolve_workspace(self.workspace_root, tool_runtime)

    def _security_decision(
        self, command: str, tool_name: str, tool_runtime: Any = None
    ) -> tuple[str, str]:
        evaluator = WorkspaceToolOperationSecurity()
        decision = evaluator.evaluate(
            OperationSecurityRequest(
                action_type="tool_call",
                tool_name=tool_name,
                tool_args={"command": command},
                operation_kind="shell_execute",
                command=command,
            ),
            OperationSecurityContext(
                workspace=_resolve_workspace(self.workspace_root, tool_runtime),
                security_config=self.security_config,
            ),
        )
        if decision.verdict == "risk_hint":
            # RFC-LOOP-030: sub-critical rule hit — allow with audit (the
            # guard already logged the hint); judgment-capable hosts saw the
            # hint at their pre-execution gate and did not block.
            return (
                "allow",
                f"Command allowed with audit (risk_hint rule={decision.rule_id} "
                f"severity={decision.severity})",
            )
        if decision.verdict != "allow":
            # Honor a loop-scoped human approval plumbed through the LangGraph
            # configurable: without this, the tool's own gate re-denies a
            # command the operator just approved via tool_approval, so the
            # retry loop re-escalates until the model emits an empty turn.
            allowlist = _tool_approval_allowlist_from_config()
            if command_approved_by_allowlist(command, decision.rule_id, allowlist):
                return "allow", "Command allowed by loop-scoped approval"
        return decision.verdict, decision.reason

    def _run(
        self,
        command: str,
        timeout: int | None = None,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
        run_manager: Any = None,
    ) -> str:
        verdict, reason = self._security_decision(command, self.name, runtime)
        if verdict != "allow":
            logger.warning("Operation security denied command: %s (%s)", command, reason)
            return f"Error: {reason}"

        executor = self.executor or HostShellExecutor(max_output_chars=self.max_output_length)
        sandboxed = executor.workspace_root is not None

        if not sandboxed:
            shell_error = macos_shell_compatibility_error(command)
            if shell_error is not None:
                return shell_error

        actual_timeout = clamp_execute_timeout(timeout if timeout is not None else self.timeout)

        if sandboxed:
            # Guest paths are real paths: no host virtual-path translation,
            # and the guest is Linux so the macOS guard does not apply.
            cwd = executor.workspace_root
        else:
            cwd_raw = _resolve_workspace(self.workspace_root, runtime)
            cwd = str(expand_path(cwd_raw)) if cwd_raw else None
            command = _translate_virtual_paths_in_command(
                command,
                cwd,
                virtual_mode=_virtual_mode_from_security(self.security_config),
            )

        try:
            outcome = executor.run(command, cwd=cwd, timeout=actual_timeout)
        except Exception as e:
            logger.exception("CLI command failed")
            return f"Error executing command: {e}"

        if outcome.timed_out:
            return (
                f"Error: Command timed out after {actual_timeout}s. "
                "The process group was terminated. "
                "For servers/daemons or open-ended jobs, use run_background; "
                "for bounded sync work, pass a higher timeout argument."
            )
        if outcome.error is not None:
            if outcome.error.startswith("Error"):
                return outcome.error
            return f"Error executing command: {outcome.error}"

        output = outcome.stdout or ""
        output = _ANSI_ESCAPE.sub("", output) if output else ""
        return output.strip()

    async def _arun(
        self,
        command: str,
        timeout: int | None = None,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> str:
        return await run_in_executor(
            None,
            functools.partial(self._run, command, timeout, runtime=runtime),
        )


class RunPythonInput(BaseModel):
    """Arguments for ``run_python``."""

    code: str = Field(..., description="Python code to execute.")


def _sanitize_python_repl_input(query: str) -> str:
    """Strip markdown/REPL fences LLMs often wrap around Python snippets."""
    query = re.sub(r"^(\s|`)*(?i:python)?\s*", "", query)
    query = re.sub(r"(\s|`)*$", "", query)
    return query


def _restore_host_modules(snapshot: Mapping[str, ModuleType]) -> None:
    """Revert ``sys.modules`` damage done by a REPL snippet.

    The REPL shares the host interpreter, so a snippet doing
    ``sys.modules[name] = stub`` (or ``del sys.modules[name]``) for an
    already-imported module would otherwise poison every later import in the
    worker process for its remaining lifetime (e.g. stubbing ``httpx`` breaks
    litellm/openai client construction). Genuine imports made by the snippet
    (modules backed by an import spec) are kept: REPL imports persist across
    calls by design. Spec-less ``ModuleType`` stubs added by the snippet are
    removed so fake modules never outlive the call that created them.
    """
    replaced = [
        name
        for name, module in sys.modules.items()
        if name in snapshot and module is not snapshot[name]
    ]
    deleted = [name for name in snapshot if name not in sys.modules]
    added_stubs = [
        name
        for name, module in sys.modules.items()
        if name not in snapshot and module.__spec__ is None and type(module) is ModuleType
    ]
    if not replaced and not deleted and not added_stubs:
        return
    logger.warning(
        "run_python snippet mutated sys.modules; restoring host state "
        "(replaced=%s deleted=%s stubs_removed=%s)",
        replaced,
        deleted,
        added_stubs,
    )
    for name in replaced:
        sys.modules[name] = snapshot[name]
    for name in deleted:
        sys.modules[name] = snapshot[name]
    for name in added_stubs:
        sys.modules.pop(name, None)


class _SoothePythonREPL:
    """In-process Python REPL with an isolated globals namespace."""

    def __init__(self) -> None:
        self.globals: dict[str, Any] = {"__name__": "__soothe_repl__"}
        self.locals: dict[str, Any] | None = None

    def run(self, command: str) -> str:
        """Execute ``command`` and return captured stdout/stderr (or ``repr(exc)``)."""
        from io import StringIO

        modules_snapshot = dict(sys.modules)
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        sys.stdout = out_buf = StringIO()
        sys.stderr = err_buf = StringIO()
        try:
            exec(_sanitize_python_repl_input(command), self.globals, self.locals)  # noqa: S102
            result = out_buf.getvalue()
            err = err_buf.getvalue()
            if err:
                result = f"{result}\n{err}" if result else err
            return result
        except Exception as exc:
            return repr(exc)
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr
            _restore_host_modules(modules_snapshot)


def _soothe_python_repl() -> _SoothePythonREPL:
    """Isolated REPL globals (not the importing module's ``globals()``)."""
    return _SoothePythonREPL()


class RunPythonREPLTool(BaseTool):
    """Persistent in-process ``run_python`` REPL tool.

    Uses an isolated namespace; state persists for the lifetime of this tool
    instance (reset when the agent tool catalog is rebuilt).
    """

    name: str = "run_python"
    description: str = (
        "Execute Python code in a persistent Python REPL. "
        "Variables and imports persist across calls on the same tool instance "
        "(reset when the agent tool catalog is rebuilt). "
        "Parameters: code (required). Use print(...) to display values."
    )
    args_schema: type[BaseModel] = RunPythonInput
    python_repl: _SoothePythonREPL = Field(default_factory=_soothe_python_repl)
    sanitize_input: bool = True
    executor: Any = Field(
        default=None,
        description="CommandExecutor; sandbox mode runs python3 in the guest",
    )
    timeout: int = Field(default=DEFAULT_EXECUTE_TIMEOUT, description="Guest run_python timeout")

    def _run_in_sandbox(self, code: str) -> Any:
        """Run the snippet as a one-shot guest ``python3`` heredoc process."""
        root = self.executor.workspace_root
        if "PY_EOF" in code:  # would terminate the heredoc early
            return "Error: code contains the reserved heredoc marker PY_EOF"
        command = f"python3 - <<'PY_EOF'\n{code}\nPY_EOF"
        actual_timeout = clamp_execute_timeout(self.timeout)
        try:
            outcome = self.executor.run(command, cwd=root, timeout=actual_timeout)
        except Exception as e:
            logger.exception("Sandbox python execution failed")
            return f"Error executing command: {e}"
        if outcome.timed_out:
            return f"Error: Python execution timed out after {actual_timeout}s."
        if outcome.error is not None:
            return outcome.error if outcome.error.startswith("Error") else f"Error: {outcome.error}"
        return outcome.stdout

    def _run(
        self,
        code: str,
        run_manager: CallbackManagerForToolRun | None = None,
    ) -> Any:
        if self.sanitize_input:
            code = _sanitize_python_repl_input(code)
        if self.executor is not None and self.executor.workspace_root is not None:
            return self._run_in_sandbox(code)
        return self.python_repl.run(code)

    async def _arun(
        self,
        code: str,
        run_manager: AsyncCallbackManagerForToolRun | None = None,
    ) -> Any:
        if self.sanitize_input:
            code = _sanitize_python_repl_input(code)
        if self.executor is not None and self.executor.workspace_root is not None:
            return await run_in_executor(None, self._run_in_sandbox, code)
        return await run_in_executor(None, self.python_repl.run, code)


class RunBackgroundInput(BaseModel):
    """Arguments for ``run_background``."""

    command: str = Field(..., description="The shell command to execute in the background.")


class RunBackgroundTool(BaseTool):
    """Background shell execution via ``run_background`` (see tool description)."""

    name: str = "run_background"
    description: str = (
        "Start a shell command in the background without waiting for completion. "
        "Use for: servers/daemons, training jobs, installs/builds you will poll later, "
        "or any process that may run indefinitely. "
        "Returns immediately with PID and log_path (stdout/stderr appended to the log). "
        "Poll output via tail_background_log or read_file on log_path; stop via kill_process. "
        "Do NOT use when you need exit code/output in the same turn — use run_command "
        "with an explicit timeout instead. "
        "Parameters: command (required)."
    )
    args_schema: type[BaseModel] = RunBackgroundInput
    workspace_root: str = Field(default="", description="Working directory for shell")
    background_log_dir: str | None = Field(
        default=None,
        description="Optional override for background log directory",
    )
    background_log_retention_days: int = Field(
        default=7,
        ge=0,
        description="Delete bg-*.log files older than this many days on spawn (0=off)",
    )
    security_config: Any = Field(default=None, description="Security configuration object")
    executor: Any = Field(
        default=None,
        description="CommandExecutor; sandbox mode spawns the job inside the guest",
    )

    def _security_decision(self, command: str, tool_runtime: Any = None) -> tuple[str, str]:
        evaluator = WorkspaceToolOperationSecurity()
        decision = evaluator.evaluate(
            OperationSecurityRequest(
                action_type="tool_call",
                tool_name=self.name,
                tool_args={"command": command},
                operation_kind="shell_execute",
                command=command,
            ),
            OperationSecurityContext(
                workspace=_resolve_workspace(self.workspace_root, tool_runtime),
                security_config=self.security_config,
            ),
        )
        if decision.verdict == "risk_hint":
            # RFC-LOOP-030: sub-critical rule hit — allow with audit.
            return (
                "allow",
                f"Command allowed with audit (risk_hint rule={decision.rule_id} "
                f"severity={decision.severity})",
            )
        return decision.verdict, decision.reason

    def _run_in_sandbox(self, command: str, executor: Any) -> dict[str, Any]:
        """Start the job via guest ``nohup``; return guest PID and log path.

        Mirrors the host flow (pending log, then rename to ``bg-{pid}.log``)
        inside one guest shell line: the ``&`` backgrounds only the ``nohup``
        job, ``$!`` captures its PID, and the rename happens after spawn so
        the open fd follows the inode. ``< /dev/null`` releases the session
        stdio so the exec call returns without waiting on the job. When
        ``setsid`` (util-linux) is available the job becomes a session
        leader, so its PID doubles as the PGID and ``kill_process`` reaps
        the whole process tree via ``kill -- -<pid>``.
        """
        root = executor.workspace_root
        bg_dir = f"{root}/.soothe/background"
        pending = f"{bg_dir}/bg-pending-{uuid.uuid4().hex[:12]}.log"
        header = _format_background_log_header(command)
        inner = f"printf {shlex.quote(header)}; exec sh -c {shlex.quote(command)}"
        # printf format: pid/pgid as bare numbers, start_time quoted (may be
        # empty on guests without /proc) — same shape `_write_process_meta`
        # writes host-side. f-string so only the schema literal is
        # interpolated; `%s` stays literal for the guest printf.
        meta_fmt = f'{{"schema":{PROCESS_META_SCHEMA},"pid":%s,"pgid":%s,"start_time":"%s"}}'
        one_liner = (
            f"mkdir -p {shlex.quote(bg_dir)} || exit 1; "
            f"command -v setsid >/dev/null 2>&1 && SETSID=setsid; "
            f"$SETSID nohup sh -c {shlex.quote(inner)} > {shlex.quote(pending)} 2>&1 < /dev/null & "
            f"pid=$!; "
            f"pg=$(ps -o pgid= -p $pid 2>/dev/null | tr -d ' '); pg=${{pg:-$pid}}; "
            f"st=$(cut -d' ' -f22 /proc/$pid/stat 2>/dev/null); "
            f'printf \'{meta_fmt}\' "$pid" "$pg" "$st" '
            f"> {shlex.quote(bg_dir)}/bg-$pid.log.meta 2>/dev/null || true; "
            f'mv {shlex.quote(pending)} "{bg_dir}/bg-$pid.log"; echo $pid'
        )
        try:
            outcome = executor.run(one_liner, cwd=root, timeout=30)
        except Exception as e:
            return _background_run_error(f"Error starting background process: {e}")
        if outcome.error is not None or outcome.timed_out:
            detail = outcome.error or "guest spawn command timed out"
            return _background_run_error(f"Error starting background process: {detail}")
        pid_text = (outcome.stdout or "").strip()
        if not pid_text.isdigit():
            return _background_run_error(
                f"Error starting background process: unexpected guest response: {pid_text!r}"
            )
        pid = int(pid_text)
        log_path = f"{bg_dir}/bg-{pid}.log"
        return {
            "pid": pid,
            "status": "running",
            "message": (
                f"Background process started with PID: {pid} (guest). "
                f"Log file: {log_path} (use tail_background_log or read_file to inspect output)."
            ),
            "log_path": log_path,
        }

    def _run(
        self,
        command: str,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> dict[str, Any]:
        """Execute command in background process.

        Args:
            command: Command to run in background

        Returns:
            Dict with ``pid``, ``status``, ``message``, and ``log_path``
        """
        verdict, reason = self._security_decision(command, runtime)
        if verdict != "allow":
            return _background_run_error(f"Error: {reason}")

        executor = self.executor
        if executor is not None and executor.workspace_root is not None:
            return self._run_in_sandbox(command, executor)

        shell_error = macos_shell_compatibility_error(command)
        if shell_error is not None:
            return _background_run_error(shell_error)

        effective = _resolve_workspace(self.workspace_root, runtime)
        cwd = str(expand_path(effective)) if effective else None

        command = _translate_virtual_paths_in_command(
            command,
            cwd,
            virtual_mode=_virtual_mode_from_security(self.security_config),
        )

        log_dir = _resolve_background_log_dir(
            configured_dir=self.background_log_dir,
            workspace=cwd,
            tool_runtime=runtime,
        )
        _cleanup_stale_background_logs(log_dir, self.background_log_retention_days)
        pending_log = log_dir / f"bg-pending-{uuid.uuid4().hex[:12]}.log"
        log_handle = open(pending_log, "w", encoding="utf-8", buffering=1)
        log_handle.write(_format_background_log_header(command))
        log_handle.flush()

        try:
            proc = subprocess.Popen(
                command,
                shell=True,
                cwd=cwd,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception as e:
            log_handle.close()
            with contextlib.suppress(OSError):
                pending_log.unlink(missing_ok=True)
            return _background_run_error(f"Error starting background process: {e}")
        finally:
            log_handle.close()

        log_path = _background_log_path_for_pid(proc.pid, log_dir)
        try:
            pending_log.rename(log_path)
        except OSError:
            logger.debug("Could not rename background log %s → %s", pending_log, log_path)
            log_path = pending_log
        _write_process_meta(proc.pid, marker=log_path)

        log_path_str = str(log_path)
        return {
            "pid": proc.pid,
            "status": "running",
            "message": (
                f"Background process started with PID: {proc.pid}. "
                f"Log file: {log_path_str} (header written; use read_file to inspect output)."
            ),
            "log_path": log_path_str,
        }

    async def _arun(
        self,
        command: str,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> dict[str, Any]:
        """Async execution (delegates to sync)."""
        return self._run(command, runtime=runtime)


class TailBackgroundLogInput(BaseModel):
    """Arguments for ``tail_background_log``."""

    pid: int = Field(..., description="Process ID from run_background.")
    lines: int = Field(
        default=50,
        ge=1,
        le=5000,
        description="Number of trailing lines to return (default 50).",
    )


class TailBackgroundLogTool(BaseTool):
    """Read the trailing lines of a ``run_background`` log file."""

    name: str = "tail_background_log"
    description: str = (
        "Read the last N lines from a run_background log file (bg-{pid}.log). "
        "Parameters: pid (required), lines (optional, default 50). "
        "Use instead of read_file for large or growing background logs."
    )
    args_schema: type[BaseModel] = TailBackgroundLogInput
    workspace_root: str = Field(default="", description="Working directory fallback")
    background_log_dir: str | None = Field(
        default=None,
        description="Optional override for background log directory",
    )
    executor: Any = Field(
        default=None,
        description="CommandExecutor; sandbox mode tails the guest log via guest tail",
    )

    def _run(
        self,
        pid: int,
        lines: int = 50,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> str:
        if pid <= 0:
            return f"Error: invalid process ID {pid}"

        if self.executor is not None and self.executor.workspace_root is not None:
            return self._run_in_sandbox(pid, lines, self.executor)

        cwd_raw = _resolve_workspace(self.workspace_root, runtime)
        cwd = str(expand_path(cwd_raw)) if cwd_raw else None
        log_dir = _resolve_background_log_dir(
            configured_dir=self.background_log_dir,
            workspace=cwd,
            tool_runtime=runtime,
        )
        log_path = _background_log_path_for_pid(pid, log_dir)
        return _tail_text_file(log_path, max_lines=lines)

    def _run_in_sandbox(self, pid: int, lines: int, executor: Any) -> str:
        """Tail the guest ``bg-{pid}.log`` with the guest's own ``tail``."""
        root = executor.workspace_root
        log_path = f"{root}/.soothe/background/bg-{pid}.log"
        count = max(1, min(int(lines), 5000))
        try:
            outcome = executor.run(
                f"tail -n {count} {shlex.quote(log_path)}",
                cwd=root,
                timeout=30,
            )
        except Exception as e:
            return f"Error reading log file: {e}"
        if outcome.error is not None or outcome.timed_out or (outcome.exit_code or 0) != 0:
            return f"Error: log file not found: {log_path}"
        output = outcome.stdout or ""
        return output if output.endswith("\n") or not output else f"{output}\n"

    async def _arun(
        self,
        pid: int,
        lines: int = 50,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> str:
        return self._run(pid, lines, runtime=runtime)


class KillProcessInput(BaseModel):
    """Arguments for ``kill_process``."""

    pid: int = Field(..., description="Process ID returned by run_background.")


class KillProcessTool(BaseTool):
    """Terminate a background process.

    Use this tool to stop a command that was started with run_background.
    You need the process ID (PID) that was returned when you started the command.
    """

    name: str = "kill_process"
    description: str = (
        "Terminate a background process started with run_background. "
        "Parameters: pid (required) — only use the PID returned by run_background. "
        "Do not kill the agent host process or use pkill/killall against the runtime "
        "that spawned you. "
        "Returns: termination status. Appends a footer to bg-{pid}.log when present."
    )
    args_schema: type[BaseModel] = KillProcessInput
    workspace_root: str = Field(default="", description="Working directory fallback for log lookup")
    background_log_dir: str | None = Field(
        default=None,
        description="Optional override for background log directory",
    )
    executor: Any = Field(
        default=None,
        description="CommandExecutor; sandbox mode kills the guest PID directly",
    )

    def _run_in_sandbox(self, pid: int, executor: Any) -> str:
        """Kill a guest PID's process group (TERM then KILL), same wording.

        ``run_background`` spawns via ``setsid`` when available, making the
        PID the session/PGID leader — ``kill -- -<pid>`` then reaps the whole
        tree, mirroring the host's killpg semantics. Without ``setsid`` the
        group signal has no target and falls back to killing the PID alone.

        The one-liner is portable across Linux (procps) and BSD/macOS
        ``kill``: it tries the process-group signal, falls back to a direct
        PID signal, escalates TERM→KILL with a short grace wait, and treats a
        lingering zombie (``kill -0`` sees it but it is reapable) as dead.
        """
        root = executor.workspace_root
        log_path = f"{root}/.soothe/background/bg-{pid}.log"
        one_liner = (
            # 1. Already gone?
            f"kill -0 {pid} 2>/dev/null || {{ echo NOT_FOUND; exit 0; }}; "
            # 2. TERM the whole group (setsid leader) and the PID directly.
            #    `kill -TERM -<pid>` is the portable group-kill form; the
            #    `kill -- -<pid>` procps form is tried as a fallback. The
            #    bare `kill <pid>` covers the no-setsid case.
            f"kill -TERM -{pid} 2>/dev/null; kill -- -{pid} 2>/dev/null; "
            f"kill -TERM {pid} 2>/dev/null; "
            # 3. Grace period for graceful shutdown, then escalate to KILL.
            f"sleep 0.2; "
            f"kill -0 {pid} 2>/dev/null && {{ "
            f"kill -KILL -{pid} 2>/dev/null; kill -9 -- -{pid} 2>/dev/null; "
            f"kill -KILL {pid} 2>/dev/null; kill -9 {pid} 2>/dev/null; "
            f"}}; "
            # 4. Reap any zombie we spawned (waitpid on the PID). On shells
            #    where the PID is not our child this is a no-op; the real
            #    parent (init) reaps orphans. Then re-check liveness.
            f"wait {pid} 2>/dev/null; sleep 0.1; "
            f"printf '\\n[soothe] process {pid} terminated\\n' >> {shlex.quote(log_path)} 2>/dev/null; "
            f"kill -0 {pid} 2>/dev/null && echo ALIVE || echo DEAD"
        )
        try:
            outcome = executor.run(one_liner, cwd=root, timeout=30)
        except Exception as e:
            return f"Error killing process: {e}"
        if outcome.error is not None or outcome.timed_out:
            detail = outcome.error or "guest kill command timed out"
            return f"Error killing process: {detail}"
        status = (outcome.stdout or "").strip()
        if status == "NOT_FOUND":
            return f"Process {pid} not found or already terminated"
        if status == "DEAD":
            return f"Process {pid} terminated"
        return f"Process {pid} termination signaled (process may still be shutting down)"

    def _run(
        self,
        pid: int,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> str:
        """Terminate background process and its children.

        Args:
            pid: Process ID to terminate

        Returns:
            Status message
        """
        # ``args_schema`` coerces streamed string args (e.g. ``"14449"``) to int
        # before this point, but guard defensively in case a caller invokes
        # ``_run`` directly. A string ``pid`` here would otherwise raise a
        # ``TypeError`` on the ``<=`` comparison and abort the whole step.
        if not isinstance(pid, int) or pid <= 0:
            return f"Error: invalid process ID {pid!r}"

        if self.executor is not None and self.executor.workspace_root is not None:
            return self._run_in_sandbox(pid, self.executor)

        refusal = _protected_kill_refusal(pid)
        if refusal is not None:
            return refusal

        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return f"Process {pid} not found or already terminated"
        except PermissionError:
            return f"Error killing process {pid}: permission denied"
        except OSError as e:
            return f"Error killing process: {e}"

        _kill_process_tree(pid, sig=signal.SIGTERM)
        if _process_is_alive(pid):
            _kill_process_tree(pid, sig=signal.SIGKILL)

        cwd_raw = _resolve_workspace(self.workspace_root, runtime)
        cwd = str(expand_path(cwd_raw)) if cwd_raw else None
        terminated = not _process_is_alive(pid)
        footer_note = (
            f"process {pid} terminated"
            if terminated
            else f"process {pid} termination signaled (may still be shutting down)"
        )
        _append_background_log_footer(
            pid,
            configured_dir=self.background_log_dir,
            workspace=cwd,
            tool_runtime=runtime,
            note=footer_note,
        )

        if terminated:
            return f"Process {pid} terminated"
        return f"Process {pid} termination signaled (process may still be shutting down)"

    async def _arun(
        self,
        pid: int,
        *,
        runtime: Annotated[ToolRuntime | None, InjectedToolArg()] = None,
    ) -> str:
        """Async execution (delegates to sync)."""
        return self._run(pid, runtime=runtime)


class ShellToolkit:
    """Toolkit for shell and Python execution."""

    def __init__(
        self,
        *,
        workspace_root: str = "",
        timeout: int = 60,
        security_config: Any = None,
        max_output_length: int = DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS,
        background_log_dir: str | None = None,
        background_log_retention_days: int = 7,
        executor: Any = None,
    ) -> None:
        """Initialize toolkit.

        Args:
            workspace_root: Working directory for commands.
            timeout: Default command timeout in seconds.
            security_config: Security configuration for operation policy.
            max_output_length: Max stdout chars for run_command.
            background_log_dir: Optional override for run_background log directory.
            background_log_retention_days: Prune bg-*.log older than this (0=off).
            executor: Optional ``CommandExecutor``; sandbox backends route
                all five tools into the guest, None keeps host subprocesses.
        """
        self._workspace_root = workspace_root
        self._timeout = timeout
        self._security_config = security_config
        self._max_output_length = max_output_length
        self._background_log_dir = background_log_dir
        self._background_log_retention_days = background_log_retention_days
        self._executor = executor

    def get_tools(self) -> list[BaseTool]:
        """Return the five execution tool instances for this toolkit."""
        python_tool_kwargs: dict[str, Any] = {}
        if self._executor is not None:
            python_tool_kwargs["executor"] = self._executor
            python_tool_kwargs["description"] = (
                "Execute Python code in the sandbox guest via a one-shot python3 process. "
                "Variables and imports do NOT persist between calls — each call is a "
                "fresh process. Parameters: code (required). Use print(...) to display values."
            )
        return [
            RunCommandShellTool(
                workspace_root=self._workspace_root,
                timeout=self._timeout,
                security_config=self._security_config,
                max_output_length=self._max_output_length,
                executor=self._executor,
            ),
            RunPythonREPLTool(**python_tool_kwargs),
            RunBackgroundTool(
                workspace_root=self._workspace_root,
                security_config=self._security_config,
                background_log_dir=self._background_log_dir,
                background_log_retention_days=self._background_log_retention_days,
                executor=self._executor,
            ),
            TailBackgroundLogTool(
                workspace_root=self._workspace_root,
                background_log_dir=self._background_log_dir,
                executor=self._executor,
            ),
            KillProcessTool(
                workspace_root=self._workspace_root,
                background_log_dir=self._background_log_dir,
                executor=self._executor,
            ),
        ]


def build_shell_toolkit(
    *,
    config: Any | None = None,
    workspace_root: str = "",
    timeout: int = DEFAULT_EXECUTE_TIMEOUT,
    security_config: Any | None = None,
    max_output_length: int | None = None,
    executor: Any = None,
) -> ShellToolkit:
    """Construct :class:`ShellToolkit` from resolver or plugin config."""
    if security_config is None and config is not None:
        security_config = getattr(config, "security", None)
    return ShellToolkit(
        workspace_root=workspace_root,
        timeout=timeout,
        security_config=security_config,
        max_output_length=(
            max_output_length
            if max_output_length is not None
            else _shell_max_output_from_config(config)
        ),
        background_log_dir=_background_log_dir_from_config(config),
        background_log_retention_days=_background_log_retention_from_config(config),
        executor=executor,
    )


def _shell_max_output_from_config(config: Any | None) -> int:
    if config is None:
        return DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS
    try:
        return int(agent_middleware_config(config).tool_output.code_exec_max_output_chars)
    except (AttributeError, TypeError, ValueError):
        return DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS


@plugin(
    name="shell",
    version="1.0.0",
    description="Shell and Python execution tools",
    trust_level="built-in",
)
class ShellPlugin:
    """Shell tools plugin."""

    def __init__(self) -> None:
        """Initialize the plugin."""
        self._tools: list[BaseTool] = []

    async def on_load(self, context) -> None:
        """Initialize tools.

        Args:
            context: Plugin context with config and logger.
        """
        workspace_root = getattr(context.config, "workspace_root", "")
        timeout = getattr(context.config, "timeout", 60)

        self._tools = build_shell_toolkit(
            config=context.soothe_config,
            workspace_root=workspace_root,
            timeout=timeout,
        ).get_tools()

        context.logger.info(
            "Loaded %d execution tools (workspace=%s, timeout=%ds)",
            len(self._tools),
            workspace_root,
            timeout,
        )


def _shell_plugin_get_tools(self: ShellPlugin) -> list[BaseTool]:
    """Return tools loaded by :meth:`ShellPlugin.on_load`.

    Assigned after class creation because ``@plugin`` replaces ``get_tools`` with
    an ``@tool`` method scanner that does not apply to toolkit-backed plugins.
    """
    return self._tools


ShellPlugin.get_tools = _shell_plugin_get_tools  # type: ignore[method-assign]
