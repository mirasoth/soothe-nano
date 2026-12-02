"""Tests for ProgressiveToolRegistry."""

from __future__ import annotations

from soothe_nano.toolkits.progressive.registry import (
    DEFAULT_CORE_TOOL_NAMES,
    ProgressiveToolRegistry,
    ToolDescriptor,
    merge_tool_activation,
    snapshot_tool_activation,
)


def _desc(name: str) -> ToolDescriptor:
    return ToolDescriptor(name=name, description=f"desc-{name}")


def test_default_core_includes_surgical_file_ops() -> None:
    assert {"edit_lines", "insert_lines", "delete_lines"}.issubset(DEFAULT_CORE_TOOL_NAMES)
    assert {"run_background"}.issubset(DEFAULT_CORE_TOOL_NAMES)
    assert {"search_skills", "invoke_skill"}.issubset(DEFAULT_CORE_TOOL_NAMES)
    assert {"search_mcp_tools", "mcp_resources_list", "mcp_resources_read"}.issubset(
        DEFAULT_CORE_TOOL_NAMES
    )
    # Runtime-critical host coordination affordances must stay core so the
    # host-injected tools survive per-hop progressive binding.
    assert {"ask_user", "request_plan_mode"}.issubset(DEFAULT_CORE_TOOL_NAMES)
    assert len(DEFAULT_CORE_TOOL_NAMES) == 22


def test_partition_core_and_deferred() -> None:
    registry = ProgressiveToolRegistry(core_tools=["run_command", "read_file"])
    descriptors = [_desc("run_command"), _desc("wizsearch_search"), _desc("read_file")]
    core, deferred = registry.partition(descriptors)
    assert {d.name for d in core} == {"run_command", "read_file"}
    assert {d.name for d in deferred} == {"wizsearch_search"}


def test_bound_tool_names_includes_promoted() -> None:
    registry = ProgressiveToolRegistry(core_tools=["run_command"])
    activation = {"sent": set(), "promoted": {"wizsearch_search"}}
    assert registry.bound_tool_names(activation) == {"run_command", "wizsearch_search"}


def test_new_for_thread_excludes_sent_and_promoted() -> None:
    registry = ProgressiveToolRegistry(core_tools=["run_command"])
    activation = {"sent": {"data_tool"}, "promoted": {"http_get"}}
    deferred = [_desc("data_tool"), _desc("http_get"), _desc("wizsearch_search")]
    new = registry.new_for_thread(activation, deferred)
    assert [d.name for d in new] == ["wizsearch_search"]


def test_merge_tool_activation_unions_sets() -> None:
    left = {"sent": {"a"}, "promoted": {"b"}}
    right = {"sent": {"c"}, "promoted": {"d"}}
    merged = merge_tool_activation(left, right)
    assert merged["sent"] == {"a", "c"}
    assert merged["promoted"] == {"b", "d"}


def test_snapshot_tool_activation_copies_sets() -> None:
    activation = {"sent": {"x"}, "promoted": {"y"}}
    snap = snapshot_tool_activation(activation)
    activation["sent"].add("z")
    assert snap["sent"] == {"x"}
    assert snap["promoted"] == {"y"}


def test_bound_tools_keeps_ask_user_visible() -> None:
    """Host-injected ask_user must survive per-hop binding (loop-fc4b regression)."""
    registry = ProgressiveToolRegistry()
    tools = [_desc("ask_user"), _desc("read_file")]
    activation = ProgressiveToolRegistry.init_activation_state()
    bound = registry.bound_tools(tools, activation)
    assert {t.name for t in bound} == {"ask_user", "read_file"}


def test_bound_tools_noop_when_host_tool_absent() -> None:
    """A core name with no matching tool is a harmless no-op (nano-only context)."""
    registry = ProgressiveToolRegistry()
    tools = [_desc("read_file")]
    activation = ProgressiveToolRegistry.init_activation_state()
    bound = registry.bound_tools(tools, activation)
    assert {t.name for t in bound} == {"read_file"}


def test_ask_user_not_listed_as_deferred() -> None:
    """Core tools do not appear in the deferred partition."""
    registry = ProgressiveToolRegistry()
    descriptors = [_desc("ask_user"), _desc("file_info")]
    core, deferred = registry.partition(descriptors)
    assert "ask_user" in {d.name for d in core}
    assert "ask_user" not in {d.name for d in deferred}


def test_search_deferred_empty_query_lists_all() -> None:
    """Empty query enumerates deferred tools (the discovery contract)."""
    registry = ProgressiveToolRegistry()
    descriptors = [_desc("file_info"), _desc("apply_diff")]
    _, deferred = registry.partition(descriptors)
    matches = registry.search_deferred("", deferred)
    assert {d.name for d in matches} == {"file_info", "apply_diff"}


def test_search_deferred_empty_query_respects_limit() -> None:
    """Empty-query enumeration is capped at the limit."""
    registry = ProgressiveToolRegistry()
    descriptors = [ToolDescriptor(name=f"tool_{i}", description=f"desc {i}") for i in range(5)]
    _, deferred = registry.partition(descriptors)
    matches = registry.search_deferred("", deferred, limit=2)
    assert len(matches) == 2


def test_search_deferred_substring_still_matches() -> None:
    """Substring matching still works for non-empty queries."""
    registry = ProgressiveToolRegistry()
    descriptors = [_desc("file_info"), _desc("apply_diff")]
    _, deferred = registry.partition(descriptors)
    matches = registry.search_deferred("diff", deferred)
    assert {d.name for d in matches} == {"apply_diff"}
