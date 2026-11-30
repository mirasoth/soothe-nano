"""Tests for tool result disk storage middleware."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from soothe_nano.middleware.tool_result_size import (
    ToolResultStorageMiddleware,
    cleanup_stale_tool_results,
)


def _request(state: dict | None, messages: list | None = None) -> MagicMock:
    req = MagicMock()
    req.state = state if state is not None else {}
    req.messages = messages or []
    return req


@pytest.mark.asyncio
async def test_resolve_session_id_prefers_state_thread_id() -> None:
    mw = ToolResultStorageMiddleware(workspace_root=".", session_id="static")
    req = _request({"thread_id": "thread-42", "loop_id": "loop-1"})
    assert mw._resolve_session_id(req) == "thread-42"

    req_loop_only = _request({"loop_id": "loop-1"})
    assert mw._resolve_session_id(req_loop_only) == "loop-1"

    req_empty = _request({})
    assert mw._resolve_session_id(req_empty) == "static"

    req_bad_state = MagicMock()
    req_bad_state.state = None
    assert mw._resolve_session_id(req_bad_state) == "static"


def test_cleanup_stale_tool_results_removes_old_files(tmp_path: Path) -> None:
    root = tmp_path
    session_dir = root / ".soothe" / "tool-results" / "session-1"
    session_dir.mkdir(parents=True)
    old_file = session_dir / "old.txt"
    new_file = session_dir / "new.txt"
    old_file.write_text("x", encoding="utf-8")
    new_file.write_text("y", encoding="utf-8")

    now = time.time()
    old_ts = now - 30 * 86400
    os.utime(old_file, (old_ts, old_ts))

    removed = cleanup_stale_tool_results(root, retention_days=7, now=now)
    assert removed == 1
    assert not old_file.exists()
    assert new_file.exists()


def test_cleanup_stale_tool_results_disabled_and_missing_root(tmp_path: Path) -> None:
    assert cleanup_stale_tool_results(tmp_path, retention_days=0) == 0
    assert cleanup_stale_tool_results(tmp_path / "missing", retention_days=7) == 0


@pytest.mark.asyncio
async def test_retention_sweep_runs_once_and_offloop() -> None:
    mw = ToolResultStorageMiddleware(workspace_root=".", retention_days=7)
    assert mw._retention_swept is False

    calls: list[tuple[Path, int]] = []

    async def fake_to_thread(fn, *args):  # noqa: ANN001, ANN202
        calls.append((args[0], args[1]))
        return 0

    import asyncio

    orig_to_thread = asyncio.to_thread
    asyncio.to_thread = fake_to_thread
    try:
        await mw._maybe_sweep_retention_once()
        await mw._maybe_sweep_retention_once()
    finally:
        asyncio.to_thread = orig_to_thread

    assert calls == [(Path("."), 7)]


@pytest.mark.asyncio
async def test_awrap_tool_call_persists_with_state_session_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mw = ToolResultStorageMiddleware(
        workspace_root=str(tmp_path),
        persist_threshold=10,
        preview_chars=5,
    )
    req = _request({"thread_id": "thread-9"})

    handler = AsyncMock()
    tool_message = MagicMock()
    tool_message.content = "x" * 500
    type(tool_message).__name__ = "ToolMessage"
    handler.return_value = tool_message

    from langchain_core.messages import ToolMessage

    real_message = ToolMessage(content="y" * 500, tool_call_id="call-1", name="read_file")
    handler.return_value = real_message

    monkeypatch.setattr(
        "soothe_nano.middleware.tool_result_size.is_persisted_content", lambda c: False
    )

    async def fake_maybe(msg, sid, root, threshold, preview):  # noqa: ANN001, ANN202
        fake_maybe.last_sid = sid  # type: ignore[attr-defined]
        return msg

    monkeypatch.setattr(
        "soothe_nano.middleware.tool_result_size.amaybe_persist_tool_result",
        fake_maybe,
    )

    await mw.awrap_tool_call(req, handler)
    assert fake_maybe.last_sid == "thread-9"  # type: ignore[attr-defined]
