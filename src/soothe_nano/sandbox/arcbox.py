"""ArcBox microVM backend: remote shell and file operations via the arcbox SDK.

Implements :class:`soothe_deepagents.backends.sandbox.BaseSandbox`, so all
file operations (``ls``/``read``/``write``/``edit``/``delete``/``glob``/
``grep``) are derived by the base class from guest-side ``execute``. The
guest image must therefore ship ``python3`` and POSIX coreutils.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import shlex
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from soothe_deepagents.backends.protocol import (
    FILE_NOT_FOUND,
    INVALID_PATH,
    IS_DIRECTORY,
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResponse,
)
from soothe_deepagents.backends.sandbox import BaseSandbox

from soothe_nano.config.models import NetworkPolicyConfig
from soothe_nano.sandbox.network import (
    NetworkCapabilities,
    NetworkPlan,
    NetworkPosture,
    negotiate,
    parse_policy,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ArcBoxBackend",
    "ArcBoxClient",
    "ArcBoxError",
    "ArcBoxFileNotFoundError",
    "ArcBoxIsDirectoryError",
    "ArcBoxTimeoutError",
    "CommandRunResult",
]

_BRIDGE_GRACE_SECONDS = 30.0
"""Extra headroom over the per-command timeout for the sync bridge round-trip."""

_FREE_SPACE_PROBE_TIMEOUT = 15
"""Bridge timeout for one ``df`` probe (cheap, but the guest may be busy)."""


class ArcBoxError(Exception):
    """ArcBox adapter failure (SDK error, transport error, or dead sandbox)."""


class ArcBoxTimeoutError(ArcBoxError):
    """The sandbox call exceeded the bridge deadline."""


class ArcBoxFileNotFoundError(ArcBoxError):
    """The requested guest path does not exist."""


class ArcBoxIsDirectoryError(ArcBoxError):
    """The requested guest path is a directory, not a file."""


@dataclass(frozen=True)
class CommandRunResult:
    """Outcome of one guest command (errors as data, not exceptions)."""

    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    timed_out: bool = False
    truncated: bool = False
    error: str | None = None


class ArcBoxClient(Protocol):
    """Sync adapter seam over the async arcbox SDK (injectable for tests)."""

    def run(
        self, command: str, *, cwd: str | None = None, timeout: int | None = None
    ) -> CommandRunResult:
        """Run one guest command; timeouts surface as ``timed_out=True``."""
        ...

    def read_bytes(self, path: str) -> bytes:
        """Read one guest file; raise ``ArcBoxFileNotFoundError`` if missing."""
        ...

    def write_bytes(self, path: str, data: bytes) -> None:
        """Write one guest file, creating or truncating it."""
        ...


class _BackgroundLoop:
    """Dedicated event loop thread bridging sync protocol calls to the async SDK.

    Protocol methods are sync and may be invoked from arbitrary worker
    threads (``asyncio.to_thread``, ``run_in_executor``), so the async SDK
    cannot share the caller's loop. A single daemon loop serves all
    sandboxes in the process.
    """

    _lock = threading.Lock()
    _loop: asyncio.AbstractEventLoop | None = None

    @classmethod
    def get(cls) -> asyncio.AbstractEventLoop:
        with cls._lock:
            if cls._loop is None or cls._loop.is_closed():
                cls._loop = asyncio.new_event_loop()
                threading.Thread(
                    target=cls._loop.run_forever,
                    name="arcbox-bridge",
                    daemon=True,
                ).start()
            return cls._loop


def _call_sync(coro: Any, *, timeout: float | None) -> Any:
    """Run ``coro`` on the bridge loop and block for its result."""
    loop = _BackgroundLoop.get()
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout)
    except concurrent.futures.TimeoutError:
        future.cancel()
        msg = f"ArcBox bridge call exceeded {timeout}s"
        raise ArcBoxTimeoutError(msg) from None


def _is_arcbox_error(exc: BaseException) -> bool:
    try:
        from arcbox.errors import ArcBoxError as _SdkArcBoxError

        return isinstance(exc, _SdkArcBoxError)
    except ImportError:
        return False


class _SdkArcBoxClient:
    """``ArcBoxClient`` implementation over the real arcbox SDK (0.1.x).

    The sandbox must already exist; this client only connects to it by id.
    Lifecycle (create/kill) belongs to the caller, per docs/arcbox-backend.md §10,
    unless a ``_SandboxManager`` is used (self-managed mode).
    """

    def __init__(
        self,
        sandbox_id: str,
        *,
        api_url: str | None = None,
        api_key: str | None = None,
        socket_path: str | None = None,
        connect_timeout: float = 60.0,
    ) -> None:
        self._sandbox_id = sandbox_id
        self._api_url = api_url
        self._api_key = api_key
        self._socket_path = socket_path
        self._connect_timeout = connect_timeout
        self._client: Any = None
        self._sandbox: Any = None

    def set_sandbox_id(self, sandbox_id: str) -> None:
        """Update the sandbox id (used after a manager creates the sandbox)."""
        if sandbox_id and sandbox_id != self._sandbox_id:
            self._sandbox_id = sandbox_id
            self._sandbox = None  # force reconnect with the new id

    def _ensure_sandbox(self) -> Any:
        if self._sandbox is not None:
            return self._sandbox
        try:
            import arcbox  # noqa: PLC0415 -- optional dependency, lazy by design
        except ImportError as exc:
            raise ArcBoxError(
                "The arcbox SDK is not available. It ships as a core dependency "
                "of soothe-nano (arcbox>=0.1.0); reinstall the package or inject "
                "a custom ArcBoxClient instead."
            ) from exc

        conn_kwargs: dict[str, Any] = {}
        if self._api_url:
            conn_kwargs["api_url"] = self._api_url
        if self._api_key:
            conn_kwargs["api_key"] = self._api_key
        if self._socket_path:
            conn_kwargs["socket_path"] = self._socket_path
        connection = arcbox.Connection(**conn_kwargs) if conn_kwargs else None
        self._client = arcbox.AsyncArcBox(connection)
        self._sandbox = _call_sync(
            self._client.connect(self._sandbox_id, timeout=self._connect_timeout),
            timeout=self._connect_timeout + _BRIDGE_GRACE_SECONDS,
        )
        return self._sandbox

    def run(
        self, command: str, *, cwd: str | None = None, timeout: int | None = None
    ) -> CommandRunResult:
        try:
            sandbox = self._ensure_sandbox()
            result = _call_sync(
                sandbox.commands.run(
                    command,
                    cwd=cwd,
                    timeout=float(timeout) if timeout is not None else None,
                ),
                timeout=(timeout + _BRIDGE_GRACE_SECONDS) if timeout is not None else None,
            )
        except ArcBoxTimeoutError:
            # Bridge deadline: only the waiter coroutine was cancelled — the
            # guest command may still be running (docs/arcbox-backend.md §8). Never claim it
            # was killed; surface as error-as-data with an explicit caveat.
            return CommandRunResult(
                error=(
                    f"Command exceeded the {timeout}s bridge deadline; "
                    "the guest command may still be running"
                ),
            )
        except Exception as exc:  # noqa: BLE001 -- SDK errors surface as data
            if not _is_arcbox_error(exc):
                raise
            return CommandRunResult(error=f"ArcBox command failed: {exc}")
        # SDK timeout kills the process group and reports signal death as data
        # (exit-as-data, not raised); SIGKILL after a requested timeout is
        # indistinguishable from an external kill, so report both faithfully.
        timed_out = timeout is not None and result.signal == "SIGKILL"
        return CommandRunResult(
            stdout=result.stdout,
            stderr=result.stderr,
            exit_code=result.exit_code,
            timed_out=timed_out,
            truncated=result.truncated,
        )

    def read_bytes(self, path: str) -> bytes:
        try:
            sandbox = self._ensure_sandbox()
            return _call_sync(sandbox.files.read_bytes(path), timeout=None)
        except Exception as exc:  # noqa: BLE001 -- mapped below
            raise self._map_file_error(exc, path) from exc

    def write_bytes(self, path: str, data: bytes) -> None:
        try:
            sandbox = self._ensure_sandbox()
            _call_sync(sandbox.files.write_bytes(path, data), timeout=None)
        except Exception as exc:  # noqa: BLE001 -- mapped below
            raise self._map_file_error(exc, path) from exc

    @staticmethod
    def _map_file_error(exc: BaseException, path: str) -> ArcBoxError:
        try:
            from arcbox.errors import InvalidArgumentError, NotFoundError

            if isinstance(exc, NotFoundError):
                return ArcBoxFileNotFoundError(path)
            if isinstance(exc, IsADirectoryError):
                return ArcBoxIsDirectoryError(path)
            if isinstance(exc, InvalidArgumentError) and "director" in str(exc).lower():
                return ArcBoxIsDirectoryError(path)
        except ImportError:
            pass
        if isinstance(exc, IsADirectoryError):
            return ArcBoxIsDirectoryError(path)
        if isinstance(exc, ArcBoxError):
            return exc
        return ArcBoxError(f"ArcBox file operation failed on {path}: {exc}")


def _merge_output(stdout: str, stderr: str) -> str:
    """Combine stdout and stderr (stderr appended; no seam when stdout empty)."""
    if stdout and stderr:
        return f"{stdout}\n{stderr}"
    return stdout or stderr


# Hypervisor capability declaration (RFC-CORE-013 §5.5): the guest NIC is
# all-or-nothing — every class can be *provided* by turning it on, none can
# be *selectively denied*. Loopback is guest-local regardless of the NIC.
_ARCBOX_CAPABILITIES = NetworkCapabilities(
    mechanism="hypervisor",
    enforced_by="arcbox",
    provides=frozenset(("loopback", "lan", "public", "metadata", "multicast")),
    selectable=frozenset(),
    name_filtering=False,
    dns_modes=frozenset({"resolver", "none"}),
    scope="guest_vm",
    loopback_reach="guest_only",
    bypass_surface="hypervisor",
    verification="probed",
    fail_closed=True,
)


class _NullProbes:
    """The hypervisor mechanism declares no relay, so no probe is ever called."""

    def relay_health(self, socket_path: str) -> bool:  # pragma: no cover
        return False


def _negotiate_arcbox(network: NetworkPolicyConfig | None) -> tuple[NetworkPlan, NetworkPosture]:
    """Negotiate the policy against the hypervisor capabilities (RFC-CORE-013)."""
    return negotiate(parse_policy(network), _ARCBOX_CAPABILITIES, probes=_NullProbes())


class _SandboxManager:
    """Create and own an ArcBox sandbox via the arcbox SDK.

    Encapsulates the sandbox lifecycle (create → connect → kill) so the
    ``ArcBoxBackend`` can be self-managing: the consuming integration sets
    ``sandbox:`` in its config and never calls the arcbox SDK directly.

    The sandbox is created lazily on first ``ensure_sandbox()`` and destroyed
    on ``close()``. All SDK interaction runs on the background bridge loop.
    """

    def __init__(
        self,
        *,
        image: str,
        vcpus: int = 2,
        mem_mib: int = 2048,
        network: bool = False,
        workspace_root: str = "/workspace",
        connect_timeout: float = 60.0,
        idle_timeout_seconds: float = 300.0,
        api_url: str | None = None,
        api_key: str | None = None,
        socket_path: str | None = None,
    ) -> None:
        self._image = image
        self._vcpus = vcpus
        self._mem_mib = mem_mib
        self._network = network
        self._workspace_root = workspace_root
        self._connect_timeout = connect_timeout
        self._idle_timeout_seconds = idle_timeout_seconds
        self._api_url = api_url
        self._api_key = api_key
        self._socket_path = socket_path
        self._sandbox_id: str | None = None
        self._client: Any = None

    def ensure_sandbox(self) -> str:
        """Create the sandbox if needed and return its id.

        Lazily creates a sandbox via the arcbox SDK on first call; subsequent
        calls return the same id. The sandbox is created with
        ``wait_until_ready=True`` and an idle timeout so the daemon reaps it
        if the owning process dies.
        """
        if self._sandbox_id is not None:
            return self._sandbox_id
        try:
            import arcbox  # noqa: PLC0415 -- optional dependency, lazy by design
        except ImportError as exc:
            raise ArcBoxError(
                "The arcbox SDK is not available. It ships as a core dependency "
                "of soothe-nano (arcbox>=0.1.0); reinstall the package or set "
                "sandbox.enabled=false to run tools host-side."
            ) from exc

        conn_kwargs: dict[str, Any] = {}
        if self._api_url:
            conn_kwargs["api_url"] = self._api_url
        if self._api_key:
            conn_kwargs["api_key"] = self._api_key
        if self._socket_path:
            conn_kwargs["socket_path"] = self._socket_path
        connection = arcbox.Connection(**conn_kwargs) if conn_kwargs else None
        self._client = arcbox.AsyncArcBox(connection)
        self._sandbox_id = _call_sync(
            self._create_and_wait(),
            timeout=self._connect_timeout + _BRIDGE_GRACE_SECONDS,
        )
        return self._sandbox_id

    async def _create_and_wait(self) -> str:
        """Create a sandbox on the bridge loop and return its id."""
        assert self._client is not None
        sandbox = await self._client.create(
            template=self._image,
            vcpus=self._vcpus,
            memory_mib=self._mem_mib,
            network=self._network,
            wait_until_ready=True,
            idle_timeout=self._idle_timeout_seconds,
            on_idle="kill",
        )
        return sandbox.id

    def close(self) -> None:
        """Kill the sandbox if one was created (best effort)."""
        if self._sandbox_id is None or self._client is None:
            return
        try:
            _call_sync(self._kill_sandbox(), timeout=_BRIDGE_GRACE_SECONDS)
        except Exception:  # noqa: BLE001 -- close is best effort
            logger.debug("ArcBox sandbox kill failed on close", exc_info=True)
        finally:
            self._sandbox_id = None
            try:
                _call_sync(self._client.aclose(), timeout=_BRIDGE_GRACE_SECONDS)
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    async def _kill_sandbox(self) -> None:
        assert self._client is not None and self._sandbox_id is not None
        sandbox = await self._client.connect(self._sandbox_id, timeout=self._connect_timeout)
        await sandbox.kill()


class ArcBoxBackend(BaseSandbox):
    """Backend bound to an ArcBox sandbox.

    Two construction modes:

    1. **External lifecycle** — the caller creates and owns the sandbox and
       injects its id via ``sandbox_id``. This backend never creates or
       destroys VMs. Use this when a session layer (e.g. flowjet) manages the
       sandbox pool.

    2. **Self-managed lifecycle** — use :meth:`from_config` to create a
       backend that manages its own sandbox via the arcbox SDK. The sandbox is
       created lazily on first ``execute`` and destroyed on :meth:`close`.
       The consuming integration only sets ``sandbox:`` in its config — no
       direct arcbox SDK calls required.

    Only the four ``BaseSandbox`` abstract members are implemented — all file
    operations are derived from guest-side ``execute``.

    Args:
        sandbox_id: Id of an existing, ready ArcBox sandbox (external mode).
        client: Optional ``ArcBoxClient`` (inject a fake for tests);
            defaults to the real arcbox SDK adapter.
        workspace_root: Guest path used as the default command cwd.
        default_timeout: Fallback ``execute`` timeout in seconds.
        api_url: Optional daemon URL (env fallback ``ARCBOX_API_URL``).
        api_key: Optional daemon credential (env fallback ``ARCBOX_API_KEY``).
        socket_path: Optional daemon Unix socket path.
        connect_timeout: Seconds to wait for the first ``connect``.
        enable_capture_offload: Opt in to ``BaseSandbox`` output offload
            once the guest image is verified to ship POSIX shell +
            coreutils; ``None`` keeps the class default (off).
        manager: Optional ``_SandboxManager`` for self-managed lifecycle.
            When set, the backend creates the sandbox lazily on first
            ``execute`` and destroys it on :meth:`close`.
        network_policy: Backend-neutral network policy (RFC-CORE-013). The
            guest NIC is derived from the negotiated plan: on iff a
            non-loopback class is allowed; an omitted policy keeps the
            isolated-guest default.
    """

    def __init__(
        self,
        *,
        sandbox_id: str,
        client: ArcBoxClient | None = None,
        workspace_root: str = "/workspace",
        default_timeout: int = 120,
        api_url: str | None = None,
        api_key: str | None = None,
        socket_path: str | None = None,
        connect_timeout: float = 60.0,
        enable_capture_offload: bool | None = None,
        manager: _SandboxManager | None = None,
        network_policy: NetworkPolicyConfig | None = None,
    ) -> None:
        if not sandbox_id and manager is None:
            msg = "ArcBoxBackend requires a non-empty sandbox_id or a manager"
            raise ValueError(msg)
        self._sandbox_id = sandbox_id
        self.workspace_root = workspace_root
        self.default_timeout = default_timeout
        self._manager = manager
        self._network_policy_cfg = network_policy
        self._client = client or _SdkArcBoxClient(
            sandbox_id,
            api_url=api_url,
            api_key=api_key,
            socket_path=socket_path,
            connect_timeout=connect_timeout,
        )
        if enable_capture_offload is not None:
            self.enable_capture_offload = enable_capture_offload

    @classmethod
    def from_config(
        cls,
        *,
        image: str,
        vcpus: int = 2,
        mem_mib: int = 2048,
        network: bool | None = None,
        network_policy: NetworkPolicyConfig | None = None,
        workspace_root: str = "/workspace",
        default_timeout: int = 120,
        connect_timeout: float = 60.0,
        idle_timeout_seconds: float = 300.0,
        min_free_bytes: int = 0,
        api_url: str | None = None,
        api_key: str | None = None,
        socket_path: str | None = None,
    ) -> ArcBoxBackend:
        """Create a self-managing ArcBoxBackend from sandbox config fields.

        The sandbox is created lazily on first :meth:`execute` (via the
        embedded :class:`_SandboxManager`) and destroyed on :meth:`close`.
        The consuming integration does not need to call the arcbox SDK
        directly — it only sets ``sandbox:`` in its config.

        Args:
            image: Guest image reference (e.g. a catalog template or
                ``docker:<ref>``). Must ship python3 + POSIX coreutils.
            vcpus: Per-sandbox vCPU allocation.
            mem_mib: Per-sandbox memory in MiB.
            network: Guest egress (NAT through the ArcBox host) — the
                pre-RFC-CORE-013 boolean; derived from the negotiated plan
                when ``network_policy`` is given instead.
            network_policy: Backend-neutral network policy (RFC-CORE-013);
                takes precedence over ``network``.
            workspace_root: Guest path used as the default command cwd.
            default_timeout: Fallback ``execute`` timeout in seconds.
            connect_timeout: Seconds to wait for sandbox creation/connect.
            idle_timeout_seconds: Daemon-side idle reaping deadline.
            min_free_bytes: Unused here (the ArcBox native headroom replaces
                the old pad-file + watermark workaround); kept for API
                compatibility with config-driven construction.
            api_url: Optional daemon URL (env fallback ``ARCBOX_API_URL``).
            api_key: Optional daemon credential (env fallback ``ARCBOX_API_KEY``).
            socket_path: Optional daemon Unix socket path.
        """
        # RFC-CORE-013: with a policy, the guest NIC is derived from the
        # negotiated plan; the legacy boolean stays for direct callers.
        if network_policy is not None:
            plan, _ = _negotiate_arcbox(network_policy)
            nic_enabled: bool = plan.nic_enabled
        else:
            nic_enabled = bool(network)
        manager = _SandboxManager(
            image=image,
            vcpus=vcpus,
            mem_mib=mem_mib,
            network=nic_enabled,
            workspace_root=workspace_root,
            connect_timeout=connect_timeout,
            idle_timeout_seconds=idle_timeout_seconds,
            api_url=api_url,
            api_key=api_key,
            socket_path=socket_path,
        )
        return cls(
            sandbox_id="",
            workspace_root=workspace_root,
            default_timeout=default_timeout,
            connect_timeout=connect_timeout,
            api_url=api_url,
            api_key=api_key,
            socket_path=socket_path,
            manager=manager,
            network_policy=network_policy,
        )

    @property
    def id(self) -> str:
        if self._manager is not None and not self._sandbox_id:
            self._sandbox_id = self._manager.ensure_sandbox()
        return self._sandbox_id

    @property
    def network_capabilities(self) -> NetworkCapabilities:
        """Hypervisor capability declaration (RFC-CORE-013 §5.5)."""
        return _ARCBOX_CAPABILITIES

    @property
    def network_posture(self) -> dict[str, object]:
        """Network enforcement ledger (RFC-CORE-013 §5.7) — honest facts.

        The guest NIC is all-or-nothing and loopback is guest-local
        (``loopback_reach: guest_only``); a written ``deny`` on a class the
        NIC makes reachable is reported as a gap (fatal under inferred
        strict).
        """
        _, posture = _negotiate_arcbox(self._network_policy_cfg)
        return posture.to_dict()

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        if self._manager is not None and not self._sandbox_id:
            self._sandbox_id = self._manager.ensure_sandbox()
            if isinstance(self._client, _SdkArcBoxClient):
                self._client.set_sandbox_id(self._sandbox_id)
        effective = self.default_timeout if timeout is None else int(timeout)
        result = self._client.run(command, cwd=self.workspace_root, timeout=effective)
        if result.error is not None:
            return ExecuteResponse(output=f"Error: {result.error}", exit_code=None)
        output = _merge_output(result.stdout, result.stderr)
        exit_code = result.exit_code
        if result.timed_out:
            # Timeout convention (docs/arcbox-backend.md §8): exit_code=124 + note text.
            note = f"Command exceeded timeout of {effective}s; the process group was killed."
            output = f"{output}\n{note}" if output else note
            exit_code = 124
        if result.truncated:
            output = f"{output}\n... (output truncated)" if output else "... (output truncated)"
        return ExecuteResponse(output=output, exit_code=exit_code, truncated=result.truncated)

    def free_space_bytes(self, path: str | None = None) -> int | None:
        """Available bytes at ``path`` (default: workspace root) inside the guest.

        One ``df -B1 -P`` round-trip. Returns ``None`` when the probe itself
        fails (guest down, unexpected output, missing coreutils) so callers
        can fail open — a broken probe must never block a turn. This method
        never raises.
        """
        if self._manager is not None and not self._sandbox_id:
            return None  # sandbox not yet created — no probe possible
        target = path or self.workspace_root
        try:
            result = self._client.run(
                f"df -B1 -P {shlex.quote(target)}",
                cwd=self.workspace_root,
                timeout=_FREE_SPACE_PROBE_TIMEOUT,
            )
            if result.error is not None or (result.exit_code not in (0, None)):
                logger.debug(
                    "ArcBox free-space probe failed on %s: %s",
                    self._sandbox_id,
                    result.error or result.stderr,
                )
                return None
            for line in (result.stdout or "").splitlines():
                fields = line.split()
                # POSIX df format: Filesystem 1B-blocks Used Available Use% Mounted-on
                if len(fields) >= 4 and fields[-1] == target:
                    try:
                        return int(fields[3])
                    except ValueError:
                        return None
            return None
        except Exception:  # noqa: BLE001 -- probe is best effort by contract
            logger.debug("ArcBox free-space probe errored on %s", self._sandbox_id, exc_info=True)
            return None

    def upload_files(self, files: Sequence[tuple[str, bytes]]) -> list[FileUploadResponse]:
        responses: list[FileUploadResponse] = []
        for path, data in files:
            if not path.startswith("/"):
                responses.append(FileUploadResponse(path=path, error=INVALID_PATH))
                continue
            try:
                self._client.write_bytes(path, data)
                responses.append(FileUploadResponse(path=path, error=None))
            except ArcBoxError as exc:
                logger.debug("ArcBox upload failed for %s: %s", path, exc)
                responses.append(FileUploadResponse(path=path, error=str(exc)))
        return responses

    def download_files(self, paths: Sequence[str]) -> list[FileDownloadResponse]:
        responses: list[FileDownloadResponse] = []
        for path in paths:
            if not path.startswith("/"):
                responses.append(FileDownloadResponse(path=path, content=None, error=INVALID_PATH))
                continue
            try:
                content = self._client.read_bytes(path)
                responses.append(FileDownloadResponse(path=path, content=content, error=None))
            except ArcBoxFileNotFoundError:
                responses.append(
                    FileDownloadResponse(path=path, content=None, error=FILE_NOT_FOUND)
                )
            except ArcBoxIsDirectoryError:
                responses.append(FileDownloadResponse(path=path, content=None, error=IS_DIRECTORY))
            except ArcBoxError as exc:
                logger.debug("ArcBox download failed for %s: %s", path, exc)
                responses.append(FileDownloadResponse(path=path, content=None, error=str(exc)))
        return responses

    def close(self) -> None:
        """Destroy the sandbox if this backend owns its lifecycle.

        In self-managed mode (created via :meth:`from_config`), the embedded
        :class:`_SandboxManager` kills the sandbox and closes the SDK client.
        In external mode (caller-injected ``sandbox_id``), this is a no-op —
        the caller owns the lifecycle.
        """
        if self._manager is not None:
            self._manager.close()
            self._sandbox_id = ""
