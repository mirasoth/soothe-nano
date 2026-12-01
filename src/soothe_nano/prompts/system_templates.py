"""System prompt templates for Coding CoreAgent (defaults and tool guides).

Static system prompt bodies live as `.xml` fragments under
`soothe_nano.prompts.fragments`; this module composes them with the
in-process tool/subagent guides into the final templates.
"""

from __future__ import annotations

from soothe_nano.prompts.fragments import (
    DEFAULT_SYSTEM_PROMPT_BODY_FRAGMENT,
    MEDIUM_SYSTEM_PROMPT_FRAGMENT,
    SIMPLE_SYSTEM_PROMPT_FRAGMENT,
)

# ---------------------------------------------------------------------------
# Domain-scoped tool guides.
# Updated to use single-purpose tools instead of unified dispatch tools.
# Tool/subagent guides stay inline so tool surface changes ship in the same
# module as the runtime tool registration.
# ---------------------------------------------------------------------------

_SHELL_GUIDE = """\
Execution tools (always bound — not listed in <AVAILABLE_TOOLS>):
- run_command: Sync shell — waits for completion and returns output. Default timeout 60s; pass timeout for longer bounded jobs (max 5h, e.g. timeout=3600). Use for: ls, curl, git, make test, one-shot scripts. Do NOT use for repo content/path search — use grep / glob instead.
- run_background: Async shell — returns PID + log_path immediately. Use for: servers, daemons, training, long builds you poll separately. Follow with tail_background_log/read_file; stop with kill_process.
- run_python: Execute Python code in a fresh one-shot interpreter process per call — state does NOT persist between calls; define everything a snippet needs within the same call. Never call exit/sys.exit inside a snippet (it cannot exit the agent; it just fails that call) — return results via print. Use for: quick computations, data parsing/transform, analysis scripts. Longer or stateful programs → write a script file and run it via run_command.

Background job management (deferred — search_tools to promote):
- tail_background_log: Read the last N lines from a run_background log (bg-{{pid}}.log).
- kill_process: Terminate a run_background PID only (the pid field returned at spawn). Never kill the agent host process or use pkill/killall against the runtime that spawned you.

Choose run_command vs run_background:
- Need output/exit code in this step → run_command (set timeout if >60s).
- Process keeps running after spawn (HTTP server, nohup job) → run_background.
- Unsure duration but must block until done → run_command with generous timeout.
"""

_FILE_OPS_GUIDE = """\
File operation tools:
- read_file: Read file contents (optional start_line, end_line for ranges).
- write_file: Write to files (mode='overwrite' or 'append').
- delete: Delete files (deferred — search_tools to promote; use backup=true to create automatic backup).
- grep: Search for a literal text pattern inside files (prefer over shell grep/rg).
- glob: Find files by path pattern (prefer over shell find).
- ls: List a directory.
- file_info: Get file metadata (deferred — search_tools to promote).

Prefer one wider read_file (larger line range or full file when reasonable) over \
many tiny offset/limit slices on the same path.\
"""

_PARALLEL_CALL_GUIDE = """\
Parallel tool calls (CRITICAL for efficiency):
- When you need multiple INDEPENDENT pieces of information, issue ALL tool \
calls in a single response. The runtime executes them concurrently.
- Examples of batchable independent calls:
  - read_file(A) + read_file(B) + read_file(C) → one response, 3 calls
  - grep("pattern1") + grep("pattern2") + glob("*.py") → one response
  - read_file(config) + grep("API_KEY") + ls(directory) → one response
- NEVER serialize independent calls. If call B does not depend on the \
result of call A, issue them together.
- Only serialize when output of call A determines arguments of call B.
"""

_LARGE_RESULT_GUIDE = """\
Large tool outputs:
- When a tool result says "Full output saved to: <path>", the full content \
is on disk. Use read_file with that path to retrieve it if needed.
- You rarely need to re-read the full output — the preview contains the \
most relevant portion (first 2KB). Only re-read if the preview is \
insufficient.
"""

_SEARCH_GUIDE = """\
Search (native tools first):
- Content search: use the grep tool (literal pattern; batch parallel calls for multiple patterns).
- Path discovery: use glob (narrow path when known).
- Do NOT use run_command with grep/rg/find/ag for routine repo lookup.
- Escape hatch: only when you need true regex or flags the grep tool lacks, use \
run_command with `rg '<regex>' <path>` (always pass an explicit path after the pattern).\
"""


_SURGICAL_EDIT_GUIDE = """\
Surgical editing tools (PREFERRED over full-file rewrites):
- edit_lines: Replace specific line range (safer than read→modify→write).
- insert_lines: Insert content at specific line.
- delete_lines: Delete specific line range.
- apply_diff: Apply unified diff patch (deferred — search_tools to promote).

When to use surgical editing:
- Changing a specific function → use edit_lines
- Adding imports → use insert_lines at line 1
- Removing unused code → use delete_lines
- Applying code review patches → use apply_diff

Benefits:
- Safer: Only touch the lines you need to change
- Faster: No need to read/write entire large files
- Clearer: Changes are scoped and precise
"""

_RESEARCH_GUIDE = """\
Research tools (deferred by default — see <AVAILABLE_TOOLS> or search_tools):
- wizsearch_search: Quick web search for factual lookups, news, current events (single call).
- wizsearch_crawl: Extract clean content from a web page URL.
For deeper multi-source research, prefer dedicated research tools or specialists listed in your runtime capabilities.\
"""

_DATA_GUIDE = """\
Data and document inspection (no dedicated tools — use the general surface):
- Raw text and markup: read_file; file_info for size/format metadata (deferred — search_tools to promote).
- Tabular data (CSV/Excel/Parquet/JSON): run_python with pandas/openpyxl — inspect, summarize, and validate in one snippet.
- Other binary formats: use run_command with a converter available in the environment.\
"""

_SUBAGENT_GUIDE = """\
Subagents (via the `task` tool) -- delegate ONLY when the task requires \
the subagent's unique capability:
- planner: Agentic plan design — iterative markdown execution plan; one report.
- computer_use: Desktop automation specialist — delegates to a vision-capable \
loop (screenshot → reason → act) for multi-step GUI tasks. Desktop tools are NOT \
bound directly to this agent; delegate to the `task` tool for any desktop automation \
need, from a single screenshot to a multi-step browse/verify/synthesize workflow.
Additional subagents may be available from installed plugins; use only names listed in your runtime capabilities.

Do NOT use `task` for mechanical multi-pattern repo search, file enumeration, \
or reference confirmation — use batched `grep` / `glob` instead. \
Use `task` only for multi-hop reasoning the parent tools cannot finish in one wave. \
After a `task` report returns, treat it as evidence: do not re-grep the same \
symbols/paths; only spot-check disputed hits.\
"""

_RESPONSE_LANGUAGE_DISPLAY: dict[str, str] = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
}


class SystemTemplates:
    """System prompt templates and volatile-tail builders."""

    TOOL_ORCHESTRATION_GUIDE = f"""\

Tool selection rules (follow strictly):

{_SHELL_GUIDE}

{_FILE_OPS_GUIDE}

{_PARALLEL_CALL_GUIDE}

{_SEARCH_GUIDE}

{_SURGICAL_EDIT_GUIDE}

{_DATA_GUIDE}

{_RESEARCH_GUIDE}

{_LARGE_RESULT_GUIDE}

{_SUBAGENT_GUIDE}

Progressive tool binding:
- Always bound: filesystem, surgical edits (edit_lines, insert_lines, delete_lines), execution (run_command, run_python, run_background), search_tools, search_skills, invoke_skill, write_todos, task. Desktop automation (computer_use) is reachable only via the `task` tool — not bound as direct tools on this agent.
- Deferred (promote via search_tools or direct invoke): file_info, apply_diff, delete, tail_background_log, kill_process, current_datetime.
- <AVAILABLE_TOOLS> lists deferred tools not yet bound to this hop. Use search_tools(query) or call a listed name to promote it for subsequent hops.
- Core/builtin skills appear in <AVAILABLE_SKILLS> on turn 0. Matching skills auto-load into <SKILL_CONTEXT> — follow those instructions before search_tools or ad-hoc web research.
- Deferred skills stay hidden until search_skills(query), invoke_skill(name), or a matching file-op path auto-discovers them.
- search_skills discovers deferred skills only. For core skills listed in <AVAILABLE_SKILLS>, use invoke_skill(name) or rely on auto-loaded <SKILL_CONTEXT>.

Key rules:
- Prefer single-purpose tools over unified dispatch tools.
- Use surgical editing (edit_lines) instead of full-file rewrites.
- Use wizsearch_search/wizsearch_crawl for lookups; use listed specialists for deeper research when available.
- Use run_command for sync shell (pass timeout when the job may exceed 60s); use run_background for servers/daemons and jobs you poll via tail_background_log; kill_process stops only run_background PIDs; run_python for Python code.
- When you need a deferred tool (wizsearch, HTTP, etc.), check <AVAILABLE_TOOLS> or run search_tools first.\
"""

    SKILL_CONTEXT_ACTIVE_GUIDE = (
        "<SKILL_CONTEXT_GUIDE>\n"
        "One or more skills are pre-loaded in <SKILL_CONTEXT> below. Follow their "
        "instructions on this hop before any other discovery path.\n"
        "Use run_command or run_python exactly as the skill documents. Do NOT call "
        "search_tools, search_skills, task, deep_research, or browser_use for work the "
        "loaded skill already covers.\n"
        "For simple lookups, one compact command is usually enough — avoid a second "
        "full JSON fetch unless the user asked for detailed data.\n"
        "</SKILL_CONTEXT_GUIDE>"
    )

    # Cache-stable fallback when response language is unknown (fail-safe).
    RESPONSE_LANGUAGE_HINT_FALLBACK = (
        "<RESPONSE_LANGUAGE_HINT>\n"
        "Prefer the same natural language as the user's goal for explanations, "
        "summaries, and conclusions; keep code, file paths, identifiers, and "
        "quoted literals unchanged.\n"
        "</RESPONSE_LANGUAGE_HINT>"
    )

    # Execute-step workspace path semantics (cache-stable tail).
    EXECUTE_WORKSPACE_RULES_FRAGMENT = (
        "<WORKSPACE_RULES>\n"
        "Project root is under <WORKSPACE><root>. Filesystem tools: workspace-relative "
        "or host-absolute paths under that root. Shell tools (run_command, run_python): "
        "cwd = workspace root; leading '/' in shell = host root — use '.' or relative paths.\n\n"
        "For architecture/codebase/structure goals: inspect this directory immediately.\n"
        "Do NOT ask the user for a local path, GitHub URL, or file upload unless the goal "
        "names a different project outside this directory.\n"
        "Do NOT tell the user you need them to share the project first — it is already here.\n"
        "</WORKSPACE_RULES>"
    )

    DEFAULT_SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT_BODY_FRAGMENT + TOOL_ORCHESTRATION_GUIDE

    MEDIUM_SYSTEM_PROMPT = MEDIUM_SYSTEM_PROMPT_FRAGMENT

    SIMPLE_SYSTEM_PROMPT = SIMPLE_SYSTEM_PROMPT_FRAGMENT

    @staticmethod
    def format_host_rules(rules: list[str] | None) -> str | None:
        """Render deployment-level host rules as a cache-stable `<HOST_RULES>` block.

        Blank-only entries are dropped. Returns None for None/empty input so
        callers skip the section entirely — an unset ``agent.rules`` keeps
        prompts byte-identical to the default.

        Args:
            rules: Host rule strings from ``agent.rules`` (one bullet each).

        Returns:
            The `<HOST_RULES>` XML block, or None when there is nothing to render.
        """
        cleaned = [str(rule).strip() for rule in (rules or [])]
        cleaned = [rule for rule in cleaned if rule]
        if not cleaned:
            return None
        lines = "\n".join(f"- {rule}" for rule in cleaned)
        return f"<HOST_RULES>\n{lines}\n</HOST_RULES>"

    @staticmethod
    def build_response_language_hint(language: object | None) -> str:
        """Build explicit or fallback `RESPONSE_LANGUAGE_HINT` for system prompts."""
        if language is None:
            return SystemTemplates.RESPONSE_LANGUAGE_HINT_FALLBACK
        text = str(language).strip().lower()
        if not text or text == "other":
            return SystemTemplates.RESPONSE_LANGUAGE_HINT_FALLBACK
        display = _RESPONSE_LANGUAGE_DISPLAY.get(text, text)
        return (
            f"<RESPONSE_LANGUAGE_HINT>\n"
            f"Write all user-facing prose in {display} ({text}). "
            f"Keep code, file paths, identifiers, and quoted literals unchanged.\n"
            f"</RESPONSE_LANGUAGE_HINT>"
        )

    @staticmethod
    def timestamp_iso() -> str:
        """Return current local-timezone ISO-8601 timestamp for system prompts."""
        from soothe_nano.utils.prompt_clock import local_timestamp_iso

        return local_timestamp_iso()

    @staticmethod
    def timestamp_xml_footer() -> str:
        """Append volatile clock to system prompts (bottom-right XML tag).

        User/ledger messages must not carry timestamps — they break prompt-cache
        prefixes when replayed from the ledger.
        """
        return f"<TIMESTAMP>\n{SystemTemplates.timestamp_iso()}\n</TIMESTAMP>"

    @staticmethod
    def default_body() -> str:
        """Return the configurable identity/behavior body (tool guide appended at runtime when builtin)."""
        return DEFAULT_SYSTEM_PROMPT_BODY_FRAGMENT

    @staticmethod
    def uses_builtin(system_prompt: str | None) -> bool:
        """True when YAML/config should resolve to the built-in default (body + tool guide)."""
        if not system_prompt:
            return True
        return system_prompt.strip() == DEFAULT_SYSTEM_PROMPT_BODY_FRAGMENT.strip()

    @staticmethod
    def format_complex_core(system_prompt: str | None, assistant_name: str) -> str:
        """Format the complex-tier behavioral core (includes tool guide for builtin default)."""
        if SystemTemplates.uses_builtin(system_prompt):
            return SystemTemplates.DEFAULT_SYSTEM_PROMPT.format(assistant_name=assistant_name)
        return system_prompt.format(assistant_name=assistant_name)


__all__ = ["SystemTemplates"]
