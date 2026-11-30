"""Mtime-based skill index for fast process-level skill discovery.

Indexes skills under ``~/.agents/skills``, package-bundled
``skills/builtin/``, host-registered roots, and ``~/.soothe/skills``.
Uses stat-only invalidation: re-parses SKILL.md only when mtime changes.
Persists cache to ~/.soothe/cache/skill_index.json for fast restarts.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from soothe_nano.skills.builtins import SkillRoots

logger = logging.getLogger(__name__)

_CACHE_FILE = Path.home() / ".soothe" / "cache" / "skill_index.json"

# Package-bundled built-in skills directory (kept for tests / introspection)
_BUILTIN_SKILLS_DIR = Path(__file__).resolve().parent / "builtin"

# Default seconds between full directory rescans in rebuild_if_stale().
_DEFAULT_SCAN_INTERVAL_SECONDS = 5.0

# Upper bound for the (path, mtime) → name-key memo; cleared when exceeded.
_NAME_KEY_CACHE_MAX = 8192


@dataclass(frozen=True, slots=True)
class SkillIndexEntry:
    """Lightweight skill metadata cached by the index."""

    name: str
    description: str
    tags: str
    source: str  # "builtin" | "agents" | "project" | "user"
    path: str
    mtime: float
    paths: tuple[str, ...] | None = None  # conditional activation patterns
    when_to_use: str | None = None  # multi-line guidance for listing
    core: bool | None = None  # True=core tier, False=deferred, None=inherit


@dataclass
class SkillIndex:
    """Mtime-aware skill index; re-parses SKILL.md only when mtime changes.

    Scans community, built-in, host-registered, and user skill directories.
    On name clashes across roots, the later root wins
    (``~/.soothe/skills`` > host builtins > nano builtins > ``~/.agents/skills``).
    Workspace/project skills are resolved by the loop at runtime, not here.

    Args:
        scan_interval_seconds: Minimum seconds between full directory rescans
            in ``rebuild_if_stale``. Calls inside the window return cached
            entries without any filesystem access. ``0`` disables the window
            (rescan every call).
    """

    scan_interval_seconds: float = _DEFAULT_SCAN_INTERVAL_SECONDS
    _entries: dict[str, SkillIndexEntry] = field(default_factory=dict, init=False, repr=False)
    _loaded: bool = field(default=False, init=False, repr=False)
    _last_scan: float = field(default=0.0, init=False, repr=False)
    _name_key_cache: dict[tuple[str, float], str] = field(
        default_factory=dict, init=False, repr=False
    )
    _sorted_entries: list[SkillIndexEntry] | None = field(default=None, init=False, repr=False)

    def entries(self) -> list[SkillIndexEntry]:
        """Return all indexed entries sorted by name (cached between rebuilds)."""
        self._ensure_loaded()
        if self._sorted_entries is None:
            self._sorted_entries = sorted(self._entries.values(), key=lambda e: e.name.lower())
        return list(self._sorted_entries)

    def resolve(self, name: str) -> SkillIndexEntry | None:
        """Resolve a skill by name (case-insensitive)."""
        self._ensure_loaded()
        return self._entries.get(name.lower())

    def rebuild_if_stale(self) -> list[SkillIndexEntry]:
        """Stat all skill directories; re-parse only changed entries.

        Scans are suppressed within ``scan_interval_seconds`` of the previous
        scan so per-hop and per-tool-call invocations skip the filesystem.

        Returns the full list of current entries after refresh.
        """
        now = time.monotonic()
        if self._loaded and (now - self._last_scan) < self.scan_interval_seconds:
            return self.entries()

        self._last_scan = now
        self._sorted_entries = None
        current_skills = self._discover_skill_dirs()
        changed = False

        new_entries: dict[str, SkillIndexEntry] = {}
        for key, (skill_dir, mtime, source) in current_skills.items():
            existing = self._entries.get(key)
            if existing and existing.mtime >= mtime and existing.path == str(skill_dir):
                new_entries[key] = existing
            else:
                entry = self._parse_skill_dir(skill_dir, mtime, source=source)
                if entry:
                    new_entries[entry.name.lower()] = entry
                    changed = True

        if set(self._entries.keys()) != set(new_entries.keys()):
            changed = True

        self._entries = new_entries
        self._loaded = True

        if changed:
            self._persist()

        return self.entries()

    def wire_entries(self) -> list[dict[str, Any]]:
        """Return wire-safe dicts (no path) for RPC serialization."""
        result: list[dict[str, Any]] = []
        for entry in self.entries():
            d: dict[str, Any] = {
                "name": entry.name,
                "description": entry.description,
                "source": entry.source,
            }
            if entry.tags:
                d["tags"] = entry.tags
            if entry.paths is not None:
                d["paths"] = list(entry.paths)
            if entry.when_to_use is not None:
                d["when_to_use"] = entry.when_to_use
            result.append(d)
        return result

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self._load_cache()
            self.rebuild_if_stale()

    def _discover_skill_dirs(self) -> dict[str, tuple[Path, float, str]]:
        """Stat SKILL.md in each candidate dir; return name key → (path, mtime, source).

        When the same skill name exists in multiple roots, the later root wins
        (last-wins dedup). ``~/.soothe/skills`` overrides host/nano built-ins which
        override ``~/.agents/skills``.
        """
        by_name: dict[str, tuple[Path, float, str]] = {}
        for root, source in SkillRoots.roots():
            if not root.is_dir():
                continue
            try:
                entries = os.scandir(root)
            except OSError:
                continue
            with entries:
                for dir_entry in entries:
                    if not dir_entry.is_dir(follow_symlinks=True):
                        continue
                    skill_md = Path(dir_entry.path) / "SKILL.md"
                    try:
                        st = skill_md.stat()
                    except OSError:
                        continue
                    skill_name_key = self._discover_skill_name_key(
                        skill_md, dir_entry.name, st.st_mtime
                    )
                    by_name[skill_name_key] = (
                        Path(dir_entry.path).resolve(),
                        st.st_mtime,
                        source,
                    )
        return by_name

    def _discover_skill_name_key(self, skill_md: Path, fallback_dir_name: str, mtime: float) -> str:
        """Return lowercase dedupe key from frontmatter ``name`` when available.

        Memoized by ``(path, mtime)`` so unchanged SKILL.md files are not
        re-read on every scan.
        """
        cache_key = (str(skill_md), mtime)
        cached = self._name_key_cache.get(cache_key)
        if cached is not None:
            return cached
        fallback = str(fallback_dir_name).strip().lower()
        try:
            text = skill_md.read_text(encoding="utf-8")
        except OSError:
            return fallback
        try:
            from soothe_deepagents.middleware.skills import parse_skill_metadata

            meta = parse_skill_metadata(text, str(skill_md), fallback_dir_name)
        except Exception:  # noqa: BLE001
            return fallback
        if meta and meta.get("name"):
            name_key = str(meta["name"]).strip().lower()
        else:
            name_key = fallback
        if len(self._name_key_cache) >= _NAME_KEY_CACHE_MAX:
            self._name_key_cache.clear()
        self._name_key_cache[cache_key] = name_key
        return name_key

    def _parse_skill_dir(
        self, skill_dir: Path, mtime: float, *, source: str = "user"
    ) -> SkillIndexEntry | None:
        """Parse SKILL.md frontmatter and build an index entry."""
        from soothe_deepagents.middleware.skills import parse_skill_metadata

        md_file = skill_dir / "SKILL.md"
        try:
            text = md_file.read_text(encoding="utf-8")
        except OSError:
            return None

        try:
            meta = parse_skill_metadata(text, str(md_file), skill_dir.name)
        except Exception:
            logger.debug("parse_skill_metadata raised for %s", md_file, exc_info=True)
            return None
        if meta is None:
            return None

        paths = meta.get("paths")
        return SkillIndexEntry(
            name=meta["name"],
            description=meta["description"],
            tags=meta.get("tags") or "",
            source=source,
            path=str(skill_dir),
            mtime=mtime,
            paths=tuple(paths) if isinstance(paths, list) else None,
            when_to_use=meta.get("when_to_use") or None,
            core=meta.get("core"),
        )

    def _load_cache(self) -> None:
        """Load persisted index from disk if available."""
        try:
            data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return

        if not isinstance(data, list):
            return

        for raw in data:
            try:
                # Tolerate old cache rows missing newer fields
                raw.setdefault("paths", None)
                raw.setdefault("when_to_use", None)
                raw.setdefault("core", None)
                entry = SkillIndexEntry(**raw)
                self._entries[entry.name.lower()] = entry
            except (TypeError, KeyError):
                continue

    def _persist(self) -> None:
        """Write current index to disk cache."""
        try:
            _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            payload = [asdict(e) for e in self._entries.values()]
            _CACHE_FILE.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        except OSError:
            logger.debug("Failed to persist skill index cache", exc_info=True)
