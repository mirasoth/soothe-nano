"""Regression tests for protocol model contracts."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from soothe_nano.protocols.concurrency import ConcurrencyPolicy
from soothe_nano.protocols.durability import ThreadFilter, ThreadInfo
from soothe_nano.protocols.memory import MemoryItem


@pytest.mark.parametrize(
    "field", ["max_parallel_steps", "max_parallel_subagents", "global_max_llm_calls"]
)
def test_concurrency_limits_allow_zero_and_reject_negative(field: str) -> None:
    assert getattr(ConcurrencyPolicy(**{field: 0}), field) == 0
    with pytest.raises(ValidationError):
        ConcurrencyPolicy(**{field: -1})


@pytest.mark.parametrize("importance", [-0.1, 1.1])
def test_memory_importance_is_bounded(importance: float) -> None:
    with pytest.raises(ValidationError):
        MemoryItem(content="x", importance=importance)


def test_memory_importance_boundaries_accepted() -> None:
    assert MemoryItem(content="x", importance=0.0).importance == 0.0
    assert MemoryItem(content="x", importance=1.0).importance == 1.0


def test_thread_status_and_filter_share_literal_set() -> None:
    now = datetime.now(UTC)
    for status in ("active", "suspended", "archived"):
        info = ThreadInfo(thread_id="t", status=status, created_at=now, updated_at=now)
        assert ThreadFilter(status=status).status == info.status

    for status in ("idle", "running", "error"):
        with pytest.raises(ValidationError):
            ThreadInfo(thread_id="t", status=status, created_at=now, updated_at=now)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            ThreadFilter(status=status)  # type: ignore[arg-type]
