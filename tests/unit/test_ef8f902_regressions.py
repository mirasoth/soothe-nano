"""Regression tests for the ef8f902 code-review follow-ups."""

from __future__ import annotations

import asyncio
import logging
import weakref
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from soothe_nano.prompts.system_templates import SystemTemplates


def test_custom_system_prompt_with_braces_is_preserved() -> None:
    custom = 'Use JSON like {"key": "value"} — never output {unexpected}.'
    assert SystemTemplates.format_complex_core(custom, "Soothe") == custom


def test_builtin_system_prompt_still_substitutes_assistant_name() -> None:
    from soothe_nano.prompts.fragments import ASSISTANT_IDENTITY_FRAGMENT

    with (
        patch.object(SystemTemplates, "uses_builtin", return_value=True),
        patch.object(SystemTemplates, "DEFAULT_SYSTEM_PROMPT", ASSISTANT_IDENTITY_FRAGMENT),
    ):
        result = SystemTemplates.format_complex_core(ASSISTANT_IDENTITY_FRAGMENT, "Ada")
    assert "You are Ada" in result
    assert "{assistant_name}" not in result


def test_project_instruction_attributes_are_xml_escaped() -> None:
    from soothe_nano.prompts.project_instructions import _format_instruction_block

    block = _format_instruction_block(
        'a&b"c',
        Path("/tmp/x<y>.md"),
        "body",
        truncated_lines=False,
        inlined="full",
    )
    assert "name='a&amp;b\"c'" in block
    assert 'path="/tmp/x&lt;y&gt;.md"' in block


def test_progress_writer_failure_does_not_escape() -> None:
    from soothe_nano.utils.progress import emit_progress

    writer = MagicMock(side_effect=TypeError("bad writer"))
    with patch("langgraph.config.get_stream_writer", return_value=writer):
        emit_progress({"type": "soothe.test"}, logging.getLogger("test.progress"))


def test_loop_bridge_is_weakly_keyed() -> None:
    from soothe_nano.utils.progress import _loop_wire_bridge

    assert isinstance(_loop_wire_bridge, weakref.WeakKeyDictionary)

    def sink(event: dict[str, Any]) -> None:
        pass

    async def scenario() -> weakref.ReferenceType[asyncio.AbstractEventLoop]:
        from soothe_nano.utils.progress import set_wire_bridge

        loop = asyncio.get_running_loop()
        token = set_wire_bridge(sink)
        assert _loop_wire_bridge.get(loop) is sink
        set_wire_bridge(None)
        token.var.reset(token)
        return weakref.ref(loop)

    loop_ref = asyncio.run(scenario())
    assert loop_ref() is None
    assert len(_loop_wire_bridge) == 0


def _langfuse_cfg(public_key: str) -> Any:
    lf = SimpleNamespace(
        public_key=public_key,
        secret_key="sk-test",
        host=None,
        environment=None,
        release=None,
        sample_rate=None,
        tags=None,
    )
    return SimpleNamespace(observability=SimpleNamespace(langfuse=lf))


def test_langfuse_init_failure_allows_retry() -> None:
    from soothe_nano.observability.langfuse import _client

    pub = "pk-retry-test"
    cfg = _langfuse_cfg(pub)
    with _client._INIT_LOCK:
        _client._CLIENT_INITIALIZED_FOR_PUBLIC_KEY.discard(pub)
        _client._CLIENT_INIT_IN_FLIGHT_FOR_PUBLIC_KEY.discard(pub)

    calls: list[int] = []

    class FakeExecutor:
        def submit(self, fn: Any, kwargs: dict[str, Any]) -> Future[None]:
            calls.append(1)
            future: Future[None] = Future()
            future.set_result(None)
            return future

    with (
        patch.object(_client, "_get_executor", return_value=FakeExecutor()),
        patch.object(_client, "_init_langfuse_client_sync", return_value=None),
    ):
        _client.ensure_langfuse_client(cfg)
        # An already-completed future registers the key synchronously.
        assert pub in _client._CLIENT_INITIALIZED_FOR_PUBLIC_KEY
        _client.ensure_langfuse_client(cfg)

    assert len(calls) == 1


def test_langfuse_init_failure_is_logged_and_retried() -> None:
    from soothe_nano.observability.langfuse import _client

    pub = "pk-fail-test"
    cfg = _langfuse_cfg(pub)
    with _client._INIT_LOCK:
        _client._CLIENT_INITIALIZED_FOR_PUBLIC_KEY.discard(pub)
        _client._CLIENT_INIT_IN_FLIGHT_FOR_PUBLIC_KEY.discard(pub)

    class FakeExecutor:
        def __init__(self) -> None:
            self.calls = 0

        def submit(self, fn: Any, kwargs: dict[str, Any]) -> Future[None]:
            self.calls += 1
            future: Future[None] = Future()
            if self.calls == 1:
                future.set_exception(RuntimeError("init failed"))
            else:
                future.set_result(None)
            return future

    executor = FakeExecutor()
    with (
        patch.object(_client, "_get_executor", return_value=executor),
        patch.object(_client, "_init_langfuse_client_sync", return_value=None),
        patch.object(_client.logger, "warning") as warn,
    ):
        _client.ensure_langfuse_client(cfg)
        assert pub not in _client._CLIENT_INITIALIZED_FOR_PUBLIC_KEY
        assert pub not in _client._CLIENT_INIT_IN_FLIGHT_FOR_PUBLIC_KEY
        _client.ensure_langfuse_client(cfg)

    assert executor.calls == 2
    warn.assert_called_once()
    with _client._INIT_LOCK:
        _client._CLIENT_INITIALIZED_FOR_PUBLIC_KEY.discard(pub)
        _client._CLIENT_INIT_IN_FLIGHT_FOR_PUBLIC_KEY.discard(pub)


def test_browser_use_plugin_forwards_resolved_config() -> None:
    from soothe_nano.subagents.browser_use import BrowserUsePlugin
    from soothe_nano.subagents.browser_use.config_model import BrowserUseSubagentConfig

    cfg = BrowserUseSubagentConfig(runtime_dir="/tmp/custom-browser", profile_mode="persistent")
    soothe_config = SimpleNamespace(
        subagents={"browser_use": SimpleNamespace(enabled=True, config=cfg.model_dump())}
    )

    async def scenario() -> None:
        with patch("soothe_nano.subagents.browser_use.create_browser_use_subagent") as factory:
            await BrowserUsePlugin().create_browser_use(None, soothe_config, None)
        forwarded = factory.call_args.kwargs["config"]
        assert forwarded.runtime_dir == "/tmp/custom-browser"
        assert forwarded.profile_mode == "persistent"

    asyncio.run(scenario())


def test_browser_use_plugin_falls_back_when_kwargs_config_invalid() -> None:
    from soothe_nano.subagents.browser_use import BrowserUsePlugin
    from soothe_nano.subagents.browser_use.config_model import BrowserUseSubagentConfig

    async def scenario() -> None:
        with patch("soothe_nano.subagents.browser_use.create_browser_use_subagent") as factory:
            await BrowserUsePlugin().create_browser_use(None, None, None, headless=True)
        forwarded = factory.call_args.kwargs["config"]
        assert isinstance(forwarded, BrowserUseSubagentConfig)

    asyncio.run(scenario())


def test_browser_output_suppression_does_not_touch_fd1() -> None:
    from soothe_nano.subagents.browser_use.implementation import _suppress_output

    with patch("soothe_nano.subagents.browser_use.implementation.os.dup2") as dup2:
        with _suppress_output():
            pass
    dup2.assert_not_called()


def test_screen_recording_probe_detects_blank_image() -> None:
    from PIL import Image

    from soothe_nano.subagents.computer_use.implementation import (
        _check_macos_screen_recording_permission,
    )

    def fake_run(cmd: list[str], **kwargs: Any) -> Any:
        target = cmd[-1]
        Image.new("RGB", (1, 1), (0, 0, 0)).save(target, format="PNG")
        return SimpleNamespace(returncode=0)

    with (
        patch("platform.system", return_value="Darwin"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = _check_macos_screen_recording_permission()

    assert result["screen_recording_granted"] is False
    assert result["detail"] == "blank_capture"


def test_screen_recording_probe_detects_nonblank_image() -> None:
    from PIL import Image

    from soothe_nano.subagents.computer_use.implementation import (
        _check_macos_screen_recording_permission,
    )

    def fake_run(cmd: list[str], **kwargs: Any) -> Any:
        target = cmd[-1]
        Image.new("RGB", (1, 1), (12, 34, 56)).save(target, format="PNG")
        return SimpleNamespace(returncode=0)

    with (
        patch("platform.system", return_value="Darwin"),
        patch("subprocess.run", side_effect=fake_run),
    ):
        result = _check_macos_screen_recording_permission()

    assert result["screen_recording_granted"] is True
    assert result["detail"] == "granted"


def test_computer_use_graph_uses_shared_backend_resolver() -> None:
    from langchain_core.messages import HumanMessage

    from soothe_nano.subagents.computer_use import implementation as impl

    sentinel = object()
    action = SimpleNamespace(action_type="done", model_dump=lambda: {"action_type": "done"})

    async def scenario() -> None:
        with (
            patch.object(impl, "resolve_computer_use_backend", return_value=sentinel) as resolver,
            patch.object(impl, "_log_computer_event"),
            patch.object(impl, "_check_macos_accessibility_permission", return_value={}),
            patch.object(impl, "_check_macos_screen_recording_permission", return_value={}),
            patch.object(impl, "emit_subagent_wire_event"),
            patch.object(impl, "_resolve_computer_llm_credentials", return_value=("m", None, None)),
            patch.object(impl, "_detect_platform_metadata", return_value={}),
            patch("langchain_openai.ChatOpenAI", return_value=MagicMock()),
            patch.object(impl, "_decide_next_action", new=AsyncMock(return_value=action)),
            patch.object(impl, "_capture_observation", new=AsyncMock(return_value=None)),
            patch.object(impl, "_execute_step", new=AsyncMock(return_value={})),
            patch.object(impl, "_synthesize_computer_use_result", new=AsyncMock(return_value=None)),
        ):
            graph = impl._build_computer_use_graph(
                config=impl.ComputerUseSubagentConfig(max_steps=1), soothe_config=MagicMock()
            )
            await graph.ainvoke({"messages": [HumanMessage(content="do nothing")]})
        resolver.assert_called_once()

    asyncio.run(scenario())


def test_generation_traced_inputs_cleaned_up_on_error() -> None:
    from soothe_nano.observability.langfuse import callback_handler as cb

    if not cb.LANGFUSE_AVAILABLE:
        import pytest

        pytest.skip("langfuse SDK not installed")

    handler = object.__new__(cb.SootheLangfuseCallbackHandler)
    handler._generation_traced_inputs = {"run-1": "secret"}

    # Stub only the SDK base call so the subclass cleanup path runs for real.
    with patch.object(cb.LangfuseCallbackHandler, "on_llm_error", return_value=None):
        handler.on_llm_error(RuntimeError("boom"), run_id="run-1")

    assert "run-1" not in handler._generation_traced_inputs
