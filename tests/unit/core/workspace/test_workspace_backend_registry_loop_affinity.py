"""Loop affinity of `WorkspaceBackendRegistry`.

A `NormalizedPathBackend` owns a `FileEditLockRegistry` whose `asyncio.Lock`
objects bind to the event loop that first contends on them. Hosts that run one
event loop per worker thread (flowjet's isolation pool) must therefore never
receive the same backend from two loops.
"""

from __future__ import annotations

import asyncio
import gc
import threading
import weakref
from pathlib import Path
from typing import Any

import pytest

from soothe_nano.workspace.workspace_filesystem import WorkspaceBackendRegistry


@pytest.fixture(autouse=True)
def _clear_registry() -> Any:
    WorkspaceBackendRegistry.clear()
    yield
    WorkspaceBackendRegistry.clear()


def _run_on_new_loop(fn: Any) -> Any:
    """Run *fn* on a fresh event loop in a dedicated thread and return its result."""
    box: dict[str, Any] = {}

    def _target() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            box["value"] = loop.run_until_complete(fn())
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
            box["error"] = exc
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    thread = threading.Thread(target=_target)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "loop thread did not finish"
    if "error" in box:
        raise box["error"]
    return box["value"]


def _edit_locks(backend: Any) -> Any:
    """Reach the deepagents `FileEditLockRegistry` behind a workspace backend."""
    return backend._fs._local_fs._backend.edit_locks


async def _contend_path_lock(locks: Any, path: str) -> None:
    """Contend on one per-path edit lock so it binds to the running loop.

    ``asyncio.Lock`` only consults ``_get_loop()`` on the contended path, and
    the registry meta-lock never contends (its critical section has no
    ``await``), so the per-path lock is what carries the loop binding.
    """
    held = asyncio.Event()

    async def _hold() -> None:
        async with locks.acquire(path):
            held.set()
            await asyncio.sleep(0.05)

    async def _wait() -> None:
        await held.wait()
        async with locks.acquire(path):
            pass

    await asyncio.gather(_hold(), _wait())


def test_get_returns_a_distinct_backend_per_event_loop(tmp_path: Path) -> None:
    async def _get() -> Any:
        return WorkspaceBackendRegistry.get(tmp_path)

    first = _run_on_new_loop(_get)
    second = _run_on_new_loop(_get)

    assert first is not second


def test_get_is_stable_within_one_loop(tmp_path: Path) -> None:
    async def _get_twice() -> tuple[Any, Any]:
        return (
            WorkspaceBackendRegistry.get(tmp_path),
            WorkspaceBackendRegistry.get(tmp_path),
        )

    first, second = _run_on_new_loop(_get_twice)

    assert first is second


def test_get_without_a_running_loop_shares_one_store(tmp_path: Path) -> None:
    first = WorkspaceBackendRegistry.get(tmp_path)
    second = WorkspaceBackendRegistry.get(tmp_path)

    assert first is second


def test_shared_backend_locks_break_on_a_second_loop(tmp_path: Path) -> None:
    """The hazard the registry guards against: one backend, two loops."""

    async def _bind_first_loop() -> Any:
        backend = WorkspaceBackendRegistry.get(tmp_path)
        await _contend_path_lock(_edit_locks(backend), "shared.txt")
        return backend

    backend = _run_on_new_loop(_bind_first_loop)

    async def _reuse_on_second_loop() -> None:
        await _contend_path_lock(_edit_locks(backend), "shared.txt")

    with pytest.raises(RuntimeError, match="bound to a different event loop"):
        _run_on_new_loop(_reuse_on_second_loop)


def test_registry_backends_survive_a_loop_change(tmp_path: Path) -> None:
    """Each loop contends on its own locks; no cross-loop binding error."""

    async def _contend_on_this_loop() -> None:
        backend = WorkspaceBackendRegistry.get(tmp_path)
        await _contend_path_lock(_edit_locks(backend), "same-path.txt")

    _run_on_new_loop(_contend_on_this_loop)
    _run_on_new_loop(_contend_on_this_loop)


def test_clear_drops_every_loop_store(tmp_path: Path) -> None:
    async def _get() -> Any:
        return WorkspaceBackendRegistry.get(tmp_path)

    before = _run_on_new_loop(_get)
    WorkspaceBackendRegistry.clear()
    after = _run_on_new_loop(_get)

    assert before is not after


def test_loop_stores_are_released_with_their_loop(tmp_path: Path) -> None:
    async def _get() -> Any:
        return WorkspaceBackendRegistry.get(tmp_path)

    loop_ref: list[weakref.ref[Any]] = []

    def _target() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_get())
            loop_ref.append(weakref.ref(loop))
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    thread = threading.Thread(target=_target)
    thread.start()
    thread.join(timeout=30)

    gc.collect()
    assert loop_ref and loop_ref[0]() is None
    assert not WorkspaceBackendRegistry._loop_backends
