"""Unit tests for PostgresPoolRegistry pool opening."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from soothe_nano.config import SootheConfig
from soothe_nano.persistence.postgres_pool_registry import PostgresPoolRegistry


def test_open_all_reopens_when_pools_registered_after_first_call() -> None:
    """An empty pool dict must not satisfy the already-open fast path."""
    registry = PostgresPoolRegistry(SootheConfig())
    registry._opened = True
    registry._pools = {}
    pool = MagicMock(closed=False)
    registry._open_pool = AsyncMock(return_value=pool)  # type: ignore[method-assign]

    async def _run() -> None:
        with (
            patch(
                "soothe_nano.persistence.postgres_provisioning.PostgresProvisioning."
                "ensure_databases_async",
                new=AsyncMock(),
            ),
        ):
            await registry.open_all()

    asyncio.run(_run())
    registry._open_pool.assert_awaited()
