"""Placement model tests (docs/arcbox-backend.md §7): derivation, overrides, shuttle."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import pytest
from langchain_core.tools import BaseTool, StructuredTool
from langchain_core.tools.base import InjectedToolArg
from pydantic import BaseModel, Field

from soothe_nano.sandbox.placement import (
    PLACEMENT_DENY,
    PLACEMENT_GUEST,
    PLACEMENT_HOST,
    PLACEMENT_PROTOCOL,
    PLACEMENT_SHUTTLE,
    resolve_placement,
    wrap_shuttle_tool,
)


@pytest.fixture()
def fake_meta(monkeypatch: pytest.MonkeyPatch):
    """Register a temp ToolMeta and clean up afterwards."""

    def _register(name: str, **kwargs: Any) -> None:
        from soothe_nano.tools.metadata import TOOL_REGISTRY, ToolMeta

        meta = ToolMeta(name=name, **kwargs)
        monkeypatch.setitem(TOOL_REGISTRY, name, meta)

    return _register


class TestResolvePlacement:
    def test_default_table(self) -> None:
        assert resolve_placement("run_command") == PLACEMENT_GUEST
        assert resolve_placement("run_background") == PLACEMENT_GUEST
        assert resolve_placement("read_file") == PLACEMENT_PROTOCOL
        assert resolve_placement("apply_diff") == PLACEMENT_PROTOCOL
        assert resolve_placement("search_tools") == PLACEMENT_HOST
        assert resolve_placement("current_datetime") == PLACEMENT_HOST
        assert resolve_placement("no_such_tool_xyz") == PLACEMENT_DENY

    def test_soothe_host_injected_tools_are_registered(self) -> None:
        """Host-injected HITL affordances must resolve, never fail-closed deny.

        Regression: ``request_plan_mode`` (built by the soothe host in
        packages/soothe) had no registry entry, so every sandbox-mode agent
        build raised ValueError at the placement gate.
        """
        for name in ("ask_user", "request_plan_mode"):
            assert resolve_placement(name) == PLACEMENT_HOST, name

    def test_mcp_resource_tools_are_host_infra(self) -> None:
        """Both resource tools are pure registry reads over MCP servers."""
        for name in ("mcp_resources_list", "mcp_resources_read"):
            assert resolve_placement(name) == PLACEMENT_HOST, name

    def test_config_override_wins(self) -> None:
        class Cfg:
            class security:  # noqa: N801 - simple namespace stand-in (RFC-CORE-013)
                class sandbox:  # noqa: N801
                    placement_overrides = {"read_file": "host", "no_such_tool_xyz": "shuttle"}

        assert resolve_placement("read_file", config=Cfg()) == PLACEMENT_HOST
        # Override can even rescue a registry miss.
        assert resolve_placement("no_such_tool_xyz", config=Cfg()) == PLACEMENT_SHUTTLE

    def test_explicit_tool_declaration_wins_over_table(self) -> None:
        class Tool:
            name = "run_command"
            _tool_placement = "host"

        assert resolve_placement("run_command", tool=Tool()) == PLACEMENT_HOST

    def test_registry_placement_beats_category(self, fake_meta) -> None:
        fake_meta(
            "my_shuttled_reader", category="generic", outcome_type="file_read", placement="host"
        )
        assert resolve_placement("my_shuttled_reader") == PLACEMENT_HOST
        fake_meta("my_plain_reader", category="generic", outcome_type="file_read")
        assert resolve_placement("my_plain_reader") == PLACEMENT_SHUTTLE

    def test_registry_derives_guest_from_code_exec(self, fake_meta) -> None:
        fake_meta("my_runner", category="shell", outcome_type="code_exec")
        assert resolve_placement("my_runner") == PLACEMENT_GUEST


class TestShuttleAdapter:
    @staticmethod
    def _make_tool(name: str, func: Any, schema: Any) -> StructuredTool:
        return StructuredTool(name=name, description="t", args_schema=schema, func=func)

    def test_roundtrip_download_run_upload_remap(self, fake_meta, tmp_path: Path) -> None:
        from pydantic import BaseModel

        class AnalyzeArgs(BaseModel):
            path: str

        uploads: list[tuple[str, bytes]] = []

        class FakeBackend:
            def download_files(self, paths: list[str]):
                from types import SimpleNamespace

                return [
                    SimpleNamespace(path=p, content=b"DATA:" + p.encode(), error=None)
                    for p in paths
                ]

            def upload_files(self, pairs: list[tuple[str, bytes]]):
                from types import SimpleNamespace

                for p, d in pairs:
                    uploads.append((p, d))
                return [SimpleNamespace(path=p, error=None) for p, _ in pairs]

        backend = FakeBackend()

        def _analyze(path: str) -> str:
            content = Path(path).read_bytes()
            return f"analyzed {len(content)} bytes from {path}"

        fake_meta(
            "shuttle_analyze",
            category="generic",
            outcome_type="file_read",
            path_arg_keys=("path",),
        )
        tool = self._make_tool("shuttle_analyze", _analyze, AnalyzeArgs)
        wrapped = wrap_shuttle_tool(tool, backend=backend)
        assert wrapped is not tool

        out = wrapped.invoke({"path": "/workspace/data.csv"})
        assert "analyzed 24 bytes" in out
        # No host temp path leaks into the model-visible output (§7.5.6 step 6).
        assert "soothe-shuttle" not in out
        assert "/workspace/data.csv" in out

    def test_write_back_uploads_result(self, fake_meta) -> None:
        from pydantic import BaseModel

        class EditArgs(BaseModel):
            path: str

        uploads: list[tuple[str, bytes]] = []

        class FakeBackend:
            def download_files(self, paths: list[str]):
                from types import SimpleNamespace

                return [
                    SimpleNamespace(path=p, content=b"file content here", error=None) for p in paths
                ]

            def upload_files(self, pairs: list[tuple[str, bytes]]):
                from types import SimpleNamespace

                uploads.extend(pairs)
                return [SimpleNamespace(path=p, error=None) for p, _ in pairs]

        def _edit(path: str) -> str:
            text = Path(path).read_text()
            Path(path).write_text(text + "\nappended")
            return f"edited {path}"

        fake_meta(
            "shuttle_edit",
            category="generic",
            outcome_type="file_write",
            path_arg_keys=("path",),
        )
        tool = self._make_tool("shuttle_edit", _edit, EditArgs)
        wrapped = wrap_shuttle_tool(tool, backend=FakeBackend())

        out = wrapped.invoke({"path": "/workspace/notes.txt"})
        assert "edited /workspace/notes.txt" in out
        assert uploads and uploads[0][0] == "/workspace/notes.txt"
        assert "appended" in uploads[0][1].decode()

    def test_oversize_transfer_errors(self, fake_meta) -> None:
        from pydantic import BaseModel

        class ReadArgs(BaseModel):
            path: str

        class Cfg:
            class security:  # noqa: N801 - RFC-CORE-013 relocation
                class sandbox:  # noqa: N801
                    max_shuttle_bytes = 4
                    placement_overrides: dict[str, str] = {}

        class FakeBackend:
            def download_files(self, paths: list[str]):
                from types import SimpleNamespace

                return [
                    SimpleNamespace(path=p, content=b"way too many bytes", error=None)
                    for p in paths
                ]

        fake_meta("shuttle_big", outcome_type="file_read", path_arg_keys=("path",))
        tool = self._make_tool("shuttle_big", lambda path: "x", ReadArgs)
        wrapped = wrap_shuttle_tool(tool, backend=FakeBackend(), config=Cfg())
        with pytest.raises(RuntimeError, match="max_shuttle_bytes"):
            wrapped.invoke({"path": "/workspace/big.bin"})

    def test_non_structured_tool_passes_through(self) -> None:
        class Weird:
            name = "weird"

        weird = Weird()
        assert wrap_shuttle_tool(weird, backend=object()) is weird


class _FakeBackend:
    """In-memory guest backend that records downloads and uploads."""

    def __init__(self, content: bytes = b"GUEST-IMAGE") -> None:
        from types import SimpleNamespace

        self._content = content
        self._ns = SimpleNamespace
        self.downloads: list[str] = []
        self.uploads: list[tuple[str, bytes]] = []

    def download_files(self, paths: list[str]):
        self.downloads.extend(paths)
        return [self._ns(path=p, content=self._content, error=None) for p in paths]

    def upload_files(self, pairs: list[tuple[str, bytes]]):
        self.uploads.extend(pairs)
        return [self._ns(path=p, error=None) for p, _ in pairs]


def _make_custom_tool() -> Any:
    """A custom BaseTool subclass mirroring AnalyzeImageTool's shape."""

    class Args(BaseModel):
        image_path: str = Field(...)
        question: str | None = Field(None)

    class CustomImageTool(BaseTool):
        name: str = "shuttle_custom_image"
        description: str = "custom image tool"
        args_schema: type[BaseModel] = Args
        workspace_root: str = "/workspace"

        def _run(
            self,
            image_path: str,
            question: str | None = None,
            *,
            runtime: Annotated[Any, InjectedToolArg()] = None,
        ) -> str:
            data = Path(image_path).read_bytes()
            return f"sync {len(data)} bytes from {image_path} q={question} rt={runtime}"

        async def _arun(
            self,
            image_path: str,
            question: str | None = None,
            *,
            runtime: Annotated[Any, InjectedToolArg()] = None,
        ) -> str:
            data = Path(image_path).read_bytes()
            return f"async {len(data)} bytes from {image_path} q={question} rt={runtime}"

    return CustomImageTool()


class TestShuttleCustomBaseTool:
    """Custom BaseTool subclasses (e.g. AnalyzeImageTool) must be shuttled too.

    Regression: the wrapper only accepted StructuredTool, so path-coupled custom
    BaseTool tools ran host-side with a warning and failed on guest paths.
    """

    def test_wraps_custom_base_tool_not_passthrough(self, fake_meta) -> None:
        fake_meta(
            "shuttle_custom_image",
            category="media",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )
        tool = _make_custom_tool()
        wrapped = wrap_shuttle_tool(tool, backend=_FakeBackend())
        assert wrapped is not tool
        assert type(wrapped) is type(tool)

    def test_preserves_custom_fields_and_schema(self, fake_meta) -> None:
        fake_meta(
            "shuttle_custom_image",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )
        tool = _make_custom_tool()
        wrapped = wrap_shuttle_tool(tool, backend=_FakeBackend())
        assert wrapped.name == tool.name
        assert wrapped.description == tool.description
        assert wrapped.args_schema is tool.args_schema
        assert wrapped.workspace_root == "/workspace"
        # injected-arg detection survives the wrap
        assert wrapped._injected_args_keys == frozenset({"runtime"})
        assert list(wrapped.get_input_schema().model_fields) == ["image_path", "question"]

    def test_sync_invocation_shuttles_and_remaps(self, fake_meta) -> None:
        fake_meta(
            "shuttle_custom_image",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )
        backend = _FakeBackend(content=b"IMGDATA")
        wrapped = wrap_shuttle_tool(_make_custom_tool(), backend=backend)

        out = wrapped.invoke({"image_path": "/workspace/pic.png", "question": "what?"})
        assert backend.downloads == ["/workspace/pic.png"]
        assert "sync 7 bytes" in out
        assert "q=what?" in out
        # No host temp path leaks; guest path is restored in the result.
        assert "soothe-shuttle" not in out
        assert "/workspace/pic.png" in out

    async def test_async_invocation_shuttles_and_remaps(self, fake_meta) -> None:
        fake_meta(
            "shuttle_custom_image",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )
        backend = _FakeBackend(content=b"IMGDATA")
        wrapped = wrap_shuttle_tool(_make_custom_tool(), backend=backend)

        out = await wrapped.ainvoke({"image_path": "/workspace/pic.png"})
        assert backend.downloads == ["/workspace/pic.png"]
        assert "async 7 bytes" in out
        assert "soothe-shuttle" not in out
        assert "/workspace/pic.png" in out

    def test_write_back_uploads_for_custom_tool(self, fake_meta) -> None:
        class Args(BaseModel):
            image_path: str = Field(...)

        class CustomWriteTool(BaseTool):
            name: str = "shuttle_custom_write"
            description: str = "d"
            args_schema: type[BaseModel] = Args

            def _run(
                self,
                image_path: str,
                *,
                runtime: Annotated[Any, InjectedToolArg()] = None,
            ) -> str:
                Path(image_path).write_bytes(b"EDITED")
                return f"wrote {image_path}"

        fake_meta(
            "shuttle_custom_write",
            outcome_type="file_write",
            path_arg_keys=("image_path",),
        )
        backend = _FakeBackend(content=b"ORIGINAL")
        wrapped = wrap_shuttle_tool(CustomWriteTool(), backend=backend)

        out = wrapped.invoke({"image_path": "/workspace/out.bin"})
        assert "wrote /workspace/out.bin" in out
        assert backend.uploads == [("/workspace/out.bin", b"EDITED")]

    def test_real_analyze_image_tool_is_shuttled(self) -> None:
        """The reported AnalyzeImageTool must be wrapped, not passed through."""
        from types import SimpleNamespace

        from soothe_nano.toolkits.vision import AnalyzeImageTool

        tool = AnalyzeImageTool(config=SimpleNamespace(), workspace_root="/workspace")
        wrapped = wrap_shuttle_tool(tool, backend=_FakeBackend())
        assert wrapped is not tool
        assert type(wrapped) is AnalyzeImageTool
        assert wrapped._injected_args_keys == frozenset({"runtime"})
        assert list(wrapped.get_input_schema().model_fields) == ["image_path", "question"]

    def test_injected_args_survive_fresh_recompute(self, fake_meta) -> None:
        """A fresh ``_injected_args_keys`` recompute must still see InjectedToolArg.

        The wrapper pins resolved (live) annotations, so detection does not depend
        on the cached value inherited from the original tool.
        """
        fake_meta(
            "shuttle_custom_image",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )
        wrapped = wrap_shuttle_tool(_make_custom_tool(), backend=_FakeBackend())
        wrapped.__dict__.pop("_injected_args_keys", None)
        assert wrapped._injected_args_keys == frozenset({"runtime"})

    def test_real_vision_tools_resolve_to_shuttle(self) -> None:
        """Both vision tools are path-coupled and must resolve to shuttle."""
        assert resolve_placement("analyze_image") == PLACEMENT_SHUTTLE
        assert resolve_placement("extract_text_from_image") == PLACEMENT_SHUTTLE

    def test_real_extract_text_tool_is_shuttled(self) -> None:
        """ExtractTextFromImageTool has the same custom BaseTool shape."""
        from types import SimpleNamespace

        from soothe_nano.toolkits.vision import ExtractTextFromImageTool

        tool = ExtractTextFromImageTool(config=SimpleNamespace(), workspace_root="/workspace")
        wrapped = wrap_shuttle_tool(tool, backend=_FakeBackend())
        assert wrapped is not tool
        assert type(wrapped) is ExtractTextFromImageTool
        assert wrapped._injected_args_keys == frozenset({"runtime"})

    def test_download_failure_cleans_up_temp_dir(self, fake_meta, tmp_path, monkeypatch) -> None:
        """A failed download must not leak the per-call host temp dir."""
        import tempfile as _tempfile

        fake_meta(
            "shuttle_custom_image",
            outcome_type="file_read",
            path_arg_keys=("image_path",),
        )

        class FailBackend:
            def download_files(self, paths):
                from types import SimpleNamespace

                return [SimpleNamespace(path=p, content=None, error="boom") for p in paths]

        made: list[str] = []
        real_mkdtemp = _tempfile.mkdtemp

        def _tracking_mkdtemp(*a, **kw):
            path = real_mkdtemp(*a, **kw)
            made.append(path)
            return path

        monkeypatch.setattr("soothe_nano.sandbox.placement.tempfile.mkdtemp", _tracking_mkdtemp)
        wrapped = wrap_shuttle_tool(_make_custom_tool(), backend=FailBackend())
        with pytest.raises(RuntimeError, match="shuttle download failed"):
            wrapped.invoke({"image_path": "/workspace/pic.png"})
        assert made and not any(Path(p).exists() for p in made)
