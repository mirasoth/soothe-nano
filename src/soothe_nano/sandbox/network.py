"""Unified sandbox network policy — intent, capabilities, negotiation, posture.

RFC-CORE-013. This module is the single policy engine for sandbox network
access. It is **pure**: it imports no sandbox backend (``os_local``,
``arcbox``, ``factory``), no pydantic config model, and performs no I/O —
backends and tests supply an injected :class:`ProbeBundle` for relay
healthchecks. Backends declare what their mechanism can enforce as
:class:`NetworkCapabilities` data; :func:`negotiate` decides whether the
operator intent is satisfiable, by which mechanism, and emits the honest
two-column :class:`NetworkPosture` ledger.

Contract highlights (RFC-CORE-013 §5):

* ``intent`` and ``enforced`` never share fields. The ``enforced`` column
  states reachability **facts** (``allow`` / ``deny``) and never uses the
  ``unmanaged`` token; ``uncontrolled`` lists the classes the mechanism has
  no independent handle on; ``gaps == written deny ∧ enforced allow``.
* Feasibility filtering happens **before** ranking: a mechanism that cannot
  deliver a written ``allow`` is never a candidate, so a weaker native tier
  can never "win" a tiebreak and then raise while a satisfying relay is
  available.
* Failure is always fail-closed; there is no direct-egress fallback path.
* The relay mechanism is available only on netns-scope backends (bwrap): its
  fail-closed property depends on the netns having no route out. The relay
  sidecar must enforce the negotiated class decisions — its configuration
  source is the same ``security.sandbox.network`` policy (see the flowjet
  egress-relay mechanism note).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

__all__ = [
    "NETWORK_CLASSES",
    "DnsMode",
    "Mechanism",
    "NetworkCapabilities",
    "NetworkClass",
    "NetworkClassRule",
    "NetworkCapabilityError",
    "NetworkPlan",
    "NetworkPolicy",
    "NetworkPolicyConfigError",
    "NetworkPolicyError",
    "NetworkPolicySource",
    "NetworkPolicyUnenforceable",
    "NetworkPosture",
    "ProbeBundle",
    "Scope",
    "Verification",
    "classify_address",
    "negotiate",
    "parse_policy",
]


# ---------------------------------------------------------------------------
# Registry and rule vocabulary (RFC-CORE-013 §5.1/§5.2)
# ---------------------------------------------------------------------------

NetworkClass = Literal["loopback", "lan", "public", "metadata", "multicast"]
NetworkClassRule = Literal["allow", "deny", "unmanaged"]
Mechanism = Literal["native", "netns", "relay", "hypervisor", "external", "uncontrolled"]
Scope = Literal["host_process", "netns", "guest_vm", "pod"]
Verification = Literal["static", "probed", "runtime"]
DnsMode = Literal["resolver", "relay", "none"]

#: Closed class registry — the single source for valid class keys.
NETWORK_CLASSES: tuple[NetworkClass, ...] = (
    "loopback",
    "lan",
    "public",
    "metadata",
    "multicast",
)

_UNMANAGED: NetworkClassRule = "unmanaged"

_NON_LOOPBACK_CLASSES: tuple[NetworkClass, ...] = ("lan", "public", "metadata", "multicast")

# Mechanism preference for ranking (after the gap count): the simpler and
# more local the enforcement, the earlier. Verification level is the final
# tiebreak. (RFC-CORE-013 §5.6; native > hypervisor > netns > relay >
# external > uncontrolled, then runtime > probed > static.)
_MECHANISM_PREFERENCE: dict[Mechanism, int] = {
    "native": 0,
    "hypervisor": 1,
    "netns": 2,
    "relay": 3,
    "external": 4,
    "uncontrolled": 5,
}
_VERIFICATION_PREFERENCE: dict[Verification, int] = {
    "runtime": 0,
    "probed": 1,
    "static": 2,
}

# Address classification table (RFC-CORE-013 §5.2). Checked in order:
# loopback → metadata → lan → multicast → public.
_LAN_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
)
_METADATA_ADDRESSES = frozenset(
    ipaddress.ip_address(a) for a in ("169.254.169.254", "fd00:ec2::254")
)
_MULTICAST_NETWORKS = (
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("ff00::/8"),
)


def classify_address(text: str) -> NetworkClass:
    """Classify one destination address into the closed class registry.

    IPv4-mapped IPv6 is classified by its embedded IPv4 address; alternate
    textual forms cannot smuggle a denied address past the policy
    (RFC-CORE-013 §5.2). Raises ``ValueError`` for non-address input.
    """
    addr = ipaddress.ip_address(text)
    if isinstance(addr, ipaddress.IPv6Address):
        mapped = addr.ipv4_mapped
        if mapped is not None:
            addr = mapped
    if addr.is_loopback:
        return "loopback"
    if addr in _METADATA_ADDRESSES:
        return "metadata"
    if any(addr in net for net in _LAN_NETWORKS):
        return "lan"
    if any(addr in net for net in _MULTICAST_NETWORKS):
        return "multicast"
    return "public"


# ---------------------------------------------------------------------------
# Configuration source protocols (structural — no pydantic import)
# ---------------------------------------------------------------------------


@runtime_checkable
class _RelaySource(Protocol):
    @property
    def transport(self) -> str: ...

    @property
    def socket(self) -> str: ...

    @property
    def shim(self) -> str: ...

    @property
    def fail_closed(self) -> bool: ...


@runtime_checkable
class _ExternalSource(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def attestation_ref(self) -> str: ...

    @property
    def verification(self) -> str: ...

    @property
    def deny_cidrs(self) -> Sequence[str]: ...


@runtime_checkable
class _EnforcementSource(Protocol):
    @property
    def mode(self) -> str: ...

    @property
    def relay(self) -> _RelaySource | None: ...

    @property
    def external(self) -> _ExternalSource | None: ...


@runtime_checkable
class NetworkPolicySource(Protocol):
    """Structural shape of ``NetworkPolicyConfig`` (duck-typed, load-validated).

    Read-only properties keep the protocol covariant, so pydantic models
    whose fields are ``Literal`` / ``dict[Literal, Literal]`` satisfy it
    without a cast. Validation of the block happened at config load.
    """

    @property
    def classes(self) -> Mapping[NetworkClass, NetworkClassRule]: ...

    @property
    def loopback_ports(self) -> Sequence[int] | None: ...

    @property
    def domains(self) -> Sequence[str] | None: ...

    @property
    def unix_sockets(self) -> Sequence[str]: ...

    @property
    def dns(self) -> str: ...

    @property
    def strict(self) -> str | bool: ...

    @property
    def enforcement(self) -> _EnforcementSource: ...


# ---------------------------------------------------------------------------
# Runtime types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NetworkPolicy:
    """Resolved operator intent (RFC-CORE-013 §5.1/§5.4).

    Unspecified classes are materialized as ``unmanaged`` and ``strict`` is
    already resolved (``auto`` → ``True`` inside any written policy; the
    omitted-key case never constructs a policy).
    """

    classes: dict[NetworkClass, NetworkClassRule]
    loopback_ports: tuple[int, ...] | None
    domains: tuple[str, ...] | None
    unix_sockets: tuple[str, ...]
    dns: Literal["auto", "resolver", "relay", "none"]
    strict: bool
    enforcement_mode: Literal["auto", "native", "relay", "external"]
    relay_transport: Literal["uds", "http_proxy", "socks5"] = "uds"
    relay_socket: str | None = None
    relay_shim: str | None = None
    external_attestation: str | None = None

    def rule(self, cls: NetworkClass) -> NetworkClassRule:
        return self.classes.get(cls, _UNMANAGED)


@dataclass(frozen=True)
class NetworkCapabilities:
    """What one mechanism can actually do (RFC-CORE-013 §5.5).

    ``provides`` and ``selectable`` are distinct on purpose: a hypervisor can
    *provide* every class by turning the guest NIC on but cannot *selectively
    deny* anything. Feasibility uses ``provides``; the honest ledger uses the
    projection of the chosen mechanism.
    """

    mechanism: Mechanism
    enforced_by: str
    provides: frozenset[NetworkClass]
    selectable: frozenset[NetworkClass]
    name_filtering: bool
    dns_modes: frozenset[DnsMode]
    scope: Scope
    loopback_reach: Literal["host", "netns_local", "guest_only", "pod_local"]
    bypass_surface: str
    verification: Verification
    fail_closed: bool


@dataclass(frozen=True)
class NetworkPlan:
    """The chosen mechanism and its wiring (RFC-CORE-013 §5.6)."""

    mechanism: Mechanism
    enforced_by: str
    nic_enabled: bool = False
    relay_transport: Literal["uds", "http_proxy", "socks5"] = "uds"
    relay_socket: str | None = None
    relay_shim: str | None = None
    dns: DnsMode = "none"


@dataclass(frozen=True)
class NetworkPosture:
    """The honest two-column ledger (RFC-CORE-013 §5.7). No ``schema`` field.

    ``enforced`` states reachability facts (``allow`` / ``deny``) and never
    ``unmanaged``; ``gaps == written deny ∧ enforced allow``; classes that are
    unreachable but uncontrollable produce no gap — ``uncontrolled`` records
    that this is structural, not selective.
    """

    source: Literal["operator_intent", "tier_default"]
    strict: bool
    intent: dict[NetworkClass, NetworkClassRule]
    enforced: dict[NetworkClass, Literal["allow", "deny"]]
    uncontrolled: tuple[NetworkClass, ...]
    gaps: tuple[NetworkClass, ...]
    mechanism: Mechanism
    enforced_by: str
    scope: Scope
    loopback_reach: str
    dns: DnsMode
    domains: tuple[str, ...] | None
    verification: Verification
    fail_closed: bool
    residual_risk: tuple[str, ...] = field(default_factory=tuple)
    limitations: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "strict": self.strict,
            "intent": dict(self.intent),
            "enforced": dict(self.enforced),
            "uncontrolled": self.uncontrolled,
            "gaps": self.gaps,
            "mechanism": self.mechanism,
            "enforced_by": self.enforced_by,
            "scope": self.scope,
            "loopback_reach": self.loopback_reach,
            "dns": self.dns,
            "domains": self.domains,
            "verification": self.verification,
            "fail_closed": self.fail_closed,
            "residual_risk": self.residual_risk,
            "limitations": self.limitations,
        }


# ---------------------------------------------------------------------------
# Errors (RFC-CORE-013 §5.8)
# ---------------------------------------------------------------------------


class NetworkPolicyError(Exception):
    """Base class for network-policy failures.

    Backends re-raise these as their own exception type (e.g.
    ``OsSandboxConfigError``) so existing callers keep matching; the
    structured payload stays attached and the original error is preserved as
    ``__cause__``.
    """


class NetworkPolicyConfigError(NetworkPolicyError):
    """Load-time: dead keys, unknown classes, boolean policy, contradictions."""


class NetworkCapabilityError(NetworkPolicyError):
    """Construction: probes failed, or a well-formed rule needs a capability
    the probed mechanism does not have (``domains``, ``loopback_ports``,
    ``dns: relay``)."""


class NetworkPolicyUnenforceable(NetworkPolicyError):  # noqa: N818 — RFC-fixed name
    """Negotiation: a written ``allow`` with no feasible mechanism, or
    ``strict`` with any gap. Carries the policy, capabilities, gaps, and the
    candidate mechanisms that would satisfy the intent."""

    def __init__(
        self,
        message: str,
        *,
        policy: NetworkPolicy | None,
        caps: NetworkCapabilities,
        gaps: tuple[NetworkClass, ...],
        candidate_mechanisms: tuple[str, ...],
    ) -> None:
        super().__init__(message)
        self.policy = policy
        self.caps = caps
        self.gaps = gaps
        self.candidate_mechanisms = candidate_mechanisms


# ---------------------------------------------------------------------------
# Probes (injected — this module performs no I/O)
# ---------------------------------------------------------------------------


@runtime_checkable
class ProbeBundle(Protocol):
    """Callable bundle supplied by the backend (or fakes, in tests)."""

    def relay_health(self, socket_path: str) -> bool: ...


# ---------------------------------------------------------------------------
# Parsing (load-time semantics)
# ---------------------------------------------------------------------------


def parse_policy(source: NetworkPolicySource | None) -> NetworkPolicy | None:
    """Resolve a written policy block; ``None`` means no operator intent.

    Unspecified classes materialize as ``unmanaged``; ``strict: auto``
    resolves to ``True`` (parse only ever sees a written block — the
    omitted-key case is the tier default and never reaches here). Wiring
    fields are copied verbatim; validation of the block itself happened at
    config load (RFC-CORE-013 §5.4/§5.8).
    """
    if source is None:
        return None
    classes: dict[NetworkClass, NetworkClassRule] = {}
    for key, rule in dict(source.classes).items():
        if key not in NETWORK_CLASSES:
            known = ", ".join(NETWORK_CLASSES)
            msg = f"unknown network class {key!r} — known classes: {known}"
            raise NetworkPolicyConfigError(msg)
        if rule not in ("allow", "deny", "unmanaged"):
            msg = f"invalid network class rule {rule!r} for {key!r} (allow | deny | unmanaged)"
            raise NetworkPolicyConfigError(msg)
        classes[key] = rule  # type: ignore[assignment]
    for cls in NETWORK_CLASSES:
        classes.setdefault(cls, _UNMANAGED)
    mode = source.enforcement.mode
    if mode not in ("auto", "native", "relay", "external"):
        msg = f"invalid enforcement mode {mode!r} (auto | native | relay | external)"
        raise NetworkPolicyConfigError(msg)
    relay = source.enforcement.relay
    external = source.enforcement.external
    strict = source.strict
    if strict == "auto":
        strict_resolved = True
    elif isinstance(strict, str):
        strict_resolved = strict.strip().lower() == "true"
    else:
        strict_resolved = bool(strict)
    return NetworkPolicy(
        classes=classes,
        loopback_ports=tuple(source.loopback_ports) if source.loopback_ports is not None else None,
        domains=tuple(source.domains) if source.domains is not None else None,
        unix_sockets=tuple(source.unix_sockets),
        dns=source.dns,  # type: ignore[arg-type]
        strict=strict_resolved,
        enforcement_mode=mode,  # type: ignore[arg-type]
        relay_transport=getattr(relay, "transport", "uds"),  # type: ignore[assignment]
        relay_socket=getattr(relay, "socket", None),
        relay_shim=getattr(relay, "shim", None),
        external_attestation=getattr(external, "attestation_ref", None),
    )


# ---------------------------------------------------------------------------
# Negotiation (RFC-CORE-013 §5.6 — the single decision point)
# ---------------------------------------------------------------------------


def _relay_candidate(
    policy: NetworkPolicy,
    caps: NetworkCapabilities,
    probes: ProbeBundle,
) -> NetworkCapabilities | None:
    """Relay is available only on netns-scope backends with declared wiring
    that passes the creation-time healthcheck (fail-closed: a declared but
    unhealthy relay is an error, never skipped)."""
    if caps.mechanism != "netns":
        return None
    if policy.enforcement_mode not in ("auto", "relay"):
        return None
    if policy.relay_socket is None or policy.relay_shim is None:
        return None
    if not probes.relay_health(policy.relay_socket):
        msg = (
            "egress relay declared but not healthy "
            f"(socket {policy.relay_socket!r}) — the session is not created and "
            "there is no direct-egress fallback"
        )
        raise NetworkCapabilityError(msg)
    return NetworkCapabilities(
        mechanism="relay",
        enforced_by="relay",
        provides=frozenset(NETWORK_CLASSES),
        selectable=frozenset(NETWORK_CLASSES),
        name_filtering=True,
        dns_modes=frozenset({"relay", "none"}),
        scope="netns",
        loopback_reach="netns_local",
        bypass_surface="libc hook; static/raw-syscall tools fail closed (no netns route)",
        verification="runtime",
        fail_closed=True,
    )


def _external_candidate(
    policy: NetworkPolicy,
    caps: NetworkCapabilities,
) -> NetworkCapabilities | None:
    """External enforcement is a deliberate claim: only ``mode: external``
    with an attestation selects it — ``auto`` never conjures one."""
    if policy.enforcement_mode != "external":
        return None
    if not policy.external_attestation:
        msg = "enforcement.mode=external requires external.attestation_ref"
        raise NetworkPolicyConfigError(msg)
    return NetworkCapabilities(
        mechanism="external",
        enforced_by="external",
        provides=frozenset(NETWORK_CLASSES),
        selectable=frozenset({"lan", "public", "metadata"}),
        name_filtering=False,
        dns_modes=frozenset({"resolver", "none"}),
        scope=caps.scope,
        loopback_reach=caps.loopback_reach,
        bypass_surface="cni policy controller",
        verification="static",
        fail_closed=False,
    )


def _nic_enabled(policy: NetworkPolicy | None) -> bool:
    """Guest NIC derivation for the hypervisor mechanism: the NIC is on iff a
    non-loopback class is allowed (loopback is guest-local regardless)."""
    if policy is None:
        return False
    return any(policy.rule(c) == "allow" for c in _NON_LOOPBACK_CLASSES)


def _project_enforced(
    mechanism: Mechanism,
    intent: Mapping[NetworkClass, NetworkClassRule],
    *,
    nic_enabled: bool,
) -> dict[NetworkClass, Literal["allow", "deny"]]:
    """Reachability facts per class (RFC-CORE-013 §5.7). Never ``unmanaged``.

    Unmanaged classes take the mechanism's structural default — the same
    posture RFC-CORE-012 documented per tier — so no intent is invented:
    native defaults to public-only, netns to loopback-only, the hypervisor to
    an isolated guest, and the relay fail-closes everything except the
    (empty) netns loopback.
    """

    def rule(cls: NetworkClass) -> NetworkClassRule:
        return intent.get(cls, _UNMANAGED)

    enforced: dict[NetworkClass, Literal["allow", "deny"]] = {}
    if mechanism == "native":
        public: Literal["allow", "deny"] = "deny" if rule("public") == "deny" else "allow"
        enforced["loopback"] = "allow" if rule("loopback") == "allow" else "deny"
        enforced["public"] = public
        for cls in _NON_LOOPBACK_CLASSES:
            if cls != "public":
                enforced[cls] = public
    elif mechanism == "netns":
        enforced["loopback"] = "allow"
        for cls in _NON_LOOPBACK_CLASSES:
            enforced[cls] = "deny"
    elif mechanism == "relay":
        for cls in NETWORK_CLASSES:
            r = rule(cls)
            if r == "allow":
                enforced[cls] = "allow"
            elif r == "deny":
                enforced[cls] = "deny"
            else:
                # Unmanaged: the (empty) netns loopback stays reachable;
                # everything else fail-closes at the relay.
                enforced[cls] = "allow" if cls == "loopback" else "deny"
    elif mechanism == "hypervisor":
        # Guest-local loopback: intent deny is enforced-but-inert (nothing
        # listens there; host daemons are unreachable regardless — the
        # honesty lives in ``loopback_reach: guest_only`` and the
        # ``uncontrolled`` set). Unmanaged keeps the guest-local default.
        r_loopback = rule("loopback")
        enforced["loopback"] = "deny" if r_loopback == "deny" else "allow"
        for cls in _NON_LOOPBACK_CLASSES:
            enforced[cls] = "allow" if nic_enabled else "deny"
    elif mechanism == "external":
        # Attested claim: denied classes denied, everything else reachable.
        for cls in NETWORK_CLASSES:
            enforced[cls] = "deny" if rule(cls) == "deny" else "allow"
    else:  # uncontrolled (Landlock): full host network
        for cls in NETWORK_CLASSES:
            enforced[cls] = "allow"
    return enforced


_UNCONTROLLED_BY_MECHANISM: dict[Mechanism, tuple[NetworkClass, ...]] = {
    "native": ("lan", "metadata", "multicast"),
    "netns": ("lan", "public", "metadata", "multicast"),
    "relay": (),
    "hypervisor": NETWORK_CLASSES,
    "external": ("loopback", "multicast"),
    "uncontrolled": NETWORK_CLASSES,
}


def _resolve_dns(
    policy: NetworkPolicy | None,
    mechanism: Mechanism,
    enforced: Mapping[NetworkClass, Literal["allow", "deny"]],
) -> DnsMode:
    if policy is not None and policy.dns != "auto":
        return policy.dns  # type: ignore[return-value]
    if mechanism == "relay":
        return "relay"
    if mechanism in ("native", "uncontrolled") and enforced.get("public") == "allow":
        return "resolver"
    if mechanism == "hypervisor" and enforced.get("public") == "allow":
        return "resolver"
    if mechanism == "uncontrolled":
        return "resolver"
    return "none"


def negotiate(
    policy: NetworkPolicy | None,
    caps: NetworkCapabilities,
    *,
    probes: ProbeBundle,
) -> tuple[NetworkPlan, NetworkPosture]:
    """Select the enforcement mechanism and emit the honest ledger.

    Feasibility filtering runs **before** ranking: a mechanism that cannot
    deliver a written ``allow`` is never a candidate. Ranking is by (gap
    count, mechanism preference, verification level). Raises
    :class:`NetworkPolicyUnenforceable` on an allow deficit or ``strict``
    with any gap, and :class:`NetworkCapabilityError` when a well-formed
    rule needs a capability the chosen mechanism lacks.
    """
    candidates: list[NetworkCapabilities] = [caps]
    if policy is not None:
        relay = _relay_candidate(policy, caps, probes)
        if relay is not None:
            candidates.append(relay)
        external = _external_candidate(policy, caps)
        if external is not None:
            candidates.append(external)

    intent: Mapping[NetworkClass, NetworkClassRule]
    if policy is None:
        intent = {cls: _UNMANAGED for cls in NETWORK_CLASSES}
    else:
        intent = policy.classes

    # Step 1 — feasibility filter (a written allow must be providable).
    allow_classes = [c for c in NETWORK_CLASSES if intent[c] == "allow"]
    feasible: list[NetworkCapabilities] = []
    for cand in candidates:
        if all(c in cand.provides for c in allow_classes):
            feasible.append(cand)
    if allow_classes and not feasible:
        names = ", ".join(c.mechanism for c in candidates) or "(none declared)"
        wanted = ", ".join(allow_classes)
        raise NetworkPolicyUnenforceable(
            f"network policy allows {wanted} but no declared mechanism can provide it "
            f"(available: {names}) — declare a relay or external enforcement, or "
            "narrow the allowed classes",
            policy=policy,
            caps=caps,
            gaps=(),
            candidate_mechanisms=tuple(c.mechanism for c in candidates),
        )

    # Step 1b — feature filter: a mechanism that cannot implement a required
    # *feature* (loopback port selection, name filtering, relay DNS) is not a
    # candidate either; if none of the feasible mechanisms can, that is a
    # capability error naming the mechanisms that could (RFC §5.8).
    def supports(cand: NetworkCapabilities) -> bool:
        if policy is None:
            return True
        if policy.loopback_ports is not None and "loopback" not in cand.selectable:
            return False
        if policy.domains is not None and not cand.name_filtering:
            return False
        if policy.dns == "relay" and cand.mechanism != "relay":
            return False
        return True

    supported = [cand for cand in feasible if supports(cand)]
    if feasible and not supported:
        if policy is not None and policy.domains is not None:
            msg = (
                "network.domains requires a name-filtering mechanism — only the "
                "relay can enforce a hostname allowlist"
            )
        elif policy is not None and policy.loopback_ports is not None:
            msg = (
                "network.loopback_ports requires a mechanism that can select "
                "loopback ports (the relay can)"
            )
        else:
            msg = "network.dns=relay requires the relay mechanism"
        raise NetworkCapabilityError(msg)

    # Step 2 — rank the supported set (gaps → preference → verification).
    def score(cand: NetworkCapabilities) -> tuple[int, int, int]:
        nic = _nic_enabled(policy) if cand.mechanism == "hypervisor" else False
        enforced = _project_enforced(cand.mechanism, intent, nic_enabled=nic)
        gaps = tuple(c for c in NETWORK_CLASSES if intent[c] == "deny" and enforced[c] == "allow")
        return (
            len(gaps),
            _MECHANISM_PREFERENCE[cand.mechanism],
            _VERIFICATION_PREFERENCE[cand.verification],
        )

    chosen = min(supported, key=score)

    nic_enabled = _nic_enabled(policy) if chosen.mechanism == "hypervisor" else False
    enforced = _project_enforced(chosen.mechanism, intent, nic_enabled=nic_enabled)
    gaps = tuple(c for c in NETWORK_CLASSES if intent[c] == "deny" and enforced[c] == "allow")

    # Allow deficit is impossible past the filter; strict-with-gap is fatal.
    strict = policy.strict if policy is not None else False
    if strict and gaps:
        detail = ", ".join(f"{c}: deny intended but reachable" for c in gaps)
        names = ", ".join(c.mechanism for c in feasible)
        raise NetworkPolicyUnenforceable(
            f"strict network policy cannot be enforced: {detail} (feasible mechanisms: "
            f"{names}) — declare a relay/external mechanism, write strict: false to "
            "accept the reported gaps, or leave the class unnamed",
            policy=policy,
            caps=chosen,
            gaps=gaps,
            candidate_mechanisms=tuple(c.mechanism for c in feasible),
        )

    dns = _resolve_dns(policy, chosen.mechanism, enforced)
    if policy is not None and policy.dns == "resolver":
        resolver_ok = "resolver" in chosen.dns_modes and (
            chosen.mechanism not in ("native", "hypervisor") or enforced.get("public") == "allow"
        )
        if not resolver_ok:
            msg = (
                "network.dns=resolver requires a mechanism with resolver access "
                "(public egress on the native/hypervisor tiers)"
            )
            raise NetworkCapabilityError(msg)

    uncontrolled = _UNCONTROLLED_BY_MECHANISM[chosen.mechanism]
    residual_risk: list[str] = []
    limitations: list[str] = []
    if dns == "resolver":
        residual_risk.append(
            "system resolver forwards hostname queries out of the machine "
            "(narrow hostname-encoded exfiltration channel)"
        )
    if gaps:
        residual_risk.append(
            "denied destination classes remain reachable (see gaps) — the "
            "mechanism cannot selectively deny them"
        )
    if chosen.mechanism == "native" and enforced.get("public") == "allow":
        limitations.append(
            "seatbelt remote filters address hosts only as * or localhost — "
            "private ranges and metadata endpoints cannot be selected"
        )
    if chosen.mechanism == "external":
        limitations.append(
            "external enforcement is an attested deployment claim, not a runtime "
            "proof (verification: static); pod-local loopback and multicast are "
            "not NetworkPolicy-addressable"
        )

    plan = NetworkPlan(
        mechanism=chosen.mechanism,
        enforced_by=chosen.enforced_by,
        nic_enabled=nic_enabled,
        relay_transport=policy.relay_transport if policy is not None else "uds",
        relay_socket=policy.relay_socket if policy is not None else None,
        relay_shim=policy.relay_shim if policy is not None else None,
        dns=dns,
    )
    posture = NetworkPosture(
        source="operator_intent" if policy is not None else "tier_default",
        strict=strict,
        intent=dict(intent),
        enforced=enforced,
        uncontrolled=uncontrolled,
        gaps=gaps,
        mechanism=chosen.mechanism,
        enforced_by=chosen.enforced_by,
        scope=chosen.scope,
        loopback_reach=chosen.loopback_reach,
        dns=dns,
        domains=policy.domains if policy is not None else None,
        verification=chosen.verification,
        fail_closed=chosen.fail_closed,
        residual_risk=tuple(residual_risk),
        limitations=tuple(limitations),
    )
    return plan, posture
