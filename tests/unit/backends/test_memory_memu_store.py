"""Tests for MemuMemoryStore mappings cache and batch writes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from soothe_nano.backends.memory.memu.memory_store import MemuMemoryStore
from soothe_nano.backends.memory.memu.models import MemoryItem


def _item(item_id: str) -> MemoryItem:
    return MemoryItem(
        id=item_id,
        content=f"content-{item_id}",
        memory_type="knowledge",
        user_id="user-1",
        importance=0.5,
        created_at=datetime.now(UTC),
    )


def _store(tmp_path: Path) -> MemuMemoryStore:
    store = MemuMemoryStore(
        memory_dir=str(tmp_path),
        agent_id="agent",
        user_id="user",
        llm_client=MagicMock(),
    )
    store.memory_agent = MagicMock()
    store.memory_agent.call_function.return_value = {
        "success": True,
        "memory_items": ["memu-1"],
    }
    return store


@pytest.mark.asyncio
async def test_add_many_writes_mappings_once(tmp_path: Path) -> None:
    store = _store(tmp_path)
    write_calls: list[object] = []
    real_dump = json.dump

    def counting_dump(obj, fh, *args, **kwargs):  # noqa: ANN001, ANN202
        write_calls.append(obj)
        real_dump(obj, fh, *args, **kwargs)

    with patch("soothe_nano.backends.memory.memu.memory_store.json.dump", counting_dump):
        ids = await store.add_many([_item("m1"), _item("m2"), _item("m3")])

    assert len(ids) == 3
    # Single mapping-file write for the whole batch (not one per item).
    assert len(write_calls) == 1

    data = json.loads((tmp_path / "agent_user_mappings.json").read_text())
    assert set(data.keys()) == {"m1", "m2", "m3"}


@pytest.mark.asyncio
async def test_single_add_still_persists_immediately(tmp_path: Path) -> None:
    store = _store(tmp_path)
    await store.add(_item("solo"))
    data = json.loads((tmp_path / "agent_user_mappings.json").read_text())
    assert "solo" in data


@pytest.mark.asyncio
async def test_reads_hit_cache_without_file_reparse(tmp_path: Path) -> None:
    store = _store(tmp_path)
    await store.add(_item("a"))
    await store.add(_item("b"))

    store2 = _store(tmp_path)
    mapping = store2._get_memory_mapping("a")
    assert mapping is not None and mapping["content"] == "content-a"

    real_load = json.load

    with patch(
        "soothe_nano.backends.memory.memu.memory_store.json.load",
        side_effect=real_load,
    ) as mock_load:
        # Warm reads after first load: no more file parses.
        store2._get_memory_mapping("a")
        store2._get_memory_mapping("b")
        store2._get_all_memory_mappings()
        assert mock_load.call_count == 0
    assert mock_load.call_count == 0


@pytest.mark.asyncio
async def test_delete_updates_cache_and_file(tmp_path: Path) -> None:
    store = _store(tmp_path)
    await store.add(_item("keep"))
    await store.add(_item("drop"))
    assert await store.delete("drop") is True

    data = json.loads((tmp_path / "agent_user_mappings.json").read_text())
    assert set(data.keys()) == {"keep"}
    assert store._get_memory_mapping("drop") is None


@pytest.mark.asyncio
async def test_add_many_returns_none_for_failed_item(tmp_path: Path) -> None:
    store = _store(tmp_path)
    failing = _item("bad")
    store.memory_agent.call_function.side_effect = [
        {"success": True, "memory_items": ["memu-ok"]},
        {"success": False, "error": "boom"},
    ]

    ids = await store.add_many([_item("ok"), failing])

    assert ids == ["ok", None]
    data = json.loads((tmp_path / "agent_user_mappings.json").read_text())
    assert set(data) == {"ok"}


@pytest.mark.asyncio
async def test_search_uses_configured_embedding_model(tmp_path: Path) -> None:
    store = _store(tmp_path)
    embeddings = {
        "alpha": [1.0, 0.0],
        "beta": [0.0, 1.0],
    }
    store.llm_client.embed.side_effect = lambda text: embeddings[text]
    await store.add(MemoryItem(id="alpha", content="alpha", user_id="user-1"))
    await store.add(MemoryItem(id="beta", content="beta", user_id="user-1"))
    store.llm_client.embed.reset_mock()
    store.llm_client.embed.side_effect = lambda text: embeddings[text]

    results = await store.search("alpha", threshold=0.5)

    assert [r.memory_item.id for r in results] == ["alpha"]
    assert results[0].search_metadata["search_type"] == "embedding_similarity"
    assert ("alpha",) in [call.args for call in store.llm_client.embed.call_args_list]


@pytest.mark.asyncio
async def test_search_falls_back_to_lexical_when_embedding_fails(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.llm_client.embed.side_effect = RuntimeError("no embedding service")
    await store.add(MemoryItem(id="alpha", content="shared words here", user_id="user-1"))

    results = await store.search("shared words", threshold=0.5)

    assert [r.memory_item.id for r in results] == ["alpha"]
    assert results[0].search_metadata["search_type"] == "text_similarity"


@pytest.mark.asyncio
async def test_concurrent_mutations_keep_mappings_file_valid(tmp_path: Path) -> None:
    import asyncio

    store = _store(tmp_path)

    async def add(index: int) -> None:
        await store.add(_item(f"item-{index}"))

    await asyncio.gather(*(add(i) for i in range(20)))

    data = json.loads((tmp_path / "agent_user_mappings.json").read_text())
    assert set(data) == {f"item-{i}" for i in range(20)}
