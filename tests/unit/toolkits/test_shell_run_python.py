"""Unit tests for run_python one-shot subprocess execution.

The tool must never execute snippets inside the agent interpreter: model code
calling ``sys.exit`` (or crashing) may only affect its own child process —
it cannot abort the agent's asyncio loop or poison host state.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from soothe_nano.toolkits.shell import ExecutorOutcome, RunPythonREPLTool


def test_run_python_sys_exit_returns_error_not_exception() -> None:
    """A snippet calling ``sys.exit`` must surface as an error string, never raise."""
    tool = RunPythonREPLTool()
    out = tool._run(code="import sys; sys.exit(3)")
    assert "Error" in str(out)
    assert "exited with code 3" in str(out)


def test_run_python_bare_exit_call_returns_error() -> None:
    tool = RunPythonREPLTool()
    out = tool._run(code="exit(1)")
    assert "Error" in str(out)
    assert "exited with code 1" in str(out)


@pytest.mark.asyncio
async def test_run_python_arun_sys_exit_does_not_raise() -> None:
    """The async path must likewise absorb snippet exit codes."""
    tool = RunPythonREPLTool()
    result = await tool._arun(code="import sys; sys.exit(2)")
    assert "exited with code 2" in str(result)


def test_run_python_state_does_not_persist() -> None:
    """Each call is a fresh interpreter; variables do not carry over."""
    tool = RunPythonREPLTool()
    tool._run(code="counter = 1")
    out = tool._run(code="print(counter)")
    assert "NameError" in str(out)
    assert "Error" in str(out)


def test_run_python_stdout_and_stderr_captured() -> None:
    tool = RunPythonREPLTool()
    out = tool._run(code="import sys; print('out-msg'); sys.stderr.write('warn-msg\\n')")
    assert "out-msg" in str(out)
    assert "warn-msg" in str(out)


def test_run_python_uncaught_exception_reports_traceback() -> None:
    tool = RunPythonREPLTool()
    out = tool._run(code="raise ValueError('boom')")
    assert "boom" in str(out)


def test_run_python_sanitizes_markdown_fences() -> None:
    tool = RunPythonREPLTool()
    out = tool._run(code="```python\nprint('fenced')\n```")
    assert "fenced" in str(out)


def test_run_python_rejects_heredoc_marker() -> None:
    tool = RunPythonREPLTool()
    out = tool._run(code="print('PY_EOF')")
    assert "Error" in str(out)
    assert "PY_EOF" in str(out)


def test_run_python_description_documents_no_persistence() -> None:
    tool = RunPythonREPLTool()
    assert "NOT persist" in tool.description


def test_run_python_sandbox_exit_code_reported() -> None:
    """The sandbox path shares the exit-code reporting."""

    class _FakeSandboxExecutor:
        workspace_root = "/workspace"

        def run(self, command: str, *, cwd: str | None, timeout: int) -> ExecutorOutcome:
            return ExecutorOutcome(stdout="", exit_code=1)

    tool = RunPythonREPLTool(executor=_FakeSandboxExecutor())
    out = tool._run(code="import sys; sys.exit(1)")
    assert "exited with code 1" in str(out)


@pytest.mark.asyncio
async def test_run_python_arun_uses_executor() -> None:
    tool = RunPythonREPLTool()

    async def fake_executor(_pool, fn, code):
        return fn(code)

    with patch("soothe_nano.toolkits.shell.run_in_executor", side_effect=fake_executor):
        result = await tool._arun(code="print(42)")
    assert "42" in str(result)
