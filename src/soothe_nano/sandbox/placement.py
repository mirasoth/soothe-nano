"""Tool placement model for sandbox mode (docs/arcbox-backend.md §7).

Every tool active under a sandbox backend gets a placement:

- ``protocol``: FS primitive — served by the middleware over the backend.
- ``guest``: semantics migrated to guest commands (shell group; rerouted
  by the shell executor).
- ``shuttle``: byte shuttle — arguments pointing at guest paths are
  downloaded to a host temp dir, the original implementation runs
  host-side, results are uploaded back and temp paths are remapped.
- ``host``: no workspace coupling — runs as-is.
- ``deny``: fail-closed — not registered (build error or drop per
  ``sandbox.on_deny``).

Resolution order: config ``placement_overrides`` > explicit tool
declaration (``@tool(placement=...)`` / ``ToolMeta.placement``) > default
derivation table (registry category/outcome_type) > ``deny`` (registry
miss).
"""

from __future__ import annotations

import functools
import inspect
import logging
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_type_hints

logger = logging.getLogger(__name__)

PLACEMENT_PROTOCOL = "protocol"
PLACEMENT_GUEST = "guest"
PLACEMENT_SHUTTLE = "shuttle"
PLACEMENT_HOST = "host"
PLACEMENT_DENY = "deny"
VALID_PLACEMENTS = frozenset(
    {PLACEMENT_PROTOCOL, PLACEMENT_GUEST, PLACEMENT_SHUTTLE, PLACEMENT_HOST, PLACEMENT_DENY}
)

DEFAULT_SHUTTLE_MAX_BYTES = 32 * 1024 * 1024

_FS_PRIMITIVE_NAMES = frozenset(
    {
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "file_info",
        "edit_lines",
        "insert_lines",
        "delete_lines",
        "apply_diff",
    }
)
_SHELL_TOOL_NAMES = frozenset(
    {"run_command", "run_python", "run_background", "tail_background_log", "kill_process"}
)

HOST_INFRA_TOOL_NAMES = frozenset(
    {
        # Catalog/listing tools: pure metadata over the host tool registry —
        # no filesystem or execution reach.
        "search_tools",
        "search_skills",
        "invoke_skill",
        "search_mcp_tools",
        "mcp_resources_list",
        "mcp_resources_read",
    }
)

_FALLBACK_PATH_ARG_KEYS = ("path", "file_path", "filepath", "filename")


@dataclass(frozen=True, slots=True)
class ToolPlacementReport:
    """Build-time placement decisions, for logs and test assertions."""

    placements: dict[str, str] = field(default_factory=dict)
    dropped: tuple[str, ...] = ()


def resolve_placement(
    tool_name: str,
    *,
    tool: Any = None,
    config: Any = None,
) -> str:
    """Resolve the placement for one tool (precedence per module docstring)."""
    # RFC-CORE-013: the sandbox block lives under ``security.sandbox``.
    override = (
        getattr(
            getattr(getattr(config, "security", None), "sandbox", None), "placement_overrides", None
        )
        or {}
    )
    if tool_name in override:
        return str(override[tool_name])

    declared = getattr(tool, "_tool_placement", None)
    if declared is None:
        from soothe_nano.tools.metadata import TOOL_REGISTRY

        meta = TOOL_REGISTRY.get(tool_name)
        declared = getattr(meta, "placement", None)
    if declared is not None:
        return str(declared)

    if tool_name in _FS_PRIMITIVE_NAMES:
        return PLACEMENT_PROTOCOL
    if tool_name in _SHELL_TOOL_NAMES:
        return PLACEMENT_GUEST
    if tool_name in HOST_INFRA_TOOL_NAMES:
        return PLACEMENT_HOST

    from soothe_nano.tools.metadata import TOOL_REGISTRY

    meta = TOOL_REGISTRY.get(tool_name)
    if meta is None:
        # Fail-closed: unregistered custom / MCP / plugin tools (§7.5.5).
        return PLACEMENT_DENY
    outcome = getattr(meta, "outcome_type", None) or ""
    if outcome == "code_exec":
        return PLACEMENT_GUEST
    if outcome in ("file_read", "file_write"):
        return PLACEMENT_SHUTTLE
    return PLACEMENT_HOST


def _shuttle_path_arg_keys(tool_name: str, args: dict[str, Any]) -> tuple[str, ...]:
    from soothe_nano.tools.metadata import TOOL_REGISTRY

    meta = TOOL_REGISTRY.get(tool_name)
    keys = tuple(getattr(meta, "path_arg_keys", ()) or ()) or _FALLBACK_PATH_ARG_KEYS
    return tuple(k for k in keys if k in args and isinstance(args[k], str) and args[k])


def _writes_back(tool_name: str) -> bool:
    from soothe_nano.tools.metadata import TOOL_REGISTRY

    meta = TOOL_REGISTRY.get(tool_name)
    return (getattr(meta, "outcome_type", None) or "") == "file_write"


def _reverse_map(output: str, mapping: dict[str, str]) -> str:
    """Replace host temp paths in tool output with the guest paths they mirror."""
    for tmp_path, vm_path in mapping.items():
        output = output.replace(tmp_path, vm_path)
    return output


class _ShuttleCall:
    """One shuttle invocation: download path args, then remap / upload back.

    Used by both ``StructuredTool`` (``func``) and custom ``BaseTool``
    subclasses (``_run`` / ``_arun``). ``prepare`` rewrites ``kwargs`` in place
    to point at host temp copies; ``finalize`` remaps leaked temp paths, uploads
    ``file_write`` outcomes, and removes the temp dir. Callers must remove
    ``tmp_dir`` themselves if ``prepare`` or the wrapped call raises.
    """

    def __init__(self, tool_name: str, *, backend: Any, max_bytes: int) -> None:
        self.tool_name = tool_name
        self.backend = backend
        self.max_bytes = max_bytes
        self.mapping: dict[str, str] = {}
        self.path_args: tuple[str, ...] = ()
        self.tmp_dir = tempfile.mkdtemp(prefix="soothe-shuttle-")

    def prepare(self, kwargs: dict[str, Any]) -> None:
        """Download each guest path arg into a host temp copy (§7.5.6 steps 1-3)."""
        self.path_args = _shuttle_path_arg_keys(self.tool_name, kwargs)
        for key in self.path_args:
            vm_path = kwargs[key]
            downloads = self.backend.download_files([vm_path])
            entry = downloads[0]
            if entry.error is not None:
                raise RuntimeError(f"shuttle download failed for {vm_path!r}: {entry.error}")
            content = entry.content or b""
            if len(content) > self.max_bytes:
                raise RuntimeError(
                    f"shuttle transfer for {vm_path!r} exceeds sandbox.max_shuttle_bytes "
                    f"({len(content)} > {self.max_bytes})"
                )
            host_path = str(Path(self.tmp_dir) / Path(vm_path).name)
            Path(host_path).write_bytes(content)
            self.mapping[host_path] = vm_path
            kwargs[key] = host_path

    def finalize(self, result: Any, kwargs: dict[str, Any]) -> Any:
        """Remap leaked temp paths, upload writes, then clean up (§7.5.6 steps 4-6)."""
        try:
            if isinstance(result, str):
                result = _reverse_map(result, self.mapping)
            if _writes_back(self.tool_name):
                for key in self.path_args:
                    host_path = kwargs[key]
                    vm_path = self.mapping.get(host_path)
                    if vm_path is None:
                        continue
                    uploads = self.backend.upload_files([(vm_path, Path(host_path).read_bytes())])
                    if uploads[0].error is not None:
                        raise RuntimeError(
                            f"shuttle upload failed for {vm_path!r}: {uploads[0].error}"
                        )
            return result
        finally:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)


def _shuttle_max_bytes(config: Any) -> int:
    """Resolve the per-transfer byte cap from sandbox config."""
    return int(
        getattr(
            getattr(getattr(config, "security", None), "sandbox", None),
            "max_shuttle_bytes",
            None,
        )
        or DEFAULT_SHUTTLE_MAX_BYTES
    )


def _wrap_structured_tool(tool: Any, *, backend: Any, max_bytes: int) -> Any:
    """Wrap a ``StructuredTool`` by replacing its ``func`` with a shuttled one."""
    original_func = tool.func

    def _shuttled(**kwargs: Any) -> Any:
        call = _ShuttleCall(tool.name, backend=backend, max_bytes=max_bytes)
        try:
            call.prepare(kwargs)
            result = original_func(**kwargs)
        except BaseException:
            shutil.rmtree(call.tmp_dir, ignore_errors=True)
            raise
        return call.finalize(result, kwargs)

    return tool.__class__(
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema,
        func=_shuttled,
    )


def _bind_shuttle_signature(wrapper: Any, original: Any) -> None:
    """Keep injected-arg detection intact on an overridden ``_run``/``_arun``.

    ``functools.wraps`` copies the original's raw ``__annotations__``, which are
    strings under ``from __future__ import annotations``. LangChain resolves
    those using the *wrapper's* module globals, where the referenced types may
    not exist, so ``InjectedToolArg`` params would silently stop being injected.
    Pin a signature whose annotations are fully resolved (live) objects, so no
    further string resolution is needed.
    """
    try:
        hints = get_type_hints(original, include_extras=True)
    except (NameError, TypeError, AttributeError):  # pragma: no cover - defensive
        return
    sig = inspect.signature(original)
    params = [
        p.replace(annotation=hints.get(p.name, p.annotation)) for p in sig.parameters.values()
    ]
    wrapper.__signature__ = sig.replace(
        parameters=params,
        return_annotation=hints.get("return", sig.return_annotation),
    )
    wrapper.__annotations__ = hints


def _wrap_base_tool(tool: Any, *, backend: Any, max_bytes: int) -> Any:
    """Wrap a custom ``BaseTool`` subclass by shuttling its ``_run`` / ``_arun``.

    Returns a ``model_copy`` so custom fields, ``args_schema``, injected-arg
    detection, and both sync and async entrypoints are preserved. Method
    wrappers keep the original signatures (including ``InjectedToolArg``
    annotations) intact so the tool's schema and runtime injection are unchanged.
    """
    # Compute the injected-arg set from the original methods before copying, so
    # the copy inherits the correct cached value even if it is never recomputed.
    _ = tool._injected_args_keys

    original_run = tool._run
    original_arun = tool._arun
    tool_name = tool.name

    def _shuttle_kwargs(kwargs: dict[str, Any]) -> _ShuttleCall:
        call = _ShuttleCall(tool_name, backend=backend, max_bytes=max_bytes)
        try:
            call.prepare(kwargs)
        except BaseException:
            shutil.rmtree(call.tmp_dir, ignore_errors=True)
            raise
        return call

    @functools.wraps(original_run)
    def _shuttled_run(*args: Any, **kwargs: Any) -> Any:
        call = _shuttle_kwargs(kwargs)
        try:
            result = original_run(*args, **kwargs)
        except BaseException:
            shutil.rmtree(call.tmp_dir, ignore_errors=True)
            raise
        return call.finalize(result, kwargs)

    @functools.wraps(original_arun)
    async def _shuttled_arun(*args: Any, **kwargs: Any) -> Any:
        call = _shuttle_kwargs(kwargs)
        try:
            result = await original_arun(*args, **kwargs)
        except BaseException:
            shutil.rmtree(call.tmp_dir, ignore_errors=True)
            raise
        return call.finalize(result, kwargs)

    _bind_shuttle_signature(_shuttled_run, original_run)
    _bind_shuttle_signature(_shuttled_arun, original_arun)

    wrapped = tool.model_copy(deep=False)
    wrapped._run = _shuttled_run
    wrapped._arun = _shuttled_arun
    return wrapped


def wrap_shuttle_tool(
    tool: Any,
    *,
    backend: Any,
    config: Any = None,
) -> Any:
    """Wrap a tool for ``shuttle`` placement (§7.5.6).

    Path arguments (per ``ToolMeta.path_arg_keys``) are downloaded from the
    guest backend into a per-call host temp dir, the original implementation
    runs on the copies, ``file_write`` outcomes are uploaded back, and every
    host temp path that leaks into the result is remapped to the guest path.
    Supports ``StructuredTool`` and custom ``BaseTool`` subclasses; other
    values pass through unchanged with a warning.
    """
    from langchain_core.tools import BaseTool, StructuredTool

    if not isinstance(tool, BaseTool):
        logger.warning(
            "[Init] Shuttle placement not supported for %r (%s); running host-side",
            getattr(tool, "name", tool),
            type(tool).__name__,
        )
        return tool

    max_bytes = _shuttle_max_bytes(config)
    if isinstance(tool, StructuredTool):
        return _wrap_structured_tool(tool, backend=backend, max_bytes=max_bytes)
    return _wrap_base_tool(tool, backend=backend, max_bytes=max_bytes)
