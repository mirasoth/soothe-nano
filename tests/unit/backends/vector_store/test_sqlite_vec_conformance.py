"""Conformance tests for SQLiteVecStore protocol behavior."""

from __future__ import annotations

import asyncio
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest

from soothe_nano.backends.vector_store.sqlite_vec import SQLiteVecStore


def _run(coro: Any) -> Any:
    """Run an async coroutine to completion."""
    return asyncio.run(coro)


@pytest.fixture
def store() -> SQLiteVecStore:
    """Fresh on-disk store with a real sqlite connection."""
    with tempfile.TemporaryDirectory() as tmpdir:
        instance = SQLiteVecStore(
            collection="conformance",
            db_path=str(Path(tmpdir) / "vectors.db"),
            vector_size=4,
        )
        try:
            _run(instance.create_collection(vector_size=4))
            yield instance
        finally:
            _run(instance.close())


def test_update_vector_only_preserves_payload(store: SQLiteVecStore) -> None:
    _run(store.insert([[1.0, 0.0, 0.0, 0.0]], payloads=[{"kind": "doc"}], ids=["r1"]))

    _run(store.update("r1", vector=[0.0, 1.0, 0.0, 0.0]))

    record = _run(store.get("r1"))
    assert record is not None
    assert record.payload == {"kind": "doc"}


def test_update_vector_and_payload_together(store: SQLiteVecStore) -> None:
    _run(store.insert([[1.0, 0.0, 0.0, 0.0]], payloads=[{"kind": "doc"}], ids=["r1"]))

    _run(store.update("r1", vector=[0.0, 1.0, 0.0, 0.0], payload={"kind": "note"}))

    record = _run(store.get("r1"))
    assert record is not None
    assert record.payload == {"kind": "note"}


def test_search_filters_before_limit(store: SQLiteVecStore) -> None:
    _run(
        store.insert(
            [[1.0, 0.0, 0.0, 0.0], [0.9, 0.1, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]],
            payloads=[{"kind": "skip"}, {"kind": "skip"}, {"kind": "keep"}],
            ids=["a", "b", "c"],
        )
    )

    results = _run(store.search("q", [1.0, 0.0, 0.0, 0.0], limit=1, filters={"kind": "keep"}))

    assert [record.id for record in results] == ["c"]


def test_list_records_filters_before_limit(store: SQLiteVecStore) -> None:
    _run(
        store.insert(
            [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]],
            payloads=[{"kind": "skip"}, {"kind": "keep"}],
            ids=["a", "b"],
        )
    )

    results = _run(store.list_records(filters={"kind": "keep"}, limit=1))

    assert [record.id for record in results] == ["b"]


def test_search_reraises_genuine_operational_errors(store: SQLiteVecStore) -> None:
    def _raise(_conn: sqlite3.Connection) -> None:
        msg = "no such table: vec_conformance"
        raise sqlite3.OperationalError(msg)

    store._runtime.run_read = _raise  # type: ignore[method-assign]

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        _run(store.search("q", [1.0, 0.0, 0.0, 0.0]))


def test_list_records_reraises_operational_errors(store: SQLiteVecStore) -> None:
    def _raise(_conn: sqlite3.Connection) -> None:
        msg = "database disk image is malformed"
        raise sqlite3.OperationalError(msg)

    store._runtime.run_read = _raise  # type: ignore[method-assign]

    with pytest.raises(sqlite3.OperationalError, match="malformed"):
        _run(store.list_records())


def test_search_falls_back_only_when_extension_function_missing(store: SQLiteVecStore) -> None:
    _run(store.insert([[1.0, 0.0, 0.0, 0.0]], payloads=[{"kind": "keep"}], ids=["r1"]))
    calls: list[str] = []

    def _run_read(fn: Any) -> Any:
        def _wrapped(conn: sqlite3.Connection) -> Any:
            class _MissingExtensionConnection:
                """Proxy that simulates sqlite-vec being unavailable."""

                def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
                    if "vec_distance_cosine" in sql:
                        calls.append("patched")
                        msg = "no such function: vec_distance_cosine"
                        raise sqlite3.OperationalError(msg)
                    return conn.execute(sql, *args)

                def __getattr__(self, name: str) -> Any:
                    return getattr(conn, name)

            return fn(_MissingExtensionConnection())  # type: ignore[arg-type]

        return original_read(_wrapped)

    original_read = store._runtime.run_read
    store._runtime.run_read = _run_read  # type: ignore[method-assign]
    results = _run(store.search("q", [1.0, 0.0, 0.0, 0.0], filters={"kind": "keep"}))
    assert [record.id for record in results] == ["r1"]
    assert calls == ["patched"]
