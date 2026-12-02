"""Config-surface tests for RFC-CORE-013 (IG-CORE-015 Task 2).

Covers the new `security.sandbox.network` object, the hard cut (legacy
keys, boolean shortcuts, top-level sandbox block), enforcement wiring
dead-key rules, and the relocation of SandboxConfig under SecurityConfig.
"""

from __future__ import annotations

import pytest

from soothe_nano.config.models import (
    ArcBoxBackendConfig,
    ExternalEnforcement,
    NetworkEnforcement,
    NetworkPolicyConfig,
    OsLocalSandboxConfig,
    RelayWiring,
    SandboxBackendConfig,
    SandboxConfig,
    SecurityConfig,
)
from soothe_nano.config.settings import SootheConfig
from soothe_nano.sandbox.arcbox import ArcBoxBackend


class TestNewPolicySurface:
    def test_object_only(self) -> None:
        with pytest.raises(ValueError, match="must be a policy object"):
            NetworkPolicyConfig.model_validate(True)
        with pytest.raises(ValueError, match="must be a policy object"):
            NetworkPolicyConfig.model_validate(False)

    def test_unspecified_classes_are_unmanaged(self) -> None:
        cfg = NetworkPolicyConfig(classes={"public": "allow"})
        assert cfg.classes == {"public": "allow"}
        assert "lan" not in cfg.classes

    def test_unknown_class_rejected(self) -> None:
        with pytest.raises(ValueError, match="classes"):
            NetworkPolicyConfig(classes={"vpn": "allow"})  # type: ignore[dict-item]

    def test_invalid_rule_rejected(self) -> None:
        with pytest.raises(ValueError, match="classes"):
            NetworkPolicyConfig(classes={"public": "maybe"})  # type: ignore[dict-item]

    def test_loopback_ports_contradiction(self) -> None:
        with pytest.raises(ValueError, match="contradiction"):
            NetworkPolicyConfig(loopback_ports=[8080])

    def test_loopback_ports_valid(self) -> None:
        cfg = NetworkPolicyConfig(classes={"loopback": "allow"}, loopback_ports=[8080])
        assert cfg.loopback_ports == [8080]

    def test_dns_resolver_contradiction(self) -> None:
        with pytest.raises(ValueError, match="contradicts"):
            NetworkPolicyConfig(classes={"public": "deny"}, dns="resolver")

    def test_domains_allowed_at_load(self) -> None:
        # Capability-checked at construction (negotiation), not reserved.
        cfg = NetworkPolicyConfig(classes={"public": "allow"}, domains=["api.example.com"])
        assert cfg.domains == ["api.example.com"]

    def test_strict_default_auto(self) -> None:
        assert NetworkPolicyConfig().strict == "auto"
        assert NetworkPolicyConfig(strict=False).strict is False


class TestEnforcementWiring:
    @staticmethod
    def _external() -> ExternalEnforcement:
        return ExternalEnforcement(provider="network_policy", attestation_ref="helm:x@sha256:abc")

    @staticmethod
    def _relay() -> RelayWiring:
        return RelayWiring(socket="/var/run/relay.sock", shim="/usr/lib/librelay.so")

    def test_relay_block_is_dead_key_without_relay_mode(self) -> None:
        with pytest.raises(ValueError, match="dead key"):
            NetworkEnforcement(mode="auto", relay=self._relay())

    def test_external_block_is_dead_key_without_external_mode(self) -> None:
        with pytest.raises(ValueError, match="dead key"):
            NetworkEnforcement(mode="auto", external=self._external())

    def test_relay_mode_requires_wiring(self) -> None:
        with pytest.raises(ValueError, match="requires enforcement.relay"):
            NetworkEnforcement(mode="relay")

    def test_external_mode_requires_attestation(self) -> None:
        with pytest.raises(ValueError, match="requires enforcement.external"):
            NetworkEnforcement(mode="external")
        with pytest.raises(ValueError, match="attestation_ref"):
            ExternalEnforcement(provider="network_policy")  # type: ignore[call-arg]

    def test_valid_wiring(self) -> None:
        cfg = NetworkPolicyConfig(
            classes={"public": "allow"},
            enforcement=NetworkEnforcement(mode="relay", relay=self._relay()),
        )
        assert cfg.enforcement.relay is not None
        assert cfg.enforcement.relay.fail_closed is True


class TestHardCutLegacyKeys:
    @pytest.mark.parametrize("legacy", [{"network": False}, {"network": True}, {"network": {}}])
    def test_os_sandbox_network_key_rejected(self, legacy: dict[str, object]) -> None:
        with pytest.raises(ValueError, match="security.sandbox.network"):
            OsLocalSandboxConfig.model_validate(legacy)

    def test_os_sandbox_egress_key_rejected(self) -> None:
        with pytest.raises(ValueError, match="security.sandbox.network"):
            OsLocalSandboxConfig.model_validate({"egress": {"enabled": False}})

    @pytest.mark.parametrize("legacy", [{"network": True}, {"network": False}])
    def test_arcbox_network_key_rejected(self, legacy: dict[str, object]) -> None:
        with pytest.raises(ValueError, match="security.sandbox.network"):
            ArcBoxBackendConfig.model_validate({"image": "x", **legacy})

    def test_top_level_sandbox_block_rejected(self) -> None:
        with pytest.raises(ValueError, match="moved under security"):
            SootheConfig.model_validate({"sandbox": {"enabled": True}})

    def test_legacy_and_new_keys_never_merge(self) -> None:
        with pytest.raises(ValueError, match="security.sandbox.network"):
            SootheConfig.model_validate(
                {
                    "sandbox": {"enabled": True},
                    "security": {"sandbox": {"network": {"classes": {"public": "allow"}}}},
                }
            )


class TestRelocationAndDeadKeys:
    def test_security_owns_sandbox(self) -> None:
        cfg = SootheConfig()
        assert isinstance(cfg.security.sandbox, SandboxConfig)
        assert cfg.security.sandbox.network is None

    def test_policy_parses_under_security(self) -> None:
        cfg = SootheConfig.model_validate(
            {
                "security": {
                    "sandbox": {
                        "enabled": True,
                        "network": {"classes": {"public": "allow"}},
                        "backend": {"type": "os_sandbox", "os_sandbox": {}},
                    }
                }
            }
        )
        assert cfg.security.sandbox.network is not None
        assert cfg.security.sandbox.network.classes == {"public": "allow"}

    def test_dead_key_when_disabled(self) -> None:
        with pytest.raises(ValueError, match="engaged sandbox backend"):
            SandboxConfig(enabled=False, network=NetworkPolicyConfig(classes={"public": "allow"}))

    def test_enabled_requires_backend(self) -> None:
        with pytest.raises(ValueError, match="requires sandbox.backend config"):
            SandboxConfig(enabled=True)

    def test_security_config_default_factory_is_independent(self) -> None:
        a, b = SecurityConfig(), SecurityConfig()
        assert a.sandbox is not b.sandbox


class TestArcBoxNicDerivation:
    @staticmethod
    def _backend(network: NetworkPolicyConfig | None) -> ArcBoxBackend:
        return ArcBoxBackend.from_config(
            image="x",
            network_policy=network,
        )

    def test_omitted_policy_is_isolated_guest(self) -> None:
        backend = self._backend(None)
        assert backend._manager is not None
        assert backend._manager._network is False

    def test_public_allow_turns_nic_on(self) -> None:
        backend = self._backend(NetworkPolicyConfig(classes={"public": "allow"}))
        assert backend._manager is not None
        assert backend._manager._network is True

    def test_loopback_only_keeps_nic_off(self) -> None:
        backend = self._backend(NetworkPolicyConfig(classes={"loopback": "allow"}))
        assert backend._manager is not None
        assert backend._manager._network is False

    def test_posture_reports_guest_scope(self) -> None:
        backend = self._backend(NetworkPolicyConfig(classes={"public": "allow"}))
        posture = backend.network_posture
        assert posture["scope"] == "guest_vm"
        assert posture["loopback_reach"] == "guest_only"
        assert posture["mechanism"] == "hypervisor"
        assert "schema" not in posture

    def test_capabilities_declare_no_selectable_classes(self) -> None:
        backend = self._backend(None)
        assert backend.network_capabilities.selectable == frozenset()
        assert "public" in backend.network_capabilities.provides


class TestFactoryRegistry:
    def test_registry_driven_dispatch(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: object
    ) -> None:
        from soothe_nano.sandbox import create_sandbox_backend, os_local
        from soothe_nano.sandbox.factory import _CONFIG_ATTRS

        assert _CONFIG_ATTRS["os_sandbox"] == "os_sandbox"
        assert _CONFIG_ATTRS["arcbox"] == "arcbox"
        monkeypatch.setattr(os_local, "_probe_bwrap", lambda: True)
        config = SandboxBackendConfig(type="os_sandbox", os_sandbox=OsLocalSandboxConfig())
        backend = create_sandbox_backend(config, network=NetworkPolicyConfig())
        assert backend.network_posture["source"] == "operator_intent"
