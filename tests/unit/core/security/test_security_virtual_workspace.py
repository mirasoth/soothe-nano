"""Workspace-mode knob contract: `virtual_workspace` (canonical) + legacy mirror.

`security.virtual_workspace` is the single canonical switch; the legacy
`allow_paths_outside_workspace` key stays in compatible mode (old configs
and env vars derive the canonical field). The pair is kept consistent by
the model validator and contradictory settings fail loud.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from soothe_nano.config import SootheConfig
from soothe_nano.config.models import SecurityConfig
from soothe_nano.toolkits.shell import _virtual_mode_from_security
from soothe_nano.workspace.workspace_paths import WorkspacePaths, virtual_workspace_from_security


def test_defaults_are_secure() -> None:
    cfg = SecurityConfig()
    assert cfg.virtual_workspace is True
    assert cfg.allow_paths_outside_workspace is False


def test_legacy_key_derives_canonical_field() -> None:
    cfg = SecurityConfig(allow_paths_outside_workspace=True)
    assert cfg.virtual_workspace is False


def test_canonical_key_syncs_legacy_mirror() -> None:
    cfg = SecurityConfig(virtual_workspace=False)
    assert cfg.allow_paths_outside_workspace is True


def test_contradictory_pair_fails_loud() -> None:
    with pytest.raises(ValueError, match="inverses"):
        SecurityConfig(virtual_workspace=True, allow_paths_outside_workspace=True)
    with pytest.raises(ValueError, match="inverses"):
        SecurityConfig(virtual_workspace="false", allow_paths_outside_workspace="false")


def test_all_consumers_read_the_canonical_field() -> None:
    unlocked = SecurityConfig(allow_paths_outside_workspace=True)
    assert WorkspacePaths.from_config(SootheConfig(security=unlocked)).virtual_mode is False
    assert _virtual_mode_from_security(unlocked) is False

    locked = SecurityConfig(virtual_workspace=True)
    assert WorkspacePaths.from_config(SootheConfig(security=locked)).virtual_mode is True
    assert _virtual_mode_from_security(locked) is True


def test_env_new_key_unlocks_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """`SOOTHE_SECURITY__VIRTUAL_WORKSPACE=false` turns the virtual view off."""
    monkeypatch.setenv("SOOTHE_SECURITY__VIRTUAL_WORKSPACE", "false")
    cfg = SootheConfig()
    assert cfg.security.virtual_workspace is False
    assert cfg.security.allow_paths_outside_workspace is True
    assert WorkspacePaths.from_config(cfg).virtual_mode is False


def test_env_legacy_key_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compatible mode: the old env var derives the canonical field."""
    monkeypatch.setenv("SOOTHE_SECURITY__ALLOW_PATHS_OUTSIDE_WORKSPACE", "true")
    cfg = SootheConfig()
    assert cfg.security.virtual_workspace is False
    assert cfg.security.allow_paths_outside_workspace is True
    assert WorkspacePaths.from_config(cfg).virtual_mode is False


def test_yaml_legacy_key_compatible(tmp_path) -> None:  # type: ignore[no-untyped-def]
    nano_yml = tmp_path / "nano.yml"
    nano_yml.write_text("security:\n  allow_paths_outside_workspace: true\n", encoding="utf-8")
    cfg = SootheConfig.from_yaml_file(str(nano_yml))
    assert cfg.security.virtual_workspace is False
    assert cfg.security.allow_paths_outside_workspace is True


def test_yaml_new_key_canonical(tmp_path) -> None:  # type: ignore[no-untyped-def]
    nano_yml = tmp_path / "nano.yml"
    nano_yml.write_text("security:\n  virtual_workspace: false\n", encoding="utf-8")
    cfg = SootheConfig.from_yaml_file(str(nano_yml))
    assert cfg.security.virtual_workspace is False
    assert cfg.security.allow_paths_outside_workspace is True


def test_post_construction_assignment_syncs_both_directions() -> None:
    cfg = SecurityConfig()
    cfg.allow_paths_outside_workspace = True
    assert cfg.virtual_workspace is False
    cfg.virtual_workspace = True
    assert cfg.allow_paths_outside_workspace is False


def test_duck_typed_legacy_attr_derives_canonical() -> None:
    """Compatible mode: duck-typed configs exposing only the legacy attr work."""
    legacy_locked = SimpleNamespace(allow_paths_outside_workspace=False)
    assert virtual_workspace_from_security(legacy_locked) is True
    assert _virtual_mode_from_security(legacy_locked) is True

    legacy_unlocked = SimpleNamespace(allow_paths_outside_workspace=True)
    assert virtual_workspace_from_security(legacy_unlocked) is False
    assert _virtual_mode_from_security(legacy_unlocked) is False


def test_duck_typed_canonical_attr_wins() -> None:
    duck = SimpleNamespace(virtual_workspace=True)
    assert virtual_workspace_from_security(duck) is True
    assert virtual_workspace_from_security(SimpleNamespace()) is False
