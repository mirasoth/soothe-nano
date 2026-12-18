"""Regression tests for interaction-mode and execution-scope state contracts."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver

from soothe_nano.agent.core_agent import SootheNanoAgent
from soothe_nano.agent.dual_mode import DualModeCoreAgent


@pytest.mark.parametrize("mode", ["agent", "ask", "plan", "bypass"])
def test_agent_preserves_all_interaction_modes(mode: str) -> None:
    agent = SootheNanoAgent(
        graph=MagicMock(),
        config=MagicMock(),
        interaction_mode=mode,  # type: ignore[arg-type]
    )
    assert agent.interaction_mode == mode


def test_agent_rejects_unknown_interaction_mode() -> None:
    with pytest.raises(ValueError, match="Unsupported interaction mode"):
        SootheNanoAgent(
            graph=MagicMock(),
            config=MagicMock(),
            interaction_mode="unknown",  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_execution_state_reads_execution_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOOTHE_EPHEMERAL_EXECUTE_STREAM", "1")
    primary = MagicMock()
    primary.checkpointer = MagicMock(spec=BaseCheckpointSaver)
    primary.aget_state = MagicMock(side_effect=AssertionError("primary graph read"))

    execution = MagicMock()
    execution.checkpointer = MagicMock(spec=BaseCheckpointSaver)
    execution.aget_state = AsyncMock(return_value="execution-snapshot")

    agent = SootheNanoAgent(
        graph=primary,
        config=MagicMock(),
        execute_graph=execution,
    )
    assert await agent.execution_aget_state() == "execution-snapshot"
    assert await agent.read_runtime_state(execution_scope=True) == "execution-snapshot"
    execution.aget_state.assert_awaited()
    primary.aget_state.assert_not_called()


@pytest.mark.asyncio
async def test_execution_state_returns_none_without_execution_checkpointer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SOOTHE_EPHEMERAL_EXECUTE_STREAM", "1")
    primary = MagicMock()
    primary.checkpointer = MagicMock(spec=BaseCheckpointSaver)
    execution = MagicMock()
    execution.checkpointer = None
    agent = SootheNanoAgent(
        graph=primary,
        config=MagicMock(),
        execute_graph=execution,
    )
    assert await agent.execution_aget_state() is None
    execution.aget_state.assert_not_called()


@pytest.mark.parametrize("mode", ["plan", "bypass"])
def test_dual_mode_materializes_requested_mode(mode: str) -> None:
    built: list[str] = []

    def factory(requested: str) -> Any:
        built.append(requested)
        agent = MagicMock()
        agent.interaction_mode = requested
        return agent

    dual = DualModeCoreAgent(factory, default_mode="agent")  # type: ignore[arg-type]
    agent = dual.materialize(mode)  # type: ignore[arg-type]
    assert agent.interaction_mode == mode
    assert built == [mode]

    other_thread = {"configurable": {"thread_id": "t1", "interaction_mode": mode}}
    assert dual.resolve_mode_for_config(other_thread) == mode
    assert dual._agent_for(other_thread) is agent


def test_dual_mode_preserves_all_default_modes() -> None:
    for mode in ("agent", "ask", "plan", "bypass"):
        dual = DualModeCoreAgent(
            lambda requested: MagicMock(interaction_mode=requested),
            default_mode=mode,  # type: ignore[arg-type]
        )
        assert dual.default_mode == mode
        assert dual.interaction_mode == mode


def test_dual_mode_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError, match="Unsupported interaction mode"):
        DualModeCoreAgent(
            MagicMock(),
            default_mode="unknown",  # type: ignore[arg-type]
        )
    dual = DualModeCoreAgent(MagicMock())
    with pytest.raises(ValueError, match="Unsupported interaction mode"):
        dual.materialize("unknown")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported interaction mode"):
        dual.resolve_mode_for_config(
            {"configurable": {"interaction_mode": "unknown", "thread_id": "t1"}}
        )
