# Changelog

All notable changes to soothe-nano are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.2.4] - 2026-12-24

### Added

- `security.virtual_workspace` (default `true`, secure) is the single canonical switch for the virtual workspace mode — env `SOOTHE_SECURITY__VIRTUAL_WORKSPACE`. `SootheConfig` now supports nested env overrides via `SOOTHE_<SECTION>__<FIELD>` (`env_nested_delimiter`).

### Changed

- `security.allow_paths_outside_workspace` continues to work in compatible mode (YAML, env `SOOTHE_SECURITY__ALLOW_PATHS_OUTSIDE_WORKSPACE`, constructor kwarg, attribute assignment) and derives `virtual_workspace` as its inverse; supplying both with contradictory values fails loud. The negation now lives in exactly one place — `virtual_workspace_from_security` — shared by workspace path resolution, the operation guard, and shell path translation (previously each consumer negated the raw flag independently and could diverge).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.2.3...v2.2.4

## [2.2.3] - 2026-12-23

### Fixed

- `WorkspaceAwareBackend` and `NormalizedPathBackend` `write`/`awrite`/`edit`/`aedit` now accept a `backup` keyword argument and forward it to the underlying filesystem, matching `BackendProtocol`. Previously `soothe-deepagents` `CompositeBackend` (which wraps every host backend to advertise the artifacts root) forwarded `backup=` unconditionally and every host `write_file`/`edit_file`/`edit_lines` tool call failed with `TypeError: ... got an unexpected keyword argument 'backup'`. `edit`/`aedit` keep `backup=True` as the default to preserve the filesystem layer's edit-backup semantics; `write`/`awrite` default to `False`.

### Changed

- Security risk hints log once (`operation_guard`) instead of twice — the policy layer no longer echoes the same `risk_hint` warning.
- `wizsearch` crawl failures log at WARNING with the error type instead of ERROR plus traceback; fetch failures are routine crawler outcomes.
- "Plugins already loaded" demoted to DEBUG — it fires on every pooled agent creation after the first.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.2.2...v2.2.3

## [2.2.2] - 2026-12-23

### Fixed

- `SootheFilesystemMiddleware` now injects `backup=self._backup_enabled` into `delete` tool calls when the caller omits `backup`, so the constructor's `backup_enabled` kwarg is honored (previously only `backup_dir` was injected and `backup_enabled=False` had no effect). Explicit `backup` values continue to win.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.2.1...v2.2.2

## [2.2.1] - 2026-12-22

### Fixed

- Operation-security guard now classifies `/tmp` as a sensitive host-root path on Linux, so absolute `/tmp/...` reads outside the workspace report `filesystem.sensitive_system_path` consistently across platforms (previously `filesystem.workspace_boundary` on Linux due to `/tmp/**` missing from the host-root patterns).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.2.0...v2.2.1

## [2.2.0] - 2026-12-16

### Added

- `init_tool_reuse_scope(scope_id)` drops a scope's tool-optimization state at execute-step start; `get_tool_reuse_metrics_snapshot()` accepts an optional `scope_id`.
- Headed-Chrome `browser_use` deep research example (`examples/08_nano_browser_use_deep_research.py`).

### Fixed

- Tool-optimization gates now actually fire: lookup reuse, duplicate-lookup blocking, `read_file` thrash guidance and the native-search redirect kept their state in a `ContextVar`, which LangGraph's tool node reset on every concurrent call.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.15...v2.2.0

## [2.1.15] - 2026-12-12

### Added

- `browser_use` subagent config accepts `mode: default | ultrafast` (default `ultrafast`), enabling browser-use's AX-tree `bu` helpers; set `mode: default` to opt out.

### Changed

- Require `browser-use>=1.0.12` for the latest 1.x browser runtime and agent fixes.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.14...v2.1.15

## [2.1.14] - 2026-12-08

### Fixed

- Workspace backend caches are now scoped to the calling event loop, so hosts running one loop per worker thread no longer fail concurrent file edits with "Lock is bound to a different event loop"; loop-bound backends are released with their loop.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.13...v2.1.14

## [2.1.13] - 2026-12-04

### Changed

- `run_command` now redirects `rg -e`/`--regexp` calls to the native grep tool when every pattern is literal: the grep tool takes a pattern list with the same any-of semantics, so multi-alternative literal searches stop spawning extra shell calls. Regex-shaped `-e` patterns still stay on `rg`.
- Dependency floor: `soothe-deepagents>=0.8.7` (multi-pattern grep tool).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.12...v2.1.13

## [2.1.12] - 2026-12-04

### Fixed

- `run_command` no longer redirects `rg` calls that need a switch the native `grep` tool lacks (case-insensitive matching, context lines, word or type filters, ...). Only calls the native tool can reproduce are redirected, so the agent stops falling back to a literal search plus extra `read_file` calls.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.11...v2.1.12

## [2.1.11] - 2026-12-03

### Fixed

- Path-coupled vision tools (`analyze_image`, `extract_text_from_image`) now run inside the sandbox instead of falling back to the host filesystem. Shuttle placement wraps custom `BaseTool` subclasses, preserving their schema, fields, and injected runtime arguments, so guest paths no longer fail in an isolated sandbox.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.10...v2.1.11

## [2.1.10] - 2026-12-03

### Fixed

- Progressive discovery tools no longer return nothing on an empty query: `search_tools`, `search_skills`, and `search_mcp_tools` now enumerate all deferred items (sorted by name, capped by `limit`) when the query is empty or omitted, and their input schemas document the contract (`query` defaults to `""`). Previously an empty query returned `[]`, leaving the model no way to discover what was available without guessing a substring.
- Host-injected runtime coordination tools (`ask_user`, `request_plan_mode`) are pinned into the core tool set so they survive per-hop progressive binding. Previously they were not part of `DEFAULT_CORE_TOOL_NAMES` and could be filtered out of `bound_tools` between model hops, silently removing the user-confirmation and plan-mode gates mid-loop. The now-unneeded `DEFERRED_FROM_CORE` set is removed.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.9...v2.1.10

## [2.1.9] - 2026-12-02

### Changed

- **Network policy is unified and backend-neutral (RFC-CORE-013)**: one `security.sandbox.network` intent object (classes `loopback` / `lan` / `public` / `metadata` / `multicast`, rules `allow` / `deny` / `unmanaged`, `strict`, `dns`, `domains`, `unix_sockets`, `loopback_ports`, and an `enforcement` wiring block) replaces the per-backend boolean switches. Backends declare `NetworkCapabilities` as data; the new pure `sandbox/network.py` module owns `negotiate()` (feasibility-before-ranking, injected probes) and the two-column `NetworkPosture` ledger (`intent` / `enforced` reachability facts / `uncontrolled` / `gaps` / mechanism / scope / verification / residual risk). The `local_network` class is renamed `lan`; `metadata` and `multicast` are first-class; `domains` is a construction-time capability check instead of a reserved field. A written `allow` with no feasible mechanism and any gap under inferred strict are `NetworkPolicyUnenforceable` with remediation naming relay / external. Seatbelt default profile clauses are byte-identical.
- **The whole `SandboxConfig` block is relocated** from the top-level `sandbox:` key to `security.sandbox`; `agent/builder.py`, `sandbox/placement.py` and the factory read the new path. `SandboxBackendFactory.create()` is registry-driven (no per-type dispatch branches), and the backend-neutral policy is passed to both backends — ArcBox derives its guest NIC from the negotiated plan; bwrap gains relay UDS/shim binds, relay env wiring and a creation-time healthcheck (fail-closed).

### Removed

- `OsNetworkConfig`, `OsLocalSandboxConfig.network`, `ArcBoxBackendConfig.network`, `_unfold_network_shortcut`, and the top-level `SootheConfig.sandbox` field. **Hard cut, no compatibility window**: legacy `network` / `egress` keys under any backend sub-config, the top-level `sandbox:` block, and boolean `security.sandbox.network` values are load-time migration errors naming the new location. `network_posture` changes shape (no `schema` field and no legacy boolean view).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.8...v2.1.9

## [2.1.8] - 2026-12-01

### Fixed

- `sandbox.backend.os_sandbox.network` no longer raises a dead-key error when `sandbox.enabled: false`. Operators can now keep a fully-configured backend (including the `network` block) in place and toggle only `enabled` — the backend is silently ignored when the sandbox is off. Previously the config loader refused a present `network` key under a disabled sandbox, forcing operators to strip the entire backend block just to turn the sandbox off.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.7...v2.1.8

## [2.1.7] - 2026-12-01

### Changed

- Tool placement: registered `request_plan_mode` as a host-side generic tool (pure HITL coordination — no filesystem or execution reach). Optimized placement derivation.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.6...v2.1.7

## [2.1.6] - 2026-12-01

### Changed

- `os_sandbox` network egress is now a tiered policy surface (RFC-CORE-012): `sandbox.backend.os_sandbox.network` accepts three orthogonal boolean switches (`loopback` / `local_network` / `public`), per-port loopback narrowing (`loopback_ports`), a Unix-socket path allowlist (`unix_sockets`), and one-line boolean shortcuts (`network: false` = offline, `network: true` = public-only) that unfold to the explicit fields at load. The default (key omitted) is **public-only** — on the Seatbelt tier the sandboxed shell plane gains outbound internet access where it previously had none (declared change: the network surface never shipped — the RFC-CORE-011 `egress` placeholder key permanently errored and is now deleted, failing validation with a migration message pointing at `network`). Enforcement is bounded by the platform, probed against sandbox-exec on macOS 26: `(remote …)` filters are host-granular (host part only `*` or `localhost`, port mandatory), so the loopback and public tiers are enforced exactly (loopback denied by default via the `localhost:*` deny under the broad allow; `loopback_ports` uses the most-specific-wins deny/re-allow pair), while `local_network` is **inexpressible** — any written switch is a loud config error naming the constraint — and with `public` enabled the private ranges and cloud metadata endpoints remain reachable, reported honestly in the new `network_posture` ledger (`enforced_by`, `dns`, `loopback_ports`, `limitations`). The bwrap tier stays structurally loopback-only (explicitly-written network configs error loudly; the omitted key is the structural default); Landlock keeps no boundary (explicit configs error; posture reports `enforced_by: uncontrolled`). `domains` is reserved for the follow-up egress relay RFC — a non-null value is a loud error. Network keys are dead and refused when `sandbox.enabled: false`; the agent builder logs the network posture alongside the sandbox posture.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.5...v2.1.6

## [2.1.5] - 2026-12-01

### Changed
- `run_python` no longer executes snippets inside the agent interpreter. Every call now runs a fresh one-shot `python3` subprocess (host mode previously used an in-process `exec` REPL; sandbox/guest mode already used the subprocess shape, so behavior is now uniform). A snippet calling `exit`/`sys.exit` — which under in-process execution raised `SystemExit` into the daemon worker's asyncio loop, collapsed the agent stream as a phantom cancellation ("Agent stream hit an unexpected cancellation"), and mislabeled the goal `user_cancelled` — now just makes the child exit nonzero and the tool returns `Error: snippet exited with code N`. Host-state hazards (snippet mutating `sys.modules`, reassigning `sys.stdout/stderr`, uncaught `SystemExit`) are structurally gone. Trade-off: state no longer persists across calls (documented in the tool description); snippets must define everything they need within one call. Nonzero exit codes are now reported for the sandbox path too (previously only stdout was returned).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.4...v2.1.5

## [2.1.4] - 2026-11-30

### Changed

- Skill index scans leave the hot path: `SkillIndex.rebuild_if_stale()` now suppresses rescans inside a 5-second staleness window (per model hop / per file-op tool call returns cached entries with zero filesystem access), memoizes the frontmatter name-key by `(path, mtime)` so unchanged `SKILL.md` files are never re-read even on forced rescans, and caches the sorted entry list between rebuilds. Listing preparation, system-prompt assembly, and workspace skill mirroring — all synchronous filesystem work that previously ran on the event loop — are offloaded via `asyncio.to_thread`.
- Persisted tool results land in per-session subdirectories: `ToolResultStorageMiddleware` resolves the live `thread_id`/`loop_id` from request state instead of a static constructor value, so each session's files stay isolated under `{workspace}/.soothe/tool-results/{session_id}/`, and a new `retention_days` setting (default 7, 0 disables) sweeps stale files once per middleware instance off the event loop.
- MemU memory store keeps the mappings file in an in-memory cache with write-through semantics: reads no longer re-parse the JSON per operation, and `add_many` coalesces to a single file write for the whole batch instead of one full rewrite per item.
- Long-lived daemons no longer grow two unbounded bookkeeping structures: the per-(thread, skill) activation lock table prunes idle locks past 256 entries, and the tool-result eviction id set clears past 8192 entries.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.3...v2.1.4

## [2.1.3] - 2026-11-30

### Fixed
- `run_python` (in-process REPL) no longer lets a snippet corrupt the host interpreter's module state. A snippet doing `sys.modules[name] = stub` for an already-imported module (observed in the wild: stubbing `httpx` while testing code whose native deps aren't installed) poisoned the worker process for its remaining lifetime — every later litellm/openai call failed with `Invalid 'http_client' argument; Expected an instance of 'httpx.AsyncClient' or 'httpx2.AsyncClient'`. The REPL now snapshots `sys.modules` per call and restores overwrites/deletions of pre-existing entries, and removes spec-less `ModuleType` stubs the snippet added. Genuine spec-backed imports made by the snippet persist across calls (documented REPL semantics unchanged), and stubs remain usable within the call that created them.

## [2.1.2] - 2026-11-27

### Fixed
- Tool timeout middleware: `analyze_image` / `extract_text_from_image` now get a per-tool timeout of 180s instead of the 60s default. Both wrap a full multimodal model call that routinely exceeds 60s on large images, producing "Tool 'analyze_image' timed out after 60.0s" errors mid-loop. Per-tool overrides remain configurable via `agent.middleware.tool_timeout.per_tool`.

## [2.1.1] - 2026-11-27

### Changed
- CI / Docker Guest Image workflow (`docker-base.yml`) no longer builds on GitHub release: it is now manually triggered only (`workflow_dispatch`), mirroring the soothe repo's `release-docker.yml` for `soothed`.

### Fixed
- Structured output on providers without native `json_schema` support no longer hides the schema from the model. The fallback path (`_StructuredOutputRunnable`) now appends a compact schema-in-prompt instruction and attaches `response_format: {"type": "json_object"}` (gated by the new `ProviderCapabilities.supports_json_object`, default true). Previously the fallback sent neither tools nor `response_format` nor an in-prompt schema, so thinking models invented field names (`goal_closed`/`confidence` instead of `goal_portion_complete`) or emitted broken JSON — on `openai/hy4-flash` this produced an 8-attempt, 9-minute retry storm in a single `assess_step_close` call (44–104 s per attempt, 8–13k output tokens each). With the schema in the prompt the same call returns exactly-correct fields in 3–5 s (6/6 live rounds).
- `invoke_structured_chat` collapses the `function_calling → None → json_schema → json_mode` method ladder to a single method for nano chat models with `supports_json_schema=False` — all four methods route onto the same fallback runnable, so the ladder was re-rolling an identical broken call up to 8 times. The collapsed path is bounded to one attempt plus one repair retry.
- `invoke_structured_chat` / `ainvoke_structured_traced` accept `deadline_s`: a total wall-clock budget for the whole method ladder that aborts with `StructuredOutputError` so callers can take their fail-closed path instead of stalling the loop.
- Structured-output validation-failure debug logs now carry the validation error detail and the received payload keys (they previously said only "schema validation failed", leaving the actual mismatch to guesswork).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.1.0...v2.1.1

## [2.1.0] - 2026-11-27

### Changed
- Vision tools now follow the shared operation-security read path instead of a toolkit-level workspace boundary: `analyze_image` / `extract_text_from_image` are classified as filesystem-read policy tools (registered `path_arg_keys` + `outcome_type="file_read"`), so `image_path` goes through the standard chain — sensitive system paths, `security.denied_paths` / `allowed_paths`, and the workspace boundary governed by `security.allow_paths_outside_workspace` (with `require_approval_for_outside_paths`). The toolkit itself only anchors relative paths to the workspace and sniffs the payload; outside-workspace images are readable when the security config allows, exactly like other read tools.

### Fixed
- `tool_error_handler` no longer misclassifies programming errors as network failures. Provider/retry layers wrap raw errors (litellm → `openai.APIConnectionError`); the previous substring match on the exception type name (`"ConnectionError" in "APIConnectionError"`) turned a wrapped `AttributeError` from message transformation into "Connection failed - network unreachable or service down", sending agents on pointless connectivity probes (62 tool calls in one real loop). `_simplify_error` now scans the exception chain for programming errors (`AttributeError`/`KeyError`/`IndexError`/non-argument `TypeError`/…) and reports them as "Tool bug — … do not retry the same call unchanged"; network classification uses exact type names plus `OSError` `isinstance`, with the timeout check first (`asyncio.TimeoutError` is an `OSError` subclass).
- `build_image_message` emits the text part as a `{"type": "text", ...}` dict instead of a bare string. litellm's OpenAI-compatible transform requires every multimodal content item to be a dict — a bare-string text part crashed `_transform_content_item` (`AttributeError: 'str' object has no attribute 'get'`), which the vision toolkit's error handler surfaced as a misleading "Connection failed - network unreachable or service down".

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.16...v2.1.0

## [2.0.16] - 2026-11-27

### Added
- Vision toolkit: new `vision` tool group with `analyze_image` (targeted image understanding via the `image` model role) and `extract_text_from_image` (OCR via the `ocr` role). Tools are workspace-anchored and read-only (relative paths anchor to the workspace root; boundary escapes, non-sniffable or disallowed formats, and oversize files are rejected — MIME comes from magic bytes, not extensions). Each tool registers only when its role is set on the router; the group degrades to an empty list otherwise. Calls go through `ainvoke_traced` (rate limiting, retry, tracing).
- `soothe_nano.llm.multimodal.build_image_message` / `ImageBytes`: shared multimodal message construction (base64 data-URL `image_url` blocks) for vision callers.
- Config: `tools.vision` (`VisionToolsConfig`) with `image_role`/`ocr_role`/`max_image_bytes` (20 MiB default)/`allowed_formats` (png, jpeg, webp, gif, bmp).

### Changed
- Workspace reserved-directory normalization: `.soothe` is the single agent-plane private namespace. It is now excluded from glob/listing surfaces (`ESSENTIAL_GLOB_EXCLUDES`), and direct tool writes into its framework-state subdirs (`backups`, `background`, `foreground`, `conversation_history`, `large_tool_results`, `skills`) are denied via the new bypass-immune `filesystem.private_namespace` rule (critical on write, medium on read) — the rest of the namespace (subagent outputs, virtual-home scratch, rails authored by skills) stays writable. The dangerous-component set shared by `PathValidator` and `WorkspaceToolOperationSecurity` is deduplicated into one definition (`security.path_security.DANGEROUS_COMPONENT_NAMES`).
- Subagent runtime directories are unified: workspace-bound agents always use `<workspace>/.soothe/agents/<name>/` (browser/computer previously used the virtual-home path, splitting outputs across two trees); `SOOTHE_HOME/agents/<name>/` remains the no-workspace fallback.
- A custom `backup_dir` is always nested under `.soothe/` (previously a relative custom name escaped the private namespace in virtual mode).
- The implicit process workspace fallback moved from the shared `/tmp/soothe-workspace` to `SOOTHE_HOME/data/tmp/workspace` (private per user).

## [2.0.15] - 2026-11-26

### Fixed

- `lc_to_litellm_messages` preserves multimodal content (list/tuple of OpenAI content-part arrays) structurally instead of flattening it with `str()`. Vision requests (text + `image_url` blocks) previously arrived at the provider as an opaque Python repr string, so the model never received the image and silently fabricated a description; dict-passthrough messages had the same flattening. Exotic non-string, non-list content still falls back to `str()`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.14...v2.0.15

## [2.0.14] - 2026-11-25

### Fixed

- `ChatLitellmModel` reports real provider token usage on OpenAI-compatible streams and non-streaming calls, and dedupes cumulative stream usage by message id — loop token totals and live UI counters no longer fall back to content-based estimates.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.13...v2.0.14

## [2.0.13] - 2026-11-24

### Added

- **Spawn-marker ownership sidecars (schema 1)**: `run_command` foreground sessions (`fg-{pid}.session`) and host-path `run_background` logs (`bg-{pid}.log`) now record a `<marker>.meta` JSON sidecar at spawn time — pid, pgid, and an OS start-time token (Linux `/proc/<pid>/stat` jiffies, macOS `ps -o lstart=`). Guest/sandbox `run_background` writes the same sidecar from the spawn one-liner (best-effort on guests without `/proc`). The host drain (`soothe` package) cross-checks the sidecar before killing a process group, so a forged marker filename in the agent-writable workspace can no longer authorize a kill; the sidecar is removed with the marker on exit, retention cleanup, and drain. New public helpers: `PROCESS_META_SCHEMA`, `marker_meta_path`, `process_start_token` in `soothe_nano.toolkits.shell`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.12...v2.0.13

## [2.0.12] - 2026-11-24

### Fixed

- **Landlock tier broke every shell tool (`run_command`/`run_python`)**: the degraded Linux launcher granted `/dev` read-only, so the capture-offload wrapper's `2>/dev/null` redirects (and its `.soothe/captures` mkdir) failed before the command ran; `run_python` additionally could not read its venv `pyvenv.cfg` outside `/usr`. A `WRITE_FILE` carve-out on `/dev/null` (mirroring Seatbelt) and a read-only allowance for `sys.prefix` fix both; writes stay confined to workspace + scratch.

## [2.0.10] - 2026-11-23

### Added

- **`os_sandbox` backend (RFC-CORE-011)**: a local OS-primitive sandbox for hosts without hardware virtualization. macOS runs agent commands under a Seatbelt profile (`(deny default)`, writes confined to the workspace + session scratch, no network); Linux runs them inside a bubblewrap mount-namespace (identity workspace bind, tmpfs `/tmp`, `--unshare-net`, host-visible PIDs so `kill_process`/`tail_background_log` semantics are unchanged) with an in-namespace launcher applying `PR_SET_NO_NEW_PRIVS` plus an arch-aware seccomp-bpf **deny-list** (ENOSYS for unknown syscalls); a Landlock tier exists as an explicitly declared degraded option (`allow_degraded`, always reported `subprocess_only`). On root-in-container hosts (root without `CAP_SYS_ADMIN`), bwrap is automatically wrapped in `unshare --user --map-root-user` — detected by a real round-trip probe that uses the exact spawn form later executions use. Selected via `sandbox.backend.type = "os_sandbox"`; construction probes the tier and fails loudly (`OsSandboxCapabilityError`) — there is no fallback to host execution. The child env is an exact allowlist (`env_allowlist`, `HOME`=workspace, `TMPDIR`=scratch) — host secrets never cross the boundary. See `docs/os-sandbox-backend.md`; isolation-capability integration suite at `tests/integration/test_os_sandbox_isolation.py`.
- **P0: bounded `execute` output capture** in `os_sandbox`: stdout/stderr are drained by reader threads capped at 16 MiB per stream (strictly above the 10 MiB guest-side capture-offload window so offloaded reads are never clipped). When the cap is hit the process group is killed and the response carries a truncation note — an unbounded writer can neither exhaust memory nor stall the timeout. Timeout keeps the `exit_code=124` contract.
- **P2: crash-orphan process-group cleanup** in `os_sandbox`: groups that outlive their command (background children) are tracked and killed by `close()` and by an atexit handler (processes die before the scratch tree is removed). Hard interpreter death (SIGKILL) is the documented residual gap on seatbelt/landlock — the bwrap tier carries kernel-level `--die-with-parent`.
- **`sandbox_posture`** on `AgentBuilder`: `full` | `subprocess_only` | `None`, derived after tool placement resolution — any tool placed `host`/`shuttle` (including the default-placed search tool group) forces `subprocess_only`; the build log lists the host-process tools.

### Fixed

- **P0: config-driven sandbox construction dropped `socket_path`** — `SandboxBackendFactory`'s arcbox branch now forwards `ArcBoxBackendConfig.socket_path` to `ArcBoxBackend.from_config` (previously the config path could never produce a working ArcBox backend even with a daemon socket configured).
- **P0: silent host-execution fallback removed** — `AgentBuilder` no longer catches `ArcBoxError` during sandbox construction and continues with the host backend; a configured sandbox either engages or aborts the build with the original error.
- **P1: macOS/Linux read-isolation parity** — the Seatbelt profile no longer grants broad `(allow file-read*)`: reads are confined to the bwrap-parity tree set (`/usr`, `/bin`, `/sbin`, `/System`, `/Library`, `/opt`, `/private/etc`, `/private/var/select` + workspace/scratch + entropy devices). Other users' data (`/Users`), `/private/var/db`, `/Applications`, and host `/private/tmp` are unreadable. The narrow profile keeps tools alive (git/sh/python verified) via three macOS-specific allowances: metadata on firmlink roots and workspace ancestors, root-dir readdir for `getcwd`, and the `/private/var/select` shell-selection tree. Paths are resolve()d before embedding — seatbelt matches firmlink-redirected paths in their resolved form.
- **bwrap `--new-session` removed** — `start_new_session=True` on the Popen already detaches the tree from the host terminal, and the inner `setsid` moved sandboxed children out of the tracked process group, so `close()`/timeout `killpg` could not reach background children after the outer command exited (caught by the new close-kill integration test on a root-in-container host).

### Changed

- **`sandbox.enabled=false` + relaxed hard-deny severities requires acknowledgment**: when the sandbox is disabled while `security.hard_deny_severities` excludes `"critical"`, agent build now requires `sandbox.acknowledge_no_isolation=true` (combining no isolation with relaxed hard denies must be deliberate; default severities `{"critical"}` are unaffected).

## [2.0.9] - 2026-11-15

### Fixed

- **postgres builtin MCP config was unlaunchable**: `@modelcontextprotocol/server-postgres` requires the DSN as a positional argument (it does not read `POSTGRES_CONNECTION_STRING`), so the builtin always exited with "Please provide a database URL". The catalog entry now passes `${POSTGRES_CONNECTION_STRING}` as an argument, and the internal MCP client expands `${VAR}` references in stdio `args` (as it already did for `env` values).

### Added

- **Builtin MCP server integration tests** (`tests/integration/test_mcp_builtin_servers_e2e.py`, `--run-integration`): real end-to-end connection tests for the playwright, chrome-devtools, and postgres catalog configs — config → stdio spawn → initialize → capability fetch → clean shutdown, plus `mcp_builtins` config resolution and a websocket fail-fast check.
- **browser-use 1.x end-to-end apps** (`examples/browser_use_e2e/`): a deterministic local test site plus a 14-scenario harness covering browser lifecycle, agent runs, structured output, custom tools, sensitive-data redaction, domain restrictions, follow-up runs, max-steps cutoff, context compaction, downloads, and profile persistence; cloud/cdp/web-search scenarios skip without keys. Integration gate in `tests/integration/test_browser_use_e2e.py`.

### Changed

- **browser-use upgraded to 1.x**: the `browser_use` subagent now runs on browser-use 1.x (Pydantic-AI engine). `Browser("chromium", ...)` replaces the removed `args`/0.x `BrowserSession` lifecycle (`agent.run(max_steps=...)` now manages start/stop itself), run errors surface through the result status, and the per-step `soothe.subagent.browser_use.step.completed` wire event was removed with the 0.x step loop (started/completed events remain). The 0.x-only `disable_extensions`, `browser_start_timeout`, and `extensions_dir` config knobs were dropped, along with the `action_format` module (1.x agents write Python, not step actions).
- **MCP stack on mcp 2.x**: replaced the `langchain-mcp-adapters` dependency (pinned to `mcp<2.0.0`, incompatible with browser-use 1.x which requires `mcp==2.3.0`) with an internal `soothe_nano.mcp.mcp_client` — a `MultiServerMCPClient` over the raw mcp 2.x SDK exposing the same `session()`/`get_tools()`/`get_resources()` surface, LangChain `StructuredTool` conversion (fresh session per call, as before), and paginated tool listing. Fixes prompt/resource listing against mcp 2.x result models and decodes `TextResourceContents`/`BlobResourceContents` natively. The `websocket` MCP transport now fails fast at connect time (removed in mcp 2.x).
- **Dependency pins for clean pip installs**: `browser-use>=1.0.0,<2.0.0` plus an explicit `langchain-google-genai>=4.2.7,<4.5.0` cap (4.5+ needs `google-genai>=3.2` while browser-use 1.x pins `google-genai==2.34.0`), and `mcp>=2.3.0,<3.0.0` with `httpx2`. Plain `pip install soothe-nano` now resolves without the google-genai conflict error.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.8...v2.0.9

## [2.0.8] - 2026-11-07

### Fixed

- **Workspace-scoped rm relaxation**: the `rm_root` / `rm_rf` / `rm_r` rules now downgrade to `rm_workspace_scoped` (medium, risk_hint allowed with audit) when every `rm` target resolves inside the configured workspace boundary. This covers the common case of a workspace nested under a system-adjacent path (e.g. `/var/workspace/project`) where `rm -rf /var/...` would otherwise trip `rm_root` (critical, hard-deny) even though the target is safely inside the workspace. Bare root (`rm -rf /`) and genuine system directories (`/etc`, `/usr`, …) never resolve inside a workspace, so they stay critical and hard-deny as before. `sudo_rm_rf` is excluded from relaxation — privilege escalation is never auto-relaxed.
- **Pattern ordering**: `sudo_rm_rf` (critical) now precedes the generic `rm_rf` / `rm_r` patterns so `sudo rm -rf /tmp/x` is classified as the more specific critical rule instead of falling through to `rm_rf` (high).
- **rm_root pattern refinement**: the old installed pattern `rm\s+-rf\s+/` matched any absolute path (including `/tmp/x`) as critical. The new pattern only matches bare root (`/`) or enumerated system directories (`/etc`, `/usr`, `/var`, …). Non-system absolute paths like `/tmp/x` correctly fall through to `rm_rf` (high). Added `["']` to the delimiter set so `bash -c "rm -rf /"` still trips `rm_root`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.7...v2.0.8

## [2.0.7] - 2026-11-06

### Fixed

- **Hunyuan hy3/hy4 thinking tokens**: the thinking filter now strips inline `<think:ID>...</think:ID>` (and `<thinking:ID>` / `<reasoning:ID>`, attribute-bearing tags, case-insensitively) used by the Hunyuan hy4/hy3 models. Previously only bare `<think>` / `<thinking>` / `<reasoning>` tags were recognized, so hy4's suffixed reasoning blocks leaked into visible agent/UI output. Both the stateless `strip_thinking` and the streaming `ThinkingStreamFilter` (including partial-tag buffering across chunk boundaries) handle the suffixed open/close tags, with captured reasoning still forwarded to the TUI reasoning branch.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.6...v2.0.7

## [2.0.6] - 2026-10-30

### Added

- `tool_call_update_event` gained an opt-in `partial` flag: when `True` the `soothe.stream.tool_call.update` payload carries `"partial": true` marking args recovered from an in-flight (unterminated) tool-args JSON stream. Consumers may render them as live hints but must not treat the kwargs as the final invocation until a non-partial update or the tool result arrives. The key is only present when `True`, so complete-arg events remain byte-identical to the historical wire (golden fixtures unchanged).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.5...v2.0.6

## [2.0.5] - 2026-10-30

### Changed

- `SecurityConfig.hard_deny_severities: []` now disables hard denies entirely — an explicitly empty set is honored as "no severity hard-denies" (sandbox posture) instead of silently falling back to the `{"critical"}` default, while a config that carries no value at all still keeps the default. Every rule hit, critical included (`command.dangerous.rm_root`, `sudo_rm_rf`, device writes, daemon self-protection, `filesystem.sensitive_system_path` / `workspace_boundary` on write, operator `denied_paths`), degrades to an audited `risk_hint`: enforcement points allow-with-audit and judgment-capable hosts can still reject. Intended for sandboxed backends where an outer boundary already contains the blast radius.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.4...v2.0.5

## [2.0.4] - 2026-10-30

### Added

- RFC-LOOP-030 severity tiering for operation security: every rule (banned command patterns, dangerous path components, sensitive system paths, workspace boundary) carries a severity (`critical` / `high` / `medium`), `OperationSecurityDecision` exposes `severity`, and a new `risk_hint` verdict surfaces sub-critical matches with `rule_id` + severity. `SecurityConfig.hard_deny_severities` (default `{"critical"}`, uniform for all downstream consumers) controls which severities still hard-deny; consumers without a judgment layer treat `risk_hint` as allow-with-audit (the guard logs a warning when it mints one). Filesystem severities are operation-kind aware: sensitive system paths and the workspace boundary are `critical` on write and `high`/`medium` hints on read; dangerous path components are `high` on write, `medium` on read. Operator-configured matches (`denied_paths`, `denied_file_types`, allowed-pattern miss) stay absolute.

### Changed

- **Security posture (behavior change)**: only `critical` rules hard-deny by default. The soothe host's built-in tool-approval deny rules migrated into the registry as `command.restricted.*` entries at `high` (su, doas, recursive chmod/chown/chgrp, fdisk, diskutil, shutdown/reboot/halt, apt/apt-get/brew, npm -g), so those commands now surface as risk hints instead of hard denials. Restore the pre-tiering behavior with `hard_deny_severities: ["critical", "high", "medium"]`. Also fixed rule ordering: device-write `dd … of=/dev/…` is now matched by `command.dangerous.dd_block_device_write` (critical) instead of the generic read-side `dd` rule.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.3...v2.0.4

## [2.0.3] - 2026-10-24

### Fixed

- Operation guard: bare relative tool paths (e.g. `write_file("working/notes.md")`) are now anchored to the workspace root before the boundary comparison, matching the file-tool backends. Previously they were resolved against the process CWD and reported as "outside workspace", which denied every relative-path file write in deployments whose workspace root is not the CWD (e.g. flowjet server sessions). Traversal inside an anchored path (`working/../../etc/x`) is still resolved and rejected by the boundary check.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.2...v2.0.3

## [2.0.2] - 2026-10-24

### Added

- `agent.rules` config key (list of strings): deployment-level host rules rendered as a cache-stable `<HOST_RULES>` block (one bullet per entry) on every system-prompt tier — both `SootheConfig.resolve_system_prompt()` and the runtime `SystemPromptMiddleware` path. None/empty (default) adds nothing; prompts stay byte-identical when unset.

### Changed

- Default assistant identity no longer carries a personal creator byline: identity answers now name only `{assistant_name}` (vendor denylist kept).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.1...v2.0.2

## [2.0.1] - 2026-10-19

### Changed
- CI / Docker Guest Images workflow: publishes the ArcBox guest image to the lacogito Aliyun Container Registry (`registry.cn-hangzhou.aliyuncs.com/lacogito/soothe-nano-vm-prod`) on GitHub release only, tagged with a standalone image version (starting at `1.0`) and `latest`. No manual dispatch builds; the GHCR destination is removed.

### Removed
- Deleted the E2E guest template (`docker/templates/e2e/`). The E2E suite (`tests/integration/test_arcbox_e2e.py`) now defaults to the production guest template `soothe-nano-prod` (`docker/templates/prod/Dockerfile`) via `ARCBOX_E2E_TEMPLATE`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.0...v2.0.1

## [2.0.0] - 2026-10-18

Stable release of the 2.0.0 line, graduating [2.0.0-alpha.1] and [2.0.0-alpha.2]. No code changes since 2.0.0-alpha.2 — see those entries for the full ArcBox sandbox backend, tool/wire reorganization, and middleware hardening details.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.4.2...v2.0.0

## [2.0.0-alpha.2] - 2026-10-18

### Added
- `SandboxConfig.max_sandboxes` field: live-sandbox (microVM) cap for the host-side sandbox pool. `0` means unlimited (no LRU eviction); a positive int pins the cap; `None` defers sizing to the runtime layer. Default `8`. Informational for nano's own agent build (placement policy doesn't spawn sandboxes); the host runtime reads it as the single source of truth for the cap, allowing operator overrides without a separate config section.

### Fixed
- Docker prod template: removed the non-root `USER` directive and `useradd`/`chown` logic — ArcBox runtime starts the guest as root regardless, so the directive had no effect. Also dropped the `# syntax=docker/dockerfile:1` directive from both templates (unreachable in network-restricted envs; the built-in frontend is sufficient).
- CI / docker-base workflows: updated runner configuration.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v2.0.0-alpha.1...v2.0.0-alpha.2

## [2.0.0-alpha.1] - 2026-10-18

### Added
- **ArcBox sandbox backend**: `ArcBoxBackend` runs shell commands and workspace file operations inside an ArcBox Linux microVM while the agent loop and model credentials stay on the host. Injected via `create_nano_agent(..., backend=ArcBoxBackend(sandbox_id=...))`; the caller owns the sandbox lifecycle. Design and usage: `docs/arcbox-backend.md`.
  - `arcbox>=0.1.0` is now a core dependency (lazily imported; a fake client can be injected for daemon-free tests).
  - Shell tools keep their names and schemas but execute through an injected `CommandExecutor`; host mode is unchanged.
  - Every tool gets a build-time placement under a sandbox backend (`protocol` / `guest` / `shuttle` / `host` / `deny`), reported via `builder.placement_report`; undeclared custom / MCP / plugin tools are rejected by default (`sandbox.on_deny`).
  - Framework state (`/memories`, `/.soothe`, `/large_tool_results`, `/conversation_history`) is routed to the host via `CompositeBackend`, so it survives VM teardown.
  - Guest background jobs use `setsid` + process-group kill; a bridge deadline never claims the guest command was killed — only the SDK's server-side timeout maps to `exit_code=124`.
  - Live E2E suite `tests/integration/test_arcbox_e2e.py` (15 tests; opt-in via `--run-integration`, requires a local daemon, skips cleanly without one).

### Removed
- Retired the `file_ops` toolkit group: the middleware filesystem surface is now the single source of file tools in every mode. `tools.file_ops.enabled=False` gates the surgical family (`file_info` / `edit_lines` / `insert_lines` / `delete_lines` / `apply_diff`) on the middleware allowlist (`delete` stays — base mutating surface); `toolkits/file_ops.py` is deleted. See `docs/arcbox-backend.md` §9.
- Deleted the `academic_research` subagent entirely (module tree, resolver factory registration, builtin plugin discovery entry, default config entry, tool metadata, and its tests) — no compat shim; use `deep_research` for all web/academic research.
- Deleted dead modules with zero consumers: `core.types` (unused `VerbosityLevel` export) and `agent.factory` (`soothe_nano.create_nano_agent` now imports from `agent.builder` directly; public name unchanged).
- Inlined single-consumer helper modules: `utils.thread_id` into `backends.durability.base`, and `utils.url_validation.validate_url` into `toolkits._internal.wizsearch`.
- Deleted the `data` and `image` toolkits (host-path-bound file-inspection tools duplicating `read_file` + `run_python`), including their config groups, plugin registrations, registry entries, and prompt guide listings.
- Resolver dead code: unused `_resolve_postgres_checkpointer`/`_mask_dsn` (superseded by the shared checkpointer pool), `clear_tool_cache`/`get_cache_stats` (no callers in any repo), the fake parallel subagent branch, the never-supplied `LazySubagentRunnable(materialize=...)` parameter, and the unused dict-like methods on `SUBAGENT_FACTORIES` (`__getitem__`/`keys`/`items`/`__len__`).
- Removed dead prompt-module exports (zero consumers, verified by import-graph sweep): `build_shared_environment_workspace_prefix` and `RFC104_CONTEXT_XML_VERSION` (`context_xml.py`), the `load_workspace_project_instructions` alias (`project_instructions.py`), and the `soothe_nano.config` re-exports of the underscore prompt template globals.

### Changed
- The planner subagent now works in sandbox mode: its read-only recon tools bind to the composite backend with the guest workspace root (it was previously disabled there). Host mode is unchanged.
- Removed the `soothe_nano.resolve` package: the full host-resolution API (protocols, durability/checkpointer, tools, subagents, lazy compilation) now lives in `soothe_nano.utils.resolver` (single module, was 6 files; it also exports `resolve_checkpointer` / `resolve_durability` so hosts bind their own pools via public imports). The shared checkpointer pool moved to `soothe_nano.persistence.shared_checkpointer_pool`. Hard moves, no shims.
- Folded the research helper modules into the `deep_research` package: `_research_json_util` → `json_util`, `_research_timeouts` → `timeouts`, `_research_topic_util` → `topic_util`, `research_wire` → `wire`; their tests moved to `tests/unit/subagents/deep_research/`. Hard moves, no shims.
- Consolidated `soothe_nano.middleware` tool-* modules (9 → 5 files), zero behavior change; import `ToolCallArgsMiddleware` / `ToolResultStorageMiddleware` / `ToolResultEvictionMiddleware` from their new modules.
- Renamed the `execution` tool group to `shell` (module, plugin, config key `tools.shell`, `ToolMeta.category`); tool names are unchanged.
- Renamed `soothe_nano.ux` to `soothe_nano.wire` — it holds wire-format contracts, not UX logic. Hard rename, no compat shim.
- Moved `soothe_nano.intention.models` to `soothe_nano.protocols.routing`, and the four duck-typed config protocols (`WebSocketConfigProtocol` / `DaemonTransportConfigProtocol` / `DaemonConfigProtocol` / `CliConfigProtocol`) from `soothe_nano.paths` to `soothe_nano.protocols.daemon_config` (re-exported from `soothe_nano.protocols`). Hard moves, no shims; `soothe_nano.paths` now holds only path constants and resolvers.
- `soothe_nano.workspace` module-level functions are now class-based APIs (hard move, no shims): `WorkspaceResolver` (`workspace_policy.py`), `WorkspaceRuntime` (`workspace_runtime.py`), `WorkspacePaths` (`workspace_paths.py`), `WorkspaceBackendRegistry` (`workspace_filesystem.py`). `workspace_api.py` is now the types facade (`ResolvedWorkspace` / `WorkspacePrecedence`); the `get_virtual_*` / `*_workspace_context` / `resolve_workspace_for_*` function families are gone.
- `soothe_nano.skills` module-level functions are now class-based APIs (hard move, no shims): `SkillRoots` (`builtins.py`), `SkillCatalog` + `SlashSkillLine` (`catalog.py`), `WorkspaceSkillMirror` (`workspace_sync.py`), `SkillSearcher` (`search.py`), `ProgressiveSkillRegistry` (`resolve_core_names` / `is_core`), `CorpusMatcher` (`corpus_match.py`), `SkillListingBudget` (`budget.py`). The langchain tool factories in `discovery_tools.py` stay module-level.
- `soothe_nano.prompts` functional modules are now class-based APIs (hard move, no shims): `ContextXml`, `PromptIdentity` (identity fragment read lazily so host persona patches apply), `ProjectInstructions`, `SystemTemplates` (template constants are now class attributes). `soothe_nano.prompts` is a class facade; `soothe_nano.config` no longer re-exports the old prompt constants.
- `soothe_nano.persistence` functional modules are now class-based APIs (hard move, no shims): `PostgresPoolLifecycle`, `PostgresProvisioning` (private hook is now `PostgresProvisioning._initialize_schemas` — patch targets follow), `ConnectionRetry` (`retry_utils.py`), `DatabaseInit` (`db_init/runner.py`). `MigrationScript` / `DatabaseSchemaResult` / `DbKey` stay module-level types.

### Fixed
- System-prompt guides now reference real bound tool names: `wizsearch_search`/`wizsearch_crawl` instead of the legacy `search_web`/`crawl_web` aliases (which the model was steered to but never bound); the data guide points tabular/document work at `read_file` + `run_python` + `file_info`. Tool-trigger registry keys renamed to match.
- Coalescing middlewares no longer impose a fixed 50 ms latency floor on lone calls: `ReadCoalescingMiddleware`, `ToolOptimizationMiddleware` (grep/glob batch window), and `EditCoalescingMiddleware` fast-flush after one event-loop tick when no sibling call has joined the window; batched calls still wait the full detection window. `read_coalescing`/`tool_optimization` futures now use `asyncio.get_running_loop()` instead of the deprecated `get_event_loop()`.
- `RoleRoutingMiddleware` no longer rescans the full message history for its debug log on every hop (the hop index is only computed when debug logging is enabled).
- Eviction dead branch removed in `ToolResultEvictionMiddleware` (`NON_EVICTABLE_TOOLS` re-check is subsumed by the `EVICTABLE_TOOLS` membership test) and the never-called `_time_since_last_assistant` placeholder deleted.
- Coalescing middlewares (`ReadCoalescingMiddleware` / `ToolOptimizationMiddleware` / `EditCoalescingMiddleware`) key their pending queues, staging buffers, and detection windows by request scope (`thread_id:checkpoint_ns`, shared helper `middleware._scope.request_scope_id`) — concurrent graph threads on one compiled graph no longer co-mingle reads/searches/edits or head-of-line block each other. `WorkspaceContextMiddleware` stores its reset token in a task-local `ContextVar` instead of instance state, so interleaved turns no longer clobber each other's workspace context.
- `SystemPromptMiddleware` per-hop dedup: recent tool calls extracted once (was 3×) and trigger sections derived once for the memory/protocol/tool-context blocks; the workspace resolution chain is skipped when `modify_request` already resolved the workspace into state. `ToolResultEvictionMiddleware` measures token estimates and collects evictable candidates in a single pass (was two full scans); `ToolResultStorageMiddleware` persists oversized outputs via `asyncio.to_thread` (`amaybe_persist_tool_result`) so large writes never block the event loop.
- Batched edit dispatch is no longer an unprotected fast path: `EditCoalescingConfig.batch_dispatch_timeout_seconds` (default 60s, matching the tool-timeout middleware default) caps each file's batched write — lone pass-through edits are excluded (their handler chain already runs through the inner tool-timeout middleware with per-tool overrides). Any timed-out or failed batch resolves every pending future with an error ToolMessage instead of hanging the caller, and one file's dispatch failure no longer hangs the remaining files in the same window. `SoothePolicyMiddleware` memoizes workspace `Path.resolve()` per raw configurable string (bounded at 128 entries).
- Shared detection-window infrastructure: `middleware._window` (`ScopeWindowBank` + `resolve_pending_results`) is now the single implementation of the enqueue/fast-flush/take cycle and the singleton-vs-gather execution + future resolution used by `ReadCoalescingMiddleware` and `ToolOptimizationMiddleware` (edit coalescing keeps its staging-aware flow). `ProgressiveListingMiddleware` reuses the stack-builder's `SkillIndex`/`ProgressiveSkillRegistry` (skills scanned once per staleness window, not once per middleware) and builds its config-derived tool-listing registry once instead of per hop.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.4.2...v2.0.0-alpha.1

## [1.4.2] - 2026-10-13

### Removed
- Dead code cleanup (verified by an AST import-graph sweep): `soothe_nano.utils.llm` back-compat shim, unreferenced DashScope embedding modules, MemU per-category config modules, `filesystem.langchain_adapter` / `filesystem.factory` (superseded by the soothe-deepagents backend layer), and various unused helpers.
- Dropped the `aiohttp`, `firecrawl-anydoc`, `dashscope`, and `httpx` runtime dependencies (unused).

### Changed
- `make examples` now also runs `example-06` (computer-use subagent) and `example-07` (computer-use WeChat Favorites harvest).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.4.1...v1.4.2

## [1.4.1] - 2026-10-13

### Fixed
- `soothe_nano.ux.stream_tool_wire` lazily imported `soothe_nano.ux.task_namespace`, which was not shipped — `ux/task_namespace.py` now ships in this package.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.4.0...v1.4.1

## [1.4.0] - 2026-10-13

### Added
- Absorb the shared-contract layer formerly shipped as the separate `soothe-sdk` package: the plugin decorator API (`soothe_nano.plugin`), event contracts (`soothe_nano.core`), protocols, paths, tool metadata (`soothe_nano.tools`), Langfuse helpers (`soothe_nano.observability.langfuse`), intent routing (`soothe_nano.intention`), wire constants (`soothe_nano.ux.stream_tool_wire`), and core utils.

### Changed
- Drop the `soothe-sdk` dependency — soothe-nano is now self-contained (only first-party runtime dep: `soothe-deepagents`).
- **Plugin authors**: migrate `soothe_sdk.*` imports to their `soothe_nano.*` equivalents; `soothe-sdk` is deprecated as a separate package.
- Host consumers (soothe / soothe-daemon): plan the migration to `soothe_nano.core.events` / `soothe_nano.core.registry` in the same deploy window.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.3.3...v1.4.0

## [1.3.3] - 2026-10-12

### Fixed
- `SootheConfig.secret_resolver` was missing, leaving the MCP registry empty and the agent with zero tools; the property now returns the shared `_resolve_env` helper.
- `fetch_tools_and_descriptors` is now async and awaits `client.get_tools(...)` (`langchain-mcp-adapters` 0.3.x); previously the coroutine was never awaited and zero tools loaded.

### Changed
- Widened `langchain-mcp-adapters` pin from `<0.3.1` to `<0.4.0` (0.3.0 caused the async `get_tools` regression above) and bumped the langchain ecosystem to latest stable: `langchain` 1.4.4, `langchain-core` 1.6.9, `langchain-openai` 1.7.0, `langchain-community` 0.4.2, `langgraph` 1.2.14, `mcp` 1.30.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.3.2...v1.3.3

## [1.3.2] - 2026-10-11

### Fixed
- Fix `run_python` REPL corrupting `sys.stderr` when user code redirects it (e.g. to capture pytest output) and the tool times out: the in-process REPL now saves/restores both `sys.stdout` and `sys.stderr` in its `finally` block, preventing a closed-file `ValueError` from cascading into step failures via `SkillActivationMiddleware` logging.
- Make `SkillIndex._parse_skill_dir` resilient to exceptions from `parse_skill_metadata` (including logging-infrastructure failures): malformed skills now produce a debug log and are skipped instead of crashing the calling step.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.3.1...v1.3.2

## [1.3.1] - 2026-09-23

### Added
- Add `PersistentRetryRunner` middleware wrapper that retries 429/529/transient-connection errors with exponential backoff (capped at 5 min/attempt, 6 hr total), yielding heartbeat events during backoff sleeps so the daemon sees periodic activity.
- Add `QuerySource` enum and query-source discrimination: background sources (compact, summary) bail immediately on 529 capacity errors instead of amplifying gateway load.
- Add model fallback on repeated capacity errors: after a configurable threshold of consecutive 529/overloaded errors, switch to a fallback model resolved via `fallback_model_role` (router role like `"fast"`) or `fallback_model` (raw spec string).
- Add stale-connection recovery: detect `ECONNRESET`/`EPIPE`/`ConnectionResetError`/`BrokenPipeError`, disable HTTP keep-alive, and retry with a fresh connection.
- Add `ModelFallbackEvent` and `LLMPersistentRetryEvent` protocol events emitted via `stream_writer` during persistent retry cycles.

### Changed
- Lower classifier `min_confidence` default from 0.75 to 0.6 to reduce false escalations on ambiguous tool-approval verdicts.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.3.0...v1.3.1

## [1.3.0] - 2026-09-21

### Changed
- Flatten `embedding_profile` from a list to a single `EmbeddingProfile` scalar on `SootheConfig`: YAML configs that passed a one-element list must now pass the profile object directly. The `_apply_embedding_profile` validator reads the scalar instead of indexing `[0]`.
- Remove `ClassifierConfig.shadow` field and its docstring entry — verdicts always apply now; calibration-only recording is gone.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.31...v1.3.0

## [1.2.31] - 2026-09-21

### Changed
- Merge classifier backends into `providers`: a backend is any entry with `provider_type: typesafe`. The standalone `classifier_providers` list is removed, so `classifier.provider` now names a `providers` entry.
- Set classifier defaults to `min_confidence: 0.75` and a 5-second provider timeout.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.30...v1.2.31

## [1.2.30] - 2026-09-21

### Added
- Add `classifier` config block (`enabled`, `provider`, `min_confidence`, `min_margin`, `suppress_min_confidence`, `strict`) plus a `classifier_providers` list, so a swappable calibrated-probability backend is configured once for nano and hosts.
- Add `classifier.suppress_min_confidence` (default 0.9): suppression verdicts need higher confidence than the fail-safe direction.
- Add `SootheConfig.classifier_provider_kwargs()` resolving the configured provider into transport kwargs.

### Fixed
- Gate classifier verdicts on `Choice` answers (binary `Noul` answers carry no confidence).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.29...v1.2.30

## [1.2.29] - 2026-09-19

### Added
- **Tool call efficiency suite.** Parallel-call batching instruction in the system prompt; cross-step tool-result eviction (`ToolResultEvictionMiddleware`); multi-file read coalescing and search consolidation in `ToolOptimizationMiddleware`; large tool outputs (>10K chars) persisted to disk with a compact reference (`ToolResultStorageMiddleware`).

### Changed
- **Core tool set reduced 26 → 20** (`file_info`, `apply_diff`, `delete`, `tail_background_log`, `kill_process`, `current_datetime` moved to deferred loading).
- Updated the tool orchestration prompt guide with batching and large-result re-fetch guidance.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.28...v1.2.29

## [1.2.28] - 2026-09-15

### Fixed
- **Thinking-only streams now trigger failover in `MultiModelChatModel`.** When thinking tokens are stripped and nothing remains, the empty stream fails over like any other failure (sync and async paths) and counts toward the circuit breaker.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.27...v1.2.28

### Added
- `DEFAULT_IDENTICAL_TOOL_CALL_THRESHOLD=3` exposed so hosts can import the Act-stream circuit-breaker threshold (stops degenerate same-tool repeat loops).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.26...v1.2.27

## [1.2.26] - 2026-09-12

### Fixed
- **`git rm` no longer blocked as a destructive `rm`** (negative lookbehind for `git `); standalone `rm -rf` variants remain blocked.
- **Tool security gate honors loop-scoped human approvals** — a command approved via the `tool_approval` pipeline is no longer re-denied by `run_command`'s own security gate.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.25...v1.2.26

## [1.2.25] - 2026-09-08

### Fixed
- **Empty 200-OK responses now trigger failover in `MultiModelChatModel`** (no text, no tool calls) across all four generation paths, and count toward the circuit breaker.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.24...v1.2.25

## [1.2.24] - 2026-09-07

### Added
- `dangerous_command_rule_id` in `security_api` and `rule_family()` in `operation_guard` — approving one rule now suppresses re-interrupt for the whole rule family (e.g. `rm` variants, `dd` writes).

### Changed
- Inter-endpoint failover cooldown in `MultiModelChatModel` (`failover_cooldown_s`, default 3) to pace failover attempts.
- Raised LLM rate-limit defaults: `rpm_limit` 60→120, `concurrent_limit` 2→4, `global_concurrent_limit` 4→10.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.23...v1.2.24

## [1.2.23] - 2026-09-03

### Fixed
- **Per-model circuit breaker in `MultiModelChatModel`.** After N consecutive failures (default 5) a model's circuit opens for 60s; falls back to the full pool if all are open; success resets.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.22...v1.2.23

## [1.2.22] - 2026-09-01

### Changed
- **Simplified docstrings in `tool_error_guard`.** Trimmed verbose module, class, and function docstrings to one-line summaries per the AGENTS.md docstring standard. Removed redundant inline comments. No behavior change.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.21...v1.2.22

## [1.2.21] - 2026-09-01

### Fixed
- **E402 lint failure in `__init__.py`.** The `bootstrap_dotenv()` call before module imports triggered E402 on all subsequent imports, failing CI. Added `__init__.py` to ruff `per-file-ignores` for E402 and removed redundant inline `# noqa: E402` comments.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.20...v1.2.21

## [1.2.20] - 2026-09-01

### Fixed
- **`.env` loaded at import time.** `bootstrap_dotenv()` runs in `__init__.py` before YAML config parsing resolves `${VAR}` placeholders, fixing auth failures in multi-model configs when env keys weren't exported in the shell.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.19...v1.2.20

## [1.2.19] - 2026-09-01

### Fixed
- Silenced litellm's bare-print debug noise via `litellm.suppress_debug_info = True` before any LangChain import; `LiteLLM` added to the suppressed third-party loggers.
- Resolved E402 lint violations in `provider.py` with intentional-ordering `# noqa` annotations.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.18...v1.2.19

## [1.2.18] - 2026-09-01

### Fixed
- `_model_cache_lock` is now an `RLock` — re-entrant acquisition within `LLMFactory` methods, fixing a deadlock under concurrent model creation.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.17...v1.2.18

## [1.2.17] - 2026-09-01

### Added
- **Bypass permissions mode (`interaction_mode="bypass"`)** — per-session mode that skips all security enforcement layers (policy middleware, dangerous paths/commands, approval prompts). Not a config default.

### Changed
- Multi-model router profiles with per-call failover.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.16...v1.2.17

## [1.2.16] - 2026-08-30

### Fixed
- **`kill_process` now coerces string PIDs** via a Pydantic `args_schema`, instead of raising `TypeError` on JSON-string PIDs and aborting the whole step.
- **New `ToolErrorGuardMiddleware` isolates single-tool failures** — exceptions become error `ToolMessage`s so the agent self-recovers instead of the whole step dying.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.15...v1.2.16

## [1.2.15] - 2026-08-29

### Fixed
- `_state_retrieval_config` now strips `__pregel_scratchpad` alongside the other parent checkpoint coordinates, fixing `KeyError: 'checkpoint_ns'` on resume.

## [1.2.14] - 2026-08-28

### Added
- **`ainvoke_structured_traced` now accepts a `methods` parameter** to override the default structured-output method order (function_calling → None → json_schema → json_mode). Forwarded to `invoke_structured_chat`; when `None`, the default order is used.
- **`decompose_task` timeout default (180s)** added to `ToolTimeoutConfig` defaults, giving the internal grounding-critic LLM call enough time for schema-repair retries.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.13...v1.2.14

## [1.2.13] - 2026-08-27

### Fixed
- `WorkspaceToolOperationSecurity` now blocks dangerous paths (`.git/`, `.bashrc`, …) even without a `SecurityConfig`.
- Expanded banned command patterns: bare `rm -rf` / `rm -r` / `sudo` / `chmod 777`, `shred`, `git push --force`.
- `PathValidator` now flags UNC paths and more dangerous components (project, shell, and git config files).

### Changed
- `build_operation_security_request` is now a standalone exported function in `soothe_nano.security.security_api`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.12...v1.2.13

## [1.2.12] - 2026-08-26

### Fixed
- **`lc_to_litellm_messages` drops `tool_calls` with a missing/empty `function.name`.** A corrupt historical tool call previously caused a non-retriable 400 `invalid_request_error` from providers, failing the whole LLM call; malformed entries are now dropped.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.11...v1.2.12

## [1.2.10] - 2026-08-24

### Changed
- **`general_purpose_subagent` is now a mode enum**: `Literal["off", "full", "readonly", "per_step"]` (default `"full"`) replaces the two booleans. `per_step` (new) registers a full variant for agent-mode steps plus a read-only variant for plan/ask steps; the deprecated `general_purpose_subagent_readonly` field is removed.

### Fixed
- Per-step GP variant wiring: the read-only variant is appended to the graph subagents so a host middleware can route plan/ask `task` calls to it without advertising it to the model.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.9...v1.2.10

## [1.2.9] - 2026-08-24

### Added
- **General-purpose readonly subagent**: new `general_purpose_subagent_readonly` flag restricting the GP subagent to read-only filesystem tools with write-deny permissions. Requires `soothe-deepagents>=0.8.6`.

## [1.2.8] - 2026-08-21

### Added
- **New `plan` interaction mode** — read-only like `ask`, but tuned for producing implementation plans. `InteractionMode` is now `Literal["agent", "ask", "plan"]`; `AgentBuilder` applies plan tool allowlists, permissions, an empty subagent allowlist, and a plan system-prompt suffix.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.7...v1.2.8

## [1.2.7] - 2026-08-21

### Fixed
- **`_StructuredOutputRunnable` tolerates a leaked `CallbackManager` in `config['callbacks']`** (not iterable), which previously routed every query through the intake fail-safe.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.6...v1.2.7

## [1.2.6] - 2026-08-21

### Added
- **New builtin skills: drawio, office, pdf, anydoc.** Renamed `builtin_skills/` → `builtin/`; the new skills ship authoring references, OOXML validators, and supporting scripts.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.5...v1.2.6

## [1.2.5] - 2026-08-20

### Fixed
- **Structured-output calls now emit Langfuse generations.** The runnable bypassed LangChain callbacks; it now uses public `invoke`/`ainvoke` with `config=` so token usage is recorded via callbacks.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.4...v1.2.5

## [1.2.4] - 2026-08-20

### Added
- **Unified Langfuse-traced LLM invocation helpers** (`soothe_nano.llm.traced`).
  Adds `ainvoke_traced`, `ainvoke_structured_traced`, and
  `build_traced_invoke_config` as the single entry point for direct LLM
  `ainvoke` calls. Every call gets Langfuse callbacks (when observability is
  enabled), is wrapped in `await_with_llm_call_policy` for rate-limit/timeout/
  retry, and structured-output calls are traced the same way as plain
  `ainvoke`. The helpers are safe to call without a config (unit tests,
  headless runs) — the call still works, just without tracing.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.3...v1.2.4

## [1.2.3] - 2026-08-17

### Fixed
- **`lc_to_litellm_messages` now accepts plain dict messages**, normalizing role aliases and content; fixes `AttributeError` on the structured-output draft path.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.2...v1.2.3

## [1.2.2] - 2026-08-16

### Fixed
- **`_StructuredOutputRunnable` no longer leaks the LangChain `config` into litellm kwargs** (previously failed JSON serialization → `StructuredOutputError` → degraded intake classification); the config is popped before forwarding.
- **Token-usage callback now fires inline for structured-output calls**, so loop token accumulation keeps working for planner/intent calls.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.1...v1.2.2

## [1.2.1] - 2026-08-16

### Fixed
- Disable litellm's remote model-cost-map fetch (`LITELLM_LOCAL_MODEL_COST_MAP=True`) to avoid offline timeouts on import.
- Use `ConfigDict` instead of deprecated `class Config` in `ChatLitellmModel`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.2.0...v1.2.1

## [1.2.0] - 2026-08-16

### Changed
- **LLM utilities consolidated into a top-level `soothe_nano.llm` package** (`factory`, `registry`, `provider`, `base`, `message`, `tools`, `structured`, `thinking`, `observability`, `invoke_policy`, `response_text`, `schema_wire`, `types`); old `utils/llm` shims removed (thin re-exports kept during migration).
- Provider abstraction is first-class; structured output now drives `json_schema` method routing with validation-retry recovery from empty payloads.
- Subagents, middleware, and toolkits import from the new `soothe_nano.llm` package.

### Added
- `examples/llm/` with eight runnable examples plus a shared `_helpers` module and README.

### Fixed
- Test fixes aligning with the middleware's no-op contract and the validation-retry path.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.19...v1.2.0

## [1.1.19] - 2026-08-14

### Changed
- Removed the Muse-Glimmer-specific adapter — the model-agnostic implementation in `OpenAICompatModelWrapper` already covers every OpenAI-compatible provider.
- `bind_tools` re-wraps the bound model so thinking-token stripping and streaming auto-fallback apply on every tool-bound invocation.

### Fixed
- Lockfile markers for platform-conditional dependencies so `uv sync` resolves cleanly across platforms.

## [1.1.18] - 2026-08-13

### Changed
- **Protocol detection is now content-based, not name-based** — the adapter no-ops when the wire markers are absent, so new models sharing the protocol need no code change.
- **Streaming auto-fallback** for servers ignoring `stream: true` (e.g. vLLM-Metal).
- Provider-level `max_tokens` on `ModelProviderConfig`.
- `bind_tools` re-wraps the bound model so the adapter and auto-fallback apply on every tool-bound invocation.

### Removed
- Name-based `muse_glimmer` detection and flag — superseded by content detection.

## [1.1.17] - 2026-08-13

### Added
- Muse-Glimmer response adapter: strips the self-talk wire protocol, extracts the `to=user` reply, parses six XML tool-call dialects into structured `tool_calls`, and detects the repetition loop.
- Document parsing for Word, PowerPoint, OpenDocument, `.rtf`, `.epub` via `firecrawl-anydoc`; `ExtractTextTool` routes the new formats.

### Changed
- `LLMFactory` injects a default `max_tokens=2048` for Muse-Glimmer models; `OpenAICompatModelWrapper` gains `streaming`/`muse_glimmer` flags with buffered streaming turns; `_parse_document` routes anydoc extensions with PDF/DOCX/TXT fallback.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.16...v1.1.17

## [1.1.16] - 2026-08-13

### Changed
- `LLMFactory` reads a per-provider `streaming` flag (default `True`); the model cache key no longer hard-codes `streaming:`.

### Removed
- The `muse_glimmer` adapter and auto-detection — replaced by disabling streaming at the provider level for servers with broken streaming endpoints.

### Fixed
- `ModelProviderConfig.streaming` field (default `True`) lets a provider opt out of streaming.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.15...v1.1.16

## [1.1.15] - 2026-08-12

### Added
- Muse-Glimmer response adapter (`soothe_nano.utils.llm.muse_glimmer`): strips self-talk, extracts the `to=user` reply, parses XML tool calls into structured `tool_calls`, and buffers streaming turns into one transformed chunk. Wired via a `muse_glimmer` flag auto-triggered for `muse-glimmer` models.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.14...v1.1.15

## [1.1.14] - 2026-08-12

### Fixed
- `computer_use` vision loop: attach the latest screenshot as a multimodal block, auto-capture observations, treat observe-only runs as no-progress, and probe Retina coordinate scale.
- Missing `pyautogui` now raises a step-level error with install guidance instead of aborting the whole run.
- Stop emitting the noisy `soothe.internal.policy.checked` event per check; denials still emit `PolicyDeniedEvent`.

### Changed
- Default `computer_use` `max_steps` raised 10 → 99.
- Example `07` brings WeChat forward via Spotlight and relies on auto-detected coordinate scale.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.13...v1.1.14

## [1.1.13] - 2026-08-12

### Added
- `computer_use` subagent factory functions (`create_computer_use_tools`, `resolve_computer_use_backend`) for direct main-agent desktop-tool binding.
- Foreground session tracking for `run_command` so host cancel can reap the process group.
- Examples `06` (desktop GUI automation) and `07` (WeChat Favorites harvester).

### Changed
- Examples inject the repo `src/` onto `sys.path`; the system prompt advertises the `computer_use` subagent as reachable via `task`.

### Fixed
- Foreground `run_command` registers an in-flight session marker so cancellation drains the child process group.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.12...v1.1.13

## [1.1.12] - 2026-08-11

### Fixed
- `computer_use` subagent: missing import fix + ruff format.
- **Strip inline thinking tokens** (`<think>`, `<thinking>`, `<reasoning>`) from DeepSeek-R1-style output: stateless `strip_thinking` and stateful `ThinkingStreamFilter`, wired through `SootheConfig.hide_thinking_tokens`, the LLM wrapper chain, and `llm_response_text`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.11...v1.1.12

## [1.1.11] - 2026-08-10

### Fixed
- Fallback (no-index) skill scan and `resolve_skill_directory` now label
  `.agents/skills` as `"agents"` and `.soothe/skills` as `"project"`,
  matching the index path. Previously the fallback path used only `"user"`
  for all non-builtin skills, causing inconsistent source labels between
  the fast (indexed) and legacy (full-scan) code paths.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.10...v1.1.11

## [1.1.10] - 2026-08-10

### Changed
- Version bump for maintenance release.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.9...v1.1.10

## [1.1.9] - 2026-08-10

### Changed
- Version bump for maintenance release.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.8...v1.1.9

## [1.1.8] - 2026-08-09

### Changed
- Version bump for maintenance release.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.7...v1.1.8

## [1.1.7] - 2026-08-08

### Changed
- Default `agent.middleware.llm_rate_limit.concurrent_limit` from `8` to `2`
  and `global_concurrent_limit` from `0` to `4` (safer under typical provider
  concurrency quotas; raise for higher-tier APIs).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.6...v1.1.7

## [1.1.6] - 2026-08-08

### Fixed
- `llm_rate_limit_config_from` reads `agent.middleware.llm_rate_limit` instead
  of the removed `agent.loop` path, so direct LLM calls (planner, classifiers,
  autopilot reasoners) honor configured timeouts, retries, and concurrency.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.5...v1.1.6

## [1.1.5] - 2026-08-08

### Added
- `agent.middleware.llm_rate_limit.global_concurrent_limit` (default `0` =
  no global cap), wired to `soothe-deepagents` process-wide LLM concurrency
  slots; per-budget `concurrent_limit` still applies

### Changed
- Require `soothe-deepagents>=0.8.5` for loop-safe LLM rate-limit registry

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.4...v1.1.5

## [1.1.4] - 2026-08-06

### Fixed
- Pin `langchain-mcp-adapters<0.3.1` and `mcp<2.0.0` so standalone CI lock
  resolution stays compatible (mcp 2.0 broke `RequestContext` imports).
- MCP auth transport unit tests import `langchain_mcp_adapters.client` before
  `patch()`.

### Changed
- Web search/crawl (`wizsearch_search` / `wizsearch_crawl`) now call `tarzi>=0.2.3`
  directly. Dropped the `wizsearch` package dependency. Tool names and
  `tools.wizsearch` config keys are unchanged for compatibility. Engines are an
  ordered failover list; crawl uses tarzi WebFetcher (plain HTTP → browser).
- Default `tools.wizsearch.default_engines` is now
  `tavily → google_serper → duckduckgo → bing → brave` (API engines plus
  tarzi's built-in web defaults).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.2...v1.1.4

## [1.1.3] - 2026-08-06

Yanked / not published (CI lock pulled mcp 2.0 incompatibly). See 1.1.4.

## [1.1.2] - 2026-08-04

### Added
- `looprail-creator` builtin skill: authors and validates Soothe LoopRail YAML
  workflow patterns for Autopilot. Covers event/when/then protocol, CE builtins
  only, draft→promote workflow, and protocol-invariant checks. Includes
  `references/looprail-protocol.md` and `references/templates.md`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.1...v1.1.2

## [1.1.1] - 2026-07-31

### Added
- Dual ASK / AGENT interaction modes (opt-in). Default remains AGENT and is
  behavior-compatible for existing callers.
  - `create_nano_agent(..., interaction_mode="ask"|"agent")` and
    `agent.runtime.interaction_mode` config (default `agent`).
  - Hard Ask: read-only `filesystem_tools`, write-deny permissions, `ask`
    policy profile, no `execution`/`file_ops` tool groups, planner-only
    subagent allowlist, Ask system-prompt suffix.
  - Opt-in `DualModeCoreAgent` / `create_dual_mode_nano_agent` with per-thread
    mode pin.

### Removed
- `CodingCoreAgent` compatibility alias; use `SootheNanoAgent`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.1.0...v1.1.1

## [1.1.0] - 2026-07-31

### Fixed
- `delete` tool no longer crashes with `TypeError: async_delete() missing 1
  required positional argument: 'runtime'`. `SootheFilesystemMiddleware` wrapped
  the tool's `func`/`coroutine` in `*args, **kwargs` closures to supply the
  default `backup_dir`, which erased the `ToolRuntime` annotation that `ToolNode`
  reads to decide what to inject. The default is now supplied only through
  `wrap_tool_call` / `awrap_tool_call`, leaving tool signatures intact.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.15...v1.1.0

## [1.0.15] - 2026-07-31

### Fixed
- Structured chat: bind-time `jsonschema.ValidationError` from
  `JsonSchemaModelWrapper` (e.g. reasoning models returning `{}`) now gets one
  repair-hint retry and method fallback instead of failing the call immediately.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.14...v1.0.15

## [1.0.14] - 2026-07-31

### Changed
- File-operation backups now default to workspace `.soothe/backups` (configured
  in nano) instead of scattered `.backups` folders. `SootheFilesystemMiddleware`
  injects this path when delete omits `backup_dir`; soothe-deepagents remains
  brand-neutral with its own `.backups` default.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.13...v1.0.14

## [1.0.13] - 2026-07-31

### Fixed
- Structured chat: when `function_calling` returns `None` (model emits schema
  JSON in content without a tool call), fall through to `json_schema` /
  `json_mode` instead of retrying the same method. Callers can pass
  `methods=` to prefer JSON response formats on the first request (intake
  classifiers).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.12...v1.0.13

## [1.0.12] - 2026-07-30

### Fixed
- Require `wizsearch>=1.1.9` (pulls `tarzi>=0.1.11`) so blocking web search
  releases the Python GIL. Previously tarzi held the GIL across headless-browser
  I/O and froze the daemon event loop / WebSocket heartbeats during
  `deep_research` / wizsearch fan-out.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.11...v1.0.12

## [1.0.11] - 2026-07-29

### Fixed
- browser_use subagent now stops the browser `Agent.eventbus` from an outer
  `finally` on both happy and failure paths. Previously the bubus `_run_loop`
  re-armed on `CancelledError` and the process hung forever after the answer
  was already printed.
- `operation_guard` denies bare `kill <pid>` against the live daemon, self, or
  parent via protected-kill hooks; banned-command patterns cover common shell
  idioms (port 8765, pidfile, `pgrep soothed`) that resolve the daemon PID.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.10...v1.0.11

## [1.0.10] - 2026-07-29

### Fixed
- `RunBackgroundTool` now declares `RunBackgroundInput` / `args_schema` so LangChain
  strips unknown LLM kwargs (e.g. Cursor-style `description`) instead of raising
  `TypeError: _arun() got an unexpected keyword argument 'description'`.
- Diagnose only fails providers used by the active profile.
- Planner recon tools run via `ToolNode` so `ToolRuntime` injection works.

### Added
- Readonly recon tools for the plan-design subagent.
- Planner stage progress events; nano logs surface in `soothe.log`.

### Changed
- Require `soothe-sdk>=1.0.7`.
- Planner produces a solution report (goal-completion proposal) instead of an
  investigation roadmap.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.8...v1.0.10

## [1.0.8] - 2026-07-25

### Added
- Public `soothe_nano.diagnose` API for package-owned doctor checks (`tool_deps`,
  `providers`, `observability`; deep: MCP, vector stores, models, protocols).
- Tool dependency checks use deepagents `get_rg_bin` / `get_fd_bin` helpers.

### Fixed
- Diagnose status aggregation no longer prefers lexicographic `"ok"` over
  `"error"` when combining `CheckStatus` values (`StrEnum` + `max()`).

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.7...v1.0.8

## [1.0.7] - 2026-07-25

### Fixed
- Import `is_rg_available` from `soothe_deepagents.backends.grep_search` (filesystem re-exports were missing in deepagents 0.8.3).
- Omit LangGraph `durability` kwargs when no checkpointer is present (ephemeral execute twin).

### Changed
- Require `soothe-deepagents>=0.8.4` for directory-capable glob (`fd` + scandir) and `grep_search` helpers.
- Workspace/local glob uses deepagents discovery helpers directly; drop the local `grep_search` shim.

### Added
- Directory glob coverage (`trailing /`, `include_dirs`) in unit tests.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.6...v1.0.7

## [1.0.4] - 2026-07-24

### Fixed
- `toolkits.execution` no longer depends on the sunset `langchain-experimental` `ShellTool` / `PythonREPL`; `run_command` and `run_python` are now implemented on `BaseTool` with an in-process REPL.

### Changed
- Unify SQLite durability, vector store, and persistence under a single process-scoped runtime (`sqlite_runtime`); centralize SQLite path resolution in `paths.sqlite_paths`.
- Bump `soothe-sdk>=1.0.6`.

### Added
- `tests/unit/persistence/test_sqlite_runtime.py` covering the new SQLite runtime.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.3...v1.0.4

## [1.0.3] - 2026-07-24

### Changed
- Drop SDK re-export shims in `events` and `plugin` packages; import the canonical registry and plugin contracts directly from `soothe_sdk`.
- Expose the `project_instructions` prompt module as part of the public API surface.
- Minor refactors in MCP config and the academic / deep research subagent implementations.

### Removed
- Dead code swept across grep search, MCP reconnect, middleware tool-name hints, backend ops, polite HTTP, browser CDP, circuit breaker, outcome preview, prompt clock, and text preview modules.
- Host-owned constants pruned from `events.constants`; nano references only its own protocol type strings.
- Pruned unit tests tied to removed dead code: grep search, static headers provider, prompt clock, text preview, and MCP auth.

### Fixed
- Internal reference numbering aligned to the canonical scheme across tests and module docstrings.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.2...v1.0.3

## [1.0.2] - 2026-07-23

### Fixed
- `ToolOptimizationMiddleware` now redirects simple shell content/path searches (`grep`, `egrep`, `fgrep`, `ag`, literal `rg`, `find -name`) to the native `grep` / `glob` tools, while keeping an escape hatch for true-regex `rg` invocations (metacharacters or explicit regex flags).
- `discovery_hints` module exposes search-backend (`ripgrep` / `python_fallback`) detection helpers.
- Active search backend surfaced in the environment context XML and system-prompt guidance.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.1...v1.0.2

## [1.0.1] - 2026-07-22

### Added
- `WorkspaceAwareBackend.virtual_mode` property and `bind_workspace()` method so deepagents `FilesystemMiddleware` can bind nested task workspaces without host config objects.
- `ToolOptimizationMiddleware`: short-circuit empty `write_todos` payloads and guide on repeated same-path `read_file` slices; expose new metrics counters.
- Tests: workspace-aware backend IG-645 coverage and tool optimization middleware regression tests.

### Changed
- Require `soothe-deepagents>=0.8.2` for workspace bind / GP middleware propagate support.
- `WorkspaceContextMiddleware` resolves `virtual_mode` from the live backend / workspace context instead of injecting `soothe_config`; opts into `propagate_to_general_purpose` so middleware carries into subagents.
- `system_templates`: prefer one wider `read_file` over many offset/limit slices; restrict task subagent to multi-hop reasoning, not mechanical repo search.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v1.0.0...v1.0.1

## [1.0.0] - 2026-07-22

### Added
- `ErrorGeneralEvent` registered in the shared `REGISTRY` — canonical `soothe.error.general.failed` model for stream/wire error payloads.
- `mcp-builder` builtin skill for MCP server development, loaded on demand with `skill-creator` instead of at cold start.

### Changed
- Raise `AgentRuntimeConfig.recursion_limit` default from 200 to 9_999.
- Decouple nano from the host package (import paths, docs, tests now point at `soothe_nano` / `soothe.coreagent`).
- Add host extension points: `PostgresPoolRegistry` template methods, injectable pool classes in `resolve_durability`/`resolve_checkpointer`, and `_REGISTRY_CLS` on `SharedCheckpointerPool`.
- Require `soothe-sdk>=1.0.5` for the updated wire constants.

### Removed
- `pytest.importorskip("soothe")` guards from tests; replaced host Veritas schema import with inline schema; dropped Executor tests that depended on host `soothe.sloop`.

[Compare with previous version]: https://github.com/mirasoth/soothe-nano/compare/v0.9.9...v1.0.0

## [0.9.9] - 2026-07-21

### Added
- Extensible builtin skill roots and MCP server catalog — `skill-creator` and `mcp-builder` load on demand; the builtin skill index discovers skill roots without cold-start cost.

## [0.9.8] - 2026-07-21

### Changed
- Share paths via `soothe_sdk` and make the metadata pool extensible — nano no longer hard-codes workspace path resolution; path contracts come from the SDK.

## [0.9.7] - 2026-07-21

### Removed
- Unused / host-owned direct dependencies: `aiosqlite`, `anyio`, `pexpect`, `bubus`, `jinja2`, `openai`, `anthropic`, `pyjwt`, `langgraph-checkpoint-sqlite`, `arxiv`, `tavily-python`, `chardet`, `watchdog` (host already declares checkpointer/JWT/jinja/watchdog; `openai` remains via `langchain-openai`)

### Fixed
- `security.operation_guard` no longer bans remote git operations (e.g. `git push` / `git fetch`); these are gated by the `allow_out` network policy instead. Banned pattern removed; remote git is now permitted for CI and commit workflows.

### Changed
- `events.catalog` no longer redefines `EventRegistry` / `EventMeta` / `EventPriority` / `register_event` locally; it re-exports the canonical implementations from `soothe_sdk.core.registry` and registers protocol events via the shared `register_event`.
- `events.constants` keeps only the protocol type strings nano's own models reference; host-owned MCP/plugin/skill/replay constants removed.
- `plugin.events` corrects type identifiers to `soothe.internal.plugin.*` to match the internal domain classification.
- `skills.events` removes host-owned `SkillActivatedEvent`.
- `resolve._resolver_infra._resolve_sqlite_checkpointer` docstring clarified: it resolves the SQLite checkpointer database path and defers `AsyncSqliteSaver` creation to async context (same pattern as PostgreSQL); callers constructing the saver require `langgraph-checkpoint-sqlite`.

## [0.9.6] - 2026-07-21

### Removed
- `logging.thread_logger.ThreadLogger` (host-owned at `soothe.logging.thread_logger`)
- `config.reload.ConfigWatcher` / `ConfigReloadEvent` / `start_config_watcher` / `stop_config_watcher` / `get_config_watcher` / `DEFAULT_NANO_CONFIG_PATH` / `DEFAULT_CONFIG_PATH` / `ConfigReloadCallback` (host-owned at `soothe.config.reload`)
- `paths.thread_paths.THREADS_DATA_DIR` / `PersistenceDirectoryManager` (host-owned at `soothe.sloop.checkpoints.directory_manager`)
- `workspace.workspace_policy.normalize_user_id` / `user_id_for_hash` / `compute_scoped_workspace_dir_name` / `validate_client_workspace` / `translate_client_path_to_container` / `translate_container_path_to_client` (host-owned at `soothe.workspace.scoped` / `.resolution`)
- `backends.persistence.display_store.DisplayCardStore` / `configure_display_card_store` / `get_display_card_store` (moved to daemon `soothe_daemon.display.display_store`)
- `persistence.sql.soothe_checkpoints.init.sql` (host-owned at `soothe.persistence.sql.soothe_checkpoints`); `cron_jobs` + `identity_*` DDL removed from `soothe_metadata/init.sql` (host applies at runtime)
- `utils.progress.set_step_context` / `reset_step_context` / `get_step_id` (dead — zero callers)
- `utils.error_format.log_exception_simplified` (dead — only its own docstring referenced it)

### Changed
- `persistence.unified.configure_unified_persistence` no longer configures the display-card store (daemon calls `configure_display_card_store` directly)
- `persistence.postgres_pool_registry.open_all` no longer opens a checkpoints pool (host-owned; standalone nano uses `SharedCheckpointerPool` + `AsyncPostgresSaver.setup()`)

## [0.9.5] - 2026-07-21

### Fixed
- Align `WorkspaceAwareBackend` / `NormalizedPathBackend` `edit` with deepagents positional protocol so `edit_file` applies
- Honor `replace_all` through LocalFilesystem → workspace backends (was always forced off)
- Align `grep` / `agrep` with BackendProtocol so middleware `content` mode returns line text; keep `output_mode` keyword-only
- Implement `download_files` / `upload_files` on workspace backends (no longer raise `NotImplementedError`)

## [0.9.4] - 2026-07-21

### Fixed
- Release gate: deepagents dependency floor assertion accepts `>=0.8.x`

## [0.9.3] - 2026-07-21

### Changed
- Adapt workspace filesystem and toolkits to `soothe-deepagents` 0.8.0 (`DeleteResult`, no `ls_info` / backend factories)
- Require `soothe-deepagents>=0.8.0`
- `WorkspaceAwareBackend` no longer implements `__call__` (avoids false factory deprecation warnings)

## [0.9.2] - 2026-07-20

### Added
- Declare `browser-use` as a first-party nano dependency (owned by the browser subagent)

### Removed
- Unused `asyncpg` pin (Postgres paths use `psycopg`)

## [0.9.1] - 2026-07-20

### Added
- Structured LLM invoke retries once with a schema-repair hint when strict JSON Schema validation fails
- Integration test helpers in `tests/conftest.py` for base config loading and API-key gating

### Changed
- Filesystem types and locks come from `soothe-deepagents` directly (no nano protocol re-export shims)
- `LocalFilesystem` write/edit/delete/batch/grep delegate to `FilesystemBackend`
- Skill catalog, index, and builtins discovery use deepagents public skill parse/list APIs
- Require `soothe-deepagents>=0.7.24`

### Removed
- `soothe_nano.filesystem.protocol` and `soothe_nano.filesystem._lock_registry` shim modules
- Parallel `ag`-based grep subprocess stack (search uses deepagents ripgrep + Python fallback)

## [0.9.0] - 2026-07-20

### Added
- Initial public soothe-nano packaging on PyPI as a batteries-included Coding CoreAgent

