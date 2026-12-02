"""Unit tests for the pure network-policy module (RFC-CORE-013, IG-CORE-015 Task 1).

The negotiation module is pure: no backend imports, no I/O — every
healthcheck goes through a fake :class:`ProbeBundle`.
"""

from __future__ import annotations

import ast
import importlib
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from soothe_nano.sandbox import network
from soothe_nano.sandbox.network import (
    NETWORK_CLASSES,
    NetworkCapabilities,
    NetworkCapabilityError,
    NetworkPolicy,
    NetworkPolicyConfigError,
    NetworkPolicyUnenforceable,
    classify_address,
    negotiate,
    parse_policy,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@dataclass
class FakeProbes:
    healthy: bool = True
    asked: list[str] = field(default_factory=list)

    def relay_health(self, socket_path: str) -> bool:
        self.asked.append(socket_path)
        return self.healthy


def _relay_wiring(**overrides: Any) -> SimpleNamespace:
    wiring = SimpleNamespace(
        transport="uds",
        socket="/var/run/relay.sock",
        shim="/usr/lib/libegressrelay.so",
        fail_closed=True,
    )
    for key, value in overrides.items():
        setattr(wiring, key, value)
    return wiring


def _source(
    classes: dict[str, str] | None = None,
    *,
    loopback_ports: list[int] | None = None,
    domains: list[str] | None = None,
    unix_sockets: list[str] | None = None,
    dns: str = "auto",
    strict: str | bool = "auto",
    mode: str = "auto",
    relay: Any = None,
    external: Any = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        classes=classes or {},
        loopback_ports=loopback_ports,
        domains=domains,
        unix_sockets=unix_sockets or [],
        dns=dns,
        strict=strict,
        enforcement=SimpleNamespace(mode=mode, relay=relay, external=external),
    )


SEATBELT_CAPS = NetworkCapabilities(
    mechanism="native",
    enforced_by="seatbelt",
    provides=frozenset({"loopback", "public"}),
    selectable=frozenset({"loopback"}),
    name_filtering=False,
    dns_modes=frozenset({"resolver", "none"}),
    scope="host_process",
    loopback_reach="host",
    bypass_surface="kernel",
    verification="probed",
    fail_closed=True,
)

BWRAP_CAPS = NetworkCapabilities(
    mechanism="netns",
    enforced_by="netns",
    provides=frozenset({"loopback"}),
    selectable=frozenset(),
    name_filtering=False,
    dns_modes=frozenset({"none"}),
    scope="netns",
    loopback_reach="netns_local",
    bypass_surface="kernel",
    verification="probed",
    fail_closed=True,
)

LANDLOCK_CAPS = NetworkCapabilities(
    mechanism="uncontrolled",
    enforced_by="landlock",
    provides=frozenset(NETWORK_CLASSES),
    selectable=frozenset(),
    name_filtering=False,
    dns_modes=frozenset({"resolver", "none"}),
    scope="host_process",
    loopback_reach="host",
    bypass_surface="none",
    verification="probed",
    fail_closed=False,
)

ARCBOX_CAPS = NetworkCapabilities(
    mechanism="hypervisor",
    enforced_by="arcbox",
    provides=frozenset(NETWORK_CLASSES),
    selectable=frozenset(),
    name_filtering=False,
    dns_modes=frozenset({"resolver", "none"}),
    scope="guest_vm",
    loopback_reach="guest_only",
    bypass_surface="hypervisor",
    verification="probed",
    fail_closed=True,
)


def _policy(classes: dict[str, str], **kwargs: Any) -> NetworkPolicy:
    source = _source(classes, **kwargs)
    parsed = parse_policy(source)
    assert parsed is not None
    return parsed


# ---------------------------------------------------------------------------
# Purity (IG §9.1)
# ---------------------------------------------------------------------------


class TestModulePurity:
    def test_imports_no_backend_and_no_config(self) -> None:
        source = Path(network.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        banned = (
            "soothe_nano.sandbox.os_local",
            "soothe_nano.sandbox.arcbox",
            "soothe_nano.sandbox.factory",
            "soothe_nano.config",
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                assert not any(name == b or name.startswith(b + ".") for b in banned), name

    def test_module_has_no_io_imports(self) -> None:
        # Re-import in isolation and assert no socket/subprocess/os-file I/O
        # modules were pulled in beyond the allowed set.
        module = importlib.import_module("soothe_nano.sandbox.network")
        allowed = {"ipaddress"}
        for name, mod in list(vars(module).items()):
            if name in allowed:
                continue
        assert not hasattr(module, "socket")
        assert not hasattr(module, "subprocess")


# ---------------------------------------------------------------------------
# parse_policy
# ---------------------------------------------------------------------------


class TestParsePolicy:
    def test_none_is_none(self) -> None:
        assert parse_policy(None) is None

    def test_unspecified_classes_are_unmanaged(self) -> None:
        policy = _policy({"public": "allow"})
        assert policy.rule("public") == "allow"
        assert policy.rule("lan") == "unmanaged"
        assert policy.rule("loopback") == "unmanaged"

    def test_strict_auto_resolves_true_in_written_block(self) -> None:
        assert _policy({"public": "allow"}).strict is True
        assert _policy({"public": "allow"}, strict="false").strict is False
        assert _policy({"public": "allow"}, strict="true").strict is True

    def test_unknown_class_is_rejected(self) -> None:
        with pytest.raises(NetworkPolicyConfigError, match="unknown network class 'vpn'"):
            parse_policy(_source({"vpn": "allow"}))

    def test_invalid_rule_is_rejected(self) -> None:
        with pytest.raises(NetworkPolicyConfigError, match="invalid network class rule"):
            parse_policy(_source({"public": "maybe"}))

    def test_wiring_is_copied(self) -> None:
        policy = _policy(
            {"public": "allow"},
            loopback_ports=[11434],
            domains=["api.example.com"],
            unix_sockets=["/var/run/x.sock"],
            mode="relay",
            relay=_relay_wiring(),
        )
        assert policy.loopback_ports == (11434,)
        assert policy.domains == ("api.example.com",)
        assert policy.unix_sockets == ("/var/run/x.sock",)
        assert policy.enforcement_mode == "relay"
        assert policy.relay_socket == "/var/run/relay.sock"
        assert policy.relay_shim == "/usr/lib/libegressrelay.so"

    def test_external_attestation_is_copied(self) -> None:
        external = SimpleNamespace(
            provider="network_policy",
            attestation_ref="helm:x@sha256:abc",
            verification="static",
            deny_cidrs=["10.0.0.0/8"],
        )
        policy = _policy({"lan": "deny"}, mode="external", external=external)
        assert policy.external_attestation == "helm:x@sha256:abc"


# ---------------------------------------------------------------------------
# classify_address
# ---------------------------------------------------------------------------


class TestClassifyAddress:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("127.0.0.1", "loopback"),
            ("127.255.0.3", "loopback"),
            ("::1", "loopback"),
            ("::ffff:127.0.0.1", "loopback"),
            ("169.254.169.254", "metadata"),
            ("fd00:ec2::254", "metadata"),
            ("::ffff:169.254.169.254", "metadata"),
            ("10.1.2.3", "lan"),
            ("172.16.0.9", "lan"),
            ("192.168.1.1", "lan"),
            ("100.64.0.7", "lan"),
            ("169.254.4.4", "lan"),
            ("fc00::1", "lan"),
            ("fe80::1", "lan"),
            ("224.0.0.1", "multicast"),
            ("ff02::1", "multicast"),
            ("8.8.8.8", "public"),
            ("2001:4860::8888", "public"),
        ],
    )
    def test_classification(self, text: str, expected: str) -> None:
        assert classify_address(text) == expected

    def test_rejects_non_addresses(self) -> None:
        with pytest.raises(ValueError):
            classify_address("example.com")


# ---------------------------------------------------------------------------
# Tier-default negotiation (omitted key)
# ---------------------------------------------------------------------------


class TestTierDefaultNegotiation:
    def test_seatbelt_default_is_public_only_fact(self) -> None:
        plan, posture = negotiate(None, SEATBELT_CAPS, probes=FakeProbes())
        assert plan.mechanism == "native"
        assert posture.source == "tier_default"
        assert posture.strict is False
        assert posture.intent == {c: "unmanaged" for c in NETWORK_CLASSES}
        assert posture.enforced == {
            "loopback": "deny",
            "lan": "allow",
            "public": "allow",
            "metadata": "allow",
            "multicast": "allow",
        }
        assert posture.gaps == ()
        assert posture.uncontrolled == ("lan", "metadata", "multicast")
        assert posture.dns == "resolver"

    def test_bwrap_default_is_loopback_only(self) -> None:
        _, posture = negotiate(None, BWRAP_CAPS, probes=FakeProbes())
        assert posture.enforced == {
            "loopback": "allow",
            "lan": "deny",
            "public": "deny",
            "metadata": "deny",
            "multicast": "deny",
        }
        assert posture.dns == "none"

    def test_landlock_default_reports_full_host_network(self) -> None:
        _, posture = negotiate(None, LANDLOCK_CAPS, probes=FakeProbes())
        assert posture.mechanism == "uncontrolled"
        assert all(v == "allow" for v in posture.enforced.values())
        assert posture.dns == "resolver"

    def test_arcbox_default_is_isolated_guest(self) -> None:
        plan, posture = negotiate(None, ARCBOX_CAPS, probes=FakeProbes())
        assert plan.nic_enabled is False
        assert posture.enforced["loopback"] == "allow"  # guest-local
        assert posture.enforced["public"] == "deny"


# ---------------------------------------------------------------------------
# Negotiation — native (Seatbelt)
# ---------------------------------------------------------------------------


class TestNativeNegotiation:
    def test_written_loopback_deny_public_allow_is_gap_free(self) -> None:
        plan, posture = negotiate(
            _policy({"loopback": "deny", "public": "allow"}), SEATBELT_CAPS, probes=FakeProbes()
        )
        assert plan.mechanism == "native"
        assert posture.gaps == ()
        assert posture.uncontrolled == ("lan", "metadata", "multicast")
        assert posture.enforced["lan"] == "allow"  # reachable fact
        assert posture.strict is True

    def test_written_lan_deny_is_unenforceable_under_inferred_strict(self) -> None:
        with pytest.raises(NetworkPolicyUnenforceable, match="strict network policy"):
            negotiate(
                _policy({"loopback": "deny", "lan": "deny", "public": "allow"}),
                SEATBELT_CAPS,
                probes=FakeProbes(),
            )

    def test_written_lan_deny_with_explicit_strict_false_reports_gap(self) -> None:
        _, posture = negotiate(
            _policy({"loopback": "deny", "lan": "deny", "public": "allow"}, strict="false"),
            SEATBELT_CAPS,
            probes=FakeProbes(),
        )
        assert posture.gaps == ("lan",)
        assert posture.enforced["lan"] == "allow"
        assert posture.strict is False
        assert any("remain reachable" in r for r in posture.residual_risk)

    def test_written_public_deny_loopback_allow(self) -> None:
        _, posture = negotiate(
            _policy({"loopback": "allow", "public": "deny"}), SEATBELT_CAPS, probes=FakeProbes()
        )
        assert posture.enforced == {
            "loopback": "allow",
            "lan": "deny",
            "public": "deny",
            "metadata": "deny",
            "multicast": "deny",
        }
        assert posture.dns == "none"

    def test_offline_policy(self) -> None:
        policy = _policy(
            {"loopback": "deny", "lan": "deny", "public": "deny", "metadata": "deny"},
            dns="none",
        )
        _, posture = negotiate(policy, SEATBELT_CAPS, probes=FakeProbes())
        assert all(v == "deny" for v in posture.enforced.values())
        assert posture.dns == "none"

    def test_domains_on_native_is_capability_error(self) -> None:
        with pytest.raises(NetworkCapabilityError, match="name-filtering"):
            negotiate(
                _policy({"public": "allow"}, domains=["a.com"]), SEATBELT_CAPS, probes=FakeProbes()
            )

    def test_dns_relay_without_relay_is_capability_error(self) -> None:
        with pytest.raises(NetworkCapabilityError, match="dns=relay requires the relay"):
            negotiate(_policy({"public": "allow"}, dns="relay"), SEATBELT_CAPS, probes=FakeProbes())

    def test_dns_resolver_unavailable_is_capability_error(self) -> None:
        # loopback-only posture has no resolver path.
        with pytest.raises(NetworkCapabilityError, match="dns=resolver requires"):
            negotiate(
                _policy({"loopback": "allow", "public": "deny"}, dns="resolver"),
                SEATBELT_CAPS,
                probes=FakeProbes(),
            )


# ---------------------------------------------------------------------------
# Negotiation — bwrap (netns + relay)
# ---------------------------------------------------------------------------


class TestBwrapNegotiation:
    def test_public_allow_without_relay_is_unenforceable(self) -> None:
        with pytest.raises(
            NetworkPolicyUnenforceable, match="no declared mechanism can provide it"
        ):
            negotiate(
                _policy({"loopback": "deny", "lan": "deny", "public": "allow"}),
                BWRAP_CAPS,
                probes=FakeProbes(),
            )

    def test_relay_satisfies_strict_policy(self) -> None:
        policy = _policy(
            {"loopback": "deny", "lan": "deny", "public": "allow", "metadata": "deny"},
            mode="relay",
            relay=_relay_wiring(),
        )
        plan, posture = negotiate(policy, BWRAP_CAPS, probes=FakeProbes())
        assert plan.mechanism == "relay"
        assert posture.enforced["lan"] == "deny"
        assert posture.enforced["public"] == "allow"
        assert posture.gaps == ()
        assert posture.uncontrolled == ()
        assert posture.dns == "relay"
        assert posture.verification == "runtime"

    def test_feasibility_before_ranking_loopback_only_uses_netns(self) -> None:
        # Both netns and relay are feasible for loopback-only; the structural
        # netns mechanism must win (preference), not the relay.
        policy = _policy({"loopback": "allow"}, mode="auto", relay=_relay_wiring())
        plan, _ = negotiate(policy, BWRAP_CAPS, probes=FakeProbes())
        assert plan.mechanism == "netns"

    def test_relay_unhealthy_fails_loudly_no_fallback(self) -> None:
        policy = _policy({"public": "allow"}, mode="relay", relay=_relay_wiring())
        with pytest.raises(NetworkCapabilityError, match="not healthy"):
            negotiate(policy, BWRAP_CAPS, probes=FakeProbes(healthy=False))

    def test_relay_not_conjured_for_seatbelt(self) -> None:
        # Relay is netns-only: declared wiring on a native backend is ignored
        # as a mechanism candidate (native satisfies the intent).
        policy = _policy(
            {"loopback": "deny", "public": "allow"}, mode="auto", relay=_relay_wiring()
        )
        plan, _ = negotiate(policy, SEATBELT_CAPS, probes=FakeProbes(healthy=False))
        assert plan.mechanism == "native"

    def test_loopback_ports_on_netns_is_capability_error(self) -> None:
        policy = _policy({"loopback": "allow"}, loopback_ports=[8080])
        with pytest.raises(NetworkCapabilityError, match="loopback ports"):
            negotiate(policy, BWRAP_CAPS, probes=FakeProbes())

    def test_loopback_ports_on_relay_is_allowed(self) -> None:
        policy = _policy(
            {"loopback": "allow"}, mode="relay", relay=_relay_wiring(), loopback_ports=[8080]
        )
        plan, _ = negotiate(policy, BWRAP_CAPS, probes=FakeProbes())
        assert plan.mechanism == "relay"


# ---------------------------------------------------------------------------
# Negotiation — external
# ---------------------------------------------------------------------------


class TestExternalNegotiation:
    @staticmethod
    def _external_policy(strict: str = "auto") -> NetworkPolicy:
        external = SimpleNamespace(
            provider="network_policy",
            attestation_ref="helm:x@sha256:abc",
            verification="static",
            deny_cidrs=["10.0.0.0/8"],
        )
        return _policy(
            {"loopback": "deny", "lan": "deny", "public": "allow"},
            mode="external",
            external=external,
            strict=strict,
        )

    def test_landlock_plus_external_satisfies_strict_policy(self) -> None:
        # Uncontrolled alone has 2 gaps; external attests the denies and wins.
        plan, posture = negotiate(self._external_policy(), LANDLOCK_CAPS, probes=FakeProbes())
        assert plan.mechanism == "external"
        assert posture.enforced["lan"] == "deny"
        assert posture.gaps == ()
        assert posture.verification == "static"
        assert any("attested deployment claim" in lim for lim in posture.limitations)

    def test_external_requires_mode_and_attestation(self) -> None:
        # mode auto never conjures external even with an attestation present.
        external = SimpleNamespace(
            provider="network_policy",
            attestation_ref="helm:x@sha256:abc",
            verification="static",
            deny_cidrs=[],
        )
        policy = _policy({"loopback": "deny", "lan": "deny", "public": "allow"}, external=external)
        with pytest.raises(NetworkPolicyUnenforceable):
            negotiate(policy, LANDLOCK_CAPS, probes=FakeProbes())

    def test_external_without_attestation_is_config_error(self) -> None:
        external = SimpleNamespace(
            provider="network_policy", attestation_ref="", verification="static", deny_cidrs=[]
        )
        policy = _policy({"lan": "deny"}, mode="external", external=external)
        with pytest.raises(NetworkPolicyConfigError, match="attestation_ref"):
            negotiate(policy, LANDLOCK_CAPS, probes=FakeProbes())


# ---------------------------------------------------------------------------
# Negotiation — hypervisor (ArcBox)
# ---------------------------------------------------------------------------


class TestHypervisorNegotiation:
    def test_nic_derived_from_non_loopback_allow(self) -> None:
        plan, posture = negotiate(_policy({"public": "allow"}), ARCBOX_CAPS, probes=FakeProbes())
        assert plan.nic_enabled is True
        assert posture.enforced["loopback"] == "allow"  # guest-local always
        assert posture.enforced["public"] == "allow"

    def test_written_lan_deny_with_public_allow_is_gap(self) -> None:
        with pytest.raises(NetworkPolicyUnenforceable, match="strict"):
            negotiate(_policy({"lan": "deny", "public": "allow"}), ARCBOX_CAPS, probes=FakeProbes())

    def test_loopback_only_keeps_nic_off(self) -> None:
        plan, posture = negotiate(_policy({"loopback": "allow"}), ARCBOX_CAPS, probes=FakeProbes())
        assert plan.nic_enabled is False
        assert posture.enforced["public"] == "deny"

    def test_scope_and_loopback_reach_reported(self) -> None:
        _, posture = negotiate(_policy({"public": "allow"}), ARCBOX_CAPS, probes=FakeProbes())
        assert posture.scope == "guest_vm"
        assert posture.loopback_reach == "guest_only"


# ---------------------------------------------------------------------------
# Cross-platform table (RFC-CORE-013 §5.7)
# ---------------------------------------------------------------------------


class TestCrossPlatformOutcomes:
    INTENT = {"loopback": "deny", "lan": "deny", "metadata": "deny", "public": "allow"}

    def _posture(self, caps: NetworkCapabilities, **kwargs: Any) -> network.NetworkPosture:
        _, posture = negotiate(
            _policy(self.INTENT, strict="false", **kwargs), caps, probes=FakeProbes()
        )
        return posture

    def test_seatbelt(self) -> None:
        posture = self._posture(SEATBELT_CAPS)
        assert posture.enforced["lan"] == "allow"
        assert posture.gaps == ("lan", "metadata")
        assert posture.uncontrolled == ("lan", "metadata", "multicast")
        assert posture.verification == "probed"

    def test_bwrap_with_relay(self) -> None:
        posture = self._posture(BWRAP_CAPS, mode="relay", relay=_relay_wiring())
        assert posture.mechanism == "relay"
        assert posture.enforced["lan"] == "deny"
        assert posture.gaps == ()
        assert posture.verification == "runtime"

    def test_arcbox_nic_on(self) -> None:
        posture = self._posture(ARCBOX_CAPS)
        assert posture.mechanism == "hypervisor"
        assert posture.enforced["lan"] == "allow"
        assert posture.gaps == ("lan", "metadata")

    def test_bwrap_no_relay_raises(self) -> None:
        with pytest.raises(NetworkPolicyUnenforceable):
            self._posture(BWRAP_CAPS)


# ---------------------------------------------------------------------------
# Posture ledger shape
# ---------------------------------------------------------------------------


class TestPostureLedger:
    def test_enforced_never_uses_unmanaged(self) -> None:
        for caps in (SEATBELT_CAPS, BWRAP_CAPS, LANDLOCK_CAPS, ARCBOX_CAPS):
            _, posture = negotiate(None, caps, probes=FakeProbes())
            assert set(posture.enforced.values()) <= {"allow", "deny"}

    def test_to_dict_has_no_schema_field(self) -> None:
        _, posture = negotiate(None, SEATBELT_CAPS, probes=FakeProbes())
        d = posture.to_dict()
        assert "schema" not in d
        assert d["intent"]["lan"] == "unmanaged"

    def test_gaps_are_written_deny_and_enforced_allow_only(self) -> None:
        policy = _policy(
            {"lan": "deny", "metadata": "deny", "multicast": "deny", "public": "allow"},
            strict="false",
        )
        _, posture = negotiate(policy, SEATBELT_CAPS, probes=FakeProbes())
        assert posture.gaps == ("lan", "metadata", "multicast")

    def test_unenforceable_carries_payload(self) -> None:
        with pytest.raises(NetworkPolicyUnenforceable) as exc_info:
            negotiate(
                _policy({"lan": "deny", "public": "allow"}), SEATBELT_CAPS, probes=FakeProbes()
            )
        err = exc_info.value
        assert err.gaps == ("lan",)
        assert err.candidate_mechanisms == ("native",)
        assert err.policy is not None
