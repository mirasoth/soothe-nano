"""Tests for MemU memory backend integration."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from soothe_nano.backends.memory.memu.models import MemoryItem as MemuMemoryItem
from soothe_nano.backends.memory.memu.models import SearchResult
from soothe_nano.backends.memory.memu_adapter import MemUMemory
from soothe_nano.protocols.memory import MemoryItem


@pytest.fixture
def mock_config():
    """Create a mock SootheConfig."""
    config = MagicMock()
    config.create_chat_model.return_value = MagicMock()
    config.create_embedding_model.return_value = MagicMock()
    config.agent.name = "test_agent"
    config.agent.protocols.memory.llm_chat_role = "default"
    config.agent.protocols.memory.persist_dir = "/tmp/test_memory"
    return config


@pytest.fixture
def mock_memory_store():
    """Create a mock MemuMemoryStore."""
    store = AsyncMock()
    store.user_id = "default_user"
    store.add.return_value = "test-memory-id-123"

    memu_item = MemuMemoryItem(
        id="memory-1",
        content="Test memory content",
        memory_type="knowledge",
        user_id="thread-1",
        importance=0.7,
        tags=["knowledge"],
        created_at=datetime.now(UTC),
    )
    store.search.return_value = [SearchResult(memory_item=memu_item, relevance_score=0.9)]
    store.get_all.return_value = [memu_item]
    store.delete.return_value = True
    store.update.return_value = True
    return store


@pytest.fixture(autouse=True)
def _patched_store(mock_memory_store):
    """Patch MemuMemoryStore for every test in this module."""
    with patch(
        "soothe_nano.backends.memory.memu_adapter.MemuMemoryStore",
        return_value=mock_memory_store,
    ) as store_cls:
        yield store_cls


def _memory(mock_config, mock_memory_store) -> MemUMemory:
    """Build an adapter whose per-request stores are the shared mock."""
    return MemUMemory(config=mock_config)


class TestMemUMemoryInit:
    """Test MemUMemory initialization."""

    def test_init_success(self, mock_config, mock_memory_store):
        """Test successful initialization."""
        memory = _memory(mock_config, mock_memory_store)
        assert memory._llm_adapter is not None

    def test_init_with_custom_dir(self, mock_config, mock_memory_store):
        """Test initialization with custom memory directory."""
        mock_config.agent.protocols.memory.persist_dir = "/custom/memory/dir"
        memory = _memory(mock_config, mock_memory_store)
        assert str(memory._memory_dir) == "/custom/memory/dir"


class TestMemUMemoryRemember:
    """Test remember operation."""

    @pytest.mark.asyncio
    async def test_remember_basic(self, mock_config, mock_memory_store):
        """Test basic memory storage."""
        memory = _memory(mock_config, mock_memory_store)
        item = MemoryItem(content="Test memory content", source_thread="thread-1")

        memory_id = await memory.remember(item)

        assert memory_id == "test-memory-id-123"
        mock_memory_store.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_remember_binds_store_to_source_thread(
        self, mock_config, mock_memory_store, _patched_store
    ):
        """Each remember() creates a store scoped to its source thread."""
        memory = MemUMemory(config=mock_config)
        await memory.remember(MemoryItem(content="a", source_thread="thread-a"))
        await memory.remember(MemoryItem(content="b", source_thread="thread-b"))

        users = [call.kwargs["user_id"] for call in _patched_store.call_args_list]
        assert users == ["thread-a", "thread-b"]

    @pytest.mark.asyncio
    async def test_remember_with_metadata(self, mock_config, mock_memory_store):
        """Test memory with metadata."""
        memory = _memory(mock_config, mock_memory_store)
        item = MemoryItem(
            content="User name is Alice",
            source_thread="thread-1",
            tags=["profile", "personal"],
            metadata={"importance": 0.9},
        )
        assert await memory.remember(item) == "test-memory-id-123"


class TestMemUMemoryRecall:
    """Test recall operation."""

    @pytest.mark.asyncio
    async def test_recall_basic(self, mock_config, mock_memory_store):
        """Test basic semantic search."""
        memory = _memory(mock_config, mock_memory_store)
        results = await memory.recall("test query", limit=5)

        assert len(results) == 1
        assert results[0].id == "memory-1"
        assert results[0].content == "Test memory content"
        mock_memory_store.search.assert_called_once_with(query="test query", limit=5)

    @pytest.mark.asyncio
    async def test_recall_respects_limit(self, mock_config, mock_memory_store):
        """Test that recall respects the limit parameter."""
        memory = _memory(mock_config, mock_memory_store)
        assert len(await memory.recall("query", limit=1)) == 1


class TestMemUMemoryRecallByTags:
    """Test recall_by_tags operation."""

    @pytest.mark.asyncio
    async def test_recall_by_tags_basic(self, mock_config, mock_memory_store):
        """Test tag-based retrieval."""
        memory = _memory(mock_config, mock_memory_store)
        results = await memory.recall_by_tags(["knowledge"], limit=10)

        assert len(results) == 1
        assert results[0].tags == ["knowledge"]
        mock_memory_store.get_all.assert_called_once()


class TestMemUMemoryForget:
    """Test forget operation."""

    @pytest.mark.asyncio
    async def test_forget_success(self, mock_config, mock_memory_store):
        """Test successful memory deletion."""
        memory = _memory(mock_config, mock_memory_store)
        assert await memory.forget("memory-1") is True
        mock_memory_store.delete.assert_called_once_with("memory-1")

    @pytest.mark.asyncio
    async def test_forget_failure(self, mock_config, mock_memory_store):
        """Test failed memory deletion returns False."""
        mock_memory_store.delete.return_value = False
        memory = _memory(mock_config, mock_memory_store)
        assert await memory.forget("invalid-id") is False


class TestMemUMemoryUpdate:
    """Test update operation."""

    @pytest.mark.asyncio
    async def test_update_success(self, mock_config, mock_memory_store):
        """Test successful memory update."""
        memory = _memory(mock_config, mock_memory_store)
        await memory.update("memory-1", "Updated content")
        mock_memory_store.update.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_not_found_raises_keyerror(self, mock_config, mock_memory_store):
        """Test update raises KeyError when memory not found."""
        mock_memory_store.update.return_value = False
        memory = _memory(mock_config, mock_memory_store)
        with pytest.raises(KeyError, match="Memory item 'invalid-id' not found"):
            await memory.update("invalid-id", "New content")


class TestIntegration:
    """Integration tests for MemU memory backend."""

    @pytest.mark.asyncio
    async def test_full_lifecycle(self, mock_config, mock_memory_store):
        """Test complete CRUD lifecycle."""
        memory = _memory(mock_config, mock_memory_store)
        memory_id = await memory.remember(MemoryItem(content="Test", tags=["knowledge"]))
        assert memory_id == "test-memory-id-123"
        assert len(await memory.recall("Test")) > 0
        await memory.update(memory_id, "Updated test")
        assert await memory.forget(memory_id) is True
