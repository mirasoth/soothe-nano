"""Nano agent + browser_use: deep research in a headed Chrome window.

The ``browser_use`` subagent drives a real Chrome window to research a topic
you supply interactively (or with ``--topic``). The run is deliberately
**headed** and **ultrafast** so a human can watch the AX-tree ``bu`` helpers
work: each model call costs ~1 s, ``bu.state()`` prints the accessibility tree,
and ``bu.click(id)`` / ``bu.type(id, text)`` act on it directly. Watching the
window is the point of this example — it is a manual verification harness for
``mode: ultrafast``.

What it demonstrates
--------------------
- ``BrowserUseSubagentConfig(mode="ultrafast", ...)`` passed to
  ``create_browser_use_subagent`` — the mode reaches browser-use's ``Agent``.
- ``headless=False`` so the Chrome window is visible for human inspection.
- A deep-research task prompt (search, open several sources, cross-check,
  cite URLs, synthesize) given to the browser subagent.
- Direct subagent runnable invocation, bypassing the nano router for a
  deterministic single-browser research session.
- ``soothe.subagent.browser_use.*`` wire events surfaced through ``astream``
  ``custom`` chunks (started / completed, duration, success, summary).

Prerequisites
-------------
- ``browser-use>=1.0.12`` (declared dependency) and Google Chrome installed
  (or set ``BH_CHROME_PATH`` / ``CHROME_PATH`` to a Chrome-family binary).
- A working LLM provider for the router ``default`` role — the browser agent
  and the post-run synthesis quality gate both use it. See
  ``subagents.browser_use.model_role`` / ``synthesis_role``.
- A local display: macOS/Linux desktop or Windows (no headless shell).

Run:
    python examples/08_nano_browser_use_deep_research.py
    python examples/08_nano_browser_use_deep_research.py --topic "state of EU AI Act enforcement"
    python examples/08_nano_browser_use_deep_research.py --topic "..." --max-steps 40 --mode default

Verification tips
-----------------
- Ultrafast: the window reacts in ~1 s bursts; ``bu.state()`` output shows
  ``[id] role "name" = value`` lines; actions chain into few, dense steps.
- ``--mode default`` is the opt-out control: the same research task runs
  without the AX-tree ``bu`` helpers, for an A/B comparison.
- Structured ``browser_use event=...`` lines (run_start, agent_run_end, ...)
  go to ``$SOOTHE_HOME/logs/soothe.log``; ``mode=ultrafast`` appears there.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Make local ``_shared`` importable when run as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _shared.config import load_nano_example_config

from soothe_nano.logging import setup_logging
from soothe_nano.subagents.browser_use import create_browser_use_subagent
from soothe_nano.subagents.browser_use.config_model import BrowserUseSubagentConfig

load_dotenv()

DEFAULT_TOPIC = "the current state of open-weight LLM inference engines"
WIRE_EVENT_PREFIX = "soothe.subagent.browser_use."


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse topic, browser mode, and step budget from the CLI."""
    parser = argparse.ArgumentParser(
        description="Deep research in a headed Chrome via the browser_use subagent."
    )
    parser.add_argument(
        "--topic",
        default="",
        help="Research topic (prompted interactively when omitted).",
    )
    parser.add_argument(
        "--mode",
        choices=("ultrafast", "default"),
        default="ultrafast",
        help="browser-use agent mode; 'ultrafast' enables the AX-tree bu helpers (default).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=30,
        help="Maximum browser agent steps (model requests) for the research run.",
    )
    args = parser.parse_args(argv)
    if args.max_steps < 1:
        parser.error("--max-steps must be >= 1")
    return args


def resolve_topic(cli_topic: str) -> str:
    """Return the CLI topic or ask the human for one."""
    topic = cli_topic.strip()
    if not topic:
        topic = input("Research topic (what should Chrome investigate?): ").strip()
    if not topic:
        topic = DEFAULT_TOPIC
        print(f"No topic given; using the default: {topic}")
    return topic


def research_task(topic: str) -> str:
    """Build a deep-research prompt for the browser-use agent."""
    return (
        f"Perform deep research on this topic using the web: {topic}\n\n"
        "Work in a real browser, in multiple passes:\n"
        "1. Search for the topic from at least two different starting points "
        "(e.g. a general web search engine and a specialist/news or primary-source site).\n"
        "2. Open at least three distinct relevant pages, not just search result "
        "snippets. Read the actual content, including dates and numbers.\n"
        "3. Cross-check the key claims across sources; note where sources "
        "disagree or where a claim is only supported by one source.\n"
        "4. Deliver a structured research brief in markdown: a short executive "
        "summary, 5-10 key findings with the supporting source URL next to each, "
        "a 'Conflicts / uncertainties' section, and a 'Sources' list of the URLs "
        "you actually opened.\n\n"
        "Be precise: do not invent facts or URLs. If a page cannot be opened, "
        "say so and continue with other sources. Finish by returning the brief "
        "itself as your final result."
    )


def print_browser_header(config: Any, browser_config: BrowserUseSubagentConfig, topic: str) -> None:
    """Print the human-facing header banner for verifying ultrafast mode."""
    print("=" * 60)
    print("Example 08: Nano Agent + browser_use (deep research in Chrome)")
    print("=" * 60)
    print(f"\n[Topic] {topic}")
    print(f"[Config] Model role: {config.subagents['browser_use'].model_role or 'default'}")
    print(f"[Config] Router default: {config.router.default}")
    print(f"[Browser] mode={browser_config.mode}  max_steps={browser_config.max_steps}")
    print("[Browser] headless=False (Chrome window will open — watch it!)")
    if browser_config.mode == "ultrafast":
        print(
            "[Verify] Ultrafast mode: ~1 s per model call, bu.state() prints the "
            'AX tree ([id] role "name" = value), bu.click(id)/bu.type(id, text) '
            "act directly on those ids."
        )
        print("[Verify] For an A/B control, re-run with --mode default.")
    else:
        print("[Verify] Default mode: AX-tree bu helpers are disabled (opt-out control).")


def print_wire_event(event: dict[str, Any], started_at: float) -> None:
    """Print a browser_use started/completed wire event for human inspection."""
    etype = event.get("type", "")
    if etype == f"{WIRE_EVENT_PREFIX}started":
        print(f"\n  [Event] started: {event.get('task_preview', '')}")
    elif etype == f"{WIRE_EVENT_PREFIX}completed":
        print(
            f"\n  [Event] completed: success={event.get('success')} "
            f"duration_ms={event.get('duration_ms')} summary={event.get('summary', '')}"
        )
    else:
        return
    print(f"  [Elapsed] {time.perf_counter() - started_at:.1f}s since launch", flush=True)


async def run_research(
    config: Any,
    browser_config: BrowserUseSubagentConfig,
    topic: str,
) -> str:
    """Invoke the browser_use runnable directly and stream its wire events."""
    subagent = create_browser_use_subagent(
        headless=False,
        config=browser_config,
        soothe_config=config,
    )
    runnable = subagent["runnable"]

    print("\n[Run] Launching headed Chrome — keep the window visible.", flush=True)
    started_at = time.perf_counter()
    answer = ""

    try:
        async for chunk in runnable.astream(
            {"messages": [{"role": "user", "content": research_task(topic)}]},
            stream_mode=["updates", "custom"],
        ):
            if not isinstance(chunk, tuple) or len(chunk) != 2:
                continue
            mode, data = chunk
            if mode == "custom" and isinstance(data, dict):
                print_wire_event(data, started_at)
            elif mode == "updates" and isinstance(data, dict):
                for node_output in data.values():
                    if isinstance(node_output, dict) and "answer" in node_output:
                        answer = str(node_output["answer"])
    except Exception as exc:
        print(f"\n[Error] {type(exc).__name__}: {exc}", flush=True)
        raise

    print(f"\n[Run] Finished in {time.perf_counter() - started_at:.1f}s", flush=True)
    return answer


def print_answer(answer: str) -> None:
    """Print the research brief returned by the subagent."""
    print("\n" + "─" * 60)
    print("Research brief (browser_use subagent)")
    print("─" * 60)
    print(answer or "(no answer returned)")
    print("─" * 60)


async def main() -> None:
    """Run the headed-Chrome ultrafast deep-research example."""
    args = parse_args()
    config = load_nano_example_config()
    setup_logging(config)
    logging.getLogger("soothe_nano").setLevel(logging.INFO)

    browser_config = BrowserUseSubagentConfig(
        mode=args.mode,
        max_steps=args.max_steps,
        # A dedicated headed Chrome of our own: no CDP attach to an existing
        # browser, so the human always sees the window this run controls.
        enable_existing_browser=False,
        profile_mode="ephemeral",
    )
    topic = resolve_topic(args.topic)
    print_browser_header(config, browser_config, topic)

    answer = await run_research(config, browser_config, topic)
    print_answer(answer)

    print("\n" + "=" * 60)
    print("Example completed successfully!")
    print("=" * 60)
    print(
        "\nTip: verify ultrafast by watching the Chrome window and checking "
        "`browser_use event=run_start ... mode='ultrafast'` in "
        "$SOOTHE_HOME/logs/soothe.log. Re-run with --mode default to compare."
    )


if __name__ == "__main__":
    asyncio.run(main())
