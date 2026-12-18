"""Phase 2 review regressions: workspace boundaries, transfer caps, guard purity, builder paths."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from soothe_nano.config.models import SecurityConfig
from soothe_nano.filesystem.exceptions import FilesystemError, PathTraversalError
from soothe_nano.filesystem.local import LocalFilesystem
from soothe_nano.protocols.operation_security import (
    OperationSecurityContext,
    OperationSecurityRequest,
)
from soothe_nano.security.operation_guard import WorkspaceToolOperationSecurity
from soothe_nano.workspace.workspace_filesystem import NormalizedPathBackend


def test_virtual_mode_host_root_absolute_path_escape_is_blocked(tmp_path: Path) -> None:
    """A real host-root absolute must not escape a virtual-mode workspace."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")

    fs = LocalFilesystem(workspace=ws, virtual_mode=True)
    with pytest.raises(PathTraversalError):
        fs.read(str(secret))
    with pytest.raises(PathTraversalError):
        fs.read_bytes_bounded(str(secret))
    with pytest.raises(PathTraversalError):
        fs.write_bytes_atomic(str(secret), b"overwrite")

    backend = NormalizedPathBackend(root_dir=ws, virtual_mode=True)
    with pytest.raises(PathTraversalError):
        backend.resolve_os_path(str(secret))
    blocked_read = backend.read(str(secret))
    assert blocked_read.error

    assert secret.read_text(encoding="utf-8") == "TOP SECRET"


def test_bulk_download_uses_size_cap_and_workspace_boundary(tmp_path: Path) -> None:
    """download_files rejects oversized and out-of-workspace files before returning bytes."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "ok.bin").write_bytes(b"hello")
    (ws / "big.bin").write_bytes(b"x" * (1024 * 1024 + 1))
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"secret")

    backend = NormalizedPathBackend(root_dir=ws, virtual_mode=True, max_file_size_mb=1)
    responses = backend.download_files(["ok.bin", "big.bin", str(outside)])

    assert responses[0].error is None
    assert responses[0].content == b"hello"
    assert responses[1].content is None
    assert responses[1].error and "too large" in responses[1].error
    assert responses[2].content is None
    assert responses[2].error


def test_bulk_upload_is_atomic_and_respects_cap(tmp_path: Path) -> None:
    """upload_files writes via the locked atomic primitive and rejects oversized input."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    backend = NormalizedPathBackend(root_dir=ws, virtual_mode=True, max_file_size_mb=1)

    ok = backend.upload_files([("new/data.bin", b"payload")])
    assert ok[0].error is None
    assert (ws / "new" / "data.bin").read_bytes() == b"payload"

    too_big = backend.upload_files([("big.bin", b"x" * (1024 * 1024 + 1))])
    assert too_big[0].error and "too large" in too_big[0].error
    assert not (ws / "big.bin").exists()

    outside = tmp_path / "outside.bin"
    escaped = backend.upload_files([(str(outside), b"escaped")])
    assert escaped[0].error
    assert not outside.exists()


def test_operation_guard_evaluate_is_stateless(tmp_path: Path) -> None:
    """Per-call whitelists must not leak through shared guard instance state."""
    guard = WorkspaceToolOperationSecurity()

    def evaluate(whitelist: list[str]) -> str:
        context = OperationSecurityContext(
            workspace=str(tmp_path),
            security_config=SimpleNamespace(whitelist_commands_bypass=whitelist),
        )
        request = OperationSecurityRequest(
            action_type="tool_call",
            tool_name="run_command",
            operation_kind="shell_execute",
            command="rm -rf /",
        )
        return guard.evaluate(request, context).verdict

    assert evaluate([r"rm\s+-rf\s+/"]) == "allow"
    assert evaluate([]) == "deny"
    assert not hasattr(guard, "_command_whitelist_patterns")


@pytest.mark.parametrize(
    "path",
    [
        "/Users/someone/.ssh/id_rsa",
        "/tmp/secret.txt",
        "/var/log/system.log",
        "/home/u/private.txt",
    ],
)
def test_sensitive_host_root_paths_are_covered(path: str, tmp_path: Path) -> None:
    """Host-root home/temp trees are covered by the sensitive-path rule."""
    guard = WorkspaceToolOperationSecurity()
    context = OperationSecurityContext(
        workspace="/workspace", security_config=SecurityConfig(allow_paths_outside_workspace=False)
    )
    request = OperationSecurityRequest(
        action_type="tool_call",
        tool_name="read_file",
        operation_kind="filesystem_read",
        target_path=path,
    )
    decision = guard.evaluate(request, context)
    assert decision.rule_id == "filesystem.sensitive_system_path"


def test_builder_requires_explicit_root_and_never_empty_session_bucket(tmp_path: Path) -> None:
    """Storage never falls back to CWD or a shared empty session bucket."""
    from soothe_nano.config import SootheConfig
    from soothe_nano.middleware import build_soothe_middleware_stack

    config = SootheConfig()
    config.filesystem_middleware.workspace_root = str(tmp_path)

    stack = build_soothe_middleware_stack(config, policy=None, session_id="session-1")
    storage = next(mw for mw in stack if mw.name == "ToolResultStorageMiddleware")
    assert storage._workspace_root == str(tmp_path)
    assert storage._session_id == "session-1"

    config.filesystem_middleware.workspace_root = None
    stack = build_soothe_middleware_stack(config, policy=None, session_id="session-1")
    assert not any(mw.name == "ToolResultStorageMiddleware" for mw in stack)

    config.filesystem_middleware.workspace_root = str(tmp_path)
    fallback = build_soothe_middleware_stack(config, policy=None)
    storage = next(mw for mw in fallback if mw.name == "ToolResultStorageMiddleware")
    request = SimpleNamespace(state={})
    assert storage._storage_session_id(request)
    assert storage._storage_session_id(request) == storage._storage_session_id(request)


def test_local_read_line_window_contract(tmp_path: Path) -> None:
    """Local and workspace backends agree on line-based offset/limit."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "lines.txt").write_text("a\nb\nc\nd\n", encoding="utf-8")

    local = LocalFilesystem(workspace=ws, virtual_mode=True)
    result = local.read("lines.txt", offset=1, limit=2)
    assert result.file_data is not None
    assert result.file_data["content"] == "b\nc\n"

    with pytest.raises(FilesystemError):
        local.read("lines.txt", offset=10)
