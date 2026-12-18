"""Unit tests for SqliteStoreRuntime / Registry."""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pytest

from soothe_nano.config.models import SqliteRuntimeConfig
from soothe_nano.persistence.sqlite_runtime import (
    SqliteRuntimeRegistry,
    SqliteStoreRuntime,
)


@pytest.fixture(autouse=True)
def _reset_registry() -> None:
    SqliteRuntimeRegistry.close_all_sync()
    SqliteRuntimeRegistry.set_default_config(None)
    yield
    SqliteRuntimeRegistry.close_all_sync()
    SqliteRuntimeRegistry.set_default_config(None)


def test_run_write_creates_table_and_commits(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    runtime = SqliteStoreRuntime(db, SqliteRuntimeConfig(reader_pool_size=2))

    def _init(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
        conn.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("a", "1"))

    runtime.run_write_sync(_init)

    def _load(conn: sqlite3.Connection) -> str | None:
        row = conn.execute("SELECT v FROM kv WHERE k = ?", ("a",)).fetchone()
        return row[0] if row else None

    assert runtime.run_read_sync(_load) == "1"
    runtime.close_sync()


def test_write_rollback_on_error(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    runtime = SqliteStoreRuntime(db)

    def _init(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")

    runtime.run_write_sync(_init)

    def _fail(conn: sqlite3.Connection) -> None:
        conn.execute("INSERT INTO kv (k, v) VALUES (?, ?)", ("a", "1"))
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        runtime.run_write_sync(_fail)

    def _count(conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0])

    assert runtime.run_read_sync(_count) == 0
    runtime.close_sync()


def test_reader_leases_are_distinct_under_concurrency(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    runtime = SqliteStoreRuntime(db, SqliteRuntimeConfig(reader_pool_size=4))
    runtime.run_write_sync(
        lambda c: c.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY)")
    )

    barrier = threading.Barrier(4)

    def _hold(conn: sqlite3.Connection) -> int:
        barrier.wait(timeout=5)
        return id(conn)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(runtime.run_read_sync, _hold) for _ in range(4)]
        ids = [f.result(timeout=10) for f in as_completed(futures)]

    assert len(set(ids)) == 4
    runtime.close_sync()


def test_busy_timeout_and_wal_pragmas(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    runtime = SqliteStoreRuntime(db, SqliteRuntimeConfig(busy_timeout_ms=12_345))

    def _check(conn: sqlite3.Connection) -> tuple[str, int]:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        return str(mode).lower(), int(timeout)

    mode, timeout = runtime.run_read_sync(_check)
    assert mode == "wal"
    assert timeout == 12_345
    runtime.close_sync()


def test_registry_refcount_closes_once(tmp_path: Path) -> None:
    db = tmp_path / "shared.db"
    a = SqliteRuntimeRegistry.acquire(db)
    b = SqliteRuntimeRegistry.acquire(db)
    assert a is b

    SqliteRuntimeRegistry.release_sync(db)
    a.run_write_sync(lambda c: c.execute("CREATE TABLE IF NOT EXISTS x (i INTEGER)"))

    SqliteRuntimeRegistry.release_sync(db)
    with pytest.raises(RuntimeError, match="closed"):
        a.run_write_sync(lambda c: None)


def test_reused_runtime_applies_late_connection_hook(tmp_path: Path) -> None:
    db = tmp_path / "hook.db"
    first = SqliteRuntimeRegistry.acquire(db)
    first.run_write_sync(lambda c: c.execute("CREATE TABLE t (id INTEGER)"))

    def hook(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA user_version = 7")

    second = SqliteRuntimeRegistry.acquire(db, configure_connection=hook)
    assert second is first
    assert first.run_read_sync(lambda c: int(c.execute("PRAGMA user_version").fetchone()[0])) == 7

    def check_new(conn: sqlite3.Connection) -> int:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])

    assert first.run_read_sync(check_new) == 7
    SqliteRuntimeRegistry.release_sync(db)
    SqliteRuntimeRegistry.release_sync(db)


def test_concurrent_acquire_hook_and_first_use(tmp_path: Path) -> None:
    """Concurrent hook registration and first connection open must not deadlock."""
    db = tmp_path / "concurrent.db"
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def hook_for(index: int):
        def hook(conn: sqlite3.Connection) -> None:
            conn.execute(f"PRAGMA user_version = {index}")

        return hook

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            runtime = SqliteRuntimeRegistry.acquire(db, configure_connection=hook_for(index))
            runtime.run_write_sync(lambda c: c.execute("CREATE TABLE IF NOT EXISTS t (i INTEGER)"))
            runtime.run_read_sync(lambda c: c.execute("SELECT COUNT(*) FROM t").fetchone())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            SqliteRuntimeRegistry.release_sync(db)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, i) for i in range(8)]
        for future in futures:
            future.result(timeout=30)

    assert not errors, errors


@pytest.mark.asyncio
async def test_async_run_write_read(tmp_path: Path) -> None:
    db = tmp_path / "async.db"
    runtime = SqliteStoreRuntime(db)

    await runtime.run_write(
        lambda c: c.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
    )
    await runtime.run_write(lambda c: c.execute("INSERT INTO kv VALUES (?, ?)", ("k", "v")))

    value = await runtime.run_read(
        lambda c: c.execute("SELECT v FROM kv WHERE k = ?", ("k",)).fetchone()[0]
    )
    assert value == "v"
    await runtime.close()
