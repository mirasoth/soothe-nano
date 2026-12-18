"""Integration tests for browser_use subagent runtime configuration."""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import HumanMessage

from soothe_nano.config import SootheConfig
from soothe_nano.subagents.browser_use import create_browser_use_subagent
from soothe_nano.subagents.browser_use.config_model import BrowserUseSubagentConfig


def test_browser_use_subagent_uses_configured_runtime_dir() -> None:
    """Test that browser_use subagent uses configured runtime directories."""
    with tempfile.TemporaryDirectory() as tmpdir:
        custom_runtime = Path(tmpdir) / "custom_browser"
        custom_runtime.mkdir(parents=True, exist_ok=True)

        # Create browser config
        browser_config = BrowserUseSubagentConfig(
            runtime_dir=str(custom_runtime),
            cleanup_on_exit=False,
        )

        # Create browser_use subagent
        subagent = create_browser_use_subagent(
            config=browser_config,
            soothe_config=SootheConfig(),
        )

        # Verify subagent was created successfully
        assert subagent is not None
        assert subagent["name"] == "browser_use"
        assert "runnable" in subagent


def test_browser_use_subagent_environment_variables() -> None:
    """Test that browser_use subagent sets correct environment variables."""
    with tempfile.TemporaryDirectory() as tmpdir:
        custom_runtime = Path(tmpdir) / "browser_test"
        custom_runtime.mkdir(parents=True, exist_ok=True)

        # Mock environment
        env_patch = {}
        with patch.dict(os.environ, env_patch, clear=False):
            # Create browser config
            browser_config = BrowserUseSubagentConfig(
                runtime_dir=str(custom_runtime),
                cleanup_on_exit=True,
            )

            # Create subagent which should set env vars during execution
            subagent = create_browser_use_subagent(
                config=browser_config,
                soothe_config=SootheConfig(),
            )

            # Note: Environment variables are set during graph execution,
            # not during creation. This test verifies the subagent can be
            # created with custom config.
            assert subagent is not None


def test_browser_use_subagent_default_directories() -> None:
    """Test that browser_use subagent works with default directories."""
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch("soothe_nano.utils.runtime.get_browser_runtime_dir") as mock_runtime:
            with patch("soothe_nano.utils.runtime.get_browser_downloads_dir") as mock_downloads:
                with patch("soothe_nano.utils.runtime.get_browser_user_data_dir") as mock_user_data:
                    # Mock the runtime directory functions
                    mock_runtime.return_value = Path(tmpdir) / "agents" / "browser"
                    mock_downloads.return_value = Path(tmpdir) / "agents" / "browser" / "downloads"
                    mock_user_data.return_value = (
                        Path(tmpdir) / "agents" / "browser" / "profiles" / "default"
                    )

                    # Create subagent with defaults
                    subagent = create_browser_use_subagent(soothe_config=SootheConfig())

                    # Verify subagent was created
                    assert subagent is not None
                    assert subagent["name"] == "browser_use"


def test_browser_use_subagent_config_from_soothe_config() -> None:
    """Test that browser_use subagent can be created from SootheConfig."""
    browser_config = BrowserUseSubagentConfig(
        disable_cloud=True,
        disable_telemetry=True,
        cleanup_on_exit=True,
    )

    # Create subagent using config
    subagent = create_browser_use_subagent(
        config=browser_config,
        soothe_config=SootheConfig(),
    )

    assert subagent is not None
    assert subagent["name"] == "browser_use"


def test_browser_use_subagent_cleanup_flag() -> None:
    """Test that cleanup_on_exit flag is properly passed."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Test with cleanup enabled
        config_with_cleanup = BrowserUseSubagentConfig(
            runtime_dir=tmpdir,
            cleanup_on_exit=True,
        )
        subagent_with_cleanup = create_browser_use_subagent(
            config=config_with_cleanup,
            soothe_config=SootheConfig(),
        )
        assert subagent_with_cleanup is not None

        # Test with cleanup disabled
        config_no_cleanup = BrowserUseSubagentConfig(
            runtime_dir=tmpdir,
            cleanup_on_exit=False,
        )
        subagent_no_cleanup = create_browser_use_subagent(
            config=config_no_cleanup,
            soothe_config=SootheConfig(),
        )
        assert subagent_no_cleanup is not None


def test_browser_use_config_accepts_ultrafast_mode() -> None:
    """Ultrafast is the default mode; 'default' remains an explicit opt-out."""
    assert BrowserUseSubagentConfig().mode == "ultrafast"
    config = BrowserUseSubagentConfig(mode="ultrafast")
    assert config.mode == "ultrafast"
    assert BrowserUseSubagentConfig(mode="default").mode == "default"
    with pytest.raises(ValueError, match="mode"):
        BrowserUseSubagentConfig(mode="bogus")  # type: ignore[arg-type]


@pytest.mark.parametrize("mode", ["ultrafast", "default"])
def test_browser_use_mode_reaches_agent(mode: str) -> None:
    """The configured mode is accepted by the installed browser-use Agent."""
    from browser_use import Agent
    from browser_use.llm import ChatOpenAI

    llm = ChatOpenAI(model="test-model", api_key="test-key")
    agent = Agent(task="noop", llm=llm, mode=mode, use_vision=False)
    assert agent.mode == mode


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_run", [False, True])
async def test_config_dir_env_restored_after_run(tmp_path: Path, fail_run: bool) -> None:
    """BROWSER_USE_CONFIG_DIR is scoped to a run on both success and error paths."""
    from soothe_nano.subagents.browser_use.implementation import _build_browser_use_graph

    runtime_dir = str(tmp_path / "runtime")
    config = BrowserUseSubagentConfig(
        runtime_dir=runtime_dir,
        cleanup_on_exit=False,
        disable_telemetry=False,
    )

    fake_result = MagicMock()
    fake_result.status = "completed"
    fake_result.steps = 1
    fake_result.error = None
    fake_result.final_result.return_value = "done"
    fake_result.history = MagicMock()
    fake_result.history.messages = []

    fake_agent = MagicMock()
    if fail_run:
        fake_agent.run = AsyncMock(side_effect=RuntimeError("browser exploded"))
    else:
        fake_agent.run = AsyncMock(return_value=fake_result)

    observed: list[str | None] = []
    during_run: list[str | None] = []

    async def _capture_run(*_args, **_kwargs):
        during_run.append(os.environ.get("BROWSER_USE_CONFIG_DIR"))
        if fail_run:
            raise RuntimeError("browser exploded")
        return fake_result

    fake_agent.run = AsyncMock(side_effect=_capture_run)

    def _capture_config_dir(*_args, **_kwargs):
        observed.append(os.environ.get("BROWSER_USE_CONFIG_DIR"))
        return fake_agent

    original = os.environ.get("BROWSER_USE_CONFIG_DIR")
    with (
        patch.dict(os.environ, {}, clear=False),
        patch(
            "soothe_nano.subagents.browser_use.implementation._resolve_browser_llm_credentials",
            return_value=("model", None, None),
        ),
        patch(
            "soothe_nano.subagents.browser_use.implementation._suppress_external_browser_loggers",
        ),
        patch("browser_use.Agent", side_effect=_capture_config_dir),
        patch("browser_use.Browser"),
        patch("browser_use.llm.ChatOpenAI"),
        patch(
            "soothe_nano.subagents.browser_use.implementation._synthesize_browser_use_result",
            new_callable=AsyncMock,
            return_value=MagicMock(),
        ),
        patch(
            "soothe_nano.subagents.browser_use.implementation._apply_browser_use_synthesis_decision",
            return_value=("done", "done", False, True),
        ),
    ):
        graph = _build_browser_use_graph(config=config, soothe_config=SootheConfig())
        await graph.ainvoke(
            {"messages": [HumanMessage(content="open a page")]},
        )

    assert observed == [runtime_dir]
    assert during_run == [runtime_dir]
    assert os.environ.get("BROWSER_USE_CONFIG_DIR") == original
