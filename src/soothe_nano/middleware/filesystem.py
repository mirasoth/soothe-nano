"""SootheFilesystemMiddleware -- surgical file operations."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from soothe_deepagents.backends.protocol import BackendProtocol
from soothe_deepagents.middleware.filesystem import FilesystemMiddleware

from soothe_nano.filesystem.discovery_hints import GLOB_TOOL_DESCRIPTION, GREP_TOOL_DESCRIPTION

if TYPE_CHECKING:
    from soothe_deepagents.middleware.filesystem import ApplyDiffSchema as ApplyDiffSchema

__all__ = [
    "ApplyDiffSchema",
    "SootheFilesystemMiddleware",
    "coerce_provider_safe_tool_message",
]
logger = logging.getLogger(__name__)


def __getattr__(name: str) -> Any:
    """Lazy-export `ApplyDiffSchema` so module import does not hard-fail early.

    Startup imports `SootheFilesystemMiddleware` only. Requiring
    `ApplyDiffSchema` at import time crashed environments that still had
    older soothe-deepagents installed even when the class was unused.
    """
    if name == "ApplyDiffSchema":
        try:
            from soothe_deepagents.middleware.filesystem import (
                ApplyDiffSchema,
            )
        except ImportError as exc:
            raise ImportError(_apply_diff_requirement_message()) from exc
        return ApplyDiffSchema
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _installed_deepagents_version() -> str:
    try:
        return version("soothe-deepagents")
    except PackageNotFoundError:
        return "unknown"


def _apply_diff_requirement_message() -> str:
    return (
        "Soothe filesystem tools require soothe-deepagents with "
        "ApplyDiffSchema / apply_diff support. "
        f"Installed soothe-deepagents version: {_installed_deepagents_version()}. "
        "Upgrade with: pip install -U soothe-deepagents"
    )


def _ensure_upstream_apply_diff_support() -> None:
    """Fail fast with a clear upgrade hint when apply_diff is unavailable."""
    filesystem_mod = getattr(FilesystemMiddleware, "__module__", "")
    try:
        from soothe_deepagents.middleware import filesystem as da_filesystem
    except ImportError as exc:
        raise ImportError(_apply_diff_requirement_message()) from exc

    if not hasattr(da_filesystem, "ApplyDiffSchema") or not hasattr(
        FilesystemMiddleware, "_create_apply_diff_tool"
    ):
        logger.warning(
            "Missing deepagents apply_diff support. %s", _apply_diff_requirement_message()
        )
        raise ImportError(f"{_apply_diff_requirement_message()} (module={filesystem_mod!r})")


# OpenAI-compatible chat APIs used by many Soothe providers (e.g. coding-plan) reject
# LangChain ``file`` / ``audio`` tool-result blocks. ``read_file`` on PDFs returns those.
_PROVIDER_SAFE_TOOL_BLOCK_TYPES = frozenset(
    {"text", "image", "image_url", "video", "video_url"},
)


def coerce_provider_safe_tool_message(
    message: ToolMessage | Command[Any],
) -> ToolMessage | Command[Any]:
    """Replace unsupported multimodal tool blocks with plain-text guidance.

    Deepagents ``read_file`` returns ``file`` blocks for PDFs and ``audio`` blocks for
    audio files. Providers that only accept ``text``, ``image_url``, and ``video*``
    then fail the next model turn with ``Invalid value: file``.

    Args:
        message: Tool result from filesystem middleware (or a Command wrapper).

    Returns:
        A copy of the message with unsafe blocks converted to text, or the original
        value when no conversion is needed.
    """
    if not isinstance(message, ToolMessage):
        return message

    blocks = message.content_blocks
    if not blocks:
        return message

    safe_blocks: list[dict[str, Any]] = []
    converted = False
    for block in blocks:
        block_type = block.get("type") if isinstance(block, dict) else None
        if block_type in _PROVIDER_SAFE_TOOL_BLOCK_TYPES:
            safe_blocks.append(block)
            continue

        converted = True
        path = message.additional_kwargs.get("read_file_path", "")
        mime = block.get("mime_type") if isinstance(block, dict) else None
        mime_part = f", mime_type={mime}" if mime else ""
        path_part = f" at {path}" if path else ""
        safe_blocks.append(
            {
                "type": "text",
                "text": (
                    "System reminder: read_file returned a document or media file"
                    f"{path_part} (block type={block_type!r}{mime_part}) that cannot be "
                    "sent inline to this chat model. Use goal attachment text, "
                    "run_command (e.g. pdftotext or a PDF parser), or paginated text "
                    "reads on extracted files instead of read_file on this path."
                ),
            }
        )

    if not converted:
        return message

    return message.model_copy(update={"content": safe_blocks})


class SootheFilesystemMiddleware(FilesystemMiddleware):
    """Filesystem middleware extended with ``apply_diff`` and workspace resolution.

    Adds unified-diff patch application on top of the base filesystem tools
    and resolves the active workspace from runtime state rather than a
    deprecated callable backend. Tool schemas, runtime injection, and path
    validation follow the standard deepagents patterns.

    Args:
        backup_enabled: Enable delete backups by default when callers omit an
            explicit ``backup`` flag.
        backup_dir: Workspace-relative or absolute backup directory.
        workspace_root: Root directory for workspace operations.
        workspace_backend_factory: Optional factory returning a backend for a
            given workspace path.
        **kwargs: Additional arguments forwarded to ``FilesystemMiddleware``.

    Example:
        mw = SootheFilesystemMiddleware(workspace_root="/path/to/ws")
    """

    def __init__(
        self,
        *,
        backup_enabled: bool = True,
        backup_dir: str | None = None,
        workspace_root: str | None = None,
        workspace_backend_factory: Callable[[str], BackendProtocol] | None = None,
        **kwargs,
    ) -> None:
        """Initialize the filesystem middleware and verify apply_diff support.

        Args:
            backup_enabled: Enable delete backups by default when callers omit
                an explicit ``backup`` flag.
            backup_dir: Custom backup directory.
            workspace_root: Workspace root directory for path resolution.
            workspace_backend_factory: Factory taking a workspace path and
                returning a ``BackendProtocol`` for thread workspace resolution.
            **kwargs: Forwarded to ``FilesystemMiddleware``.
        """
        from soothe_nano.workspace.workspace_paths import WORKSPACE_BACKUP_DIR

        _ensure_upstream_apply_diff_support()
        custom_descriptions = dict(kwargs.pop("custom_tool_descriptions", None) or {})
        custom_descriptions.setdefault("glob", GLOB_TOOL_DESCRIPTION)
        custom_descriptions.setdefault("grep", GREP_TOOL_DESCRIPTION)
        kwargs["custom_tool_descriptions"] = custom_descriptions
        kwargs.setdefault(
            "tools",
            [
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
            ],
        )
        kwargs.setdefault("large_tool_results_prefix", ".soothe/large_tool_results")
        kwargs.setdefault("conversation_history_prefix", ".soothe/conversation_history")
        super().__init__(**kwargs)
        if not any(getattr(tool, "name", None) == "apply_diff" for tool in self.tools):
            raise ImportError(_apply_diff_requirement_message())

        self._backup_enabled = backup_enabled
        configured = (backup_dir or "").strip() or WORKSPACE_BACKUP_DIR
        self._backup_dir = configured
        self._workspace_root = workspace_root
        self._workspace_backend_factory = workspace_backend_factory

    def _resolved_delete_backup_dir(self) -> str:
        """Return backup_dir path suitable for the current backend mode."""
        from pathlib import Path

        from soothe_nano.workspace.workspace_paths import WorkspacePaths

        cwd = getattr(self.backend, "cwd", None)
        if self._workspace_root is None and cwd is None:
            # No backend cwd and no configured root: keep the configured dir as-is.
            path = Path(self._backup_dir)
            return str(path) if path.is_absolute() else self._backup_dir

        return WorkspacePaths(cwd if cwd is not None else self._workspace_root).resolve_backup_dir(
            self._backup_dir,
            backend=self.backend,
        )

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        """Inject delete backup defaults, then coerce provider-safe results."""
        request = self._request_with_default_backup_dir(request)
        result = super().wrap_tool_call(request, handler)
        return coerce_provider_safe_tool_message(result)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        """Async variant of delete backup defaults + provider-safe coercion."""
        request = self._request_with_default_backup_dir(request)
        result = await super().awrap_tool_call(request, handler)
        return coerce_provider_safe_tool_message(result)

    def _request_with_default_backup_dir(self, request: ToolCallRequest) -> ToolCallRequest:
        tool_call = getattr(request, "tool_call", None)
        if not isinstance(tool_call, dict) or tool_call.get("name") != "delete":
            return request
        args = tool_call.get("args")
        if not isinstance(args, dict):
            return request
        defaults: dict[str, Any] = {}
        if args.get("backup") is None:
            defaults["backup"] = self._backup_enabled
        if args.get("backup_dir") is None:
            defaults["backup_dir"] = self._resolved_delete_backup_dir()
        if not defaults:
            return request
        modified = {**tool_call, "args": {**args, **defaults}}
        return request.override(tool_call=modified)

    def _get_backend(self, runtime: ToolRuntime | None = None) -> BackendProtocol:
        """Get backend, resolving the effective stream workspace when available.

        Args:
            runtime: Tool runtime with config/state containing potential thread workspace.

        Returns:
            BackendProtocol instance for the effective workspace.
        """
        from soothe_nano.workspace.workspace_filesystem import WorkspaceBackendRegistry
        from soothe_nano.workspace.workspace_policy import WorkspaceResolver

        workspace = WorkspaceResolver.resolve_tool_execution(
            runtime=runtime,
            fallback=self._workspace_root,
            use_langgraph_config=True,
        )
        if workspace is None:
            return self.backend

        ws_str = str(workspace)
        if self._workspace_backend_factory is not None:
            return self._workspace_backend_factory(ws_str)

        virtual_mode = bool(getattr(self.backend, "virtual_mode", False))
        max_mb = 10
        if runtime is not None and isinstance(getattr(runtime, "config", None), dict):
            configurable = runtime.config.get("configurable") or {}
            if isinstance(configurable, dict):
                soothe_config = configurable.get("soothe_config")
                if soothe_config is not None:
                    from soothe_nano.workspace.workspace_paths import WorkspacePaths

                    paths = WorkspacePaths.from_config(soothe_config)
                    virtual_mode = paths.virtual_mode
                    max_mb = paths.max_file_size_mb

        return WorkspaceBackendRegistry.get(
            workspace,
            virtual_mode=virtual_mode,
            max_file_size_mb=max_mb,
        )
