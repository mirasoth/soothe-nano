"""Regression tests for SharedCheckpointerPool setup coordination and shutdown."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from soothe_nano.persistence import shared_checkpointer_pool as pool_module
from soothe_nano.persistence.shared_checkpointer_pool import SharedCheckpointerPool


@pytest.fixture(autouse=True)
def _reset_globals() -> None:
    pool_module._shared_checkpointer_pool = None
    pool_module._checkpointer_setup_done = False
    pool_module._setup_waiter = None
    pool_module._setup_error = None
    yield
    pool_module._shared_checkpointer_pool = None
    pool_module._checkpointer_setup_done = False
    pool_module._setup_waiter = None
    pool_module._setup_error = None


class _Cursor:
    async def execute(self, *args: object) -> None:
        return None

    async def __aenter__(self) -> _Cursor:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class _Connection:
    def __init__(self) -> None:
        self._cursor = _Cursor()

    async def set_autocommit(self, value: bool) -> None:  # noqa: ARG002
        return None

    def cursor(self) -> _Cursor:
        return self._cursor

    async def __aenter__(self) -> _Connection:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class _FakePool:
    def __init__(self) -> None:
        self.connection_instance = _Connection()

    def connection(self) -> _Connection:
        return self.connection_instance


@pytest.mark.asyncio
async def test_waiters_propagate_setup_failure() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def failing_setup() -> None:
        started.set()
        await release.wait()
        msg = "schema init failed"
        raise RuntimeError(msg)

    async def leader() -> Exception | None:
        try:
            await SharedCheckpointerPool.setup_checkpointer(
                _FakePool(),  # type: ignore[arg-type]
                failing_setup,  # type: ignore[arg-type]
            )
        except Exception as exc:
            return exc
        return None

    leader_task = asyncio.create_task(leader())
    await asyncio.wait_for(started.wait(), timeout=5)

    async def waiter() -> Exception | None:
        try:
            await SharedCheckpointerPool.setup_checkpointer(
                _FakePool(),  # type: ignore[arg-type]
                AsyncMock(),  # type: ignore[arg-type]
            )
        except Exception as exc:
            return exc
        return None

    waiter_task = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    release.set()

    waiter_error = await asyncio.wait_for(waiter_task, timeout=5)
    assert isinstance(waiter_error, RuntimeError)
    assert "Shared checkpointer setup failed" in str(waiter_error)
    assert isinstance(waiter_error.__cause__, RuntimeError)
    assert "schema init failed" in str(waiter_error.__cause__)
    assert isinstance(await asyncio.wait_for(leader_task, timeout=5), RuntimeError)


@pytest.mark.asyncio
async def test_successful_setup_unblocks_waiters() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def setup() -> None:
        started.set()
        await release.wait()

    leader_task = asyncio.create_task(
        SharedCheckpointerPool.setup_checkpointer(
            _FakePool(),  # type: ignore[arg-type]
            setup,  # type: ignore[arg-type]
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)

    waiter_task = asyncio.create_task(
        SharedCheckpointerPool.setup_checkpointer(
            _FakePool(),  # type: ignore[arg-type]
            AsyncMock(),  # type: ignore[arg-type]
        )
    )
    await asyncio.sleep(0)
    release.set()

    await asyncio.wait_for(leader_task, timeout=5)
    await asyncio.wait_for(waiter_task, timeout=5)


@pytest.mark.asyncio
async def test_close_shared_instance_closes_pool() -> None:
    pool = MagicMock()
    pool.closed = False
    pool.close = AsyncMock()
    pool_module._shared_checkpointer_pool = pool
    pool_module._checkpointer_setup_done = True

    await SharedCheckpointerPool.close_shared_instance()

    pool.close.assert_awaited_once()
    assert pool_module._shared_checkpointer_pool is None
    assert pool_module._checkpointer_setup_done is False
