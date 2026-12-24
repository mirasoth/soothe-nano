"""Pydantic configuration models for Soothe."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from soothe_nano.config.constants import (
    DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS,
    DEFAULT_TASK_TIMEOUT_SECONDS,
    DEFAULT_TOOL_OUTPUT_CHARS,
    DEFAULT_TOOL_RESULT_EVICTION_MAX_TOKENS,
    DEFAULT_TOOL_RESULT_EVICTION_PROTECT_RECENT,
    DEFAULT_TOOL_RESULT_PER_MESSAGE_BUDGET,
    DEFAULT_TOOL_RESULT_PERSIST_THRESHOLD,
    DEFAULT_TOOL_RESULT_PREVIEW_CHARS,
)


class UIConfig(BaseModel):
    """Configuration for UI preferences.

    Args:
        theme: Theme name for the TUI (e.g., 'langchain', 'langchain-light').
    """

    theme: str | None = None
    """Theme preference for the TUI."""


class UpdateConfig(BaseModel):
    """Configuration for CLI update and auto-update preferences.

    Args:
        check: Whether to run a PyPI version check on startup (CLI).
        auto_update: Whether auto-update is enabled when an update is available.
    """

    check: bool = True
    """Run version check on CLI startup."""

    auto_update: bool = True
    """Auto-update preference."""


class ModelProviderConfig(BaseModel):
    """Configuration for a single model provider.

    One class serves both chat model providers and classifier backends. A
    provider is a classifier backend when ``provider_type`` is ``"typesafe"``
    (the TypeSafe ``/v1/systemone`` protocol); those entries use the `model`,
    `timeout_seconds`, and `max_states_per_request` fields, which chat
    providers ignore.

    Args:
        name: Provider name (e.g., `openai`, `openrouter`, `ollama`).
        api_base_url: Base URL for the provider's API endpoint.
        api_key: API key. Plain string or `${ENV_VAR}`.
        provider_type: Provider type for capability detection (`openai`,
            `anthropic`, `ollama`, `custom`), or `typesafe` for a classifier
            backend.
        models: Model names available from this provider (documentation only).
        streaming: Whether to stream this provider's responses. Set to `False`
            for OpenAI-compatible servers whose streaming endpoint is broken.
        max_tokens: Default maximum generation tokens for this provider's chat
            completions (model-agnostic).
        model: Single model identifier sent to a classifier backend.
        timeout_seconds: Per-request timeout for a classifier backend.
        max_states_per_request: Server-side batch cap for a classifier backend
            (NanoJev: 32 states).
    """

    name: str
    api_base_url: str | None = None
    api_key: str | None = None
    provider_type: str = "openai"
    models: list[str] = Field(default_factory=list)
    streaming: bool = True
    """Whether to enable LangChain streaming for this provider."""
    max_tokens: int | None = None
    """Default max generation tokens for this provider (model-agnostic)."""
    stream_timeout: float | None = Field(default=None, gt=0)
    """Streaming read timeout (seconds): error out when the endpoint sends no
    data for this long, instead of hanging until the litellm default (600s)."""
    model: str | None = None
    """Single model identifier sent to a classifier backend."""
    timeout_seconds: float | None = Field(default=None, gt=0)
    """Per-request timeout for classifier backends."""
    max_states_per_request: int | None = Field(default=None, ge=1, le=32)
    """Server-side batch cap for classifier backends."""


class ClassifierConfig(BaseModel):
    """Calibrated-probability classifier configuration.

    Shared by every consumer of the classifier — the host tool-approval gate
    and (future) nano internals that replace LLM round trips with local
    classification. Thresholds live here, not in each consumer, so a
    deployment calibrates once.

    A calibrated probability is only meaningful inside the endpoint's
    training distribution: `min_confidence` gates whether a verdict is
    trusted at all, and the two band thresholds map the trusted probability
    onto allow / escalate / reject.

    Consumers ask categorical (`Choice`) questions so each answer carries a
    selected label, the full probability distribution, and a confidence
    score. Binary (`Noul`) answers expose only a probability — they carry no
    confidence, so they cannot be gated for distribution shift.

    Args:
        enabled: Whether classification is consulted at all.
        provider: Name of a `providers` entry whose `provider_type` is
            `typesafe`.
        min_confidence: Minimum answer confidence to trust a verdict.
            Out-of-distribution inputs return diffuse distributions and
            therefore low confidence; below this the verdict is unusable and
            the caller falls back to its deterministic behaviour.
        min_margin: Minimum gap between the top two label probabilities.
            Near-ties indicate the endpoint cannot separate the options and
            are escalated rather than acted on.
        max_calls_per_turn: Cap on classified subjects per decision turn.
        suppress_min_confidence: Confidence floor for a verdict that
            *suppresses* downstream work — skipping a coverage audit, letting
            a call through unchallenged. Asymmetric by design: the fail-safe
            direction (run the audit, ask the operator) needs only
            `min_confidence`, because acting on a wrong suppression is more
            costly than doing the redundant work.
        strict: When true, untrusted or unavailable verdicts do not fall back
            to the caller's permissive default.
    """

    enabled: bool = False
    provider: str = "local-nanojev"
    min_confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    min_margin: float = Field(default=0.15, ge=0.0, le=1.0)
    suppress_min_confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    max_calls_per_turn: int = Field(default=4, ge=1)
    strict: bool = False

    def trusted(self, confidence: float | None) -> bool:
        """Whether an answer's confidence clears the distribution-shift floor.

        Args:
            confidence: Answer confidence, or `None` when the endpoint omits
                it (treated as usable — absence is not evidence of drift).
        """
        if confidence is None:
            return True
        return confidence >= self.min_confidence

    def decisive(self, probabilities: Mapping[str, float] | None) -> bool:
        """Whether the top label leads the runner-up by `min_margin`.

        Args:
            probabilities: Per-label probability distribution, or `None`.
        """
        if not probabilities:
            return True
        ordered = sorted((float(p) for p in probabilities.values()), reverse=True)
        if len(ordered) < 2:
            return True
        return (ordered[0] - ordered[1]) >= self.min_margin


class VectorStoreProviderConfig(BaseModel):
    """Configuration for a single vector store provider.

    Args:
        name: Provider identifier (used in router).
        provider_type: Backend type (pgvector, weaviate, in_memory).
        dsn: PostgreSQL DSN (pgvector). Plain string or `${ENV_VAR}`.
        index_type: Index type (pgvector): hnsw, ivfflat, none.
        url: Weaviate server URL. Plain string or `${ENV_VAR}`.
        api_key: Weaviate Cloud API key. Plain string or `${ENV_VAR}`.
        grpc_port: Weaviate gRPC port.
    """

    name: str
    provider_type: Literal["pgvector", "weaviate", "in_memory", "sqlite_vec"] = "sqlite_vec"

    # pgvector options
    dsn: str | None = None
    index_type: Literal["hnsw", "ivfflat", "none"] = "hnsw"

    # Weaviate options
    url: str | None = None
    api_key: str | None = None
    grpc_port: int = 50051


ModelRole = Literal["default", "fast", "think", "image", "ocr", "embedding"]
"""Valid purpose-based model roles.

- `default`: Main orchestrator reasoning (CoreAgent, failure analysis, system context).
- `fast`: Cheap/fast operations (intent classification, routing, scenario classification,
  deep_research subagents, memory extraction, document tooling).
- `think`: Stronger reasoning (planning, consensus validation, backoff reasoning).
- `image`: Vision-capable model (image analysis, vision preflight).
- `ocr`: Dedicated OCR / document text extraction model.
- `embedding`: Embedding model (MemU vector search, semantic memory).
"""


class ModelRouter(BaseModel):
    """Maps :data:`ModelRole` values to `provider_name:model_name` strings.

    Unset roles fall back to `default`.

    Args:
        default: Default model for orchestrator reasoning.
        think: Stronger model for planning and complex reasoning.
        fast: Cheap/fast model for classification and scoring.
        image: Vision-capable model for image understanding.
        ocr: OCR model for document text extraction.
    """

    default: str = "openai:gpt-4o-mini"
    think: str | None = None
    fast: str | None = None
    image: str | None = None
    ocr: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy_embedding_role(cls, data: Any) -> Any:
        """Reject removed `router.embedding` mappings."""
        if isinstance(data, dict) and "embedding" in data:
            msg = (
                "router.embedding has been removed. "
                "Configure embeddings via top-level embedding_profile instead."
            )
            raise ValueError(msg)
        return data


class RouterProfile(BaseModel):
    """Named preset combining a :class:`ModelRouter`.

    Use with `active_router_profile` on :class:`SootheConfig`
    to switch between deployment targets (cloud vs local) without editing role mappings.

    Args:
        name: Unique profile identifier (e.g. `production`, `local-deploy`).
        router: Role → `provider:model` mapping for this preset.
    """

    name: str
    router: ModelRouter

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy_embedding_dims(cls, data: Any) -> Any:
        """Reject removed `router_profiles[].embedding_dims` values."""
        if isinstance(data, dict) and "embedding_dims" in data:
            msg = (
                "router_profiles[].embedding_dims has been removed. "
                "Configure embeddings via top-level embedding_profile instead."
            )
            raise ValueError(msg)
        return data


class EmbeddingProfile(BaseModel):
    """Embedding model + vector dimension configuration.

    Args:
        model_role: Embedding model spec in `provider:model` form.
        embedding_dims: Output vector dimension for the embedding model.
    """

    model_role: str = "openai:text-embedding-3-small"
    embedding_dims: int = 1536

    @field_validator("model_role")
    @classmethod
    def _validate_model_role(cls, value: str) -> str:
        spec = str(value or "").strip()
        if ":" not in spec:
            msg = "embedding_profile.model_role must use 'provider:model' format."
            raise ValueError(msg)
        return spec


class VectorStoreRouter(BaseModel):
    """Maps component roles to "provider:collection" strings.

    Format: "provider_name:collection_name"
    Example: "pgvector_prod:soothe_context"

    Args:
        default: Default assignment for unspecified roles.
        context: Reserved for future use.
    """

    default: str | None = None


class SubagentConfig(BaseModel):
    """Configuration for a single subagent.

    Args:
        enabled: Whether this subagent is enabled.
        model: Optional explicit `provider:model` override.
        model_role: Optional router role for model selection.
        transport: Subagent transport mode.
        endpoint: Remote endpoint URL when using remote transports.
        config: Subagent-specific nested configuration.
        runtime_dir: Runtime directory for subagent artifacts.
    """

    enabled: bool = True
    model: str | None = Field(
        default=None,
        description=(
            "Explicit ``provider:model`` override for subagents that support it "
            "(``planner``, ``deep_research``). "
            "Takes precedence over ``model_role``. ``browser_use`` uses ``model_role`` only."
        ),
    )
    model_role: ModelRole | None = Field(
        default=None,
        description=(
            "Router profile role for subagents that resolve via ModelRouter. "
            "``planner`` defaults to ``think`` when unset; ``browser_use`` defaults to ``default``."
        ),
    )
    transport: Literal["local", "acp", "a2a", "langgraph"] = "local"
    endpoint: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    runtime_dir: str = ""
    """Runtime directory for subagent. Defaults to SOOTHE_HOME/agents/<name>/."""

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_url_field(cls, data: Any) -> Any:
        """Accept legacy `url` input and map it to `endpoint`."""
        if isinstance(data, dict) and "endpoint" not in data and "url" in data:
            data = dict(data)
            data["endpoint"] = data.get("url")
        return data


class PluginConfig(BaseModel):
    """Configuration for a single plugin.

    Args:
        name: Plugin name.
        enabled: Whether this plugin is enabled.
        module: Python import path (e.g., "my_package:MyPlugin").
        config: Plugin-specific configuration dictionary.
    """

    name: str
    enabled: bool = True
    module: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class MCPTransport(StrEnum):
    """Transport types for MCP server connections."""

    STDIO = "stdio"
    SSE = "sse"
    STREAMABLE_HTTP = "streamable_http"
    WEBSOCKET = "websocket"


class MCPAuthHeaders(BaseModel):
    """Bearer tokens / API keys via headers. Supports ${ENV_VAR} interpolation."""

    headers: dict[str, str] = Field(default_factory=dict)


class MCPServerConfig(BaseModel):
    """Configuration for a single MCP server.

    Connection specs mirror the internal `mcp_client` module (stdio, sse,
    streamable_http). Websocket is rejected at validation (removed in mcp 2.x).

    Args:
        name: Required unique server identifier.
        transport: Transport type (stdio, sse, streamable_http).
        command: Subprocess command for stdio transport.
        args: Command arguments for stdio transport.
        env: Environment variables for stdio (supports ${ENV_VAR} interpolation).
        url: Server URL for remote transports.
        auth: Bearer/header auth configuration (v1; OAuth deferred).
        enabled: Per-server on/off toggle.
        defer: When True, tools are progressive (not in default tool array).
        tool_filter: Allowlist glob patterns for tool names (fnmatch).
        timeout_seconds: Connection timeout.
        request_timeout_seconds: Per-RPC timeout.
        tool_timeout_seconds: Tool-call hard cap.
    """

    name: str
    transport: MCPTransport = MCPTransport.STDIO
    # stdio
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    # remote
    url: str | None = None
    auth: MCPAuthHeaders | None = None
    # behavior
    enabled: bool = True
    defer: bool = True
    tool_filter: list[str] | None = None
    timeout_seconds: float = 30.0
    request_timeout_seconds: float = 60.0
    tool_timeout_seconds: float = 600.0

    @model_validator(mode="after")
    def _validate_transport_fields(self) -> MCPServerConfig:
        if self.transport == MCPTransport.WEBSOCKET:
            msg = f"Server '{self.name}': websocket transport is not supported by mcp 2.x"
            raise ValueError(msg)
        if self.transport == MCPTransport.STDIO:
            if not self.command:
                raise ValueError(f"Server '{self.name}': stdio requires 'command'")
            if self.url:
                raise ValueError(f"Server '{self.name}': stdio cannot have 'url'")
        else:
            if not self.url:
                raise ValueError(f"Server '{self.name}': {self.transport.value} requires 'url'")
            if self.command:
                raise ValueError(
                    f"Server '{self.name}': {self.transport.value} cannot have 'command'"
                )
        return self


class ToolConfig(BaseModel):
    """Base configuration for tool groups.

    Args:
        enabled: Whether this tool group is enabled.
    """

    enabled: bool = True


class ShellToolsConfig(ToolConfig):
    """Configuration for shell tools (run_command, run_python, run_background, etc.).

    Args:
        enabled: Whether shell tools are bound to the agent.
        background_log_dir: Optional directory for `run_background` stdout/stderr logs.
            When null, logs go under `<workspace>/.soothe/background` or soothe home.
        background_log_retention_days: Prune `bg-*.log` older than this on spawn (0=off).
    """

    background_log_dir: str | None = Field(
        default=None,
        description=(
            "Directory for run_background stdout/stderr logs. "
            "Null uses workspace .soothe/background or soothe home fallback."
        ),
    )
    background_log_retention_days: int = Field(
        default=7,
        ge=0,
        description=(
            "Delete bg-*.log files older than this many days when run_background spawns "
            "(0 disables cleanup)."
        ),
    )


# Ordered tarzi failover: API engines first, then tarzi's default web cascade.
DEFAULT_WIZSEARCH_ENGINES: list[str] = [
    "tavily",
    "google_serper",
    "duckduckgo",
    "bing",
    "brave",
]


class WebSearchConfig(ToolConfig):
    """Configuration for web search tools.

    Args:
        enabled: Whether web search tools are enabled.
        default_engines: Ordered engine failover list (first success wins).
        max_results_per_engine: Maximum results per search engine.
        timeout: Request timeout in seconds.
        proxy: Optional HTTP(S) proxy URL for tarzi search/crawl
            (e.g. `http://127.0.0.1:7890`). Applied for the duration of each
            search/crawl call; process-wide `HTTP(S)_PROXY` still wins if set.

    Note: Default is tavily → google_serper → duckduckgo → bing → brave
    (API engines plus tarzi's built-in web defaults). Crawl uses tarzi
    WebFetcher (plain HTTP → browser cascade when enabled).
    """

    default_engines: list[str] = Field(default_factory=lambda: list(DEFAULT_WIZSEARCH_ENGINES))
    max_results_per_engine: int = 10
    timeout: int = 30
    proxy: str | None = None


class DeepxivToolsConfig(ToolConfig):
    """DeepXiv academic paper search and reading tools.

    Args:
        enabled: Whether DeepXiv tools are enabled.
        token: API token as a plain string, `${DEEPXIV_API_KEY}` / `${DEEPXIV_TOKEN}`,
            or null for env lookup (`DEEPXIV_API_KEY` / `DEEPXIV_TOKEN`).
        timeout: Request timeout in seconds.
        max_retries: Maximum retry attempts per request.
    """

    token: str | None = None
    timeout: int = 60
    max_retries: int = 3


class HttpRequestsToolsConfig(ToolConfig):
    """LangChain Community `RequestsToolkit` (HTTP verbs).

    Requires `allow_dangerous_requests=True` to instantiate tools (upstream LangChain gate).

    Args:
        enabled: Whether to register HTTP request tools (default on).
        allow_dangerous_requests: Required for LangChain tool construction; default on with toolkit enabled.
        headers: Optional default headers for `TextRequestsWrapper` (e.g. Bearer tokens via `${ENV}`).
        verify_ssl: Whether to verify TLS certificates (passed through to the requests wrapper).
    """

    enabled: bool = Field(
        default=True,
        description="Enable requests_get / requests_post / ... tools.",
    )
    allow_dangerous_requests: bool = Field(
        default=True,
        description="Must be True for LangChain to construct dangerous request tools.",
    )
    headers: dict[str, str] = Field(default_factory=dict)
    verify_ssl: bool = Field(default=True, description="TLS verification for outbound HTTP.")


DEFAULT_VISION_MAX_IMAGE_BYTES = 20 * 1024 * 1024
"""Default maximum image payload size for vision tools (20 MiB)."""

DEFAULT_VISION_ALLOWED_FORMATS: tuple[str, ...] = ("png", "jpeg", "webp", "gif", "bmp")
"""Allowed vision tool image formats, matched against magic bytes."""


class VisionToolsConfig(ToolConfig):
    """Vision tools (analyze_image, extract_text_from_image).

    Each tool registers only when its model role is set on the router; the
    group degrades to empty when no roles are configured.

    Args:
        enabled: Whether vision tools are registered.
        image_role: Router role for targeted image understanding.
        ocr_role: Router role for OCR text extraction.
        max_image_bytes: Maximum decoded image size in bytes.
        allowed_formats: Allowed image formats, matched against magic bytes.
    """

    enabled: bool = Field(
        default=True,
        description="Enable analyze_image / extract_text_from_image tools.",
    )
    image_role: str = Field(default="image", description="Router role for image understanding.")
    ocr_role: str = Field(default="ocr", description="Router role for OCR text extraction.")
    max_image_bytes: int = Field(
        default=DEFAULT_VISION_MAX_IMAGE_BYTES,
        gt=0,
        description="Maximum decoded image size in bytes.",
    )
    allowed_formats: tuple[str, ...] = Field(
        default_factory=lambda: tuple(DEFAULT_VISION_ALLOWED_FORMATS),
        description="Allowed image formats, matched against magic bytes.",
    )


class ToolsConfig(BaseModel):
    """Configuration for all tool groups.

    Each tool group can be enabled/disabled and have specific settings.
    Tool groups not listed here use defaults.

    Args:
        execution: Execution tools config (run_command, run_python, etc.).
        datetime: DateTime tool config.
        wizsearch: Tarzi-backed multi-engine search/crawl tools config
            (tool names `wizsearch_*` kept for wire/config compatibility).
        http_requests: LangChain Requests toolkit (HTTP GET/POST/PATCH/PUT/DELETE).
        deepxiv: DeepXiv academic paper search tools (disabled by default).
        vision: Vision tools (analyze_image, extract_text_from_image).
    """

    shell: ShellToolsConfig = Field(default_factory=ShellToolsConfig)
    datetime: ToolConfig = Field(default_factory=ToolConfig)
    wizsearch: WebSearchConfig = Field(default_factory=WebSearchConfig)
    http_requests: HttpRequestsToolsConfig = Field(default_factory=HttpRequestsToolsConfig)
    deepxiv: DeepxivToolsConfig = Field(default_factory=lambda: DeepxivToolsConfig(enabled=False))
    vision: VisionToolsConfig = Field(default_factory=VisionToolsConfig)


class ArcBoxBackendConfig(BaseModel):
    """Configuration for the ArcBox microVM sandbox backend.

    Passed to :meth:`ArcBoxBackend.from_config` when ``sandbox.backend.type``
    is ``"arcbox"``. All lifecycle (create/kill) is managed internally by the
    backend via the arcbox SDK — the consuming integration never calls the SDK.

    Args:
        type: Discriminator — always ``"arcbox"``.
        image: Guest image reference; must ship python3 + POSIX coreutils.
            Required.
        vcpus: Per-sandbox vCPU allocation.
        mem_mib: Per-sandbox memory in MiB.
        workspace_root: Guest path used as the default command cwd.
        default_timeout: Fallback ``execute`` timeout in seconds.
        connect_timeout: Seconds to wait for the first ``connect``.
        idle_timeout_seconds: Guest idle reaper timeout.
        min_free_bytes: Refuse turns when guest free space is below this
            (bytes). ``0`` disables the probe. With native rootfs headroom
            (``rootfs_headroom_mib``), the watermark is satisfied at birth
            for typical images.
        rootfs_headroom_mib: Headroom (MiB) the ArcBox rootfs formatter adds
            to a template's content size. Informational for nano (the daemon's
            ``vmm.toml`` is the source of truth); documents the expected
            headroom so the watermark can be validated.
        api_url: Optional daemon URL (env fallback ``ARCBOX_API_URL``).
        api_key: Optional daemon credential (env fallback ``ARCBOX_API_KEY``).
        socket_path: Optional daemon Unix socket path.
    """

    type: Literal["arcbox"] = Field(default="arcbox")

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy_network_keys(cls, data: Any) -> Any:
        """RFC-CORE-013 hard cut: network policy moved to security.sandbox.network."""
        if isinstance(data, dict) and ("network" in data or "egress" in data):
            key = "network" if "network" in data else "egress"
            msg = (
                f"sandbox.backend.arcbox.{key} was removed by the RFC-CORE-013 hard "
                "cut — the guest NIC is now derived from the negotiated plan; write "
                "the policy under security.sandbox.network "
                "(classes: {public: allow} for a guest NIC, omitted for an isolated guest)"
            )
            raise ValueError(msg)
        return data

    image: str = Field(...)
    vcpus: int = Field(default=2, ge=1)
    mem_mib: int = Field(default=2048, ge=128)
    workspace_root: str = Field(default="/workspace")
    default_timeout: int = Field(default=120, ge=1)
    connect_timeout: float = Field(default=60.0, ge=1.0)
    idle_timeout_seconds: float = Field(default=300.0, ge=1.0)
    min_free_bytes: int = Field(default=0, ge=0)
    rootfs_headroom_mib: int = Field(default=3072, ge=0)
    api_url: str | None = Field(default=None)
    api_key: str | None = Field(default=None)
    socket_path: str | None = Field(default=None)


_OS_SANDBOX_DEFAULT_ENV_ALLOWLIST = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
    "HOME",
)


_NetworkClassName = Literal["loopback", "lan", "public", "metadata", "multicast"]
_NetworkRuleName = Literal["allow", "deny", "unmanaged"]

_NETWORK_CLASS_NAMES: tuple[_NetworkClassName, ...] = (
    "loopback",
    "lan",
    "public",
    "metadata",
    "multicast",
)


class RelayWiring(BaseModel):
    """Egress-relay wiring (RFC-CORE-013 §5.4) — wiring only, never policy.

    Args:
        transport: Client transport to the relay sidecar.
        socket: Unix-domain socket the relay listens on (inside the sandbox
            mount namespace).
        shim: Path of the LD_PRELOAD connect/getaddrinfo shim, visible in
            the namespace.
        fail_closed: When false, a failed creation-time healthcheck
            downgrades to a warning — never to direct egress.
    """

    transport: Literal["uds", "http_proxy", "socks5"] = Field(default="uds")
    socket: str = Field(...)
    shim: str = Field(...)
    fail_closed: bool = Field(default=True)


class ExternalEnforcement(BaseModel):
    """Externally enforced policy attestation (RFC-CORE-013 §5.11).

    Args:
        provider: What enforces the policy outside this process.
        attestation_ref: Rendered external policy artifact (template path
            plus content digest). A deployment claim, not a runtime proof.
        verification: Evidence level for the claim.
        deny_cidrs: The CIDRs the external artifact denies (must agree with
            the denied classes; validated at chart-render time).
    """

    provider: Literal["network_policy", "cni", "kata_vm"] = Field(...)
    attestation_ref: str = Field(...)
    verification: Literal["static", "probed", "runtime"] = Field(default="static")
    deny_cidrs: list[str] = Field(default_factory=list)


class NetworkEnforcement(BaseModel):
    """Enforcement wiring (RFC-CORE-013 §5.4): which mechanism, where.

    Args:
        mode: ``auto`` picks the best declared-and-healthy mechanism (never
            conjuring an external attestation); the explicit values pin one.
        relay: Relay wiring — required with ``mode: relay``.
        external: External attestation — required with ``mode: external``.
    """

    mode: Literal["auto", "native", "relay", "external"] = Field(default="auto")
    relay: RelayWiring | None = Field(default=None)
    external: ExternalEnforcement | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_mode_blocks(self) -> NetworkEnforcement:
        if self.relay is not None and self.mode != "relay":
            msg = (
                "security.sandbox.network.enforcement.relay is a dead key with "
                f"enforcement.mode={self.mode!r} — set mode: relay or drop the block"
            )
            raise ValueError(msg)
        if self.external is not None and self.mode != "external":
            msg = (
                "security.sandbox.network.enforcement.external is a dead key with "
                f"enforcement.mode={self.mode!r} — set mode: external or drop the block"
            )
            raise ValueError(msg)
        if self.mode == "relay" and self.relay is None:
            msg = "enforcement.mode=relay requires enforcement.relay wiring"
            raise ValueError(msg)
        if self.mode == "external" and self.external is None:
            msg = "enforcement.mode=external requires enforcement.external attestation"
            raise ValueError(msg)
        return self


class NetworkPolicyConfig(BaseModel):
    """Network-access policy — ``security.sandbox.network`` (RFC-CORE-013).

    Backend-neutral intent: the operator writes *what* may be reached, never
    *how* it is enforced. An object only — there is no boolean shortcut and
    no ``schema`` version field (hard cut). Unnamed classes are ``unmanaged``
    ("no opinion"); the class formerly named ``local_network`` is ``lan``.

    Args:
        classes: Per-class rules. A class the operator does not name is
            ``unmanaged`` — it contributes no intent and therefore no gap.
        loopback_ports: Optional port allowlist narrowing the loopback class
            (credential-bearing surface). ``None`` = all ports. Only valid
            with ``loopback: allow``.
        domains: Hostname allowlist — only name-filtering mechanisms (the
            relay) can enforce it; elsewhere it is a loud capability error.
        unix_sockets: Explicit Unix-domain-socket path allowlist; default
            deny.
        dns: ``auto`` follows the mechanism (relay / native public resolver /
            none). Explicit values are capability-checked at construction.
        strict: ``auto`` (default) infers strictness from whether a policy
            was written: any written block is binding (a written ``deny``
            that cannot be enforced is an error, not a gap); write
            ``strict: false`` to accept reported gaps.
        enforcement: Wiring for relay / external mechanisms — never policy.
    """

    classes: dict[_NetworkClassName, _NetworkRuleName] = Field(default_factory=dict)
    loopback_ports: list[int] | None = Field(default=None)
    domains: list[str] | None = Field(default=None)
    unix_sockets: list[str] = Field(default_factory=list)
    dns: Literal["auto", "resolver", "relay", "none"] = Field(default="auto")
    strict: Literal["auto", True, False] = Field(default="auto")
    enforcement: NetworkEnforcement = Field(default_factory=NetworkEnforcement)

    @model_validator(mode="before")
    @classmethod
    def _reject_boolean_shortcut(cls, data: Any) -> Any:
        if data is not None and not isinstance(data, dict):
            msg = (
                "security.sandbox.network must be a policy object — a policy is "
                "written by naming classes, e.g. "
                "network: {classes: {public: allow}} (boolean shortcuts were "
                "removed by the RFC-CORE-013 hard cut)"
            )
            raise ValueError(msg)
        return data

    @model_validator(mode="after")
    def _validate_rules(self) -> NetworkPolicyConfig:
        if self.loopback_ports is not None and self.classes.get("loopback") != "allow":
            msg = (
                "security.sandbox.network.loopback_ports requires "
                "classes.loopback: allow (contradiction otherwise)"
            )
            raise ValueError(msg)
        if self.dns == "resolver" and self.classes.get("public") == "deny":
            msg = (
                "security.sandbox.network.dns=resolver contradicts "
                "classes.public: deny — the resolver socket would be an egress "
                "path the policy denies"
            )
            raise ValueError(msg)
        return self


class OsLocalSandboxConfig(BaseModel):
    """Configuration for the os_sandbox local OS-primitive backend.

    Passed to :class:`OsLocalSandbox` when ``sandbox.backend.type`` is
    ``"os_sandbox"``. The sandbox binds the real host workspace directory
    with identity path mapping — guest paths are host paths.

    Args:
        type: Discriminator — always ``"os_sandbox"``.
        workspace_root: Host workspace directory to bind. ``None`` defers to
            builder injection via ``bind_workspace`` (thread-aware workspaces).
        linux_tier: ``"auto"`` probes bwrap first, then Landlock (only when
            ``allow_degraded``); explicit values pin a tier and fail loudly
            when its OS prerequisites are missing.
        allow_degraded: Gate for accepting the Landlock tier (file-access
            denial only — no filesystem view, network, or process isolation).
        default_timeout: Fallback ``execute`` timeout in seconds.
        env_allowlist: Exact environment keys the child may receive; secrets
            outside the allowlist never cross the sandbox boundary.
    """

    type: Literal["os_sandbox"] = Field(default="os_sandbox")
    workspace_root: str | None = Field(default=None)
    linux_tier: Literal["auto", "bwrap", "landlock"] = Field(default="auto")
    allow_degraded: bool = Field(default=False)
    default_timeout: int = Field(default=120, ge=1)
    env_allowlist: list[str] = Field(
        default_factory=lambda: list(_OS_SANDBOX_DEFAULT_ENV_ALLOWLIST)
    )

    @model_validator(mode="before")
    @classmethod
    def _reject_legacy_network_keys(cls, data: Any) -> Any:
        """RFC-CORE-013 hard cut: network policy moved to security.sandbox.network."""
        if isinstance(data, dict) and ("network" in data or "egress" in data):
            key = "network" if "network" in data else "egress"
            msg = (
                f"sandbox.backend.os_sandbox.{key} was removed by the RFC-CORE-013 "
                "hard cut — write the policy under security.sandbox.network "
                "(boolean shortcuts and the local_network key are gone; the class "
                "is named lan)"
            )
            raise ValueError(msg)
        return data


class SandboxBackendConfig(BaseModel):
    """Backend-agnostic sandbox configuration with a type discriminator.

    The ``backend`` field selects which sandbox backend to use. Each backend
    type has its own config model (e.g. :class:`ArcBoxBackendConfig`) with
    backend-specific lifecycle parameters. New backends are added by
    registering a config model + factory in :mod:`soothe_nano.sandbox.factory`.

    Args:
        type: Backend type discriminator (``"arcbox"``, ``"os_sandbox"``).
        config: Backend-specific config. When ``None``, defaults are used
            (ArcBoxBackendConfig with only ``image`` required).
    """

    type: str = Field(default="arcbox")
    arcbox: ArcBoxBackendConfig | None = Field(default=None)
    os_sandbox: OsLocalSandboxConfig | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_config_matches_type(self) -> SandboxBackendConfig:
        """Ensure the config sub-field matches the declared ``type``."""
        if self.type == "arcbox":
            if self.arcbox is None:
                msg = "sandbox.backend.type='arcbox' requires sandbox.backend.arcbox config"
                raise ValueError(msg)
        elif self.type == "os_sandbox":
            if self.os_sandbox is None:
                msg = "sandbox.backend.type='os_sandbox' requires sandbox.backend.os_sandbox config"
                raise ValueError(msg)
        elif self.type not in _SANDBOX_BACKEND_TYPES:
            msg = (
                f"Unknown sandbox backend type: {self.type!r}. "
                f"Known types: {', '.join(sorted(_SANDBOX_BACKEND_TYPES))}"
            )
            raise ValueError(msg)
        return self


# Registry of known backend type names. Populated by factory registration.
_SANDBOX_BACKEND_TYPES: set[str] = set()


def _register_backend_type(name: str) -> None:
    """Register a sandbox backend type name (called by the factory module)."""
    _SANDBOX_BACKEND_TYPES.add(name)


class SandboxConfig(BaseModel):
    """Sandbox-mode tool placement policy and backend configuration.

    When ``enabled`` is true, the agent build creates a sandbox backend from
    ``backend`` config via :class:`SandboxBackendFactory`. The backend manages
    its own lifecycle (create/kill) so the consuming integration (e.g.
    flowjet) does not need to call any sandbox SDK directly — it only passes
    the config.

    **New config format** (multi-backend, breaks backward compatibility with
    the flat ``image`` / ``vcpus`` / etc. fields)::

        sandbox:
          enabled: true
          backend:
            type: arcbox
            arcbox:
              image: registry.../soothe-nano-vm-prod
              vcpus: 2
              mem_mib: 2048

    Args:
        enabled: Whether to run tool calls in a sandbox. When ``False``
            (default), tools run host-side and ``backend`` is ignored.
        backend: Backend selection + lifecycle config. Required when
            ``enabled`` is true.
        on_deny: Action for tools whose placement resolves to ``deny``
            (registry miss with no declaration). "raise" (default,
            fail-closed) aborts the build; "drop" removes them with a warning.
        placement_overrides: Per-tool placement declarations by the operator,
            e.g. ``{"analyze_image": "shuttle", "my_tool": "host"}``. Valid
            values: protocol / guest / shuttle / host / deny. Overrides beat
            explicit tool declarations and the default derivation table.
        max_shuttle_bytes: Upper bound for a single ``shuttle`` transfer
            (docs/arcbox-backend.md §7); over-limit transfers error out instead of silently
            shuttling large datasets.
        max_sandboxes: Live sandbox (microVM) cap for the host-side sandbox
            pool. ``0`` means unlimited — no LRU eviction is applied. A
            positive int pins the cap explicitly. ``None`` defers sizing to
            the runtime layer that owns the sandbox pool. This field is
            informational for soothe-nano's own agent build (placement
            policy doesn't spawn sandboxes); the host runtime reads it as
            the single source of truth for the cap, allowing operator
            overrides without a separate config section.
        acknowledge_no_isolation: Explicit acknowledgment required when the
            sandbox is disabled while ``security.hard_deny_severities``
            excludes ``"critical"`` — combining no isolation with relaxed
            hard denies must be a deliberate choice, never a silent default.
        network: Backend-neutral network policy (RFC-CORE-013). ``None``
            (omitted) means no operator intent: the backend keeps its
            structural default and the posture reports
            ``source: tier_default``.
    """

    enabled: bool = Field(default=False)
    backend: SandboxBackendConfig | None = Field(default=None)
    on_deny: Literal["raise", "drop"] = Field(default="raise")
    placement_overrides: dict[str, str] = Field(default_factory=dict)
    max_shuttle_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    max_sandboxes: int | None = Field(default=8, ge=0)
    acknowledge_no_isolation: bool = Field(default=False)
    network: NetworkPolicyConfig | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_enabled_requires_backend(self) -> SandboxConfig:
        """``enabled=true`` requires a ``backend`` config; network needs one."""
        if self.enabled and self.backend is None:
            msg = "sandbox.enabled=true requires sandbox.backend config"
            raise ValueError(msg)
        if not self.enabled and self.network is not None:
            msg = (
                "network policy requires an engaged sandbox backend — "
                "security.sandbox.enabled=false makes security.sandbox.network "
                "a dead key; enable the sandbox or drop the network block"
            )
            raise ValueError(msg)
        return self


class SqliteRuntimeConfig(BaseModel):
    """Optional tuning for `SqliteStoreRuntime`.

    Paths are fixed under `$SOOTHE_DATA_DIR/databases/` — not configurable here.
    """

    reader_pool_size: int = Field(default=3, ge=1, le=32)
    busy_timeout_ms: int = Field(default=60_000, ge=0, le=600_000)
    wal_checkpoint_on_shutdown: bool = True


class PostgresPoolConfig(BaseModel):
    """Shared PostgreSQL `AsyncConnectionPool` tuning.

    DSN / database-name identity stays on `PersistenceConfig`
    (`postgres_base_dsn`, `postgres_databases`, `soothe_postgres_dsn`).
    """

    pool_min_size: int = Field(
        default=4,
        ge=1,
        le=32,
        description=(
            "psycopg ``AsyncConnectionPool`` min_size for shared PostgreSQL pools. "
            "Keeps warm connections ready under thread_pool load."
        ),
    )
    checkpoints_pool_size: int = Field(
        default=32,
        ge=1,
        le=128,
        description=(
            "Shared PostgreSQL pool max_size for the checkpoints database per process. "
            "Used by LangGraph checkpointer and durable metadata stores; "
            "and anchor manager (single pool via PostgresPoolRegistry)."
        ),
    )
    metadata_pool_size: int = Field(
        default=16,
        ge=1,
        le=128,
        description=(
            "Shared metadata/durability PostgreSQL pool max_size per process. "
            "Singleton in thread_pool mode — not multiplied by runner count."
        ),
    )
    vectors_pool_size: int = Field(
        default=16,
        ge=1,
        le=128,
        description=("Shared pgvector PostgreSQL pool max_size per process (vectors database)."),
    )
    connection_budget_warn: int = Field(
        default=120,
        ge=16,
        le=512,
        description=(
            "Log a warning when checkpoints + metadata + vectors pool max sizes exceed this sum."
        ),
    )
    pool_max_idle_seconds: float = Field(
        default=120.0,
        ge=10.0,
        le=3600.0,
        description=(
            "Close idle PostgreSQL pool connections after this many seconds (psycopg max_idle). "
            "Lower values return connections to PgBouncer faster under bursty load."
        ),
    )
    pool_max_lifetime_seconds: float = Field(
        default=1800.0,
        ge=60.0,
        le=86400.0,
        description="Recycle pool connections after this many seconds (psycopg max_lifetime).",
    )
    pool_acquire_timeout_seconds: float = Field(
        default=45.0,
        ge=1.0,
        le=300.0,
        description="Seconds to wait for a free pool connection before PoolTimeout.",
    )


class PersistenceConfig(BaseModel):
    """Unified persistence settings for protocol backends.

    Multi-database PostgreSQL architecture for lifecycle isolation,
    backup granularity, and pgvector extension requirements.

    Args:
        postgres_base_dsn: Base PostgreSQL DSN without database name.
            Plain string or `${ENV_VAR}` (e.g. `postgresql://user:pass@host:port`).
            Used with postgres_databases to construct full DSNs for each component.
            Unresolved placeholders are treated as unset at resolve time.
        postgres_databases: Named database mapping for each component.
            Maps component names to database names.
            Default: {"checkpoints": "soothe_checkpoints", "metadata": "soothe_metadata",
                      "vectors": "soothe_vectors", "memory": "soothe_memory"}
        soothe_postgres_dsn: Single-database PostgreSQL DSN when `postgres_base_dsn` is unset.
            Plain string or `${ENV_VAR}`.
        default_backend: Default backend for new protocols (can be overridden).
        postgres: Shared PostgreSQL pool tuning.
        sqlite: Optional SqliteStoreRuntime tuning.
    """

    # Multi-database PostgreSQL architecture
    postgres_base_dsn: str | None = None
    """Base PostgreSQL DSN without database name."""

    postgres_databases: dict[str, str] = {
        "checkpoints": "soothe_checkpoints",
        "metadata": "soothe_metadata",
        "vectors": "soothe_vectors",
        "memory": "soothe_memory",
    }
    """Named database mapping for each component.

    Note: LangGraph checkpoints share the process checkpoints database
    with separate table names for schema isolation.
    """

    soothe_postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/soothe"
    """Single-database PostgreSQL DSN when `postgres_base_dsn` is not set."""

    default_backend: Literal["postgresql", "sqlite"] = "sqlite"

    postgres: PostgresPoolConfig = Field(
        default_factory=PostgresPoolConfig,
        description="Shared PostgreSQL AsyncConnectionPool tuning (min/max sizes, idle/lifetime).",
    )

    sqlite: SqliteRuntimeConfig | None = Field(
        default=None,
        description=(
            "Optional SqliteStoreRuntime tuning (reader pool, busy_timeout). "
            "Paths are fixed under $SOOTHE_DATA_DIR/databases/."
        ),
    )

    # Loop archival configuration
    archive_enabled: bool = Field(
        default=True,
        description="Enable loop checkpoint archival on /clear command.",
    )
    archive_retention_days: int = Field(
        default=90,
        ge=1,
        le=365,
        description="Days to retain archived loops before automatic cleanup.",
    )
    archive_max_count: int = Field(
        default=1000,
        ge=10,
        le=10000,
        description="Maximum number of archived loops to retain.",
    )


class MemUConfig(BaseModel):
    """MemU memory backend configuration.

    Args:
        enabled: Whether MemU memory backend is enabled. Default off pending redesign.
        persist_dir: Directory for memory files. Defaults to ~/.soothe/memory.
        llm_chat_role: Router role for chat model (extraction/categorization).
        llm_embed_role: Router role for embedding model (vector search).
        enable_embeddings: Enable embedding-based similarity search.
        enable_auto_categorization: Enable automatic categorization using LLM.
        enable_category_summaries: Enable category summary generation.
        memory_categories: Predefined memory categories.
    """

    enabled: bool = False
    persist_dir: str | None = None

    llm_chat_role: str = "fast"
    llm_embed_role: str = "embedding"

    enable_embeddings: bool = True
    enable_auto_categorization: bool = True
    enable_category_summaries: bool = True
    memory_categories: list[dict[str, str]] = [
        {"name": "personal_info", "description": "Personal information"},
        {"name": "preferences", "description": "User preferences and interests"},
        {"name": "knowledge", "description": "Facts and learned information"},
        {"name": "experiences", "description": "Past experiences and events"},
    ]


class PlannerProtocolConfig(BaseModel):
    """Planner Protocol configuration.

    Args:
        model: Model role used for planning (resolved via ModelRouter).
            Use "think" for complex reasoning (default), "fast" for speed,
            or "default" as fallback.
        routing: Routing strategy for planner selection.
    """

    model: str = "think"

    # Config fields
    routing: Literal["auto", "always_direct", "always_planner"] = "auto"

    @field_validator("routing", mode="before")
    @classmethod
    def _normalize_legacy_routing(cls, value: Any) -> Any:
        if value == "always_claude":
            return "auto"
        return value


class PolicyProtocolConfig(BaseModel):
    """Policy Protocol configuration.

    Args:
        profile: Named profile from policy_profiles.yml.
    """

    profile: str = "standard"


class DurabilityProtocolConfig(BaseModel):
    """Durability Protocol configuration.

    Args:
        backend: Durability backend for thread lifecycle and metadata.
            Use 'default' to inherit from persistence.default_backend.
        checkpointer: LangGraph checkpoint backend (consistent naming).
            Use 'default' to inherit from persistence.default_backend.
        persist_dir: Directory for durability persistence.
        thread_inactivity_timeout_hours: Hours before an active thread with no updates is marked as suspended.
    """

    backend: Literal["postgresql", "sqlite", "default"] = "default"
    checkpointer: Literal["postgresql", "sqlite", "default"] = "default"
    persist_dir: str | None = None
    thread_inactivity_timeout_hours: int = Field(default=72, ge=1, le=720)


class ProtocolsConfig(BaseModel):
    """Protocol backends configuration.

    Args:
        memory: MemU memory backend configuration.
        planner: Planner Protocol configuration.
        policy: Policy Protocol configuration.
        durability: Durability Protocol configuration.
    """

    memory: MemUConfig = Field(default_factory=MemUConfig)
    planner: PlannerProtocolConfig = Field(default_factory=PlannerProtocolConfig)
    policy: PolicyProtocolConfig = Field(default_factory=PolicyProtocolConfig)
    durability: DurabilityProtocolConfig = Field(default_factory=DurabilityProtocolConfig)


class ReportOutputConfig(BaseModel):
    """Configuration for report output behavior.

    Args:
        display_threshold: Max chars to display in terminal. Reports larger than this
            are saved to file with preview. Set to 0 to always save to file.
        preview_chars: Number of chars to show in terminal preview when report is saved to file.
        synthesis_max_chars: Max chars for LLM-synthesized reports. Set to 0 for unlimited.
    """

    display_threshold: int = Field(default=20000, ge=0, le=100000)
    preview_chars: int = Field(default=500, ge=0, le=5000)
    synthesis_max_chars: int = Field(default=0, ge=0, le=50000)


class ToolCallLimitConfig(BaseModel):
    """Tool call limit configuration for ToolCallLimitMiddleware.

    Args:
        global_thread_limit: Maximum tool calls allowed per thread across all tools.
        global_run_limit: Maximum tool calls allowed per single agent invocation.
        tool_specific_limits: Tool-specific limit overrides (tool_name -> limits).
    """

    global_thread_limit: int = Field(
        default=200, ge=1, description="Global thread-level tool call limit"
    )
    global_run_limit: int = Field(default=200, ge=1, description="Global run-level tool call limit")
    tool_specific_limits: dict[str, dict[str, int]] = Field(
        default_factory=lambda: {
            "wizsearch_search": {"thread_limit": 5, "run_limit": 3},
            "wizsearch_crawl": {"thread_limit": 5, "run_limit": 3},
            "web_search": {"thread_limit": 5, "run_limit": 3},
            "fetch_url": {"thread_limit": 5, "run_limit": 3},
            "search": {"thread_limit": 5, "run_limit": 3},
        },
        description="Tool-specific limit overrides",
    )


class ToolRetryConfig(BaseModel):
    """Tool retry configuration for ToolRetryMiddleware.

    Args:
        max_retries: Maximum number of retry attempts after initial failure.
        backoff_factor: Exponential backoff multiplier.
        initial_delay: Initial delay in seconds before first retry.
    """

    max_retries: int = Field(default=3, ge=0, description="Max retry attempts")
    backoff_factor: float = Field(default=2.0, ge=0, description="Backoff multiplier")
    initial_delay: float = Field(default=1.0, ge=0, description="Initial delay in seconds")


class QuerySource(StrEnum):
    """Origin of an LLM invocation within the agent graph.

    Used by query-source discrimination to decide whether a capacity
    error should trigger persistent retry or bail immediately.

    Members:
        main_loop: Primary agent reasoning loop — foreground, retries on 529.
        compact: Context compaction pass — background, bails on 529.
        summary: Conversation summarisation pass — background, bails on 529.
        clarification: User clarification round-trip — foreground, retries on 529.
        subagent: Delegated subagent invocation — foreground, retries on 529.
    """

    main_loop = "main_loop"
    compact = "compact"
    summary = "summary"
    clarification = "clarification"
    subagent = "subagent"


class LLMRateLimitConfig(BaseModel):
    """LLM rate limiting, timeout, and retry configuration.

    Args:
        enabled: When false, LLM rate-limit middleware is not installed.
        rpm_limit: Soft cap on LLM HTTP requests per minute.
        concurrent_limit: Max concurrent in-flight LLM calls per budget key
            (per asyncio event loop).
        global_concurrent_limit: Process-wide max concurrent in-flight LLM calls
            across all budget keys and event loops. `0` means no global cap
            (per-budget `concurrent_limit` still applies).
        call_timeout_seconds: Per-LLM-call timeout.
        call_timeout_max_seconds: Upper bound for retry timeout escalation.
        retry_on_timeout: Enable retry with timeout escalation.
        max_timeout_retries: Max retry attempts after timeout.
        timeout_retry_multiplier: Timeout multiplier on retry.
        retry_on_rate_limit: Enable retry on HTTP 429 rate limit errors.
        max_rate_limit_retries: Max retry attempts after 429 error.
        rate_limit_backoff_base: Exponential backoff base in seconds.
        rate_limit_backoff_max: Maximum backoff wait in seconds.
        respect_retry_after_header: Use retry-after header from API when present.
        rate_limit_retry_timeout_seconds: Per-attempt timeout after a 429 (shorter than normal calls).
        persistent_retry_enabled: Enable indefinite persistent retry on 429/529
            and transient-connection errors with exponential backoff. Intended
            for 24/7 autopilot mode; off by default for interactive sessions.
        persistent_retry_max_backoff_seconds: Per-attempt backoff ceiling in
            seconds. Capped at 300 (5 min) regardless of caller override.
        persistent_retry_total_cap_seconds: Hard wall-clock ceiling for the
            entire persistent-retry sequence. Capped at 21600 (6 hr).
        query_source_discrimination_enabled: When true, graph invocations are
            tagged with a ``QuerySource`` and background sources (compact,
            summary) bail immediately on 529 instead of amplifying retries.
        fallback_model: Model spec string to switch to after
            ``fallback_model_threshold`` consecutive 529/overloaded errors.
            ``None`` disables model-spec fallback.
        fallback_model_role: Model router role (e.g. 'fast') to resolve the
            fallback model from the configured ``ModelRouter``. Takes
            precedence over ``fallback_model`` when both are set; the role
            path is preferred because it reuses the router's provider/model
            mapping and caching. Set to ``None`` to disable role-based fallback.
        fallback_model_threshold: Consecutive 529/overloaded errors before
            switching to ``fallback_model``.
        stale_connection_recovery_enabled: When true, ECONNRESET/EPIPE/
            ConnectionResetError triggers HTTP keep-alive disable and a fresh
            client/connection for the next retry attempt.
    """

    enabled: bool = Field(
        default=True,
        description="Enable LLM rate-limit middleware (RPM, concurrency, timeouts, retries)",
    )
    rpm_limit: int = Field(default=120, ge=1, le=10_000)
    concurrent_limit: int = Field(default=4, ge=1, le=500)
    global_concurrent_limit: int = Field(
        default=10,
        ge=0,
        le=500,
        description=("Process-wide max concurrent in-flight LLM HTTP calls (0 = no global limit)"),
    )
    # Increased timeouts for robust step execution (600s default)
    call_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    call_timeout_max_seconds: int = Field(default=900, ge=60, le=3600)
    retry_on_timeout: bool = True
    # Increased retries for robust step execution (10 default)
    max_timeout_retries: int = Field(default=10, ge=0, le=15)
    timeout_retry_multiplier: float = Field(default=1.2, ge=1.0, le=5.0)

    # HTTP 429 rate limit retry configuration
    retry_on_rate_limit: bool = Field(
        default=True,
        description="Retry LLM calls on HTTP 429 rate limit errors",
    )
    max_rate_limit_retries: int = Field(
        default=10,
        ge=0,
        le=20,
        description="Max retry attempts after 429 error",
    )
    rate_limit_backoff_base: float = Field(
        default=2.0,
        ge=1.0,
        le=10.0,
        description="Exponential backoff base (seconds)",
    )
    rate_limit_backoff_max: float = Field(
        default=60.0,
        ge=10.0,
        le=300.0,
        description="Maximum backoff wait (seconds)",
    )
    respect_retry_after_header: bool = Field(
        default=True,
        description="Use retry-after header from API when present",
    )
    rate_limit_retry_timeout_seconds: int = Field(
        default=120,
        ge=10,
        le=600,
        description="Per-attempt timeout for LLM calls after HTTP 429 (seconds)",
    )

    # Persistent retry with heartbeat
    persistent_retry_enabled: bool = Field(
        default=False,
        description=(
            "Retry 429/529/transient-connection errors indefinitely with "
            "exponential backoff and heartbeat events. Off by default for "
            "interactive sessions; enable for 24/7 autopilot."
        ),
    )
    persistent_retry_max_backoff_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=300.0,
        description="Per-attempt backoff ceiling (seconds, capped at 300)",
    )
    persistent_retry_total_cap_seconds: float = Field(
        default=21600.0,
        ge=60.0,
        le=21600.0,
        description="Hard wall-clock ceiling for persistent retry (seconds, capped at 21600)",
    )

    # Foreground/background query-source discrimination
    query_source_discrimination_enabled: bool = Field(
        default=False,
        description=(
            "Tag graph invocations with a QuerySource; background sources "
            "(compact, summary) bail immediately on 529 without retry."
        ),
    )

    # Model fallback on repeated capacity errors
    fallback_model: str | None = Field(
        default=None,
        description=(
            "Model spec to switch to after fallback_model_threshold "
            "consecutive 529/overloaded errors. None disables fallback."
        ),
    )
    fallback_model_role: ModelRole | None = Field(
        default="fast",
        description=(
            "Model router role to resolve the fallback model from (e.g. "
            "'fast' for a cheap/fast model). When set, the fallback model is "
            "created via the router role instead of a raw spec string. "
            "Ignored when fallback_model is set. Set to None to disable "
            "role-based fallback."
        ),
    )
    fallback_model_threshold: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Consecutive 529/overloaded errors before model fallback",
    )

    # Stale-connection detection and recovery
    stale_connection_recovery_enabled: bool = Field(
        default=False,
        description=(
            "Detect ECONNRESET/EPIPE/ConnectionResetError and disable HTTP "
            "keep-alive for the retry with a fresh client/connection."
        ),
    )


class LoopToolOutputConfig(BaseModel):
    """Tool result size caps for graph state and model context.

    Args:
        code_exec_max_output_chars: Max chars for shell/code tool stdout.
        tool_output_max_chars: Max chars for non-code_exec tool output.
    """

    code_exec_max_output_chars: int = Field(
        default=32_000,
        ge=1000,
        le=500_000,
        description="Max chars for shell/code tool stdout in graph state and model context",
    )
    tool_output_max_chars: int = Field(
        default=DEFAULT_TOOL_OUTPUT_CHARS,
        ge=500,
        le=500_000,
        description="Max chars for non-code_exec tool output in graph state and model context",
    )


class ToolResultStorageConfig(BaseModel):
    """Configuration for tool result disk storage (IG-778 §6).

    Args:
        enabled: Whether to persist large tool results to disk.
        persist_threshold_chars: Character threshold above which to persist.
        per_message_budget_chars: Aggregate per-turn budget for tool results.
        preview_chars: Preview size shown in the compact reference.
        retention_days: Days to keep persisted tool-result files under
            ``{workspace}/.soothe/tool-results/``; 0 disables cleanup.
    """

    enabled: bool = Field(
        default=True,
        description="Persist large tool results to disk with compact reference",
    )
    persist_threshold_chars: int = Field(
        default=DEFAULT_TOOL_RESULT_PERSIST_THRESHOLD,
        ge=1000,
        le=500_000,
        description="Character threshold above which to persist to disk",
    )
    per_message_budget_chars: int = Field(
        default=DEFAULT_TOOL_RESULT_PER_MESSAGE_BUDGET,
        ge=10_000,
        le=1_000_000,
        description="Aggregate per-turn budget for tool results (chars)",
    )
    preview_chars: int = Field(
        default=DEFAULT_TOOL_RESULT_PREVIEW_CHARS,
        ge=500,
        le=10_000,
        description="Preview size shown in the compact reference (chars)",
    )
    retention_days: int = Field(
        default=7,
        ge=0,
        le=365,
        description="Days to keep persisted tool-result files (0 disables cleanup)",
    )


class ToolResultEvictionConfig(BaseModel):
    """Configuration for tool result eviction (IG-778 §2).

    Args:
        enabled: Whether to evict old tool results from context.
        max_tokens: Maximum estimated tool-result tokens before eviction.
        protect_recent: Number of most-recent tool results to protect.
    """

    enabled: bool = Field(
        default=True,
        description="Evict old tool results from context to prevent re-read churn",
    )
    max_tokens: int = Field(
        default=DEFAULT_TOOL_RESULT_EVICTION_MAX_TOKENS,
        ge=10_000,
        le=500_000,
        description="Maximum estimated tool-result tokens before eviction triggers",
    )
    protect_recent: int = Field(
        default=DEFAULT_TOOL_RESULT_EVICTION_PROTECT_RECENT,
        ge=1,
        le=20,
        description="Number of most-recent tool results protected from eviction",
    )


class ToolTimeoutConfig(BaseModel):
    """Tool timeout middleware configuration.

    Wraps tool invocations with configurable timeouts, preventing indefinite hangs
    from tools that lack internal timeout guards.

    Args:
        enabled: Enable tool timeout middleware.
        default_seconds: Default timeout for tools without specific override.
        per_tool: Per-tool timeout overrides (tool_name -> seconds).
        skip_tools_with_internal_timeout: Skip wrapping tools with robust internal timeout.
    """

    enabled: bool = Field(
        default=True,
        description="Enable tool timeout middleware",
    )
    default_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=3600.0,
        description="Default timeout for tools without specific override (seconds)",
    )
    per_tool: dict[str, float] = Field(
        default_factory=lambda: {
            "grep": 30.0,
            "read_file": 30.0,
            "browser_use": 1800.0,  # Browser automation (30 minutes)
            "task": float(DEFAULT_TASK_TIMEOUT_SECONDS),
            # decompose_task wraps an internal structured LLM call (grounding
            # critic) that may need schema-repair retries; give it 3x default.
            "decompose_task": 180.0,
            # Vision tools wrap a full multimodal model call that can run long
            # on large images; 3x default keeps them under the timeout ceiling.
            "analyze_image": 180.0,
            "extract_text_from_image": 180.0,
        },
        description="Per-tool timeout overrides (tool_name -> seconds)",
    )
    skip_tools_with_internal_timeout: bool = Field(
        default=True,
        description="Skip wrapping tools that already have robust internal timeout (glob)",
    )


class FileLoggingConfig(BaseModel):
    """File logging configuration.

    Args:
        level: Logging level for file output.
        path: Log file path (empty = SOOTHE_HOME/logs/soothe.log).
        max_bytes: Maximum file size before rotation.
        backup_count: Number of rotating backup files.
    """

    level: str = "INFO"
    path: str | None = None
    max_bytes: int = 5242880  # 5 MB
    backup_count: int = 3


class ConsoleLoggingConfig(BaseModel):
    """Console logging configuration.

    Args:
        enabled: Whether to output logs to console (disabled by default for TUI compatibility).
        level: Logging level for console output.
        stream: Output stream ('stdout' or 'stderr').
        format: Log format string for console output.
    """

    enabled: bool = False
    level: str = "WARNING"
    stream: Literal["stdout", "stderr"] = "stderr"
    format: str = "%(level_short)s %(name)s %(message)s"


class GlobalHistoryConfig(BaseModel):
    """Global cross-thread input history configuration.

    Args:
        enabled: Enable global input history storage and TUI navigation.
        max_size: Maximum entries in global history file.
        dedup_window: Number of recent entries to check for duplicate prevention.
        retention_days: Days to retain global history before cleanup.
    """

    enabled: bool = True
    max_size: int = 5000
    dedup_window: int = 10
    retention_days: int = 90


class ThreadLoggingConfig(BaseModel):
    """Thread logging configuration.

    Args:
        enabled: Whether thread logging is enabled.
        dir: Directory for thread logs.
        retention_days: Days to retain thread logs.
        max_size_mb: Maximum total size for thread logs.
    """

    enabled: bool = True
    dir: str | None = None
    retention_days: int = 30
    max_size_mb: int = 100


class LangfuseIntegrationConfig(BaseModel):
    """Langfuse OpenTelemetry + LangChain callback integration (install `langfuse` package).

    When `enabled` is true, Soothe attaches Langfuse's LangChain `CallbackHandler` to
    LangGraph `astream` calls. Credentials may be set here as a plain string or
    `${ENV_VAR}`, or omitted/null to use standard Langfuse environment variables
    (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`).

    Args:
        enabled: Turn Langfuse tracing on for graph runs.
        public_key: Langfuse public key (plain string, `${ENV_VAR}`, or omit for env).
        secret_key: Langfuse secret key (plain string, `${ENV_VAR}`, or omit for env).
        host: Langfuse API base URL (plain string, `${ENV_VAR}`, or omit for env).
        environment: Langfuse `environment` tag (e.g. `production`, `dev`).
        release: Langfuse `release` tag for deployment correlation.
        sample_rate: Client-side sampling rate `0.0`–`1.0` (passed to the Langfuse client).
        trace_name: Optional LangGraph `run_name` for the root run when set.
        tags: Optional list of trace tags (Langfuse `langfuse_tags` metadata) for
            dashboard filters and cost breakdowns.
        user_id: Optional Langfuse `user_id` (`langfuse_user_id` metadata); supports
            `${ENV_VAR}`. Prefer non-PII stable tenant ids in production.
    """

    enabled: bool = Field(
        default=False,
        description="Enable Langfuse LangChain callbacks on CoreAgent LangGraph streams",
    )
    public_key: str | None = Field(
        default=None,
        description="Langfuse public key; plain string or ${ENV_VAR}",
    )
    secret_key: str | None = Field(
        default=None,
        description="Langfuse secret key; plain string or ${ENV_VAR}",
    )
    host: str | None = Field(
        default=None,
        description="Langfuse API host / base URL; plain string or ${ENV_VAR}",
    )
    environment: str | None = Field(
        default=None,
        description="Langfuse environment label (e.g. production, staging)",
    )
    release: str | None = Field(
        default=None,
        description="Langfuse release / version label",
    )
    sample_rate: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional Langfuse client sample rate between 0.0 and 1.0",
    )
    trace_name: str | None = Field(
        default=None,
        description="If set, used as RunnableConfig run_name for traced graph invocations",
    )
    tags: list[str] | None = Field(
        default=None,
        description="Optional Langfuse trace tags (langfuse_tags in Runnable metadata)",
    )
    user_id: str | None = Field(
        default=None,
        description="Optional Langfuse user id (langfuse_user_id); supports ${ENV_VAR}",
    )


class ObservabilityConfig(BaseModel):
    """Unified observability configuration for debugging and monitoring.

    Consolidates logging, verbosity, thread logs, and Langfuse tracing into one section.

    Args:
        log_file_level: Logging level for file output (DEBUG, INFO, WARNING, ERROR).
        log_file_path: Log file path (empty = SOOTHE_HOME/logs/soothe.log).
        log_file_max_bytes: Maximum file size before rotation (default: 5 MB).
        log_file_backup_count: Number of rotating backup files.
        verbosity: Verbosity level for TUI/headless activity display (quiet, normal, detailed, debug).
        thread_logging_enabled: Whether thread-specific logging is enabled.
        thread_logging_retention_days: Days to retain thread logs before cleanup.
        thread_logging_max_size_mb: Maximum total size for thread logs directory.
        profile_model_calls: Log per-model-call middleware timing for latency debugging.
        langfuse: Langfuse OpenTelemetry / LangChain callback settings.
    """

    # File logging settings
    log_file_level: str = Field(
        default="INFO",
        description="Logging level for file output (DEBUG, INFO, WARNING, ERROR)",
    )

    log_file_path: str | None = Field(
        default=None,
        description="Log file path (empty = SOOTHE_HOME/logs/soothe.log)",
    )

    log_file_max_bytes: int = Field(
        default=5242880,  # 5 MB
        description="Maximum file size before rotation",
    )

    log_file_backup_count: int = Field(
        default=3,
        description="Number of rotating backup files",
    )

    console: ConsoleLoggingConfig = Field(
        default_factory=ConsoleLoggingConfig,
        description="Console logging for foreground runs and optional stderr/stdout logging",
    )

    global_history: GlobalHistoryConfig = Field(
        default_factory=GlobalHistoryConfig,
        description="Global cross-thread input history (TUI navigation)",
    )

    # Verbosity settings
    verbosity: Literal["quiet", "normal", "debug"] = Field(
        default="normal",
        description="Verbosity level for TUI/headless activity display",
    )

    # Thread logging settings
    thread_logging_enabled: bool = Field(
        default=True,
        description="Whether thread-specific logging is enabled",
    )

    thread_logging_retention_days: int = Field(
        default=30,
        ge=1,
        description="Days to retain thread logs before cleanup",
    )

    thread_logging_max_size_mb: int = Field(
        default=100,
        ge=1,
        description="Maximum total size for thread logs directory",
    )

    profile_model_calls: bool = Field(
        default=False,
        description=(
            "Enable model-call profiler middleware (logs pre/post-handler timing per LLM call)"
        ),
    )

    langfuse: LangfuseIntegrationConfig = Field(
        default_factory=LangfuseIntegrationConfig,
        description="Langfuse tracing (install `langfuse` package)",
    )


class FailureIntentConfig(BaseModel):
    """Failure intent classification for reflection."""

    enabled: bool = True
    llm_confidence_threshold: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Deprecated: LLM is primary when enabled; keyword path is offline fallback only.",
    )


class StructuredPlanConfig(BaseModel):
    """Structured LLM plan parsing."""

    enabled: bool = True


class OptimizationConfig(BaseModel):
    """Keyword/heuristic optimization settings."""

    failure_intent: FailureIntentConfig = Field(default_factory=FailureIntentConfig)
    structured_plan: StructuredPlanConfig = Field(default_factory=StructuredPlanConfig)


class FilesystemMiddlewareConfig(BaseModel):
    """Configuration for SootheFilesystemMiddleware.

    Path sandboxing (`virtual_mode`) is derived from
    `security.allow_paths_outside_workspace` — set that flag, not a field here.

    Args:
        backup_enabled: Enable automatic backup before file deletion.
        backup_dir: Directory for backup files.
        workspace_root: Root directory for workspace operations.
        max_file_size_mb: Maximum file size for operations.
        tool_token_limit_before_evict: Token limit for large result eviction.
    """

    backup_enabled: bool = True
    """Enable automatic file backup on delete operations."""

    backup_dir: str | None = None
    """Directory for backup files. Defaults to workspace `.soothe/backups`."""

    workspace_root: str | None = None
    """Root directory for workspace operations."""

    max_file_size_mb: int = 10
    """Maximum file size for operations (MB) - passed to FilesystemBackend."""

    tool_token_limit_before_evict: int | None = 20000
    """Token limit before evicting large tool results (inherited from FilesystemMiddleware)."""


class WorkspaceMountConfig(BaseModel):
    """Path mapping for containerized deployments.

    When the agent runs inside a Docker container, client workspace paths
    must be translated to container paths. Set both host_root and
    container_root to enable; leave both unset for local runs.
    """

    host_root: str | None = None
    """Parent directory on the host machine that is volume-mounted into the container."""

    container_root: str | None = None
    """Mount point inside the container where host_root is mounted."""

    @model_validator(mode="after")
    def _validate_pair(self) -> WorkspaceMountConfig:
        """Both fields must be set together, or neither."""
        has_host = bool(self.host_root and self.host_root.strip())
        has_container = bool(self.container_root and self.container_root.strip())
        if has_host != has_container:
            msg = (
                "workspace_mount.host_root and workspace_mount.container_root "
                "must both be set or both be unset"
            )
            raise ValueError(msg)
        return self

    @property
    def is_configured(self) -> bool:
        """True when both host_root and container_root are non-empty."""
        return bool(self.host_root) and bool(self.container_root)


class CodeInterpreterConfig(BaseModel):
    """Configuration for CodeInterpreterMiddleware.

    Enables embedded QuickJS interpreter for programmatic tool calling and
    stateful code execution within the agent loop.

    Reference: https://www.langchain.com/blog/give-your-agents-an-interpreter

    Args:
        enabled: Enable the code interpreter middleware (default: False, opt-in).
        ptc_allowlist: List of tool names exposed to interpreter via tools.* namespace.
            Empty list means no tools are exposed (security-first default).
        memory_limit_mb: Interpreter memory limit in MB.
        timeout_seconds: Per-eval timeout in seconds.
        max_ptc_calls: Maximum programmatic tool calls per eval.
        max_result_size: Maximum result size in characters.
        console_capture: Capture console.log output.
        snapshot_between_turns: Preserve interpreter state between conversation turns.
    """

    enabled: bool = False
    """Enable the code interpreter middleware. Disabled by default (opt-in)."""

    ptc_allowlist: list[str] = Field(default_factory=list)
    """Tools exposed to interpreter via tools.* namespace. Empty = security-first default."""

    memory_limit_mb: int = 128
    """Interpreter memory limit in MB."""

    timeout_seconds: int = 30
    """Per-eval timeout in seconds."""

    max_ptc_calls: int = 50
    """Maximum programmatic tool calls per eval."""

    max_result_size: int = Field(
        default=DEFAULT_CODE_EXEC_MAX_OUTPUT_CHARS,
        ge=1000,
        le=1_000_000,
    )
    """Maximum result size in characters (code_exec / interpreter)."""

    console_capture: bool = True
    """Capture console.log output from interpreter."""

    snapshot_between_turns: bool = False
    """Preserve interpreter state between conversation turns."""


class ProgressiveSkillsConfig(BaseModel):
    """Tunables for progressive skill listing and discovery."""

    budget_pct: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        description=(
            "Fraction of CoreAgentMiddlewareConfig.context_window_limit (chars, not tokens) "
            "available for the <AVAILABLE_SKILLS> listing per turn."
        ),
    )
    max_listing_chars_per_entry: int = Field(
        default=250,
        ge=0,
        description="Hard per-entry character cap for description in the listing.",
    )
    min_listing_chars_per_entry: int = Field(
        default=20,
        ge=0,
        description="Below this, non-builtin entries fall back to names-only mode.",
    )
    core_skills: list[str] | None = Field(
        default=None,
        description=(
            "Skill names always listed on turn 0 (core tier). When null, built-in defaults apply."
        ),
    )
    search_skills_enabled: bool = Field(
        default=True,
        description="Register search_skills and invoke_skill tools for deferred discovery.",
    )
    semantic_search_enabled: bool = Field(
        default=True,
        description="Use Skillify vector search to supplement substring search_skills results.",
    )
    semantic_search_min_score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Minimum vector similarity score for semantic search_skills matches.",
    )
    intent_prefetch_enabled: bool = Field(
        default=True,
        description=(
            "Auto-discover deferred skills and auto-invoke matched core/builtin skills "
            "from the first user message on a cold thread."
        ),
    )
    core_intent_auto_invoke_enabled: bool = Field(
        default=True,
        description=(
            "When intent prefetch matches a core-tier skill, load its SKILL.md body "
            "into SKILL_CONTEXT on turn 0 (no invoke_skill tool call required)."
        ),
    )
    intent_prefetch_top_k: int = Field(
        default=2,
        ge=0,
        le=10,
        description="Maximum skills to match per tier on turn-0 intent prefetch.",
    )
    intent_prefetch_min_query_chars: int = Field(
        default=4,
        ge=0,
        description="Skip intent prefetch when the user message is shorter than this.",
    )
    max_concurrent_vector_searches: int = Field(
        default=4,
        ge=1,
        le=32,
        description=("Process-wide limit on concurrent pgvector searches from Skillify retrieval."),
    )


class ProgressiveToolsConfig(BaseModel):
    """Progressive builtin-tool loading: core tier bound, deferred tools listed."""

    enabled: bool = Field(
        default=True,
        description="When true, bind only core tools on cold start; list deferred tools in prompt",
    )
    budget_pct: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        description="Fraction of context_window_limit for <AVAILABLE_TOOLS> listing per turn",
    )
    max_listing_chars_per_entry: int = Field(
        default=120,
        ge=0,
        description="Hard per-entry character cap for deferred tool descriptions",
    )
    min_listing_chars_per_entry: int = Field(
        default=20,
        ge=0,
        description="Below this, deferred entries fall back to names-only mode",
    )
    core_tools: list[str] | None = Field(
        default=None,
        description="Explicit core-tier tool names; null uses built-in defaults",
    )
    search_tools_enabled: bool = Field(
        default=True,
        description="Include search_tools in core tier for discovering deferred tools",
    )


class ProgressiveMCPConfig(BaseModel):
    """Tunables for progressive MCP tool listing budget."""

    budget_pct: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        description=(
            "Fraction of CoreAgentMiddlewareConfig.context_window_limit (chars, not tokens) "
            "available for the <AVAILABLE_MCP_TOOLS> listing per turn."
        ),
    )
    max_listing_chars_per_entry: int = Field(
        default=250,
        ge=0,
        description="Hard per-entry character cap for tool description in the listing.",
    )
    min_listing_chars_per_entry: int = Field(
        default=20,
        ge=0,
        description="Below this, non-essential entries fall back to names-only mode.",
    )


class RoleRoutingConfig(BaseModel):
    """Per-hop model role routing for CoreAgent ReAct loop.

    Args:
        enabled: When true, `RoleRoutingMiddleware` swaps the chat model per hop.
        orchestration_model_role: Router role for tool-orchestration hops.
        generation_model_role: Router role for synthesis and post-cap hops.
        max_orchestration_hops: Use orchestration role for the first N model hops
            after each user message (hop 0 = first call in the segment).
    """

    enabled: bool = Field(
        default=True,
        description="Enable per-hop orchestration vs generation model routing in CoreAgent",
    )
    orchestration_model_role: ModelRole = Field(
        default="fast",
        description="Router role for tool-orchestration model hops",
    )
    generation_model_role: ModelRole = Field(
        default="default",
        description="Router role for content synthesis and hops after the orchestration cap",
    )
    max_orchestration_hops: int = Field(
        default=1,
        ge=1,
        le=50,
        description="Orchestration role applies while hop index since last user message is below this",
    )


GeneralPurposeSubagentMode = Literal["off", "full", "readonly", "per_step"]
"""General-purpose subagent mode.

Values:
    off: GP subagent disabled (not registered on the `task` tool).
    full: Single GP variant with full filesystem access (inherits parent tools/perms).
    readonly: Single GP variant restricted to read-only filesystem tools
        (ls, read_file, file_info, glob, grep) + write-deny permissions.
    per_step: Two variants registered — `general-purpose` (full) for agent-mode
        steps and `general-purpose-readonly` for plan/ask steps. A host middleware
        redirects `task` calls to the readonly variant on plan/ask steps. Eval
        steps ride agent mode. The model only sees `general-purpose`.
"""


class AgentRuntimeConfig(BaseModel):
    """CoreAgent startup and materialization tuning.

    Args:
        lazy_core_agent: Defer `create_deep_agent` until first Layer-1 execution.
        general_purpose_subagent: GP subagent mode (off/full/readonly/per_step).
        recursion_limit: LangGraph recursion limit for CoreAgent graph execution.
        role_routing: Per-hop orchestration vs generation model roles.
        interaction_mode: Default CoreAgent interaction mode (`agent` or `ask`).
    """

    lazy_core_agent: bool = Field(
        default=True,
        description="Defer CoreAgent graph compile until first execute access",
    )
    general_purpose_subagent: GeneralPurposeSubagentMode = Field(
        default="full",
        description=(
            "General-purpose subagent mode. ``off`` disables GP entirely; ``full`` "
            "registers a single GP variant with full filesystem access; ``readonly`` "
            "restricts it to read-only tools (ls, read_file, file_info, glob, grep) "
            "with write-deny permissions; ``per_step`` registers both variants so a "
            "host middleware routes full GP on agent-mode steps (incl. Eval) and "
            "read-only GP on plan/ask steps. Only effective when interaction_mode "
            "is agent."
        ),
    )
    recursion_limit: int = Field(
        default=9_999,
        ge=1,
        le=10_000,
        description=(
            "LangGraph recursion limit for CoreAgent runs; higher values allow deeper "
            "ReAct/tool-call loops before GraphRecursionError."
        ),
    )
    role_routing: RoleRoutingConfig = Field(
        default_factory=RoleRoutingConfig,
        description="Per-hop model role routing for CoreAgent ReAct loop",
    )
    interaction_mode: Literal["agent", "ask"] = Field(
        default="agent",
        description=(
            "Default CoreAgent interaction mode. ``agent`` allows mutating tools; "
            "``ask`` is hard read-only (no writes/shell). Overridable per "
            "``create_nano_agent(..., interaction_mode=...)``."
        ),
    )


def _default_agent_system_prompt_body() -> str:
    """Lazy import to avoid pulling prompt fragments at config import time."""
    from soothe_nano.prompts.system_templates import SystemTemplates

    return SystemTemplates.default_body()


class CoreAgentMiddlewareConfig(BaseModel):
    """CoreAgent middleware tuning (context limits, tool caps, rate limits).

    Replaces legacy `agent.loop.*` fields used by Coding CoreAgent middleware.
    """

    context_window_limit: int = Field(
        default=200_000,
        description="Model context window token limit for percentage calculation",
        ge=10_000,
        le=1_000_000,
    )
    tool_output: LoopToolOutputConfig = Field(
        default_factory=LoopToolOutputConfig,
        description="Tool result size caps for graph state and model context",
    )
    tool_result_storage: ToolResultStorageConfig = Field(
        default_factory=ToolResultStorageConfig,
        description="Tool result disk storage with compact reference",
    )
    tool_result_eviction: ToolResultEvictionConfig = Field(
        default_factory=ToolResultEvictionConfig,
        description="Tool result eviction from context",
    )
    llm_rate_limit: LLMRateLimitConfig = Field(
        default_factory=LLMRateLimitConfig,
        description="LLM rate limiting, per-call timeouts, and retry escalation",
    )
    tool_timeout: ToolTimeoutConfig = Field(
        default_factory=ToolTimeoutConfig,
        description="Tool timeout middleware configuration",
    )
    tool_call_limit: ToolCallLimitConfig = Field(
        default_factory=ToolCallLimitConfig,
        description="Tool call count limits per thread/run",
    )
    tool_retry: ToolRetryConfig = Field(
        default_factory=ToolRetryConfig,
        description="Tool failure retry policy",
    )
    report_output: ReportOutputConfig = Field(
        default_factory=ReportOutputConfig,
        description="Terminal/file behavior for synthesized reports",
    )


class AgentConfig(BaseModel):
    """Slim Coding CoreAgent configuration (identity, protocols, middleware tuning).

    Args:
        name: Display name for the assistant identity in system prompts.
        system_prompt: System prompt override. None generates default using name.
        rules: Deployment-level host rules appended to every system prompt tier
            as a `<HOST_RULES>` block. None or empty adds nothing (default).
        protocols: Protocol backends configuration (planner, policy, durability).
        code_interpreter: Code interpreter middleware configuration.
        runtime: CoreAgent cold-start and materialization tuning.
        middleware: Context limits, tool output caps, and middleware guards.
    """

    model_config = ConfigDict(extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _strip_legacy_claude_core_agent(cls, data: Any) -> Any:
        """Drop removed Claude Code core-agent YAML keys."""
        if not isinstance(data, dict):
            return data
        for key in (
            "core_agent_backend",
            "claude_permission_mode",
            "claude_max_turns",
            "claude_model",
        ):
            data.pop(key, None)
        return data

    name: str = "Soothe"
    """Display name for the assistant identity in system prompts."""

    system_prompt: str | None = Field(
        default_factory=_default_agent_system_prompt_body,
        description=(
            "Behavioral system prompt body; supports {assistant_name}. "
            "null or the built-in default body uses default_system_body.xml plus the "
            "runtime tool-orchestration guide. Any other value replaces the body only."
        ),
    )

    agent_instructions_max_chars: int = Field(
        default=8000,
        ge=500,
        le=100_000,
        description="Max chars inlined from AGENTS.md/CLAUDE.md in AGENT_INSTRUCTIONS",
    )

    rules: list[str] | None = Field(
        default=None,
        description=(
            "Deployment-level host rules appended to every system prompt tier "
            "as a <HOST_RULES> block (one bullet per entry). None or empty "
            "adds nothing, keeping prompts byte-identical to the default."
        ),
    )

    @model_validator(mode="after")
    def _normalize_system_prompt_whitespace(self) -> AgentConfig:
        """Strip YAML block-scalar trailing newlines so defaults match the XML fragment."""
        if self.system_prompt is not None:
            object.__setattr__(self, "system_prompt", self.system_prompt.rstrip())
        return self

    protocols: ProtocolsConfig = Field(
        default_factory=ProtocolsConfig,
        description="Protocol backends configuration (planner, policy, durability)",
    )

    code_interpreter: CodeInterpreterConfig = Field(
        default_factory=CodeInterpreterConfig,
        description="Code interpreter middleware configuration",
    )

    runtime: AgentRuntimeConfig = Field(
        default_factory=AgentRuntimeConfig,
        description="CoreAgent cold-start and materialization tuning",
    )

    middleware: CoreAgentMiddlewareConfig = Field(
        default_factory=CoreAgentMiddlewareConfig,
        description="CoreAgent middleware tuning (context limits, tool caps, rate limits)",
    )


def _coerce_bool(value: Any) -> bool:
    """Coerce raw env/YAML values with pydantic's bool rules ("true"/"1"/...)."""
    return bool(TypeAdapter(bool).validate_python(value))


class SecurityConfig(BaseModel):
    """Security policy configuration for filesystem access control.

    Args:
        virtual_workspace: Canonical mode — virtual materialized workspace with
            paths outside the root denied (secure default ``True``).
        allow_paths_outside_workspace: Legacy inverse mirror of
            ``virtual_workspace`` (compatible mode; derive-only).
        require_approval_for_outside_paths: Require user approval for outside paths.

        denied_paths: Glob patterns for explicitly denied paths.
            Examples: ["~/.ssh/**", "~/.gnupg/**", "**/.env", "**/credentials.json"]
            Priority: High (evaluated first)

        allowed_paths: Glob patterns for explicitly allowed paths (overrides denied).
            Examples: ["**"] (allow all), ["/tmp/**"] (only /tmp)
            Priority: Medium (evaluated after denied)

        denied_file_types: File extensions that require approval or are denied.
            Examples: [".env", ".pem", ".key", ".p12", ".pfx"]

        require_approval_for_file_types: File types that need user approval.
            Examples: [".env", ".pem", ".key"] - User will be prompted before access

    Path Evaluation Order:
    1. Check denied_paths - if matched, deny immediately
    2. Check allowed_paths - if matched, allow
    3. Check workspace boundary
    4. Apply file type restrictions
    5. Default deny
    """

    virtual_workspace: bool = True
    """Canonical workspace mode: file tools operate on a virtual materialized
    view and paths outside the workspace root are denied (secure default).

    Env: ``SOOTHE_SECURITY__VIRTUAL_WORKSPACE``. The legacy inverse key
    ``allow_paths_outside_workspace`` (YAML, env
    ``SOOTHE_SECURITY__ALLOW_PATHS_OUTSIDE_WORKSPACE``, constructor kwarg,
    attribute assignment) keeps working via the property below.
    """
    require_approval_for_outside_paths: bool = True

    denied_paths: list[str] = Field(
        default_factory=lambda: [
            "/etc/**",
            "/bin/**",
            "/sbin/**",
            "/usr/**",
            "/System/**",
            "/Library/**",
            "/private/etc/**",
            "~/.ssh/**",
            "~/.gnupg/**",
            "~/.aws/**",
            "**/.env",
            "**/credentials.json",
            "**/secrets.json",
        ]
    )
    allowed_paths: list[str] = Field(default_factory=lambda: ["**"])

    denied_file_types: list[str] = Field(default_factory=list)
    require_approval_for_file_types: list[str] = Field(
        default_factory=lambda: [".env", ".pem", ".key", ".p12", ".pfx", ".crt"]
    )
    whitelist_paths_bypass: list[str] = Field(default_factory=list)
    """Path patterns that bypass default deny checks in operation security."""
    whitelist_commands_bypass: list[str] = Field(default_factory=list)
    """Regex patterns that bypass default command deny checks in operation security."""
    hard_deny_severities: set[str] = Field(default_factory=lambda: {"critical"})
    """Rule severities that hard-deny; other matches return `risk_hint`.

    RFC-LOOP-030 risk tiering: `critical` (default) keeps only the highest
    risk level as a hard deny, uniform for all downstream consumers.
    Operators restore the pre-tiering behavior with
    `["critical", "high", "medium"]`, and disable hard denies entirely with
    `[]`. The empty set is a real opt-out — not "unset" — so every rule hit,
    critical ones included, degrades to an audited `risk_hint` that
    enforcement points allow and judgment-capable hosts may still reject.
    Only use it where an outer boundary already contains the blast radius
    (a sandboxed backend running throwaway state); operator-configured
    `denied_paths` are relaxed the same way.
    """

    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    """Sandbox tool-placement and backend configuration (RFC-CORE-013
    relocated this block from the top-level ``sandbox:`` key so the
    security-relevant surface lives under one section)."""

    @model_validator(mode="before")
    @classmethod
    def _resolve_virtual_workspace(cls, data: Any) -> Any:
        """Digest the legacy inverse key into the canonical field.

        ``virtual_workspace`` is canonical; ``allow_paths_outside_workspace``
        is its legacy inverse (compatible mode: old configs, env vars, and
        constructor kwargs keep working). Supplying both with contradictory
        values fails loud.
        """
        if not isinstance(data, dict):
            return data
        legacy_raw = data.get("allow_paths_outside_workspace")
        if legacy_raw is None and "allow_paths_outside_workspace" not in data:
            return data
        data.pop("allow_paths_outside_workspace", None)
        new_raw = data.get("virtual_workspace")
        if new_raw is None and "virtual_workspace" not in data:
            data["virtual_workspace"] = not _coerce_bool(legacy_raw)
            return data
        try:
            legacy_val = _coerce_bool(legacy_raw)
            new_val = _coerce_bool(new_raw)
        except ValueError:
            # Let field validation report the malformed value.
            return data
        if legacy_val == new_val:
            raise ValueError(
                "security.virtual_workspace and security.allow_paths_outside_workspace "
                "are inverses — set only one (prefer virtual_workspace)"
            )
        return data

    @property
    def allow_paths_outside_workspace(self) -> bool:
        """Legacy inverse of ``virtual_workspace`` (compatible mode)."""
        return not self.virtual_workspace

    @allow_paths_outside_workspace.setter
    def allow_paths_outside_workspace(self, value: bool) -> None:
        self.virtual_workspace = not value


# ---------------------------------------------------------------------------
# Model Knowledge Cutoff Constants
# ---------------------------------------------------------------------------

MODEL_KNOWLEDGE_CUTOFFS: dict[str, str] = {
    # Claude 4.x family
    "claude-opus-4-6": "2025-05",
    "claude-sonnet-4-6": "2025-05",
    "claude-haiku-4-5": "2025-10",
    # Claude 3.5 family
    "claude-3-5-sonnet": "2025-04",
    "claude-3-5-haiku": "2025-04",
    # Claude 3 family
    "claude-3-opus": "2025-02",
    "claude-3-sonnet": "2024-08",
    "claude-3-haiku": "2024-08",
    # OpenAI models
    "gpt-4o": "2025-03",
    "gpt-4o-mini": "2025-03",
    "gpt-4-turbo": "2025-01",
    "gpt-4": "2025-01",
    "o1": "2025-04",
    "o1-mini": "2025-04",
    "o3-mini": "2025-04",
    # DeepSeek
    "deepseek-chat": "2025-02",
    "deepseek-reasoner": "2025-02",
    # Default fallback
    "default": "2025-01",
}
"""Knowledge cutoff dates for known models (YYYY-MM format)."""


def get_knowledge_cutoff(model_id: str) -> str:
    """Get knowledge cutoff date for a model.

    Args:
        model_id: Model identifier string (e.g., "claude-opus-4-6" or "openai:claude-opus-4-6").

    Returns:
        Knowledge cutoff date string in YYYY-MM format.
    """
    # Handle provider:model format
    if ":" in model_id:
        model_id = model_id.rsplit(":", maxsplit=1)[-1]

    return MODEL_KNOWLEDGE_CUTOFFS.get(model_id, MODEL_KNOWLEDGE_CUTOFFS["default"])


def parse_model_specs(value: str | None) -> list[str]:
    """Split a ``;``-separated role string into ``provider:model`` specs."""
    if not value:
        return []
    specs: list[str] = []
    for part in value.split(";"):
        spec = part.strip()
        if not spec:
            continue
        if ":" not in spec:
            msg = f"model spec '{spec}' must be 'provider:model'"
            raise ValueError(msg)
        specs.append(spec)
    return specs
