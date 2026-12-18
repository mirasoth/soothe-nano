"""Unit tests for AgentBuilder sandbox-mode wiring (ArcBoxBackend injection)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from soothe_deepagents.backends.composite import CompositeBackend
from soothe_deepagents.backends.protocol import SandboxBackendProtocol

from soothe_nano.agent.builder import AgentBuilder
from soothe_nano.agent.interaction_mode import (
    FILESYSTEM_TOOLS_ASK,
    FILESYSTEM_TOOLS_SANDBOX,
    SANDBOX_EXCLUDED_TOOL_GROUPS,
)
from soothe_nano.config import SootheConfig
from soothe_nano.sandbox.arcbox import ArcBoxBackend, CommandRunResult
from soothe_nano.utils.resolver import resolve_tools


class ScriptedClient:
    """Idle guest client: build-time code paths never run guest commands."""

    def run(
        self, command: str, *, cwd: str | None = None, timeout: int | None = None
    ) -> CommandRunResult:
        return CommandRunResult(stdout="", exit_code=0)

    def read_bytes(self, path: str) -> bytes:
        raise NotImplementedError

    def write_bytes(self, path: str, data: bytes) -> None:
        raise NotImplementedError


def make_sandbox(workspace_root: str = "/workspace") -> ArcBoxBackend:
    return ArcBoxBackend(
        sandbox_id="sbx-builder-test",
        client=ScriptedClient(),
        workspace_root=workspace_root,
    )


class TestExtractSandboxBackend:
    def test_bare_sandbox_detected(self) -> None:
        sandbox = make_sandbox()
        assert AgentBuilder._extract_sandbox_backend(sandbox) is sandbox

    def test_composite_default_unwrapped(self) -> None:
        sandbox = make_sandbox()
        composite = CompositeBackend(default=sandbox, routes={"/memories": sandbox})
        assert AgentBuilder._extract_sandbox_backend(composite) is sandbox

    def test_host_backend_returns_none(self) -> None:
        from soothe_deepagents.backends.filesystem import FilesystemBackend

        assert AgentBuilder._extract_sandbox_backend(FilesystemBackend(root_dir="/tmp")) is None


class TestWrapSandboxBackend:
    def test_bare_sandbox_wrapped_with_host_routes(self) -> None:
        builder = AgentBuilder(SootheConfig())
        sandbox = make_sandbox()
        wrapped = builder._wrap_sandbox_backend(sandbox, sandbox, None)
        assert isinstance(wrapped, CompositeBackend)
        assert wrapped.default is sandbox
        assert set(wrapped.routes) == {"/memories", "/.soothe"}
        assert all(backend is not sandbox for backend in wrapped.routes.values())

    def test_caller_composite_trusted_as_is(self) -> None:
        builder = AgentBuilder(SootheConfig())
        sandbox = make_sandbox()
        composite = CompositeBackend(default=sandbox, routes={"/memories": sandbox})
        assert builder._wrap_sandbox_backend(sandbox, composite, None) is composite


class TestResolveToolsSandboxBinding:
    def test_shell_group_gets_guest_executor(self) -> None:
        sandbox = make_sandbox()
        tools_config = SootheConfig().tools
        tools = resolve_tools(tools_config, config=None, sandbox_backend=sandbox)
        shell_tools = [
            t
            for t in tools
            if getattr(t, "name", "")
            in {
                "run_command",
                "run_python",
                "run_background",
                "tail_background_log",
                "kill_process",
            }
        ]
        assert len(shell_tools) == 5
        for tool in shell_tools:
            executor = tool.executor
            assert executor is not None
            assert executor.workspace_root == "/workspace"

    def test_sandbox_shell_never_served_from_cache(self) -> None:
        sandbox_a, sandbox_b = make_sandbox(), make_sandbox()
        tools_config = SootheConfig().tools
        first = [
            t
            for t in resolve_tools(tools_config, sandbox_backend=sandbox_a)
            if t.name == "run_command"
        ]
        second = [
            t
            for t in resolve_tools(tools_config, sandbox_backend=sandbox_b)
            if t.name == "run_command"
        ]
        assert first and second
        assert first[0] is not second[0]
        assert first[0].executor._backend is sandbox_a
        assert second[0].executor._backend is sandbox_b

    def test_host_mode_shell_untouched(self) -> None:
        tools_config = SootheConfig().tools
        tools = resolve_tools(tools_config, config=None, sandbox_backend=None)
        run_command = next(t for t in tools if t.name == "run_command")
        assert run_command.executor is None


class TestAgentBuilderSandboxMode:
    def _build_with_patches(
        self,
        cfg: SootheConfig,
        backend: Any,
        resolve_kwargs: dict[str, Any],
        captured: dict[str, Any],
        *,
        interaction_mode: str | None = None,
        tools: list[Any] | None = None,
        config_subagents: list[Any] | None = None,
        subagent_kwargs: dict[str, Any] | None = None,
        _builder: Any = None,
    ) -> Any:
        def _fake_create_deep_agent(**kwargs: Any) -> MagicMock:
            captured.update(kwargs)
            return MagicMock(name="graph")

        def _fake_resolve_tools(*args: Any, **kwargs: Any) -> list[Any]:
            resolve_kwargs.update(kwargs)
            return []

        def _fake_resolve_subagents(*args: Any, **kwargs: Any) -> list[Any]:
            if subagent_kwargs is not None:
                subagent_kwargs.update(kwargs)
            return list(config_subagents or [])

        with (
            patch(
                "soothe_deepagents.create_deep_agent",
                side_effect=_fake_create_deep_agent,
            ),
            patch(
                "soothe_nano.agent.builder.resolve_tools",
                side_effect=_fake_resolve_tools,
            ),
            patch(
                "soothe_nano.agent.builder.resolve_subagents",
                side_effect=_fake_resolve_subagents,
            ),
            patch(
                "soothe_nano.agent.builder.filter_subagents_for_mode",
                side_effect=lambda agents, mode: list(agents),
            ),
            patch(
                "soothe_nano.agent.builder.build_soothe_middleware_stack",
                return_value=(),
            ),
            patch.object(
                type(cfg),
                "create_chat_model",
                return_value=MagicMock(name="model"),
            ),
            patch(
                "soothe_nano.agent.builder.ephemeral_execute_stream_enabled",
                return_value=False,
            ),
        ):
            return (_builder if _builder is not None else AgentBuilder(cfg)).build(
                backend=backend,
                interaction_mode=interaction_mode,
                tools=tools,
            )

    def test_sandbox_backend_wrapped_and_fs_surface_extended(self) -> None:
        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        agent = self._build_with_patches(cfg, sandbox, resolve_kwargs, captured)

        backend_arg = captured["backend"]
        assert isinstance(backend_arg, CompositeBackend)
        assert backend_arg.default is sandbox
        assert set(backend_arg.routes) == {"/memories", "/.soothe"}
        assert backend_arg.artifacts_root == "/.soothe"

        assert captured["filesystem_tools"] == FILESYSTEM_TOOLS_SANDBOX
        assert captured["permissions"] is None
        assert resolve_kwargs.get("sandbox_backend") is sandbox
        excluded = resolve_kwargs.get("exclude_tool_groups") or frozenset()
        assert set(excluded) >= set(SANDBOX_EXCLUDED_TOOL_GROUPS)
        assert agent.list_capabilities().metadata.get("sandbox") is True

    def test_preassembled_composite_passes_through(self) -> None:
        cfg = SootheConfig()
        sandbox = make_sandbox()
        composite = CompositeBackend(default=sandbox, routes={"/memories": sandbox})
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        self._build_with_patches(cfg, composite, resolve_kwargs, captured)
        assert captured["backend"] is composite

    def test_host_backend_keeps_legacy_surface(self) -> None:
        from soothe_nano.agent.interaction_mode import FILESYSTEM_TOOLS_AGENT

        cfg = SootheConfig()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        self._build_with_patches(cfg, None, resolve_kwargs, captured)
        backend_arg = captured["backend"]
        assert isinstance(backend_arg, CompositeBackend)
        assert backend_arg.routes == {}
        assert backend_arg.artifacts_root == "/.soothe"
        assert captured["filesystem_tools"] == FILESYSTEM_TOOLS_AGENT
        assert captured["permissions"] is None
        assert resolve_kwargs.get("sandbox_backend") is None
        assert resolve_kwargs.get("exclude_tool_groups") is None

    def test_ask_plus_sandbox_drops_permissions_and_warns(self, caplog) -> None:
        from soothe_nano.agent.interaction_mode import (
            ASK_MUTATING_TOOL_GROUPS,
            FILESYSTEM_TOOLS_ASK,
        )

        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        self._build_with_patches(cfg, sandbox, resolve_kwargs, captured, interaction_mode="ask")
        assert captured["filesystem_tools"] == FILESYSTEM_TOOLS_ASK
        assert captured["permissions"] is None
        excluded = set(resolve_kwargs.get("exclude_tool_groups") or ())
        assert excluded >= set(ASK_MUTATING_TOOL_GROUPS) | set(SANDBOX_EXCLUDED_TOOL_GROUPS)
        assert "shell" in excluded  # readonly modes never expose shell, even guest-bound
        assert any("permissions dropped" in rec.message for rec in caplog.records)

    def test_sandbox_backend_is_protocol_instance(self) -> None:
        assert isinstance(make_sandbox(), SandboxBackendProtocol)


class TestArtifactsRootNamespace:
    """Summarization offloads must stay under the workspace's .soothe namespace."""

    def test_wrap_sets_private_artifacts_root(self) -> None:
        from soothe_nano.workspace import FrameworkFilesystem

        host = FrameworkFilesystem.initialize(SootheConfig())
        wrapped = AgentBuilder._wrap_artifacts_root(host)
        assert isinstance(wrapped, CompositeBackend)
        assert wrapped.default is host
        assert wrapped.routes == {}
        assert wrapped.artifacts_root == "/.soothe"

    def test_wrap_leaves_composite_untouched(self) -> None:
        composite = CompositeBackend(
            default=make_sandbox(), routes={"/memories": make_sandbox()}
        )
        assert AgentBuilder._wrap_artifacts_root(composite) is composite

    def test_upstream_derives_private_history_prefix(self) -> None:
        from soothe_deepagents.middleware.summarization import (
            SummarizationMiddleware,
        )

        from soothe_nano.workspace import FrameworkFilesystem

        wrapped = AgentBuilder._wrap_artifacts_root(
            FrameworkFilesystem.initialize(SootheConfig())
        )
        middleware = SummarizationMiddleware(
            model=MagicMock(), backend=wrapped, trigger=("tokens", 1000)
        )
        assert middleware._history_path_prefix == "/.soothe/conversation_history"
        assert middleware._large_tool_results_prefix == "/.soothe/large_tool_results"

    def test_host_build_backend_derives_private_history_prefix(self) -> None:
        cfg = SootheConfig()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, None, resolve_kwargs, captured
        )
        assert captured["backend"].artifacts_root == "/.soothe"


class TestSandboxToolPlacementGate:
    """Fail-closed gate for tools without a declared sandbox placement."""

    @staticmethod
    def _fake_tool(name: str) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(name=name)

    def test_undeclared_custom_tool_raises(self) -> None:
        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with pytest.raises(ValueError, match="my_custom_tool"):
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg, sandbox, resolve_kwargs, captured, tools=[self._fake_tool("my_custom_tool")]
            )

    def test_override_declares_tool(self) -> None:
        cfg = SootheConfig()
        cfg.security.sandbox.placement_overrides = {"my_custom_tool": "host"}
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, sandbox, resolve_kwargs, captured, tools=[self._fake_tool("my_custom_tool")]
        )
        assert any(getattr(t, "name", "") == "my_custom_tool" for t in captured["tools"])

    def test_on_deny_drop_removes_tool(self, caplog) -> None:
        cfg = SootheConfig()
        cfg.security.sandbox.on_deny = "drop"
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, sandbox, resolve_kwargs, captured, tools=[self._fake_tool("mcp_fs_read")]
        )
        assert all(getattr(t, "name", "") != "mcp_fs_read" for t in captured["tools"])
        assert any(
            "dropping tools without a declared placement" in rec.message for rec in caplog.records
        )

    def test_host_mode_never_gates(self) -> None:
        cfg = SootheConfig()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, None, resolve_kwargs, captured, tools=[self._fake_tool("my_custom_tool")]
        )
        assert any(getattr(t, "name", "") == "my_custom_tool" for t in captured["tools"])

    def test_infra_catalog_tools_allowed(self) -> None:
        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg,
            sandbox,
            resolve_kwargs,
            captured,
            tools=[self._fake_tool(n) for n in ("search_tools", "mcp_resources_list")],
        )
        names = {getattr(t, "name", "") for t in captured["tools"]}
        assert {"search_tools", "mcp_resources_list"} <= names

    def test_placement_report_covers_all_tools(self) -> None:
        """§7.5.8: the report covers every tool, incl. builtin group tools."""
        from soothe_nano.agent.builder import AgentBuilder

        cfg = SootheConfig()
        cfg.security.sandbox.placement_overrides = {"my_custom_tool": "host"}
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        builder = AgentBuilder(cfg)
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg,
            sandbox,
            resolve_kwargs,
            captured,
            tools=[self._fake_tool("my_custom_tool")],
            _builder=builder,
        )
        report = builder.placement_report
        assert report is not None
        tool_names = {getattr(t, "name", "") for t in captured["tools"]}
        assert tool_names
        assert tool_names <= set(report.placements)
        assert report.placements["my_custom_tool"] == "host"
        assert report.dropped == ()


class TestSandboxPlannerThreading:
    """docs/arcbox-backend.md §6: planner recon tools bind to the injected sandbox backend."""

    def test_sandbox_mode_threads_backend_and_keeps_planner(self) -> None:
        from types import SimpleNamespace

        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        subagent_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg,
            sandbox,
            resolve_kwargs,
            captured,
            config_subagents=[
                SimpleNamespace(name="planner"),
                SimpleNamespace(name="deep_research"),
            ],
            subagent_kwargs=subagent_kwargs,
        )
        names = [getattr(sa, "name", None) for sa in captured["subagents"]]
        assert "planner" in names
        assert "deep_research" in names
        # Composite (resolved_backend) is threaded for the planner context.
        assert subagent_kwargs.get("sandbox_backend") is captured["backend"]

    def test_host_mode_passes_no_backend(self) -> None:
        from types import SimpleNamespace

        cfg = SootheConfig()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        subagent_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg,
            None,
            resolve_kwargs,
            captured,
            config_subagents=[SimpleNamespace(name="planner")],
            subagent_kwargs=subagent_kwargs,
        )
        assert any(getattr(sa, "name", None) == "planner" for sa in captured["subagents"])
        assert subagent_kwargs.get("sandbox_backend") is None


class _RecordingOsSandbox(ArcBoxBackend):
    """ArcBoxBackend shape plus the os_sandbox duck-typed extras.

    ``bind_workspace`` and ``sandbox_posture`` are not protocol members —
    the builder reaches them via ``getattr`` — so this fake mirrors the
    os_sandbox surface for builder-level wiring assertions.
    """

    def __init__(self, posture: str = "full") -> None:
        super().__init__(
            sandbox_id="sbx-os-fake",
            client=ScriptedClient(),
            workspace_root="/workspace",
        )
        self.bound_roots: list[str] = []
        self._fake_posture = posture

    def bind_workspace(self, host_root: str) -> None:
        self.bound_roots.append(host_root)

    @property
    def sandbox_posture(self) -> str:
        return self._fake_posture

    @property
    def tier(self) -> str:
        return "fake_tier"


def _enabled_sandbox_cfg() -> SootheConfig:
    """A config whose sandbox creation path activates (backend factory patched)."""
    from soothe_nano.config.models import ArcBoxBackendConfig, SandboxBackendConfig

    cfg = SootheConfig()
    cfg.security.sandbox.enabled = True
    cfg.security.sandbox.backend = SandboxBackendConfig(
        type="arcbox", arcbox=ArcBoxBackendConfig(image="debian:12")
    )
    return cfg


class TestSandboxBackendConstruction:
    """RFC-CORE-011: builder-driven construction — engage or abort, never fallback."""

    def test_construction_failure_propagates_no_host_fallback(self) -> None:
        from soothe_nano.sandbox.arcbox import ArcBoxError

        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch(
            "soothe_nano.sandbox.create_sandbox_backend",
            side_effect=ArcBoxError("daemon unreachable"),
        ):
            with pytest.raises(ArcBoxError, match="daemon unreachable"):
                TestAgentBuilderSandboxMode()._build_with_patches(
                    cfg, None, resolve_kwargs, captured
                )

    def test_created_backend_flows_into_tool_resolution(self) -> None:
        fake = _RecordingOsSandbox()
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake):
            TestAgentBuilderSandboxMode()._build_with_patches(cfg, None, resolve_kwargs, captured)
        assert resolve_kwargs.get("sandbox_backend") is fake
        assert captured["backend"].default is fake

    def test_explicit_backend_bypasses_factory(self) -> None:
        sandbox = make_sandbox()
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch("soothe_nano.sandbox.create_sandbox_backend") as factory:
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg, sandbox, resolve_kwargs, captured
            )
        factory.assert_not_called()


class TestOsSandboxWorkspaceBinding:
    """RFC-CORE-011: os_sandbox gets the resolved host workspace bound at build."""

    def test_bind_workspace_called_with_effective_tool_workspace(self) -> None:
        from soothe_nano.workspace.workspace_policy import WorkspaceResolver

        fake = _RecordingOsSandbox()
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake):
            TestAgentBuilderSandboxMode()._build_with_patches(cfg, None, resolve_kwargs, captured)
        assert fake.bound_roots == [str(WorkspaceResolver.effective_tool_workspace(cfg))]

    def test_arcbox_backend_without_binder_is_untouched(self) -> None:
        """Backends without a ``bind_workspace`` extra are not coerced."""
        sandbox = make_sandbox()  # ArcBoxBackend: no bind_workspace attribute
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=sandbox):
            TestAgentBuilderSandboxMode()._build_with_patches(cfg, None, resolve_kwargs, captured)
        assert not hasattr(sandbox, "bind_workspace")
        assert resolve_kwargs.get("sandbox_backend") is sandbox


class TestSandboxPosture:
    """RFC-CORE-011: achieved posture (full | subprocess_only) derivation."""

    def test_full_posture_with_guest_only_tools(self) -> None:
        fake = _RecordingOsSandbox("full")
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        builder = AgentBuilder(cfg)
        # Builtin infra tools (search_tools, ...) derive to host placement and
        # legitimately force subprocess_only; force a guest-only surface to
        # observe the full posture.
        with (
            patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake),
            patch("soothe_nano.sandbox.placement.resolve_placement", return_value="guest"),
        ):
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg, None, resolve_kwargs, captured, _builder=builder
            )
        placements = builder.placement_report.placements if builder.placement_report else {}
        assert placements and all(p == "guest" for p in placements.values())
        assert builder.sandbox_posture == "full"

    def test_degraded_backend_tier_forces_subprocess_only(self) -> None:
        fake = _RecordingOsSandbox("subprocess_only")
        cfg = _enabled_sandbox_cfg()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        builder = AgentBuilder(cfg)
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake):
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg, None, resolve_kwargs, captured, _builder=builder
            )
        assert builder.sandbox_posture == "subprocess_only"

    def test_host_routed_tool_forces_subprocess_only(self) -> None:
        from types import SimpleNamespace

        fake = _RecordingOsSandbox("full")
        cfg = _enabled_sandbox_cfg()
        cfg.security.sandbox.placement_overrides = {"analyze_image": "host"}
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        builder = AgentBuilder(cfg)
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake):
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg,
                None,
                resolve_kwargs,
                captured,
                tools=[SimpleNamespace(name="analyze_image")],
                _builder=builder,
            )
        assert builder.sandbox_posture == "subprocess_only"

    def test_host_build_leaves_posture_unset(self) -> None:
        cfg = SootheConfig()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        builder = AgentBuilder(cfg)
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, None, resolve_kwargs, captured, _builder=builder
        )
        assert builder.sandbox_posture is None


class TestNoIsolationAcknowledgement:
    """sandbox off + relaxed hard-deny severities requires an explicit ack."""

    def test_relaxed_hard_deny_without_ack_raises(self) -> None:
        cfg = SootheConfig()
        cfg.security.hard_deny_severities = set()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with pytest.raises(ValueError, match="acknowledge_no_isolation"):
            TestAgentBuilderSandboxMode()._build_with_patches(cfg, None, resolve_kwargs, captured)

    def test_ack_allows_the_relaxed_combination(self) -> None:
        cfg = SootheConfig()
        cfg.security.hard_deny_severities = set()
        cfg.security.sandbox.acknowledge_no_isolation = True
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, None, resolve_kwargs, captured
        )  # builds fine

    def test_enabled_sandbox_never_requires_ack(self) -> None:
        fake = _RecordingOsSandbox()
        cfg = _enabled_sandbox_cfg()
        cfg.security.hard_deny_severities = set()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        with patch("soothe_nano.sandbox.create_sandbox_backend", return_value=fake):
            TestAgentBuilderSandboxMode()._build_with_patches(
                cfg, None, resolve_kwargs, captured
            )  # builds fine

    def test_default_critical_severity_never_requires_ack(self) -> None:
        cfg = SootheConfig()  # hard_deny_severities defaults to {"critical"}
        assert "critical" in cfg.security.hard_deny_severities
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, None, resolve_kwargs, captured
        )  # builds fine


class TestAllModesTimesSandbox:
    """docs/arcbox-backend.md §6: every interaction mode × sandbox combination must build."""

    def test_plan_plus_sandbox(self, caplog) -> None:
        from soothe_nano.agent.interaction_mode import (
            ASK_MUTATING_TOOL_GROUPS,
            FILESYSTEM_TOOLS_ASK,
        )

        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, sandbox, resolve_kwargs, captured, interaction_mode="plan"
        )
        assert captured["filesystem_tools"] == FILESYSTEM_TOOLS_ASK
        assert captured["permissions"] is None
        excluded = set(resolve_kwargs.get("exclude_tool_groups") or ())
        assert excluded >= set(ASK_MUTATING_TOOL_GROUPS) | set(SANDBOX_EXCLUDED_TOOL_GROUPS)
        assert "shell" in excluded
        assert any("permissions dropped" in rec.message for rec in caplog.records)

    def test_bypass_plus_sandbox(self, caplog) -> None:
        cfg = SootheConfig()
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(
            cfg, sandbox, resolve_kwargs, captured, interaction_mode="bypass"
        )
        assert captured["filesystem_tools"] == FILESYSTEM_TOOLS_SANDBOX
        assert captured["permissions"] is None
        excluded = set(resolve_kwargs.get("exclude_tool_groups") or ())
        assert excluded >= set(SANDBOX_EXCLUDED_TOOL_GROUPS)
        assert "shell" not in excluded  # bypass keeps guest-bound shell
        assert any("permissions dropped" in rec.message for rec in caplog.records)


class RecordingClient:
    """Guest client recording every wire call for routing assertions."""

    def __init__(self) -> None:
        self.commands: list[tuple[str, str | None]] = []
        self.written: dict[str, bytes] = {}

    def run(
        self, command: str, *, cwd: str | None = None, timeout: int | None = None
    ) -> CommandRunResult:
        self.commands.append((command, cwd))
        if command == "pwd":
            return CommandRunResult(stdout="/workspace", exit_code=0)
        return CommandRunResult(stdout="", exit_code=0)

    def read_bytes(self, path: str) -> bytes:
        return self.written.get(path, b"")

    def write_bytes(self, path: str, data: bytes) -> None:
        self.written[path] = data


class TestGeneralPurposeSubagentSandbox:
    """GP subagent variants stay host-permission-free under a sandbox backend."""

    def _sandbox_cfg(self, gp_mode: str) -> SootheConfig:
        cfg = SootheConfig()
        cfg.agent.runtime.general_purpose_subagent = gp_mode
        return cfg

    def test_per_step_registers_permissions_free_readonly_spec(self) -> None:
        from soothe_deepagents.middleware.filesystem import FilesystemMiddleware

        cfg = self._sandbox_cfg("per_step")
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(cfg, sandbox, resolve_kwargs, captured)

        assert captured["enable_general_purpose_subagent"] is True
        assert captured["general_purpose_subagent_profile"] is None
        spec = next(
            sa
            for sa in captured["subagents"]
            if isinstance(sa, dict) and sa.get("name") == "general-purpose-readonly"
        )
        assert len(spec["middleware"]) == 1
        fs_mw = spec["middleware"][0]
        assert isinstance(fs_mw, FilesystemMiddleware)
        # Sandbox mode: no host permissions, read-only tool allowlist only.
        assert fs_mw._permissions == []
        assert set(fs_mw._enabled_tools or frozenset()) == set(FILESYSTEM_TOOLS_ASK)
        assert fs_mw.backend is captured["backend"]

    def test_readonly_profile_empty_permissions_and_readonly_allowlist(self) -> None:
        cfg = self._sandbox_cfg("readonly")
        sandbox = make_sandbox()
        captured: dict[str, Any] = {}
        resolve_kwargs: dict[str, Any] = {}
        TestAgentBuilderSandboxMode()._build_with_patches(cfg, sandbox, resolve_kwargs, captured)

        profile = captured["general_purpose_subagent_profile"]
        assert profile is not None
        assert profile.permissions == []
        assert list(profile.filesystem_tools) == list(FILESYSTEM_TOOLS_ASK)
        assert not {"write_file", "edit_file", "delete"} & set(FILESYSTEM_TOOLS_ASK)
        assert captured["enable_general_purpose_subagent"] is True
        # subagents_for_graph is None when no config subagents exist.
        assert not any(
            isinstance(sa, dict) and sa.get("name") == "general-purpose-readonly"
            for sa in captured["subagents"] or []
        )


class TestCompositeRoutingBehavior:
    """Behavioral routing of the builder-assembled composite shape.

    Mirrors ``_wrap_sandbox_backend``'s production shape (four host prefixes,
    sandbox default) against a real host ``FilesystemBackend`` and a
    recording guest client.
    """

    @staticmethod
    def _make_composite(sandbox: ArcBoxBackend, host_root: str) -> CompositeBackend:
        from soothe_deepagents.backends.filesystem import FilesystemBackend

        return CompositeBackend(
            default=sandbox,
            routes={
                "/memories": FilesystemBackend(root_dir=host_root),
                "/.soothe": FilesystemBackend(root_dir=host_root),
                "/large_tool_results": FilesystemBackend(root_dir=host_root),
                "/conversation_history": FilesystemBackend(root_dir=host_root),
            },
        )

    def test_host_prefixes_guest_default_and_execute_routing(self, tmp_path) -> None:
        client = RecordingClient()
        sandbox = ArcBoxBackend(
            sandbox_id="sbx-routing", client=client, workspace_root="/workspace"
        )
        composite = self._make_composite(sandbox, str(tmp_path))

        uploads = composite.upload_files(
            [
                ("/memories/session.md", b"host-side"),
                ("/workspace/notes.txt", b"guest-side"),
                ("/workspace/.soothe/background/bg-1.log", b"guest-log"),
            ]
        )
        assert all(r.error is None for r in uploads)
        # Host prefixes land in the host backend's root, never the guest client.
        assert (tmp_path / "session.md").read_bytes() == b"host-side"
        # Guest paths (including guest-space .soothe logs) fall through to the
        # sandbox default.
        assert client.written == {
            "/workspace/notes.txt": b"guest-side",
            "/workspace/.soothe/background/bg-1.log": b"guest-log",
        }

        downloads = composite.download_files(["/memories/session.md"])
        assert downloads[0].content == b"host-side"

        # Execution is never path-routed: always the guest default.
        response = composite.execute("pwd")
        assert response.output == "/workspace"
        assert response.exit_code == 0
        assert client.commands == [("pwd", "/workspace")]


class TestExecuteToolHiddenInSandbox:
    """The built-in FS ``execute`` must never reach the model in sandbox mode.

    Guest shell access is owned by nano's ``run_command``; upstream
    ``FilesystemMiddleware`` constructs its ``execute`` tool unconditionally,
    so hiding relies on the allowlist-driven filter in
    ``_unsupported_tools_and_execution_state``.
    """

    def test_execute_filtered_out_of_model_requests(self) -> None:
        from soothe_deepagents.middleware.filesystem import FilesystemMiddleware

        # Construction-level guarantee: the allowlist never lists execute.
        assert "execute" not in FILESYSTEM_TOOLS_SANDBOX

        sandbox = make_sandbox()
        mw = FilesystemMiddleware(backend=sandbox, tools=list(FILESYSTEM_TOOLS_SANDBOX))
        # Middleware constructs execute unconditionally (upstream behavior).
        request_names = {t.name for t in mw.tools} | {"run_command"}
        assert "execute" in request_names

        # runtime=None is tolerated: workspace binding is duck-typed and no-ops.
        unsupported, execution_active, _ = mw._unsupported_tools_and_execution_state(
            request_names, None
        )
        assert "execute" in unsupported
        assert execution_active is False
        visible = {name for name in request_names if name not in unsupported}
        assert "execute" not in visible
        assert "run_command" in visible
