"""Sandbox backend factory: registry-based backend construction.

Each sandbox backend (ArcBox, future Docker/Kata/gVisor/…) registers a
factory function here. The :class:`AgentBuilder` calls
:func:`create_sandbox_backend` with a :class:`SandboxBackendConfig`, which
dispatches to the registered factory by ``type``. New backends are added by:

1. Defining a backend config model in ``config/models.py``.
2. Implementing the backend class (inheriting ``BaseSandbox``).
3. Registering a factory here via :func:`register_backend_factory`.

This decouples the builder from any specific backend — it never imports a
backend module directly; the factory does the lazy import.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from soothe_nano.config.models import (
    ArcBoxBackendConfig,
    NetworkPolicyConfig,
    OsLocalSandboxConfig,
    SandboxBackendConfig,
    _register_backend_type,
)

if TYPE_CHECKING:
    from soothe_deepagents.backends.protocol import BackendProtocol

logger = logging.getLogger(__name__)

# Register the built-in backend types.
_register_backend_type("arcbox")
_register_backend_type("os_sandbox")


# Type of a factory function: takes the backend-specific config and the
# backend-neutral network policy (RFC-CORE-013), returns a BackendProtocol
# (specifically a SandboxBackendProtocol).
BackendFactory = Callable[[Any, "NetworkPolicyConfig | None"], "BackendProtocol"]

# Config attribute on SandboxBackendConfig for each registered backend type
# (``"arcbox" -> config.arcbox``). Registered alongside the factory so
# dispatch is data-driven — no per-type branches (RFC-CORE-013 §5.12).
_CONFIG_ATTRS: dict[str, str] = {}


class SandboxBackendFactory:
    """Registry of sandbox backend factory functions, keyed by type name.

    Backends register themselves at import time (or explicitly). The builder
    resolves the factory by ``SandboxBackendConfig.type`` and delegates
    construction. This is the single extension point for new backends.
    """

    _factories: dict[str, BackendFactory] = {}

    @classmethod
    def register(cls, backend_type: str, factory: BackendFactory, *, config_attr: str) -> None:
        """Register a factory function for a backend type.

        Args:
            backend_type: Type discriminator string (e.g. ``"arcbox"``).
            factory: Callable that takes the backend-specific config model
                and the network policy, and returns a ``BackendProtocol``.
            config_attr: Attribute name of the backend sub-config on
                ``SandboxBackendConfig`` (e.g. ``"arcbox"``).
        """
        cls._factories[backend_type] = factory
        _CONFIG_ATTRS[backend_type] = config_attr
        _register_backend_type(backend_type)
        logger.debug("Registered sandbox backend factory: %s", backend_type)

    @classmethod
    def create(
        cls,
        config: SandboxBackendConfig,
        *,
        network: NetworkPolicyConfig | None = None,
    ) -> BackendProtocol:
        """Create a sandbox backend from the discriminated config.

        Dispatches through the registry (type name → config attribute →
        factory) — no per-type branches (RFC-CORE-013 §5.12). Raises
        ``ValueError`` for unknown types or a missing sub-config.

        Args:
            config: The resolved ``SandboxBackendConfig`` from ``SandboxConfig``.
            network: The backend-neutral network policy
                (``security.sandbox.network``, RFC-CORE-013); backends
                negotiate it against their declared capabilities.
        """
        factory = cls._factories.get(config.type)
        if factory is None:
            known = ", ".join(sorted(cls._factories)) or "(none)"
            msg = (
                f"No sandbox backend factory registered for type "
                f"{config.type!r}. Known types: {known}."
            )
            raise ValueError(msg)

        config_attr = _CONFIG_ATTRS.get(config.type, config.type)
        sub_config = getattr(config, config_attr, None)
        if sub_config is None:
            msg = (
                f"sandbox.backend.type={config.type!r} requires the "
                f"sandbox.backend.{config_attr} config block"
            )
            raise ValueError(msg)
        return factory(sub_config, network)


def _arcbox_factory(
    cfg: ArcBoxBackendConfig, network: NetworkPolicyConfig | None
) -> BackendProtocol:
    """Create an ``ArcBoxBackend`` from ``ArcBoxBackendConfig``.

    Lazy import so the arcbox module (and its SDK dependency) is only loaded
    when the arcbox backend is actually selected. The guest NIC is derived
    from the negotiated plan (RFC-CORE-013 §5.11).
    """
    from soothe_nano.sandbox.arcbox import ArcBoxBackend

    return ArcBoxBackend.from_config(
        image=cfg.image,
        vcpus=cfg.vcpus,
        mem_mib=cfg.mem_mib,
        network_policy=network,
        workspace_root=cfg.workspace_root,
        default_timeout=cfg.default_timeout,
        connect_timeout=cfg.connect_timeout,
        idle_timeout_seconds=cfg.idle_timeout_seconds,
        min_free_bytes=cfg.min_free_bytes,
        api_url=cfg.api_url,
        api_key=cfg.api_key,
        socket_path=cfg.socket_path,
    )


def _os_sandbox_factory(
    cfg: OsLocalSandboxConfig, network: NetworkPolicyConfig | None
) -> BackendProtocol:
    """Create an ``OsLocalSandbox`` from ``OsLocalSandboxConfig``.

    Lazy import so the backend module is only loaded when os_sandbox is
    actually selected. Construction runs the tier capability probe and the
    network negotiation, and fails loudly when prerequisites are missing or
    the policy is unenforceable (never a host fallback).
    """
    from soothe_nano.sandbox.os_local import OsLocalSandbox

    return OsLocalSandbox(cfg, network=network)


# Register the built-in factories.
SandboxBackendFactory.register("arcbox", _arcbox_factory, config_attr="arcbox")
SandboxBackendFactory.register("os_sandbox", _os_sandbox_factory, config_attr="os_sandbox")


def create_sandbox_backend(
    config: SandboxBackendConfig,
    *,
    network: NetworkPolicyConfig | None = None,
) -> BackendProtocol:
    """Convenience wrapper for :meth:`SandboxBackendFactory.create`."""
    return SandboxBackendFactory.create(config, network=network)
