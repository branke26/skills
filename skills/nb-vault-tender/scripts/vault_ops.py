#!/usr/bin/env python3
"""Read-only structural inspection and post-move verification for an Obsidian vault.

Strict invariants:
- Pure Python standard library, strictly read-only (zero writes, zero deletes, zero external calls).
- Never performs a default full-vault scan; callers must provide explicit scopes or targeted checks.
- Strictly blocks sensitive directories (00-Inbox/BrAn.KE), trash/system dirs (.trash, .obsidian, .git),
  frozen archive zone (40-Archives), credential files, out-of-vault paths, symlinks, and Windows junctions.
- Never misclassifies unmatched out-of-scope basename links as dead links.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import posixpath
import re
import stat
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_CHECKS = (
    "domains",
    "area-index",
    "links-headings",
    "raw-index",
    "question-index",
    "duplicates",
    "moc-coverage",
    "post-move",
    "impact",
    "inbox-queue",
)

FORBIDDEN_SYSTEM_SEGMENTS = {".trash", ".obsidian", ".git"}
CREDENTIAL_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
NON_MD_ATTACHMENT_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".bmp",
    ".ico",
    ".pdf",
    ".mp4",
    ".mov",
    ".webm",
    ".mp3",
    ".wav",
    ".m4a",
    ".flac",
    ".zip",
    ".rar",
    ".7z",
    ".docx",
    ".xlsx",
    ".pptx",
    ".csv",
    ".canvas",
}

WIKILINK_RE = re.compile(r"(?P<embed>!?)\[\[(?P<inner>[^\[\]\r\n]+)\]\]")
FENCE_RE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})[ \t]+(?P<text>.+?)[ \t]*#*$")
BLOCK_ID_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?P<body>.+)$")
INLINE_CODE_RE = re.compile(r"(`+)([^`]*?)\1")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
WIKILINK_DISPLAY_RE = re.compile(r"\[\[([^\]|]+)(?:\\?\|([^\]]+))?\]\]")
ENV_FILE_RE = re.compile(r"^\.env(?:\..+)?$", re.IGNORECASE)
NEAR_DUP_STRIP_RE = re.compile(r"[\s\-_·・,，.。:：;；/\\()（）\[\]【】]+")
DOMAIN_RE = re.compile(r"(?P<group>[A-Z]+)-(?P<code>[A-Z]+)-(?P<name>.+)")
DATAVIEW_RE = re.compile(r"^\s*(?:\x60{3,}|~{3,})dataview(?:js)?[ \t]*$", re.MULTILINE | re.I)
_EMPHASIS_RE = re.compile(r"(?<!\w)[*_]([^*_]+)[*_](?!\w)")
_WHITESPACE_RE = re.compile(r"\s+")
_PIPE_SPLIT_RE = re.compile(r"\\?\|")
_HASH_SPLIT_RE = re.compile(r"(?<!\\)#")
_PCT_ENCODED_RE = re.compile(r"(?:%[0-9a-fA-F]{2})+")
_MD_ESC_RE = re.compile(r"\\([\\()\s])")
_URI_SCHEME_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|//)")
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_SHORT_83_RE = re.compile(r"~\d+(?:\.|$)")
_DAYS_AGO_RE = re.compile(r"^(\d+)[dD]$")
CAPTURE_PENDING_MARKERS = ("待并入", "待升级")
CHANGED_SINCE_NOTICE = "改标题/移文后的正式验收仍须用完整 links-headings 或 post-move"


@dataclass
class Wikilink:
    line_no: int
    raw: str
    is_embed: bool
    target: str
    anchor: str
    alias: str


@dataclass
class Heading:
    line_no: int
    level: int
    raw_text: str
    normalized: str


@dataclass
class GuardState:
    vault_root: Path
    vault_resolved: Path
    blocked_scopes: list[dict[str, str]] = field(default_factory=list)
    skipped_entries: list[dict[str, str]] = field(default_factory=list)
    scanned_scopes: list[str] = field(default_factory=list)
    scanned_files: list[str] = field(default_factory=list)
    _seen_skips: set[tuple[str, str]] = field(default_factory=set)
    _seen_scanned_files: set[str] = field(default_factory=set)
    # Per-process, in-memory caches only (never persisted): one CLI run lasts about a second,
    # so filesystem state cannot drift meaningfully between check and use.
    _segment_cache: dict[str, tuple[bool, bool, bool | None]] = field(default_factory=dict)
    _validate_cache: dict[str, tuple[Path | None, str | None, str | None]] = field(default_factory=dict)
    walked_dirs: set[str] = field(default_factory=set)
    walked_files_lower: set[str] = field(default_factory=set)
    _validated_files: set[str] = field(default_factory=set)
    _file_mtimes: dict[str, float] = field(default_factory=dict)

    def record_scanned_file(self, rel_posix: str) -> None:
        if rel_posix not in self._seen_scanned_files:
            self._seen_scanned_files.add(rel_posix)
            # Callers feed sorted keys; only the count is reported, so no per-insert sort.
            self.scanned_files.append(rel_posix)

    def record_skip(self, rel_or_raw: str, reason: str) -> None:
        key = (rel_or_raw, reason)
        if key not in self._seen_skips:
            self._seen_skips.add(key)
            self.skipped_entries.append({"path": rel_or_raw, "reason": reason})

    def record_blocked_scope(self, raw_scope: str, reason: str) -> None:
        self.blocked_scopes.append({"scope": raw_scope, "reason": reason})


def normalize_rel_input(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def classify_forbidden_parts(parts: tuple[str, ...]) -> str | None:
    if not parts:
        return None
    lowered = [p.lower() for p in parts]
    for seg in lowered:
        if seg in FORBIDDEN_SYSTEM_SEGMENTS:
            return "forbidden_system_or_trash"
    if "bran.ke" in lowered:
        return "forbidden_sensitive_dir"
    if lowered[0] == "40-archives":
        return "frozen_archive_zone"
    for seg in lowered:
        if (
            (seg.startswith(".env") and (len(seg) == 4 or (len(seg) > 5 and seg[4] == ".")))
            or seg.endswith(CREDENTIAL_SUFFIXES)
            or "llm-api-key" in seg
        ):
            return "forbidden_credential_file"
    for seg in lowered:
        if seg.startswith("."):
            return "forbidden_system_or_trash"
    return None


_SYMLINK_TAG = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
_MOUNT_TAG = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def stat_link_info(st: Any) -> tuple[bool, bool]:
    """Classify one lstat result as (is_symlink_or_junction, has_any_reparse_attribute).

    A single lstat carries everything Path.is_symlink() and os.path.isjunction() would
    re-query, so callers make one syscall per path component instead of three.
    """
    has_reparse = False
    if os.name == "nt":
        reparse_tag = getattr(st, "st_reparse_tag", 0)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if not isinstance(reparse_tag, int):
            reparse_tag = 0
        if not isinstance(file_attrs, int):
            file_attrs = 0
        has_reparse = bool(reparse_tag) or bool(file_attrs & _REPARSE_FLAG)
        if reparse_tag in (_SYMLINK_TAG, _MOUNT_TAG):
            return True, True
        if reparse_tag == 0 and (file_attrs & _REPARSE_FLAG):
            return True, True
    mode = getattr(st, "st_mode", 0)
    if isinstance(mode, int) and stat.S_ISLNK(mode):
        return True, True
    return False, has_reparse


def is_symlink_or_junction(path: Path) -> bool:
    try:
        return stat_link_info(os.lstat(path))[0]
    except OSError:
        return False


def _segment_info(guard: GuardState, path: Path) -> tuple[bool, bool, bool | None]:
    """Cached (is_link, has_reparse, is_regular_file) for one vault path component.

    is_regular_file is True/False when known without following reparse points, or None when
    callers must fall back to Path.is_file().
    """
    key = str(path)
    info = guard._segment_cache.get(key)
    if info is None:
        try:
            st = os.lstat(path)
            is_link, has_reparse = stat_link_info(st)
            is_reg = None if (is_link or has_reparse) else stat.S_ISREG(st.st_mode)
            info = (is_link, has_reparse, is_reg)
        except (FileNotFoundError, NotADirectoryError):
            info = (False, False, False)
        except OSError:
            # Unknown permission/IO error: force resolve() fallback for strict equivalence.
            info = (False, True, None)
        guard._segment_cache[key] = info
    return info


def _is_validated_file(guard: GuardState, full_path: Path) -> bool:
    info = guard._segment_cache.get(str(full_path))
    if info is not None and info[2] is not None:
        return info[2]
    return full_path.is_file()


def validate_vault_rel_path(
    guard: GuardState, raw_rel: str
) -> tuple[Path | None, str | None, str | None]:
    """Validate a vault-relative path without traversing symlinks/junctions or forbidden zones.

    Returns (full_path, normalized_rel_posix, block_reason).
    """
    cached = guard._validate_cache.get(raw_rel)
    if cached is not None:
        return cached
    result = _validate_vault_rel_path_uncached(guard, raw_rel)
    guard._validate_cache[raw_rel] = result
    return result


def _validate_vault_rel_path_uncached(
    guard: GuardState, raw_rel: str
) -> tuple[Path | None, str | None, str | None]:
    norm = normalize_rel_input(raw_rel)
    if not norm:
        return None, None, "empty_or_full_vault_scope_not_allowed"

    # Reject drive-letter paths, UNC paths, leading slashes, or parent traversal.
    if (
        norm.startswith("/")
        or norm.startswith("//")
        or _DRIVE_LETTER_RE.match(norm)
    ):
        return None, None, "out_of_vault_path"

    raw_parts = tuple(p for p in norm.split("/") if p and p != ".")
    if not raw_parts:
        return None, None, "empty_or_full_vault_scope_not_allowed"
    if any(p == ".." for p in raw_parts):
        return None, None, "out_of_vault_path"
    if any(":" in part or "\0" in part or (os.name == "nt" and (
        part.endswith((".", " ")) or ("~" in part and _SHORT_83_RE.search(part))
    )) for part in raw_parts):
        return None, None, "invalid_path_component"

    forbidden_reason = classify_forbidden_parts(raw_parts)
    if forbidden_reason is not None:
        return None, "/".join(raw_parts), forbidden_reason

    cur = guard.vault_root
    any_reparse = False
    for part in raw_parts:
        cur = cur / part
        is_link, has_reparse, _ = _segment_info(guard, cur)
        if is_link:
            return None, "/".join(raw_parts), "symlink_or_junction_blocked"
        any_reparse = any_reparse or has_reparse

    if not any_reparse:
        # No component carries any reparse point, so resolving can only yield
        # vault_resolved/raw_parts (case aside); ".." and forbidden parts were already
        # rejected above. Skip the costly Windows realpath round trip.
        return cur, "/".join(raw_parts), None

    try:
        resolved = cur.resolve(strict=False)
        if not resolved.is_relative_to(guard.vault_resolved):
            return None, "/".join(raw_parts), "out_of_vault_path"
        resolved_reason = classify_forbidden_parts(resolved.relative_to(guard.vault_resolved).parts)
        if resolved_reason:
            return None, "/".join(raw_parts), resolved_reason
    except OSError:
        return None, "/".join(raw_parts), "path_resolution_error"

    return cur, "/".join(raw_parts), None


def collect_markdown_files_in_dir(
    guard: GuardState, dir_path: Path, dir_rel: str, suffixes: tuple[str, ...] = (".md",)
) -> list[tuple[str, Path]]:
    """Safely walk a validated directory without entering forbidden dirs, symlinks, or junctions."""
    collected: list[tuple[str, Path]] = []

    def _walk(cur_dir: Path, cur_rel: str) -> None:
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            guard.record_skip(cur_rel, "unreadable_directory")
            return
        if ".md" in suffixes:
            guard.walked_dirs.add(cur_rel)

        for entry in entries:
            child_rel = f"{cur_rel}/{entry.name}" if cur_rel else entry.name
            child_parts = tuple(child_rel.split("/"))

            forbidden = classify_forbidden_parts(child_parts)
            if forbidden is not None:
                guard.record_skip(child_rel, forbidden)
                continue

            try:
                # DirEntry.stat(follow_symlinks=False) reuses scandir data (no extra syscall on Windows).
                st = entry.stat(follow_symlinks=False)
                is_link, has_reparse = stat_link_info(st)
            except OSError:
                st = None
                is_link = is_symlink_or_junction(Path(entry.path))
                has_reparse = True
            if is_link:
                guard.record_skip(child_rel, "symlink_or_junction_blocked")
                continue

            if st is not None:
                is_reg = None if has_reparse else stat.S_ISREG(st.st_mode)
                guard._segment_cache[entry.path] = (False, has_reparse, is_reg)

            try:
                if entry.is_dir(follow_symlinks=False):
                    _walk(Path(entry.path), child_rel)
                elif entry.is_file(follow_symlinks=False):
                    name_lower = entry.name.lower()
                    if any(name_lower.endswith(sfx) for sfx in suffixes):
                        child_path = Path(entry.path)
                        collected.append((child_rel, child_path))
                        guard._validated_files.add(child_rel)
                        if st is not None:
                            guard._file_mtimes[child_rel] = st.st_mtime
                        if name_lower.endswith(".md"):
                            guard.walked_files_lower.add(child_rel.lower())
            except OSError:
                guard.record_skip(child_rel, "unreadable_entry")

    _walk(dir_path, dir_rel)
    return collected


def resolve_scopes(
    guard: GuardState, scopes: list[str], suffixes: tuple[str, ...] = (".md",)
) -> dict[str, Path]:
    """Validate and collect files of the requested types in the given scopes."""
    files: dict[str, Path] = {}
    for raw_scope in scopes:
        full_path, rel_posix, reason = validate_vault_rel_path(guard, raw_scope)
        if reason is not None or full_path is None or rel_posix is None:
            guard.record_blocked_scope(raw_scope, reason or "invalid_scope")
            continue
        if not full_path.exists():
            guard.record_blocked_scope(raw_scope, "scope_not_found")
            continue

        if full_path.is_dir():
            guard.scanned_scopes.append(f"{rel_posix}/")
            for f_rel, f_path in collect_markdown_files_in_dir(guard, full_path, rel_posix, suffixes):
                files[f_rel] = f_path
        elif full_path.is_file():
            if full_path.suffix.lower() not in suffixes:
                if suffixes == (".md",):
                    guard.record_skip(rel_posix, "non_markdown_file")
                else:
                    guard.record_blocked_scope(raw_scope, "unsupported_impact_source_type")
                continue
            guard.scanned_scopes.append(rel_posix)
            files[rel_posix] = full_path
            guard._validated_files.add(rel_posix)
        elif suffixes != (".md",):
            guard.record_blocked_scope(raw_scope, "unsupported_impact_source_type")

    for rel_key in sorted(files.keys()):
        if files[rel_key].suffix.lower() == ".md":
            guard.record_scanned_file(rel_key)
    return files


def strip_frontmatter_lines(lines: list[str]) -> int:
    """Return the 0-based index of the first body line after optional YAML frontmatter."""
    if not lines or lines[0].strip() != "---":
        return 0
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            return idx + 1
    return 0


def normalize_heading_text(text: str) -> str:
    def _wiki_repl(match: re.Match[str]) -> str:
        return (match.group(2) or match.group(1)).strip()

    cleaned = WIKILINK_DISPLAY_RE.sub(_wiki_repl, text) if "[[" in text else text
    if "](" in cleaned:
        cleaned = MD_LINK_RE.sub(r"\1", cleaned)
    if "**" in cleaned:
        cleaned = cleaned.replace("**", "")
    if "__" in cleaned:
        cleaned = cleaned.replace("__", "")
    if "~~" in cleaned:
        cleaned = cleaned.replace("~~", "")
    if "`" in cleaned:
        cleaned = cleaned.replace("`", "")
    if "*" in cleaned or "_" in cleaned:
        cleaned = _EMPHASIS_RE.sub(r"\1", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def strip_inline_code(line: str) -> str:
    if "`" not in line:
        return line
    return INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)


def parse_markdown_structure(
    text: str,
) -> tuple[list[Heading], set[str], list[Wikilink]]:
    """Extract headings, block IDs, and wikilinks while ignoring frontmatter and code blocks."""
    lines = text.splitlines()
    start_idx = strip_frontmatter_lines(lines)
    headings: list[Heading] = []
    block_ids: set[str] = set()
    links: list[Wikilink] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx in range(start_idx, len(lines)):
        line_no = idx + 1
        line = lines[idx]

        if "```" in line or "~~~" in line:
            fence_match = FENCE_RE.match(line)
            if fence_match:
                token = fence_match.group("fence")
                if not in_fence:
                    in_fence = True
                    fence_char = token[0]
                    fence_len = len(token)
                elif token[0] == fence_char and len(token) >= fence_len:
                    in_fence = False
                continue

        if in_fence:
            continue

        if line and line[0] == "#":
            heading_match = HEADING_RE.match(line)
            if heading_match:
                level = len(heading_match.group("hashes"))
                raw_h = heading_match.group("text").strip()
                headings.append(
                    Heading(
                        line_no=line_no,
                        level=level,
                        raw_text=raw_h,
                        normalized=normalize_heading_text(raw_h),
                    )
                )

        if "^" in line:
            block_match = BLOCK_ID_RE.search(line)
            if block_match:
                block_ids.add(block_match.group(1))

        if "[[" in line:
            cleaned_line = strip_inline_code(line)
            for match in WIKILINK_RE.finditer(cleaned_line):
                links.append(parse_single_wikilink(line_no, match))

    return headings, block_ids, links


def parse_single_wikilink(line_no: int, match: re.Match[str]) -> Wikilink:
    raw = match.group(0)
    is_embed = match.group("embed") == "!"
    inner = match.group("inner")
    parts = _PIPE_SPLIT_RE.split(inner, maxsplit=1) if "|" in inner else [inner]
    link_part = parts[0].strip()
    alias = parts[1].strip() if len(parts) > 1 else ""

    # An escaped or percent-encoded hash belongs to the filename. A plain # starts the anchor.
    if "#" in link_part:
        target_part, *anchors = _HASH_SPLIT_RE.split(link_part, maxsplit=1)
    else:
        target_part, anchors = link_part, []
    target = target_part.strip()
    if r"\#" in target:
        target = target.replace(r"\#", "#")
    if "%23" in target:
        target = target.replace("%23", "#")
    anchor = anchors[0].strip() if anchors else ""

    return Wikilink(
        line_no=line_no,
        raw=raw,
        is_embed=is_embed,
        target=target,
        anchor=anchor,
        alias=alias,
    )


def anchor_exists(
    anchor: str, headings: list[Heading], block_ids: set[str]
) -> bool:
    if not anchor:
        return True
    if anchor.startswith("^"):
        bid = anchor[1:].strip()
        if not bid:
            return False
        if bid in block_ids:
            return True
        return bid.lower() in {b.lower() for b in block_ids}

    segments = [normalize_heading_text(seg).lower() for seg in anchor.split("#") if seg.strip()]
    if not segments:
        return True

    norm_headings = [h.normalized.lower() for h in headings]
    if len(segments) == 1:
        return segments[0] in norm_headings

    # Nested heading chain: match segments in document order.
    pos = 0
    for seg in segments:
        found = False
        while pos < len(norm_headings):
            if norm_headings[pos] == seg:
                found = True
                pos += 1
                break
            pos += 1
        if not found:
            return False
    return True


def read_md_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


class StructureCache:
    """In-memory cache of parsed markdown headings & block IDs for read-only anchor checks."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[list[Heading], set[str], list[Wikilink]]] = {}

    def get(self, rel_posix: str, path: Path) -> tuple[list[Heading], set[str], list[Wikilink]] | None:
        if rel_posix in self._cache:
            return self._cache[rel_posix]
        text = read_md_safe(path)
        if text is None:
            return None
        parsed = parse_markdown_structure(text)
        self._cache[rel_posix] = parsed
        return parsed

    def get_from_text(self, rel_posix: str, text: str) -> tuple[list[Heading], set[str], list[Wikilink]]:
        cached = self._cache.get(rel_posix)
        if cached is not None:
            return cached
        parsed = parse_markdown_structure(text)
        self._cache[rel_posix] = parsed
        return parsed


def build_stem_index(scoped_files: dict[str, Path]) -> dict[str, list[str]]:
    by_stem: dict[str, list[str]] = {}
    for rel_posix in sorted(scoped_files.keys()):
        stem = Path(rel_posix).stem.lower()
        by_stem.setdefault(stem, []).append(rel_posix)
    return by_stem


def resolve_wikilink(
    guard: GuardState,
    source_rel: str,
    link: Wikilink,
    scoped_files: dict[str, Path],
    stem_index: dict[str, list[str]],
    cache: StructureCache,
) -> dict[str, Any]:
    """Resolve one wikilink safely without misclassifying out-of-scope basenames as dead links."""
    base_record = {
        "source": source_rel,
        "line": link.line_no,
        "raw": link.raw,
        "target": link.target,
        "anchor": link.anchor,
        "alias": link.alias,
        "is_embed": link.is_embed,
    }

    # Case 1: Same-file anchor (e.g., [[#Section]] or [[#^block-id]])
    if not link.target:
        src_path = scoped_files.get(source_rel) or (guard.vault_root / source_rel)
        parsed = cache.get(source_rel, src_path)
        if parsed is None:
            return {**base_record, "status": "unreadable_source"}
        headings, block_ids, _ = parsed
        if anchor_exists(link.anchor, headings, block_ids):
            return {**base_record, "status": "ok", "resolved": source_rel}
        return {**base_record, "status": "missing_anchor", "resolved": source_rel}

    target_norm = normalize_rel_input(link.target)
    suffix = Path(target_norm).suffix.lower()
    is_non_md_attachment = suffix in NON_MD_ATTACHMENT_SUFFIXES

    # Case 2: Path-qualified link (contains '/')
    if "/" in target_norm:
        if suffix == ".md":
            candidates = [target_norm]
        elif is_non_md_attachment:
            candidates = [target_norm, f"{target_norm}.md"]
        else:
            # Filenames may contain dots (e.g. "Opus 5.5", "CLAUDE.md+SOT", "skills.external_dirs")
            candidates = [f"{target_norm}.md", target_norm]
        last_block_reason: str | None = None
        for cand in candidates:
            if cand in scoped_files and not (os.name == "nt" and "~" in cand):
                # Already validated and collected as an existing file by the safe walk.
                full_path, rel_posix, reason = scoped_files[cand], cand, None
                cand_is_file = True
            else:
                full_path, rel_posix, reason = validate_vault_rel_path(guard, cand)
                cand_is_file = False
            if reason is not None:
                last_block_reason = reason
                continue
            assert full_path is not None and rel_posix is not None
            if cand_is_file or _is_validated_file(guard, full_path):
                if link.anchor and full_path.suffix.lower() == ".md":
                    parsed = cache.get(rel_posix, full_path)
                    if parsed is None:
                        return {**base_record, "status": "unreadable_target", "resolved": rel_posix}
                    headings, block_ids, _ = parsed
                    if not anchor_exists(link.anchor, headings, block_ids):
                        return {**base_record, "status": "missing_anchor", "resolved": rel_posix}
                return {**base_record, "status": "ok", "resolved": rel_posix}

        if last_block_reason == "frozen_archive_zone":
            return {**base_record, "status": "frozen_target_unchecked", "reason": last_block_reason}
        if last_block_reason is not None:
            return {**base_record, "status": "forbidden_target", "reason": last_block_reason}
        return {**base_record, "status": "broken_path"}

    # Case 3: Basename-only link (no '/')
    # Guard against credential filenames even in basename form.
    bn_forbidden = classify_forbidden_parts((target_norm,))
    if bn_forbidden is not None:
        return {**base_record, "status": "forbidden_target", "reason": bn_forbidden}

    if is_non_md_attachment:
        # Check same folder and direct 90 Attachments child safely (never full-vault scan).
        src_parent = Path(source_rel).parent.as_posix()
        direct_candidates = [
            f"{src_parent}/{target_norm}" if src_parent != "." else target_norm,
            f"90 Attachments/{target_norm}",
        ]
        for cand in direct_candidates:
            full_path, rel_posix, reason = validate_vault_rel_path(guard, cand)
            if reason is None and full_path is not None and _is_validated_file(guard, full_path):
                return {**base_record, "status": "ok", "resolved": rel_posix}
        return {
            **base_record,
            "status": "unverified_out_of_scope",
            "note": "附件未在当前范围或直属路径命中，未做全库遍历，不判死链",
        }

    target_stem = Path(target_norm).stem.lower() if suffix == ".md" else target_norm.lower()
    matches = list(stem_index.get(target_stem, []))

    # Also check sibling file in the exact same directory as source if not already in matches.
    src_parent = Path(source_rel).parent.as_posix()
    sibling_rel = (
        f"{src_parent}/{target_norm}"
        if suffix == ".md"
        else f"{src_parent}/{target_norm}.md"
    )
    if src_parent == ".":
        sibling_rel = target_norm if suffix == ".md" else f"{target_norm}.md"
    # If the source's folder was fully walked and no case-insensitive twin of the sibling was
    # collected, the sibling cannot exist as a readable, non-forbidden Markdown file: skip disk.
    sibling_known_absent = (
        src_parent in guard.walked_dirs and sibling_rel.lower() not in guard.walked_files_lower
    )
    if sibling_rel not in matches and not sibling_known_absent:
        sib_path, sib_norm, sib_reason = validate_vault_rel_path(guard, sibling_rel)
        if sib_reason is None and sib_path is not None and sib_norm is not None and _is_validated_file(guard, sib_path):
            matches.append(sib_norm)

    if len(matches) == 1:
        matched_rel = matches[0]
        matched_path = scoped_files.get(matched_rel) or (guard.vault_root / matched_rel)
        if link.anchor:
            parsed = cache.get(matched_rel, matched_path)
            if parsed is None:
                return {**base_record, "status": "unreadable_target", "resolved": matched_rel}
            headings, block_ids, _ = parsed
            if not anchor_exists(link.anchor, headings, block_ids):
                return {**base_record, "status": "missing_anchor", "resolved": matched_rel}
        return {**base_record, "status": "ok", "resolved": matched_rel}

    if len(matches) > 1:
        return {
            **base_record,
            "status": "ambiguous_duplicate",
            "matches": sorted(matches),
        }

    # Not matched within declared scope -> NEVER misclassify as dead link!
    return {
        **base_record,
        "status": "unverified_out_of_scope",
        "note": "仅含文件名的双链未在本次指定范围命中，未执行全库遍历，不伪判死链",
    }


def run_domains(guard: GuardState, areas_root: str) -> dict[str, Any]:
    """List only direct area directories and coded, independent vault-root directories."""
    areas_path, areas_rel, reason = validate_vault_rel_path(guard, areas_root)
    if reason or not areas_path or not areas_rel or not areas_path.is_dir():
        raise ValueError(f"领域目录无效或不可访问 {areas_root} ({reason or 'missing_directory'})")
    domains: list[dict[str, str]] = []
    codes: dict[str, list[str]] = {}
    for parent, prefix in ((areas_path, areas_rel + "/"), (guard.vault_root, "")):
        guard.scanned_scopes.append((prefix or "./") + " (仅一级目录名)")
        with os.scandir(parent) as entries:
            for entry in sorted(entries, key=lambda e: e.name.casefold()):
                name = entry.name
                match = DOMAIN_RE.fullmatch(name)
                # Never open unrelated root folders, even to look for an Index.
                if not prefix and (not match or name == areas_rel):
                    continue
                if name.startswith(".") or classify_forbidden_parts((name,)):
                    continue
                path = prefix + name
                if is_symlink_or_junction(Path(entry.path)):
                    guard.record_skip(path, "symlink_or_junction_blocked")
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                parts = match.groupdict() if match else {"name": name, "group": "", "code": ""}
                domains.append({"path": path, **parts})
                if parts["code"]:
                    codes.setdefault(parts["code"], []).append(path)
    return {"domains": domains, "code_conflicts": {k: v for k, v in codes.items() if len(v) > 1}}


def run_area_indexes(
    guard: GuardState, scoped_files: dict[str, Path], cache: StructureCache
) -> dict[str, Any]:
    """Check each requested directory's own Index. Semantic selections need not be exhaustive."""
    rows = []
    issues = []
    unverified = []
    stems = build_stem_index(scoped_files)
    for prefix in dict.fromkeys(guard.scanned_scopes):
        if not prefix.endswith("/"):
            issues.append({"path": prefix, "kind": "expected_directory"})
            continue
        folder = Path(prefix).name
        match = DOMAIN_RE.fullmatch(folder)
        label = match.group("name") if match else folder
        expected = prefix + f"!Index-{label}.md"
        members = [name for name in scoped_files if name.startswith(prefix)]
        candidates = sorted(
            name for name in members
            if name[len(prefix):].lower().startswith("!index-") and "/" not in name[len(prefix):]
        )
        row = {
            "path": prefix, "expected": expected, "indexes": candidates,
            "notes": len(members) - len(candidates), "dataview_blocks": 0, "links": 0,
        }
        rows.append(row)
        if candidates != [expected]:
            kind = "missing_index" if not candidates else (
                "multiple_indexes" if len(candidates) > 1 else "index_name_mismatch"
            )
            issues.append({"path": prefix, "kind": kind, "expected": expected, "found": candidates})
        for index in candidates:
            text = read_md_safe(scoped_files[index])
            if not text or not text.strip():
                issues.append({"path": index, "kind": "empty_or_unreadable_index"})
                continue
            # Counts are informational only. Never execute embedded queries or user code.
            row["dataview_blocks"] += len(DATAVIEW_RE.findall(text))
            links = cache.get_from_text(index, text)[2]
            row["links"] += len(links)
            for link in links:
                result = resolve_wikilink(guard, index, link, scoped_files, stems, cache)
                status = result["status"]
                if status in ("unverified_out_of_scope", "frozen_target_unchecked"):
                    unverified.append(result)
                elif status != "ok":
                    issues.append({"path": index, "kind": status, **result})
    return {"areas": rows, "issues": issues, "unverified_links": unverified}


def format_iso_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_changed_since(raw: str, now_ts: float | None = None) -> float:
    """Parse --changed-since value: ISO date/datetime or relative '<N>d'."""
    value = raw.strip()
    if not value:
        raise ValueError("--changed-since 参数不能为空")
    match = _DAYS_AGO_RE.fullmatch(value)
    if match:
        days = int(match.group(1))
        base = time.time() if now_ts is None else now_ts
        return base - days * 86400.0
    try:
        iso_str = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        dt = datetime.fromisoformat(iso_str)
    except ValueError as exc:
        raise ValueError(
            f"无法解析 --changed-since '{raw}'，请使用 ISO 日期（如 2026-12-01）或相对天数（如 7d）"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.timestamp()


def _get_file_mtime(guard: GuardState, rel_posix: str, path: Path) -> float | None:
    cached = guard._file_mtimes.get(rel_posix)
    if cached is not None:
        return cached
    try:
        mtime = os.lstat(path).st_mtime
    except OSError:
        return None
    guard._file_mtimes[rel_posix] = mtime
    return mtime


def run_links_headings(
    guard: GuardState,
    scoped_files: dict[str, Path],
    cache: StructureCache,
    *,
    changed_since_ts: float | None = None,
    changed_since_raw: str | None = None,
) -> dict[str, Any]:
    stem_index = build_stem_index(scoped_files)
    summary_counts: dict[str, int] = {
        "total_links": 0,
        "ok": 0,
        "broken_path": 0,
        "missing_anchor": 0,
        "ambiguous_duplicate": 0,
        "unverified_out_of_scope": 0,
        "frozen_target_unchecked": 0,
        "forbidden_target": 0,
    }
    link_issues: list[dict[str, Any]] = []
    unverified_links: list[dict[str, Any]] = []
    heading_issues: list[dict[str, Any]] = []
    checked_files = 0
    skipped_unchanged_files = 0

    for rel_posix in sorted(scoped_files.keys()):
        path = scoped_files[rel_posix]
        if changed_since_ts is not None:
            mtime = _get_file_mtime(guard, rel_posix, path)
            if mtime is not None and mtime <= changed_since_ts:
                skipped_unchanged_files += 1
                continue
        checked_files += 1
        parsed = cache.get(rel_posix, path)
        if parsed is None:
            guard.record_skip(rel_posix, "unreadable_file")
            continue
        headings, _, links = parsed

        # Heading lint checks
        file_stem_lower = Path(rel_posix).stem.lower()
        h1_lines: list[int] = []
        prev_level = 0
        for h in headings:
            if h.level == 1:
                h1_lines.append(h.line_no)
                if h.normalized.lower() == file_stem_lower:
                    heading_issues.append(
                        {
                            "file": rel_posix,
                            "line": h.line_no,
                            "kind": "h1_duplicates_filename",
                            "heading": h.raw_text,
                        }
                    )
            if prev_level > 0 and h.level > prev_level + 1:
                heading_issues.append(
                    {
                        "file": rel_posix,
                        "line": h.line_no,
                        "kind": "heading_level_skip",
                        "detail": f"H{prev_level} -> H{h.level}",
                        "heading": h.raw_text,
                    }
                )
            prev_level = h.level

        if len(h1_lines) > 1:
            heading_issues.append(
                {
                    "file": rel_posix,
                    "line": h1_lines[1],
                    "kind": "multiple_h1",
                    "lines": h1_lines,
                }
            )

        # Wikilink checks
        for link in links:
            res = resolve_wikilink(guard, rel_posix, link, scoped_files, stem_index, cache)
            status = res["status"]
            summary_counts["total_links"] += 1
            if status in summary_counts:
                summary_counts[status] += 1

            if status in ("broken_path", "missing_anchor", "ambiguous_duplicate", "forbidden_target"):
                link_issues.append(res)
            elif status in ("unverified_out_of_scope", "frozen_target_unchecked"):
                unverified_links.append(res)

    result: dict[str, Any] = {
        "summary": summary_counts,
        "link_issues": link_issues,
        "unverified_links": unverified_links,
        "heading_issues": heading_issues,
    }
    if changed_since_ts is not None:
        result["changed_since"] = {
            "input": changed_since_raw,
            "cutoff": format_iso_ts(changed_since_ts),
            "checked_files": checked_files,
            "skipped_unchanged_files": skipped_unchanged_files,
            "note": CHANGED_SINCE_NOTICE,
        }
    return result


def split_md_table_row(line: str) -> list[str]:
    """Split a Markdown table row while preserving escaped pipes (\\|)."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    cells: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in stripped:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    cells.append("".join(buf).strip())
    return cells


def is_table_separator(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c.strip()) for c in cells)


def run_raw_index(guard: GuardState) -> dict[str, Any]:
    """Reconcile 00-Inbox/Raw-Index.md against 00-Inbox/Raw/ without listing 00-Inbox/."""
    index_path, index_rel, index_reason = validate_vault_rel_path(guard, "00-Inbox/Raw-Index.md")
    raw_dir, raw_rel, raw_reason = validate_vault_rel_path(guard, "00-Inbox/Raw")

    if index_reason or raw_reason or index_path is None or raw_dir is None or index_rel is None or raw_rel is None:
        return {
            "status": "blocked",
            "index_reason": index_reason,
            "raw_reason": raw_reason,
        }

    if not index_path.is_file():
        return {"status": "missing_index_file", "path": index_rel}
    if not raw_dir.is_dir():
        return {"status": "missing_raw_dir", "path": raw_rel}

    guard.scanned_scopes.extend([index_rel, f"{raw_rel}/"])
    guard.record_scanned_file(index_rel)
    text = read_md_safe(index_path)
    if text is None:
        return {"status": "unreadable_index_file", "path": index_rel}

    raw_files_list = collect_markdown_files_in_dir(guard, raw_dir, raw_rel)
    raw_by_stem: dict[str, list[str]] = {}
    for rel_posix, _ in raw_files_list:
        guard.record_scanned_file(rel_posix)
        raw_by_stem.setdefault(Path(rel_posix).stem.lower(), []).append(rel_posix)

    declared_count: int | None = None
    table_entries: list[str] = []
    cluster_entries: list[str] = []
    current_section = ""
    in_fence = False

    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        h_match = HEADING_RE.match(line)
        if h_match and len(h_match.group("hashes")) == 2:
            current_section = normalize_heading_text(h_match.group("text"))
            continue

        if "统计" in current_section and line.strip().startswith("|"):
            cells = split_md_table_row(line)
            if len(cells) >= 2 and "笔记数量" in cells[0]:
                num_match = re.search(r"\d+", cells[1])
                if num_match:
                    declared_count = int(num_match.group(0))

        elif "完整文件清单" in current_section and line.strip().startswith("|"):
            cells = split_md_table_row(line)
            if len(cells) >= 1 and not is_table_separator(cells):
                for m in WIKILINK_RE.finditer(cells[0]):
                    wl = parse_single_wikilink(0, m)
                    if wl.target:
                        table_entries.append(wl.target)

        elif "按主题聚类" in current_section:
            lm = LIST_ITEM_RE.match(line)
            if lm:
                body = strip_inline_code(lm.group("body"))
                m = WIKILINK_RE.search(body)
                if m:
                    wl = parse_single_wikilink(0, m)
                    if wl.target:
                        cluster_entries.append(wl.target)

    def _entry_key(target: str) -> str:
        t = normalize_rel_input(target)
        return Path(t).stem.lower() if t.lower().endswith(".md") else Path(t).name.lower()

    table_keys: dict[str, list[str]] = {}
    for entry in table_entries:
        table_keys.setdefault(_entry_key(entry), []).append(entry)

    cluster_keys: set[str] = {_entry_key(e) for e in cluster_entries}
    raw_keys: set[str] = set(raw_by_stem.keys())

    duplicate_table_entries = sorted(k for k, vals in table_keys.items() if len(vals) > 1)
    unindexed_in_raw = sorted(
        path for stem, paths in raw_by_stem.items() if stem not in table_keys for path in paths
    )
    missing_in_raw = sorted(
        vals[0] for stem, vals in table_keys.items() if stem not in raw_keys
    )
    table_only_entries = sorted(
        vals[0] for stem, vals in table_keys.items() if stem not in cluster_keys
    )
    cluster_only_entries = sorted(
        e for e in cluster_entries if _entry_key(e) not in table_keys
    )

    count_mismatch = (
        declared_count is not None
        and (declared_count != len(table_entries) or declared_count != len(raw_files_list))
    )

    return {
        "status": "ok",
        "declared_count": declared_count,
        "table_entry_count": len(table_entries),
        "cluster_entry_count": len(cluster_entries),
        "raw_file_count": len(raw_files_list),
        "count_mismatch": count_mismatch,
        "unindexed_in_raw": unindexed_in_raw,
        "missing_in_raw": missing_in_raw,
        "duplicate_table_entries": duplicate_table_entries,
        "table_only_entries": table_only_entries,
        "cluster_only_entries": cluster_only_entries,
    }


def run_question_index(
    guard: GuardState,
    scoped_files: dict[str, Path],
    cache: StructureCache,
) -> dict[str, Any]:
    """Validate 00-Inbox/Question-Index.md 5-column table and column-5 links/anchors."""
    idx_path, idx_rel, idx_reason = validate_vault_rel_path(guard, "00-Inbox/Question-Index.md")
    if idx_reason or idx_path is None or idx_rel is None:
        return {"status": "blocked", "reason": idx_reason}
    if not idx_path.is_file():
        return {"status": "missing_index_file", "path": idx_rel}

    guard.scanned_scopes.append(idx_rel)
    guard.record_scanned_file(idx_rel)
    text = read_md_safe(idx_path)
    if text is None:
        return {"status": "unreadable_index_file", "path": idx_rel}

    merged_files = dict(scoped_files)
    merged_files[idx_rel] = idx_path
    stem_index = build_stem_index(merged_files)

    rows_checked = 0
    structure_issues: list[dict[str, Any]] = []
    link_issues: list[dict[str, Any]] = []
    unverified_links: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}

    in_table = False
    header_seen = False

    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped.startswith("|"):
            in_table = False
            continue
        cells = split_md_table_row(stripped)
        if not header_seen:
            if len(cells) >= 5 and cells[0].upper() == "ID":
                header_seen = True
                in_table = True
            continue
        if in_table and is_table_separator(cells):
            continue
        if not in_table:
            continue

        rows_checked += 1
        if len(cells) != 5:
            structure_issues.append(
                {
                    "line": line_no,
                    "kind": "column_count_mismatch",
                    "expected": 5,
                    "actual": len(cells),
                }
            )
            continue

        qid, _topic, _question, _context, note_cell = cells
        if not qid:
            structure_issues.append({"line": line_no, "kind": "empty_id"})
        elif qid in seen_ids:
            structure_issues.append(
                {
                    "line": line_no,
                    "kind": "duplicate_id",
                    "id": qid,
                    "first_line": seen_ids[qid],
                }
            )
        else:
            seen_ids[qid] = line_no

        cleaned_cell = strip_inline_code(note_cell)
        cell_links = [parse_single_wikilink(line_no, m) for m in WIKILINK_RE.finditer(cleaned_cell)]
        if not cell_links:
            structure_issues.append({"line": line_no, "id": qid, "kind": "missing_note_link"})
            continue

        for wl in cell_links:
            res = resolve_wikilink(guard, idx_rel, wl, merged_files, stem_index, cache)
            res["question_id"] = qid
            status = res["status"]
            if status in ("broken_path", "missing_anchor", "ambiguous_duplicate", "forbidden_target"):
                link_issues.append(res)
            elif status in ("unverified_out_of_scope", "frozen_target_unchecked"):
                unverified_links.append(res)

    return {
        "status": "ok",
        "rows_checked": rows_checked,
        "structure_issues": structure_issues,
        "link_issues": link_issues,
        "unverified_links": unverified_links,
    }


def run_duplicates(scoped_files: dict[str, Path]) -> dict[str, Any]:
    exact_groups: dict[str, list[str]] = {}
    near_groups: dict[str, list[str]] = {}

    for rel_posix in sorted(scoped_files.keys()):
        stem = Path(rel_posix).stem
        exact_key = stem.lower()
        exact_groups.setdefault(exact_key, []).append(rel_posix)

        near_key = NEAR_DUP_STRIP_RE.sub("", exact_key)
        if near_key:
            near_groups.setdefault(near_key, []).append(rel_posix)

    exact_duplicates = [
        {"stem": k, "files": v}
        for k, v in sorted(exact_groups.items())
        if len(v) > 1
    ]
    exact_sets = {tuple(sorted(g["files"])) for g in exact_duplicates}
    near_duplicates = [
        {"normalized_stem": k, "files": v}
        for k, v in sorted(near_groups.items())
        if len(v) > 1 and tuple(sorted(v)) not in exact_sets
    ]

    return {
        "exact_duplicates": exact_duplicates,
        "near_duplicates": near_duplicates,
        "note": "仅检查本次指定范围内的同名与近似名，未做全库扫描；同名不等同于必须合并",
    }


def run_moc_coverage(
    guard: GuardState,
    moc_args: list[str],
    scoped_files: dict[str, Path],
    cache: StructureCache,
) -> dict[str, Any]:
    moc_files: dict[str, Path] = {}
    for raw_moc in moc_args:
        full_path, rel_posix, reason = validate_vault_rel_path(guard, raw_moc)
        if reason is not None or full_path is None or rel_posix is None:
            guard.record_blocked_scope(raw_moc, reason or "invalid_moc")
            continue
        if not full_path.is_file():
            guard.record_blocked_scope(raw_moc, "moc_not_found")
            continue
        moc_files[rel_posix] = full_path
        guard.record_scanned_file(rel_posix)
        if rel_posix not in guard.scanned_scopes:
            guard.scanned_scopes.append(rel_posix)

    merged_files = dict(scoped_files)
    merged_files.update(moc_files)
    stem_index = build_stem_index(merged_files)

    covered_paths: set[str] = set()
    covered_stems: set[str] = set()
    bare_links: list[dict[str, Any]] = []
    moc_link_issues: list[dict[str, Any]] = []
    moc_unverified_links: list[dict[str, Any]] = []

    for moc_rel, moc_path in sorted(moc_files.items()):
        text = read_md_safe(moc_path)
        if text is None:
            guard.record_skip(moc_rel, "unreadable_moc")
            continue
        lines = text.splitlines()
        start_idx = strip_frontmatter_lines(lines)
        in_fence = False

        for idx in range(start_idx, len(lines)):
            line_no = idx + 1
            line = lines[idx]
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue

            cleaned = strip_inline_code(line)
            matches = list(WIKILINK_RE.finditer(cleaned))
            if not matches:
                continue

            # Check bare link on list items (missing positioning sentence).
            lm = LIST_ITEM_RE.match(cleaned)
            if lm:
                body = lm.group("body")
                remainder = WIKILINK_RE.sub("", body)
                remainder = re.sub(r"[\s\-—–:：|·•*`_~()（）\[\]]+", "", remainder)
                if len(remainder) < 2:
                    bare_links.append(
                        {
                            "moc": moc_rel,
                            "line": line_no,
                            "text": line.strip(),
                        }
                    )

            for m in matches:
                wl = parse_single_wikilink(line_no, m)
                res = resolve_wikilink(guard, moc_rel, wl, merged_files, stem_index, cache)
                status = res["status"]
                if status == "ok" and res.get("resolved"):
                    covered_paths.add(res["resolved"])
                elif status == "ambiguous_duplicate":
                    for matched_rel in res.get("matches", []):
                        covered_paths.add(matched_rel)
                    moc_link_issues.append(res)
                elif status in ("broken_path", "missing_anchor", "forbidden_target"):
                    moc_link_issues.append(res)
                elif status in ("unverified_out_of_scope", "frozen_target_unchecked"):
                    moc_unverified_links.append(res)

                if wl.target and "/" not in wl.target:
                    covered_stems.add(Path(wl.target).stem.lower())

    target_notes = [r for r in sorted(scoped_files.keys()) if r not in moc_files]
    covered = [
        r
        for r in target_notes
        if r in covered_paths or Path(r).stem.lower() in covered_stems
    ]
    uncovered = [r for r in target_notes if r not in covered]

    return {
        "mocs_checked": sorted(moc_files.keys()),
        "target_note_count": len(target_notes),
        "covered_count": len(covered),
        "uncovered_count": len(uncovered),
        "uncovered_notes": uncovered,
        "bare_links": bare_links,
        "moc_link_issues": moc_link_issues,
        "moc_unverified_links": moc_unverified_links,
        "note": "未挂载笔记孤立合法，不强求全部挂入 MOC",
    }


def load_move_mappings(
    map_args: list[str], map_file: str | None
) -> tuple[list[tuple[str, str]], list[str]]:
    mappings: list[tuple[str, str]] = []
    errors: list[str] = []

    for item in map_args:
        if "=" not in item:
            errors.append(f"invalid_map_format: {item}")
            continue
        old_raw, new_raw = item.split("=", 1)
        mappings.append((normalize_rel_input(old_raw), normalize_rel_input(new_raw)))

    if map_file:
        try:
            mf_path = Path(map_file).expanduser().absolute()
            if classify_forbidden_parts(mf_path.parts) or "40-archives" in {p.casefold() for p in mf_path.parts}:
                errors.append("map_file_protected_path")
            elif any(is_symlink_or_junction(p) for p in (*reversed(mf_path.parents), mf_path)):
                errors.append(f"map_file_symlink_blocked: {map_file}")
            else:
                data = json.loads(mf_path.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    for k, v in data.items():
                        mappings.append((normalize_rel_input(str(k)), normalize_rel_input(str(v))))
                elif isinstance(data, list):
                    for entry in data:
                        if isinstance(entry, dict) and "old" in entry and "new" in entry:
                            mappings.append(
                                (
                                    normalize_rel_input(str(entry["old"])),
                                    normalize_rel_input(str(entry["new"])),
                                )
                            )
                        else:
                            errors.append("invalid_map_file_entry")
                else:
                    errors.append("invalid_map_file_root")
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"map_file_read_error: {exc}")

    return mappings, errors


def link_matches_old_path(link_target: str, old_rel: str, new_rel: str) -> bool:
    if not link_target:
        return False
    norm = normalize_rel_input(link_target).lower()
    old_lower = old_rel.lower()
    old_no_ext = old_lower[:-3] if old_lower.endswith(".md") else old_lower
    if norm in (old_lower, old_no_ext):
        return True
    old_stem = Path(old_rel).stem.lower()
    new_stem = Path(new_rel).stem.lower()
    if "/" not in norm and old_stem != new_stem:
        norm_stem = norm[:-3] if norm.endswith(".md") else norm
        if norm_stem == old_stem:
            return True
    return False


def run_post_move(
    guard: GuardState,
    scoped_files: dict[str, Path],
    map_args: list[str],
    map_file: str | None,
    check_indexes: bool,
    cache: StructureCache,
) -> dict[str, Any]:
    mappings, map_errors = load_move_mappings(map_args, map_file)
    blocked_mappings: list[dict[str, str]] = []
    valid_mappings: list[tuple[str, str]] = []
    missing_new_paths: list[str] = []
    old_still_exists: list[str] = []
    moved_files_map: dict[str, Path] = {}

    for old_raw, new_raw in mappings:
        old_path, old_rel, old_reason = validate_vault_rel_path(guard, old_raw)
        new_path, new_rel, new_reason = validate_vault_rel_path(guard, new_raw)
        if old_reason is not None or old_rel is None:
            blocked_mappings.append({"old": old_raw, "new": new_raw, "reason": f"old:{old_reason}"})
            continue
        if new_reason is not None or new_rel is None or new_path is None:
            blocked_mappings.append({"old": old_raw, "new": new_raw, "reason": f"new:{new_reason}"})
            continue
        valid_mappings.append((old_rel, new_rel))
        if not new_path.is_file():
            missing_new_paths.append(new_rel)
        elif new_path.suffix.lower() == ".md":
            # Binary assets only require path verification. Do not parse as Markdown.
            moved_files_map[new_rel] = new_path
            guard.record_scanned_file(new_rel)
        if old_path is not None and old_path.exists():
            old_still_exists.append(old_rel)

    # Assemble files to check for residual old references.
    scan_set: dict[str, Path] = dict(scoped_files)
    scan_set.update(moved_files_map)

    index_files_checked: list[str] = []
    raw_idx_rel: str | None = None
    q_idx_rel: str | None = None
    if check_indexes:
        for idx_candidate in ("00-Inbox/Raw-Index.md", "00-Inbox/Question-Index.md"):
            p, rel, reason = validate_vault_rel_path(guard, idx_candidate)
            if reason is None and p is not None and rel is not None and p.is_file():
                scan_set[rel] = p
                guard.record_scanned_file(rel)
                index_files_checked.append(rel)
                if rel not in guard.scanned_scopes:
                    guard.scanned_scopes.append(rel)
                if rel.endswith("Raw-Index.md"):
                    raw_idx_rel = rel
                elif rel.endswith("Question-Index.md"):
                    q_idx_rel = rel

    residual_references: list[dict[str, Any]] = []
    raw_index_stale_entries: list[dict[str, Any]] = []
    question_index_stale_entries: list[dict[str, Any]] = []

    if valid_mappings:
        for rel_posix, path in sorted(scan_set.items()):
            parsed = cache.get(rel_posix, path)
            if parsed is None:
                continue
            _, _, links = parsed
            for wl in links:
                for old_rel, new_rel in valid_mappings:
                    if link_matches_old_path(wl.target, old_rel, new_rel):
                        rec = {
                            "file": rel_posix,
                            "line": wl.line_no,
                            "raw": wl.raw,
                            "old_path": old_rel,
                            "new_path": new_rel,
                        }
                        residual_references.append(rec)
                        if rel_posix == q_idx_rel:
                            question_index_stale_entries.append(rec)

                    # Special check: note moved OUT of 00-Inbox/Raw/ still listed in Raw-Index.md
                    if (
                        rel_posix == raw_idx_rel
                        and old_rel.lower().startswith("00-inbox/raw/")
                        and not new_rel.lower().startswith("00-inbox/raw/")
                    ):
                        target_stem = Path(normalize_rel_input(wl.target)).stem.lower()
                        if target_stem in (Path(old_rel).stem.lower(), Path(new_rel).stem.lower()):
                            raw_index_stale_entries.append(
                                {
                                    "file": rel_posix,
                                    "line": wl.line_no,
                                    "raw": wl.raw,
                                    "old_path": old_rel,
                                    "new_path": new_rel,
                                    "reason": "moved_out_of_raw_still_in_raw_index",
                                }
                            )

    # Verify links inside the moved destination files (or scoped files when no map given).
    verify_targets = moved_files_map if mappings else scoped_files
    stem_index = build_stem_index(scan_set)
    moved_file_link_issues: list[dict[str, Any]] = []
    moved_file_unverified: list[dict[str, Any]] = []

    for rel_posix, path in sorted(verify_targets.items()):
        parsed = cache.get(rel_posix, path)
        if parsed is None:
            continue
        _, _, links = parsed
        for wl in links:
            res = resolve_wikilink(guard, rel_posix, wl, scan_set, stem_index, cache)
            if res["status"] in ("broken_path", "missing_anchor", "ambiguous_duplicate", "forbidden_target"):
                moved_file_link_issues.append(res)
            elif res["status"] in ("unverified_out_of_scope", "frozen_target_unchecked"):
                moved_file_unverified.append(res)

    return {
        "mappings_checked": [{"old": o, "new": n} for o, n in valid_mappings],
        "map_errors": map_errors,
        "blocked_mappings": blocked_mappings,
        "indexes_checked": index_files_checked,
        "missing_new_paths": missing_new_paths,
        "old_still_exists": old_still_exists,
        "residual_references": residual_references,
        "raw_index_stale_entries": raw_index_stale_entries,
        "question_index_stale_entries": question_index_stale_entries,
        "moved_file_link_issues": moved_file_link_issues,
        "moved_file_unverified": moved_file_unverified,
    }


IMPACT_MD_RE = re.compile(
    r'(?P<embed>!?)\[(?P<label>(?:\\.|[^\[\]\\])*)\][ \t]*\('
    r'[ \t]*(?P<destination><[^>]+>|(?:\\.|[^()\s\\]|\([^()\r\n]*\))+)'
    r'''(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^()]*\)))?[ \t]*\)'''
)
IMPACT_MD_DEFINITION_RE = re.compile(
    r'^[ ]{0,3}\[(?P<label>[^\[\]]+)\]:[ \t]*(?P<destination><[^>]+>|\S+)'
)
IMPACT_BASE_RE = re.compile(
    r"""(?:\bfile\.(?P<field>path|name|basename|folder)\s*(?:==|!=)\s*"""
    r"""|\b(?P<call>(?:file\.)?inFolder|link|file|file\.path\.(?:startsWith|endsWith|contains))\s*\(\s*)"""
    r"""(?P<quote>["'])(?P<value>.*?)(?P=quote)"""
)
IMPACT_QUERY_RE = re.compile(r"^\s*(?:\x60{3,}|~{3,})(dataview(?:js)?|base)\b", re.I)
IMPACT_ALIAS_ITEM_RE = re.compile(r'''(?:^|,)[ \t]*(?:"([^"]*)"|'([^']*)'|([^,\[\]]+))''')
IMPACT_COMMENT_RE = re.compile(r"<!--|%%")


def decode_impact_destination(value: str) -> str:
    """Decode URI escapes without interpreting '+' as a space."""
    if "%" not in value:
        return value
    return _PCT_ENCODED_RE.sub(
        lambda match: bytes.fromhex(match[0].replace("%", "")).decode("utf-8", errors="replace"),
        value,
    )


def target_aliases(content: str) -> list[str]:
    lines = content.splitlines()
    end = strip_frontmatter_lines(lines)
    aliases = []
    for idx in range(1, end - 1):
        match = re.fullmatch(r"(?:aliases|alias):[ \t]*(.*)", lines[idx], re.I)
        if not match:
            continue
        value = match[1].strip()
        if value.startswith("[") and value.endswith("]"):
            for item in IMPACT_ALIAS_ITEM_RE.finditer(value[1:-1]):
                aliases.append(next(group for group in item.groups() if group is not None).strip())
        elif value and value not in ("null", "~"):
            aliases.append(value.strip("\"'"))
        else:
            for line in lines[idx + 1 : end - 1]:
                item = re.fullmatch(r"[ \t]*-[ \t]+(.+)", line)
                if not item:
                    break
                aliases.append(item[1].strip().strip("\"'"))
    return list(dict.fromkeys(alias for alias in aliases if alias))


def read_impact_targets(
    guard: GuardState, targets: list[str]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    snapshots = {}
    blocked = []
    for raw in targets:
        path, rel, reason = validate_vault_rel_path(guard, raw)
        if reason or path is None or rel is None:
            blocked.append({"target": raw, "reason": reason or "invalid_target"})
            continue
        if rel in snapshots:
            continue
        if not path.is_file():
            blocked.append({"target": raw, "reason": "target_not_found_or_not_file"})
            continue
        try:
            data = path.read_bytes()
        except OSError:
            blocked.append({"target": raw, "reason": "unreadable_target"})
            continue
        content = ""
        text_verified = False
        if path.suffix.lower() == ".md":
            try:
                content = data.decode("utf-8-sig")
                text_verified = True
            except UnicodeError:
                pass
        headings, block_ids, _ = parse_markdown_structure(content)
        snapshots[rel] = {
            "path": rel,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
            "aliases": target_aliases(content),
            "markdown_decoded": text_verified if path.suffix.lower() == ".md" else None,
            "headings": headings,
            "block_ids": block_ids,
        }
    return snapshots, blocked


def uncomment_impact_line(line: str, closing: str) -> tuple[str, str]:
    """Mask Obsidian and HTML comments while keeping the source column offsets."""
    start = 0
    while start < len(line):
        if not closing:
            match = IMPACT_COMMENT_RE.search(line, start)
            if not match:
                break
            start = match.start()
            end = match.end()
            closing = "-->" if match[0] == "<!--" else "%%"
        else:
            end = start
        close = line.find(closing, end)
        if close < 0:
            return line[:start] + " " * (len(line) - start), closing
        end = close + len(closing)
        line = line[:start] + " " * (end - start) + line[end:]
        start, closing = end, ""
    return line, closing


def impact_source_references(
    source: str, content: str, unverified: list[dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    """Yield static reference candidates with their original location and text."""
    is_base = Path(source).suffix.lower() == ".base"
    if is_base:
        unverified.append({"source": source, "line": 1, "reason": "base_queries_not_evaluated"})
    fence = ""
    closing_comment = ""
    lines = content.splitlines()
    frontmatter_end = 0 if is_base else strip_frontmatter_lines(lines)
    for line_no, line in enumerate(lines, 1):
        if not is_base:
            if (fence or not closing_comment) and ("```" in line or "~~~" in line):
                fence_match = FENCE_RE.match(line)
            else:
                fence_match = None
            if fence_match:
                token = fence_match["fence"]
                if not fence:
                    fence = token
                    if IMPACT_QUERY_RE.match(line):
                        unverified.append({"source": source, "line": line_no, "reason": "inline_query_not_evaluated"})
                elif token[0] == fence[0] and len(token) >= len(fence) and not line[fence_match.end():].strip():
                    fence = ""
                continue
            if fence:
                continue
            cleaned = strip_inline_code(line)
            if closing_comment or "<!--" in cleaned or "%%" in cleaned:
                cleaned, closing_comment = uncomment_impact_line(cleaned, closing_comment)
        else:
            cleaned = line.replace(r'\"', '"').replace(r"\'", "'")
            if cleaned.lstrip().startswith("#"):
                continue

        if "[[" in cleaned:
            for match in WIKILINK_RE.finditer(cleaned):
                if match.start() and cleaned[match.start() - 1] == "\\":
                    continue
                link = parse_single_wikilink(line_no, match)
                kind = "base_wikilink" if is_base else "wikilink"
                yield {
                    "source": source, "line": line_no, "raw": link.raw, "kind": kind,
                    "destination": decode_impact_destination(link.target),
                    "anchor": decode_impact_destination(link.anchor), "alias": link.alias,
                    "is_embed": link.is_embed, "frontmatter": line_no <= frontmatter_end,
                }

        if is_base:
            for match in IMPACT_BASE_RE.finditer(cleaned):
                selector = match["field"] or match["call"]
                yield {
                    "source": source, "line": line_no, "raw": line.strip(), "kind": "base_query",
                    "destination": decode_impact_destination(match["value"]),
                    "selector": selector, "anchor": "", "alias": "", "is_embed": False,
                }
            continue

        definition = IMPACT_MD_DEFINITION_RE.match(cleaned) if "]:" in cleaned else None
        matches = (
            [(match, "markdown") for match in IMPACT_MD_RE.finditer(cleaned)]
            if ("]" in cleaned and "(" in cleaned)
            else []
        )
        if definition:
            matches.append((definition, "markdown_definition"))
        for match, kind in matches:
            if match.start() and cleaned[match.start() - 1] == "\\":
                continue
            dest = match["destination"].removeprefix("<").removesuffix(">")
            if "\\" in dest:
                dest = _MD_ESC_RE.sub(r"\1", dest)
            if _URI_SCHEME_RE.match(dest):
                continue
            path, *anchors = _HASH_SPLIT_RE.split(dest, maxsplit=1) if "#" in dest else (dest,)
            yield {
                "source": source, "line": line_no, "raw": match[0], "kind": kind,
                "destination": decode_impact_destination(path.replace(r"\#", "#")),
                "anchor": decode_impact_destination(anchors[0]) if anchors else "", "alias": match["label"],
                "is_embed": match.groupdict().get("embed") == "!", "frontmatter": line_no <= frontmatter_end,
            }


def impact_path_options(reference: dict[str, Any]) -> list[tuple[str, str]]:
    """Construct lexical path candidates without probing outside the declared scope."""
    dest = reference["destination"].strip().replace("\\", "/")
    source = reference["source"]
    wiki = reference["kind"] in ("wikilink", "base_wikilink")
    if not dest:
        return [(source.casefold(), "same_file_anchor")] if reference["anchor"] else []
    if ":" in dest or dest.startswith("//"):
        return []
    parts = tuple(part for part in dest.lstrip("/").split("/") if part and part not in (".", ".."))
    if classify_forbidden_parts(parts):
        return []
    if dest.startswith("/"):
        opts = [(dest.lstrip("/"), "vault_path")]
    elif dest.startswith(("./", "../")) or not wiki and reference["kind"].startswith("markdown"):
        opts = [(posixpath.join(posixpath.dirname(source), dest), "source_relative_path")]
        if "/" in dest and not dest.startswith(("./", "../")):
            opts.append((dest, "possible_vault_path"))
    else:
        opts = [(dest, "vault_path")]
    normalized = []
    for path, match_kind in opts:
        path = posixpath.normpath(path)
        if path in (".", "..") or path.startswith("../") or classify_forbidden_parts(tuple(path.split("/"))):
            continue
        normalized.append((path.casefold(), match_kind))
    return normalized


def impact_match_kind(
    reference: dict[str, Any], candidate: str, aliases: list[str], options: list[tuple[str, str]]
) -> str | None:
    dest = reference["destination"].strip().replace("\\", "/").casefold()
    path = candidate.casefold()
    md_path = path.removesuffix(".md")
    wiki = reference["kind"] in ("wikilink", "base_wikilink")
    selector = reference.get("selector")
    if selector in ("inFolder", "file.inFolder", "folder"):
        folder = dest.rstrip("/")
        parent = posixpath.dirname(path)
        if parent == folder or (selector != "folder" and parent.startswith(folder + "/")):
            return "base_folder_candidate"
        return None
    if selector in ("name", "basename"):
        if dest == posixpath.basename(path if selector == "name" else md_path):
            return "base_name_candidate"
        return None
    if selector in ("file.path.startsWith", "file.path.endsWith", "file.path.contains"):
        comparison = {
            "file.path.startsWith": path.startswith,
            "file.path.endsWith": path.endswith,
            "file.path.contains": path.__contains__,
        }[selector]
        return "base_path_candidate" if dest and comparison(dest) else None
    if (wiki or selector == "link") and dest and "/" not in dest:
        if dest in (posixpath.basename(path), posixpath.basename(md_path)):
            return "basename_candidate"
        if dest in {alias.casefold() for alias in aliases}:
            return "frontmatter_alias_candidate"
        return None
    for value, match_kind in options:
        if value == path or ((wiki or selector == "link") and value == md_path):
            return match_kind
    if wiki and options and "/" in dest and not dest.startswith(("/", "./", "../")):
        if path.endswith("/" + dest) or md_path.endswith("/" + dest):
            return "path_suffix_candidate"
    return None


def impact_anchor_status(reference: dict[str, Any], target: dict[str, Any]) -> str:
    anchor = reference["anchor"]
    if not anchor:
        return "no_anchor"
    if not target["markdown_decoded"]:
        return "anchor_not_verified"
    headings, block_ids = target["headings"], target["block_ids"]
    if reference["kind"].startswith("markdown"):
        if anchor_exists(anchor, headings, block_ids):
            return "anchor_found"
        if any(
            re.sub(r"[^\w -]", "", heading.normalized.lower()).replace(" ", "-") == anchor.lower()
            for heading in headings
        ):
            return "possible_heading_slug"
        return "anchor_not_verified"
    return "anchor_found" if anchor_exists(anchor, headings, block_ids) else "anchor_not_found_by_static_parser"


def run_impact(
    guard: GuardState, sources: dict[str, Path], raw_targets: list[str], *, scope_available: bool
) -> dict[str, Any]:
    targets, blocked = read_impact_targets(guard, raw_targets)
    verified_sources = []
    references = []
    unverified = []
    candidates = dict.fromkeys((*sources, *targets))
    scoped_aliases = {}
    for source in sorted(sources) if targets and scope_available else ():
        if source in guard._validated_files and not (os.name == "nt" and "~" in source):
            path = sources[source]
        else:
            path, _, reason = validate_vault_rel_path(guard, source)
            if reason or path is None or not _is_validated_file(guard, path):
                guard.record_skip(source, reason or "source_not_found_or_not_file")
                continue
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            guard.record_skip(source, "unreadable_source")
            continue
        verified_sources.append(source)
        if source not in targets and path.suffix.lower() == ".md":
            aliases = target_aliases(content)
            if aliases:
                scoped_aliases[source] = aliases
        for reference in impact_source_references(source, content, unverified):
            options = impact_path_options(reference)
            matches = {}
            for rel, target in targets.items():
                match = impact_match_kind(reference, rel, target["aliases"], options)
                if match:
                    matches[rel] = match
            if matches:
                references.append((reference, options, matches))

    findings = []
    for reference, options, matches in references:
        known_matches = set(matches)
        if reference["kind"] != "base_query":
            known_matches.update(
                candidate for candidate in candidates if candidate not in matches
                and impact_match_kind(reference, candidate, scoped_aliases.get(candidate, []), options)
            )
        for rel, match_kind in matches.items():
            status = "explicit_reference"
            if len(known_matches) > 1:
                status = "ambiguous_within_known_paths"
            elif reference["kind"] in ("base_query", "base_wikilink", "markdown_definition"):
                status = "static_mention_unverified"
            elif match_kind.endswith("_candidate") or match_kind == "possible_vault_path":
                status = "resolution_unverified"
            elif reference["frontmatter"]:
                status = "static_mention_unverified"
            findings.append({
                **reference, "target": rel, "match_kind": match_kind, "status": status,
                "known_matches": sorted(known_matches),
                "anchor_status": impact_anchor_status(reference, targets[rel]),
            })

    return {
        "targets": [
            {key: value for key, value in target.items() if key not in ("headings", "block_ids")}
            for target in targets.values()
        ],
        "blocked_targets": blocked,
        "sources_checked": verified_sources,
        "references": findings,
        "unverified_sources": unverified,
        "limitations": [
            "只读显式来源范围内的 .md 和 .base。范围外、被拦截、跳过及读取失败的来源未核实。",
            "纯文件名、别名、路径后缀及部分库根写法只列候选。未查范围外同名、别名或 Obsidian 的实时链接解析。",
            "Markdown 检查单行内联链接、图片和引用式定义。没有追踪引用式定义的使用位置，也没有解析 HTML、插件链接或完整 Markdown / YAML 语法。",
            "查询只报告简单双链、.base 中的字面路径或名称比较、路径字符串匹配与 inFolder/link/file 调用。未执行 Dataview、Bases、内联查询或其他动态代码。",
            "锚点依据识别到的 ATX 标题、块标记和常见标题 slug。目标哈希是各文件在读取时的 SHA-256，供复核其字节变化。",
        ],
    }



def _scan_capture_pending(text: str) -> list[dict[str, Any]]:
    """Find non-fenced lines containing 待并入 or 待升级 in a dialogue capture file."""
    lines = text.splitlines()
    start_idx = strip_frontmatter_lines(lines)
    pending: list[dict[str, Any]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx in range(start_idx, len(lines)):
        line_no = idx + 1
        line = lines[idx]
        if "```" in line or "~~~" in line:
            fence_match = FENCE_RE.match(line)
            if fence_match:
                token = fence_match.group("fence")
                if not in_fence:
                    in_fence = True
                    fence_char = token[0]
                    fence_len = len(token)
                elif token[0] == fence_char and len(token) >= fence_len:
                    in_fence = False
                continue
        if in_fence:
            continue
        markers = [m for m in CAPTURE_PENDING_MARKERS if m in line]
        if markers:
            pending.append({"line": line_no, "markers": markers, "text": line.strip()})
    return pending


def run_inbox_queue(guard: GuardState, *, now_ts: float | None = None) -> dict[str, Any]:
    """Read-only inventory of Raw aging, pending dialogue captures, and top-level project staleness."""
    now = time.time() if now_ts is None else now_ts

    # 1. 00-Inbox/Raw/ file aging by mtime
    raw_files: list[dict[str, Any]] = []
    raw_status = "ok"
    raw_dir, raw_rel, raw_reason = validate_vault_rel_path(guard, "00-Inbox/Raw")
    if raw_reason or raw_dir is None or raw_rel is None:
        raw_status = f"blocked:{raw_reason or 'invalid'}"
    elif not raw_dir.is_dir():
        raw_status = "missing"
    else:
        guard.scanned_scopes.append(f"{raw_rel}/")

        def _walk_raw(cur_dir: Path, cur_rel: str) -> None:
            try:
                with os.scandir(cur_dir) as it:
                    entries = sorted(it, key=lambda e: e.name.lower())
            except OSError:
                guard.record_skip(cur_rel, "unreadable_directory")
                return
            for entry in entries:
                child_rel = f"{cur_rel}/{entry.name}"
                forbidden = classify_forbidden_parts(tuple(child_rel.split("/")))
                if forbidden is not None:
                    guard.record_skip(child_rel, forbidden)
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    is_link = stat_link_info(st)[0]
                except OSError:
                    st = None
                    is_link = is_symlink_or_junction(Path(entry.path))
                if is_link:
                    guard.record_skip(child_rel, "symlink_or_junction_blocked")
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        _walk_raw(Path(entry.path), child_rel)
                    elif entry.is_file(follow_symlinks=False):
                        mtime = st.st_mtime if st is not None else os.lstat(entry.path).st_mtime
                        age_days = round(max(0.0, (now - mtime) / 86400.0), 1)
                        raw_files.append(
                            {
                                "path": child_rel,
                                "mtime": format_iso_ts(mtime),
                                "age_days": age_days,
                            }
                        )
                        if entry.name.lower().endswith(".md"):
                            guard.record_scanned_file(child_rel)
                except OSError:
                    guard.record_skip(child_rel, "unreadable_entry")

        _walk_raw(raw_dir, raw_rel)
        raw_files.sort(key=lambda item: (-item["age_days"], item["path"]))

    # 2. 00-Inbox/ root *交流捕获.md pending markers (待并入 / 待升级)
    capture_files_scanned = 0
    capture_pending_files: list[dict[str, Any]] = []
    capture_total_pending = 0
    capture_status = "ok"
    inbox_dir, inbox_rel, inbox_reason = validate_vault_rel_path(guard, "00-Inbox")
    if inbox_reason or inbox_dir is None or inbox_rel is None:
        capture_status = f"blocked:{inbox_reason or 'invalid'}"
    elif not inbox_dir.is_dir():
        capture_status = "missing"
    else:
        guard.scanned_scopes.append(f"{inbox_rel}/ (仅根层 *交流捕获.md)")
        try:
            with os.scandir(inbox_dir) as it:
                inbox_entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            guard.record_skip(inbox_rel, "unreadable_directory")
            inbox_entries = []
        for entry in inbox_entries:
            child_rel = f"{inbox_rel}/{entry.name}"
            forbidden = classify_forbidden_parts(tuple(child_rel.split("/")))
            if forbidden is not None:
                guard.record_skip(child_rel, forbidden)
                continue
            try:
                is_link = stat_link_info(entry.stat(follow_symlinks=False))[0]
            except OSError:
                is_link = is_symlink_or_junction(Path(entry.path))
            if is_link:
                guard.record_skip(child_rel, "symlink_or_junction_blocked")
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                guard.record_skip(child_rel, "unreadable_entry")
                continue
            if not entry.name.endswith("交流捕获.md"):
                continue
            capture_files_scanned += 1
            guard.record_scanned_file(child_rel)
            text = read_md_safe(Path(entry.path))
            if text is None:
                guard.record_skip(child_rel, "unreadable_file")
                continue
            pending_entries = _scan_capture_pending(text)
            if pending_entries:
                capture_total_pending += len(pending_entries)
                capture_pending_files.append(
                    {
                        "path": child_rel,
                        "count": len(pending_entries),
                        "lines": [item["line"] for item in pending_entries],
                        "entries": pending_entries,
                    }
                )

    # 3. 10-Projects/ top-level subdirectories latest mtime and stale days
    projects: list[dict[str, Any]] = []
    projects_status = "ok"
    proj_dir, proj_rel, proj_reason = validate_vault_rel_path(guard, "10-Projects")
    if proj_reason or proj_dir is None or proj_rel is None:
        projects_status = f"blocked:{proj_reason or 'invalid'}"
    elif not proj_dir.is_dir():
        projects_status = "missing"
    else:
        guard.scanned_scopes.append(f"{proj_rel}/ (仅一级子目录)")
        try:
            with os.scandir(proj_dir) as it:
                proj_entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            guard.record_skip(proj_rel, "unreadable_directory")
            proj_entries = []
        for entry in proj_entries:
            child_rel = f"{proj_rel}/{entry.name}"
            forbidden = classify_forbidden_parts(tuple(child_rel.split("/")))
            if forbidden is not None:
                guard.record_skip(child_rel, forbidden)
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                is_link = stat_link_info(st)[0]
            except OSError:
                st = None
                is_link = is_symlink_or_junction(Path(entry.path))
            if is_link:
                guard.record_skip(child_rel, "symlink_or_junction_blocked")
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                guard.record_skip(child_rel, "unreadable_entry")
                continue

            latest_mtime = st.st_mtime if st is not None else os.lstat(entry.path).st_mtime
            file_count = 0

            def _scan_proj_meta(cur_dir: Path, cur_rel: str) -> None:
                nonlocal latest_mtime, file_count
                try:
                    with os.scandir(cur_dir) as sub_it:
                        sub_entries = list(sub_it)
                except OSError:
                    guard.record_skip(cur_rel, "unreadable_directory")
                    return
                for sub in sub_entries:
                    sub_rel = f"{cur_rel}/{sub.name}"
                    sub_forbidden = classify_forbidden_parts(tuple(sub_rel.split("/")))
                    if sub_forbidden is not None:
                        guard.record_skip(sub_rel, sub_forbidden)
                        continue
                    try:
                        sub_st = sub.stat(follow_symlinks=False)
                        sub_is_link = stat_link_info(sub_st)[0]
                    except OSError:
                        sub_st = None
                        sub_is_link = is_symlink_or_junction(Path(sub.path))
                    if sub_is_link:
                        guard.record_skip(sub_rel, "symlink_or_junction_blocked")
                        continue
                    try:
                        if sub.is_dir(follow_symlinks=False):
                            if sub_st is not None and sub_st.st_mtime > latest_mtime:
                                latest_mtime = sub_st.st_mtime
                            _scan_proj_meta(Path(sub.path), sub_rel)
                        elif sub.is_file(follow_symlinks=False):
                            file_count += 1
                            sub_mtime = sub_st.st_mtime if sub_st is not None else os.lstat(sub.path).st_mtime
                            if sub_mtime > latest_mtime:
                                latest_mtime = sub_mtime
                    except OSError:
                        guard.record_skip(sub_rel, "unreadable_entry")

            _scan_proj_meta(Path(entry.path), child_rel)
            stale_days = round(max(0.0, (now - latest_mtime) / 86400.0), 1)
            projects.append(
                {
                    "path": child_rel,
                    "name": entry.name,
                    "last_modified": format_iso_ts(latest_mtime),
                    "stale_days": stale_days,
                    "file_count": file_count,
                }
            )
        projects.sort(key=lambda item: (-item["stale_days"], item["path"]))

    return {
        "as_of": format_iso_ts(now),
        "raw_queue": {
            "status": raw_status,
            "file_count": len(raw_files),
            "files": raw_files,
        },
        "capture_pending": {
            "status": capture_status,
            "files_scanned": capture_files_scanned,
            "total_pending_count": capture_total_pending,
            "files": capture_pending_files,
        },
        "projects": {
            "status": projects_status,
            "dir_count": len(projects),
            "dirs": projects,
        },
    }


def compact_report(report: dict[str, Any]) -> dict[str, Any]:
    """Return a compact copy keeping statistics and confirmed issues while omitting long unverified lists."""
    results = report["results"]
    compact_results: dict[str, Any] = {}
    for key, val in results.items():
        if key == "links-headings":
            item = {k: v for k, v in val.items() if k != "unverified_links"}
            item["unverified_links_count"] = len(val["unverified_links"])
            compact_results[key] = item
        elif key == "area-index":
            item = {k: v for k, v in val.items() if k != "unverified_links"}
            item["unverified_links_count"] = len(val["unverified_links"])
            compact_results[key] = item
        elif key == "question-index":
            item = {k: v for k, v in val.items() if k != "unverified_links"}
            if "unverified_links" in val:
                item["unverified_links_count"] = len(val["unverified_links"])
            compact_results[key] = item
        elif key == "duplicates":
            item = {k: v for k, v in val.items() if k != "near_duplicates"}
            item["near_duplicates_count"] = len(val["near_duplicates"])
            compact_results[key] = item
        elif key == "moc-coverage":
            item = {k: v for k, v in val.items() if k not in ("uncovered_notes", "moc_unverified_links")}
            item["moc_unverified_links_count"] = len(val["moc_unverified_links"])
            compact_results[key] = item
        elif key == "post-move":
            item = {k: v for k, v in val.items() if k != "moved_file_unverified"}
            item["moved_file_unverified_count"] = len(val["moved_file_unverified"])
            compact_results[key] = item
        elif key == "impact":
            item = {k: v for k, v in val.items() if k not in ("sources_checked", "unverified_sources")}
            item["sources_checked_count"] = len(val["sources_checked"])
            item["unverified_sources_count"] = len(val["unverified_sources"])
            compact_results[key] = item
        elif key == "inbox-queue":
            cap = val["capture_pending"]
            compact_cap = {
                **cap,
                "files": [
                    {"path": f["path"], "count": f["count"], "lines": f["lines"]}
                    for f in cap["files"]
                ],
            }
            compact_results[key] = {**val, "capture_pending": compact_cap}
        else:
            compact_results[key] = val
    return {**report, "compact": True, "results": compact_results}


def has_confirmed_issues(results: dict[str, Any]) -> bool:
    if results.get("domains", {}).get("code_conflicts") or results.get("area-index", {}).get("issues"):
        return True
    lh = results.get("links-headings")
    if lh and (lh["link_issues"] or lh["heading_issues"]):
        return True
    ri = results.get("raw-index")
    if ri and ri.get("status") == "ok" and (
        ri["count_mismatch"]
        or ri["unindexed_in_raw"]
        or ri["missing_in_raw"]
        or ri["duplicate_table_entries"]
        or ri["table_only_entries"]
        or ri["cluster_only_entries"]
    ):
        return True
    qi = results.get("question-index")
    if qi and qi.get("status") == "ok" and (qi["structure_issues"] or qi["link_issues"]):
        return True
    dup = results.get("duplicates")
    if dup and dup["exact_duplicates"]:
        return True
    mc = results.get("moc-coverage")
    if mc and (mc["bare_links"] or mc["moc_link_issues"]):
        return True
    pm = results.get("post-move")
    if pm and (
        pm["map_errors"]
        or pm["blocked_mappings"]
        or pm["missing_new_paths"]
        or pm["residual_references"]
        or pm["raw_index_stale_entries"]
        or pm["question_index_stale_entries"]
        or pm["moved_file_link_issues"]
    ):
        return True
    return False


def format_text_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 只读结构检查报告")
    lines.append("")
    lines.append("## 检查范围")
    lines.append(f"- 执行检查：`{', '.join(report['checks_run'])}`")
    if report["scope_checked"]:
        lines.append(f"- 已检路径（{len(report['scope_checked'])} 项）：{', '.join(f'`{s}`' for s in report['scope_checked'])}")
    else:
        lines.append("- 已检路径：无")
    lines.append(f"- 扫描 Markdown 文件数：{report['scanned_file_count']}")
    lines.append("")

    lines.append("## 未检项与跳过说明")
    unch = report["unchecked"]
    lines.append(f"- 默认排除禁区：`{', '.join(unch['forbidden_zones_excluded'])}`")
    lines.append(f"- 默认排除冻结区：`{', '.join(unch['frozen_zones_excluded'])}`")
    lines.append(f"- 范围说明：{unch['out_of_scope_notice']}")
    if unch["blocked_scopes"]:
        lines.append("- 被拒绝的范围参数：")
        for item in unch["blocked_scopes"]:
            lines.append(f"  - `{item['scope']}`（原因：`{item['reason']}`）")
    if unch["skipped_entries"]:
        lines.append("- 扫描过程中跳过的条目：")
        for item in unch["skipped_entries"]:
            lines.append(f"  - `{item['path']}`（原因：`{item['reason']}`）")
    lines.append("")

    lines.append("## 检查结果")
    results = report["results"]
    compact = bool(report.get("compact"))

    if "domains" in results:
        discovery = results["domains"]
        lines.append("### 领域发现 (仅目录名)")
        for item in discovery["domains"]:
            code = f"{item['group']}-{item['code']}" if item["code"] else "无标识"
            lines.append(f"- {code}  {item['path']}")
        for code, paths in discovery["code_conflicts"].items():
            lines.append(f"- 领域标识冲突 {code}  {', '.join(paths)}")
        lines.append("")

    if "area-index" in results:
        indexes = results["area-index"]
        lines.append("### 领域索引检查 (未执行 Dataview)")
        for row in indexes["areas"]:
            lines.append(
                f"- {row['expected']}  笔记 {row['notes']} 篇，静态双链 {row['links']} 条，"
                f"查询块 {row['dataview_blocks']} 个"
            )
        for item in indexes["issues"]:
            detail = item.get("raw") or ", ".join(item.get("found", []))
            lines.append(f"- {item['kind']}  {item['path']}  {detail}")
        if compact:
            uv_count = indexes.get("unverified_links_count", 0)
            if uv_count:
                lines.append(f"- 范围外/冻结区未核验链接：{uv_count} 条（--compact 已省略明细）")
        else:
            for item in indexes["unverified_links"]:
                lines.append(f"- 未核验 {item['source']}  {item['raw']} ({item['status']})")
        lines.append("")

    if "links-headings" in results:
        lh = results["links-headings"]
        s = lh["summary"]
        lines.append("### 双链与标题检查 (`links-headings`)")
        if "changed_since" in lh:
            cs = lh["changed_since"]
            lines.append(
                f"- 增量筛选（`--changed-since {cs['input']}`，晚于 `{cs['cutoff']}`）："
                f"已检 {cs['checked_files']} 篇，跳过未变更 {cs['skipped_unchanged_files']} 篇（stem 索引仍基于完整范围）"
            )
            lines.append(f"- 验收提醒：{cs['note']}")
        lines.append(
            f"- 链接统计：共 {s['total_links']} 条（通过 {s['ok']}，显式路径缺失 {s['broken_path']}，"
            f"锚点缺失 {s['missing_anchor']}，同名歧义 {s['ambiguous_duplicate']}，"
            f"范围外未核验 {s['unverified_out_of_scope']}，冻结区未检 {s['frozen_target_unchecked']}，"
            f"禁区目标 {s['forbidden_target']}）"
        )
        if not lh["link_issues"]:
            lines.append("- 链接问题：✅ 无已确认错误")
        else:
            lines.append("- 已确认链接问题：")
            for item in lh["link_issues"]:
                lines.append(f"  - `{item['source']}`:{item['line']} `{item['raw']}` → `{item['status']}`")
        if not compact and lh.get("unverified_links"):
            lines.append(f"- 范围外/冻结区未核验链接（不判死链，共 {len(lh['unverified_links'])} 条）：")
            for item in lh["unverified_links"][:20]:
                lines.append(f"  - `{item['source']}`:{item['line']} `{item['raw']}` → `{item['status']}`")
            if len(lh["unverified_links"]) > 20:
                lines.append(f"  - …其余 {len(lh['unverified_links']) - 20} 条见 JSON 输出")
        if not lh["heading_issues"]:
            lines.append("- 标题结构：✅ 无异常")
        else:
            lines.append("- 标题结构提醒：")
            for item in lh["heading_issues"]:
                extra = f" ({item.get('detail') or item.get('heading', '')})"
                lines.append(f"  - `{item['file']}`:{item['line']} `{item['kind']}`{extra}")
        lines.append("")

    if "raw-index" in results:
        ri = results["raw-index"]
        lines.append("### Raw-Index 对账 (`raw-index`)")
        if ri.get("status") != "ok":
            lines.append(f"- 状态：`{ri.get('status')}`")
        else:
            lines.append(
                f"- 计数：声明 {ri['declared_count']} / 清单表 {ri['table_entry_count']} / "
                f"主题聚类 {ri['cluster_entry_count']} / `Raw/` 实存 {ri['raw_file_count']}"
            )
            if not (
                ri["count_mismatch"]
                or ri["unindexed_in_raw"]
                or ri["missing_in_raw"]
                or ri["duplicate_table_entries"]
                or ri["table_only_entries"]
                or ri["cluster_only_entries"]
            ):
                lines.append("- 对账结论：✅ 一致")
            else:
                if ri["count_mismatch"]:
                    lines.append("- 计数不一致：统计表数值与实存或清单行数不符")
                if ri["unindexed_in_raw"]:
                    lines.append(f"- `Raw/` 中未入表：{', '.join(f'`{x}`' for x in ri['unindexed_in_raw'])}")
                if ri["missing_in_raw"]:
                    lines.append(f"- 表中有但 `Raw/` 未找到（可能已迁出）：{', '.join(f'`{x}`' for x in ri['missing_in_raw'])}")
                if ri["duplicate_table_entries"]:
                    lines.append(f"- 清单表重复项：{', '.join(f'`{x}`' for x in ri['duplicate_table_entries'])}")
                if ri["table_only_entries"]:
                    lines.append(f"- 在清单表但缺主题聚类：{', '.join(f'`{x}`' for x in ri['table_only_entries'])}")
                if ri["cluster_only_entries"]:
                    lines.append(f"- 在主题聚类但缺清单表：{', '.join(f'`{x}`' for x in ri['cluster_only_entries'])}")
        lines.append("")

    if "question-index" in results:
        qi = results["question-index"]
        lines.append("### 问题表链接检查 (`question-index`)")
        if qi.get("status") != "ok":
            lines.append(f"- 状态：`{qi.get('status')}`")
        else:
            lines.append(f"- 已检行数：{qi['rows_checked']}")
            if not qi["structure_issues"] and not qi["link_issues"]:
                lines.append("- 校验结果：✅ 表结构与显式链接/锚点正常")
            else:
                for item in qi["structure_issues"]:
                    lines.append(f"  - 结构问题 第 {item['line']} 行：`{item['kind']}`")
                for item in qi["link_issues"]:
                    lines.append(
                        f"  - 链接问题 `{item.get('question_id', '')}` 第 {item['line']} 行 `{item['raw']}` → `{item['status']}`"
                    )
            qi_uv = qi["unverified_links_count"] if compact else len(qi["unverified_links"])
            if qi_uv:
                lines.append(f"- 范围外/冻结区未核验链接：{qi_uv} 条（不判死链）")
        lines.append("")

    if "duplicates" in results:
        dup = results["duplicates"]
        lines.append("### 同名检查 (`duplicates`)")
        if compact:
            near_cnt = dup.get("near_duplicates_count", 0)
            if not dup["exact_duplicates"] and not near_cnt:
                lines.append("- 结果：✅ 指定范围内无同名或近似名")
            else:
                for g in dup["exact_duplicates"]:
                    lines.append(f"- 精确同名 `{g['stem']}`：{', '.join(f'`{f}`' for f in g['files'])}")
                if near_cnt:
                    lines.append(f"- 近似名组数：{near_cnt} 组（--compact 已省略明细）")
        else:
            if not dup["exact_duplicates"] and not dup["near_duplicates"]:
                lines.append("- 结果：✅ 指定范围内无同名或近似名")
            else:
                for g in dup["exact_duplicates"]:
                    lines.append(f"- 精确同名 `{g['stem']}`：{', '.join(f'`{f}`' for f in g['files'])}")
                for g in dup["near_duplicates"]:
                    lines.append(f"- 近似名 `{g['normalized_stem']}`：{', '.join(f'`{f}`' for f in g['files'])}")
        lines.append("")

    if "moc-coverage" in results:
        mc = results["moc-coverage"]
        lines.append("### MOC 覆盖检查 (`moc-coverage`)")
        lines.append(
            f"- 覆盖情况：{mc['covered_count']} / {mc['target_note_count']}（未挂载 {mc['uncovered_count']}；孤立合法，仅供按需参考）"
        )
        if not compact and mc.get("uncovered_notes"):
            lines.append(f"- 未挂载笔记：{', '.join(f'`{x}`' for x in mc['uncovered_notes'])}")
        if not mc["bare_links"]:
            lines.append("- 定位句检查：✅ 无裸链")
        else:
            lines.append("- 缺少定位句的裸链：")
            for b in mc["bare_links"]:
                lines.append(f"  - `{b['moc']}`:{b['line']} `{b['text']}`")
        if mc["moc_link_issues"]:
            lines.append("- MOC 自身链接问题：")
            for item in mc["moc_link_issues"]:
                lines.append(f"  - `{item['source']}`:{item['line']} `{item['raw']}` → `{item['status']}`")
        lines.append("")

    if "post-move" in results:
        pm = results["post-move"]
        lines.append("### 移文后验证 (`post-move`)")
        lines.append(f"- 核验映射数：{len(pm['mappings_checked'])}")
        if pm["indexes_checked"]:
            lines.append(f"- 联动检查索引：{', '.join(f'`{x}`' for x in pm['indexes_checked'])}")
        if (
            not pm["map_errors"]
            and not pm["blocked_mappings"]
            and not pm["missing_new_paths"]
            and not pm["residual_references"]
            and not pm["raw_index_stale_entries"]
            and not pm["question_index_stale_entries"]
            and not pm["moved_file_link_issues"]
        ):
            lines.append("- 验证结论：✅ 新路径有效，指定范围及索引中未发现旧路径残留")
        else:
            for e in pm["map_errors"]:
                lines.append(f"  - 映射参数错误：`{e}`")
            for b in pm["blocked_mappings"]:
                lines.append(f"  - 被拦截映射：`{b['old']}` → `{b['new']}`（`{b['reason']}`）")
            for m in pm["missing_new_paths"]:
                lines.append(f"  - 目标新路径不存在：`{m}`")
            for r in pm["residual_references"]:
                lines.append(f"  - 残留旧引用：`{r['file']}`:{r['line']} `{r['raw']}`（应迁至 `{r['new_path']}`）")
            for r in pm["raw_index_stale_entries"]:
                lines.append(f"  - Raw-Index 未同步：`{r['file']}`:{r['line']} `{r['raw']}`（`{r['reason']}`）")
            for item in pm["moved_file_link_issues"]:
                lines.append(f"  - 移文后文件出链异常：`{item['source']}`:{item['line']} `{item['raw']}` → `{item['status']}`")
        if pm["old_still_exists"]:
            lines.append(
                f"- 中性提示（旧路径仍存在，若属合并不删旧文请忽略）：{', '.join(f'`{x}`' for x in pm['old_still_exists'])}"
            )
        lines.append("")

    if "impact" in results:
        impact = results["impact"]
        lines.append("### 影响检查 (`impact`)")
        for target in impact["targets"]:
            aliases = ", ".join(target["aliases"]) or "无已识别别名"
            lines.append(f"- 目标 `{target['path']}`，SHA-256 `{target['sha256']}`，别名 {aliases}")
        for target in impact["blocked_targets"]:
            lines.append(f"- 目标未检 `{target['target']}`（`{target['reason']}`）")
        src_cnt = impact["sources_checked_count"] if compact else len(impact["sources_checked"])
        lines.append(f"- 已读取来源 {src_cnt} 个，发现相关引用或候选 {len(impact['references'])} 条")
        for item in impact["references"]:
            kind = "嵌入" if item["is_embed"] else "引用"
            details = f"（{item['kind']}，{item['status']}，{item['anchor_status']}）"
            lines.append(f"  - {kind} `{item['source']}`:{item['line']} `{item['raw']}` → `{item['target']}` {details}")
            if len(item["known_matches"]) > 1:
                lines.append(f"    - 已知候选 {', '.join(item['known_matches'])}")
        if compact:
            uv_src_cnt = impact.get("unverified_sources_count", 0)
            if uv_src_cnt:
                lines.append(f"- 动态内容未核实：{uv_src_cnt} 处（--compact 已省略明细）")
        else:
            for item in impact["unverified_sources"]:
                lines.append(f"- 动态内容未核实 `{item['source']}`:{item['line']}（`{item['reason']}`）")
        lines.extend(f"- {limitation}" for limitation in impact["limitations"])
        lines.append("")

    if "inbox-queue" in results:
        iq = results["inbox-queue"]
        lines.append("### 收件箱与项目积压盘点 (`inbox-queue`)")
        lines.append(f"- 统计基准时间：`{iq['as_of']}`")
        rq = iq["raw_queue"]
        lines.append(f"- `00-Inbox/Raw/` 滞留文件（状态：`{rq['status']}`，共 {rq['file_count']} 个）：")
        for item in rq["files"]:
            lines.append(f"  - `{item['path']}`（滞留 {item['age_days']} 天，mtime `{item['mtime']}`）")
        cp = iq["capture_pending"]
        lines.append(
            f"- `00-Inbox/*交流捕获.md` 待处理标记（状态：`{cp['status']}`，"
            f"扫描 {cp['files_scanned']} 篇，含「待并入/待升级」共 {cp['total_pending_count']} 条）："
        )
        for item in cp["files"]:
            line_nums = ", ".join(str(n) for n in item["lines"])
            lines.append(f"  - `{item['path']}`：{item['count']} 条（行号：{line_nums}）")
        pj = iq["projects"]
        lines.append(f"- `10-Projects/` 一级子目录停滞情况（状态：`{pj['status']}`，共 {pj['dir_count']} 个）：")
        for item in pj["dirs"]:
            lines.append(
                f"  - `{item['path']}`（停滞 {item['stale_days']} 天，最近修改 `{item['last_modified']}`，文件 {item['file_count']} 个）"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Obsidian 知识库只读结构与影响检查工具（禁止写入与全库遍历）",
        epilog='示例：python vault_ops.py --vault "库目录" --checks impact --target "领域/笔记.md" --scope "领域/!Index-领域.md" --scope "00-Inbox/Question-Index.md"',
    )
    parser.add_argument("--vault", required=True, help="Obsidian 知识库根目录路径")
    parser.add_argument(
        "--areas-root", default="20-Areas",
        help="domains 检查使用的领域父目录，仅列举其一级目录和根层独立标识目录",
    )
    parser.add_argument(
        "--checks",
        required=True,
        help=f"逗号分隔的检查项，可选：{', '.join(VALID_CHECKS)}",
    )
    parser.add_argument(
        "--scope",
        action="append",
        default=[],
        help="显式检查范围（库内相对目录或文件路径，可重复传入）",
    )
    parser.add_argument(
        "--moc",
        action="append",
        default=[],
        help="用于 moc-coverage 的 MOC 相对路径（可重复传入）",
    )
    parser.add_argument(
        "--target", action="append", default=[],
        help="用于 impact 的库内相对目标文件路径（可重复传入）",
    )
    parser.add_argument(
        "--map",
        dest="move_maps",
        action="append",
        default=[],
        help="用于 post-move 的路径映射，格式 old_rel=new_rel（可重复传入）",
    )
    parser.add_argument(
        "--map-file",
        default=None,
        help="用于 post-move 的 JSON 路径映射文件（只读）",
    )
    parser.add_argument(
        "--no-check-indexes",
        action="store_true",
        help="post-move 时跳过自动检查 Raw-Index.md 与 Question-Index.md",
    )
    parser.add_argument(
        "--changed-since",
        default=None,
        help=(
            "仅对 mtime 晚于指定时间（ISO日期如 2026-12-01 或相对天数如 7d）的源文件做 links-headings 出链检查，"
            f"stem 索引仍用完整 scope；{CHANGED_SINCE_NOTICE}"
        ),
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="紧凑模式：text/json 均只输出统计和已确认问题，省略 unverified_links 等长列表",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="输出格式：text（默认）或 json",
    )
    parser.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="若存在已确认问题则返回退出码 1",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    checks = [c.strip() for c in args.checks.split(",") if c.strip()]
    invalid_checks = [c for c in checks if c not in VALID_CHECKS]
    if not checks or invalid_checks:
        print(
            f"ERROR: 不支持的检查项 {invalid_checks}，合法项：{', '.join(VALID_CHECKS)}",
            file=sys.stderr,
        )
        return 2

    vault_root = Path(args.vault).expanduser()
    absolute_vault = vault_root.absolute()
    if any(is_symlink_or_junction(path) for path in (*reversed(absolute_vault.parents), absolute_vault)):
        print("ERROR: 知识库根目录及其父路径不能通过软链接或目录联接点", file=sys.stderr)
        return 2
    if not vault_root.is_dir():
        print(f"ERROR: 知识库目录不存在：{vault_root}", file=sys.stderr)
        return 2
    # Enforce explicit scope requirements (never default to full-vault scan).
    if set(checks) == {"domains"} and args.scope:
        print("ERROR: domains 发现一级目录请用 --areas-root，不接受单独的 --scope", file=sys.stderr)
        return 2
    if set(checks) == {"inbox-queue"} and args.scope:
        print("ERROR: inbox-queue 只读盘点固定区域，不接受 --scope", file=sys.stderr)
        return 2
    if set(checks) <= {"domains", "inbox-queue"} and args.scope:
        print("ERROR: domains / inbox-queue 不接受 --scope", file=sys.stderr)
        return 2
    needs_scope = any(c in ("links-headings", "duplicates", "moc-coverage", "area-index", "impact") for c in checks)
    if needs_scope and not args.scope:
        print(
            "ERROR: area-index / links-headings / duplicates / moc-coverage / impact 必须通过 --scope 指定明确范围，禁止默认全库遍历",
            file=sys.stderr,
        )
        return 2
    if args.changed_since and "links-headings" not in checks:
        print("ERROR: --changed-since 仅适用于 links-headings 检查", file=sys.stderr)
        return 2
    changed_since_ts: float | None = None
    if args.changed_since is not None:
        try:
            changed_since_ts = parse_changed_since(args.changed_since)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
    if "impact" in checks and not args.target:
        print("ERROR: impact 必须通过 --target 指定至少一个库内相对文件路径", file=sys.stderr)
        return 2
    if args.target and "impact" not in checks:
        print("ERROR: --target 适用于 impact 检查", file=sys.stderr)
        return 2
    if "moc-coverage" in checks and not args.moc:
        print("ERROR: moc-coverage 必须通过 --moc 指定至少一个 MOC 文件", file=sys.stderr)
        return 2
    if "post-move" in checks and not (args.scope or args.move_maps or args.map_file):
        print(
            "ERROR: post-move 必须通过 --scope、--map 或 --map-file 指定检查范围或映射",
            file=sys.stderr,
        )
        return 2

    guard = GuardState(vault_root=vault_root, vault_resolved=vault_root.resolve())
    scope_types = (".md", ".base") if "impact" in checks else (".md",)
    sources = resolve_scopes(guard, args.scope, scope_types) if args.scope else {}
    scoped_files = {rel: path for rel, path in sources.items() if path.suffix.lower() == ".md"}
    cache = StructureCache()

    # If caller explicitly provided scopes and ALL of them were blocked, refuse with exit code 2.
    all_scopes_blocked = bool(args.scope) and not guard.scanned_scopes and bool(guard.blocked_scopes)

    results: dict[str, Any] = {}
    if "impact" in checks:
        results["impact"] = run_impact(guard, sources, args.target, scope_available=not all_scopes_blocked)
    if not all_scopes_blocked:
        if "area-index" in checks:
            results["area-index"] = run_area_indexes(guard, scoped_files, cache)
        if "domains" in checks:
            try:
                results["domains"] = run_domains(guard, args.areas_root)
            except (OSError, ValueError) as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 2
        if "links-headings" in checks:
            results["links-headings"] = run_links_headings(
                guard,
                scoped_files,
                cache,
                changed_since_ts=changed_since_ts,
                changed_since_raw=args.changed_since,
            )
        if "inbox-queue" in checks:
            results["inbox-queue"] = run_inbox_queue(guard)
        if "raw-index" in checks:
            results["raw-index"] = run_raw_index(guard)
        if "question-index" in checks:
            results["question-index"] = run_question_index(guard, scoped_files, cache)
        if "duplicates" in checks:
            results["duplicates"] = run_duplicates(scoped_files)
        if "moc-coverage" in checks:
            results["moc-coverage"] = run_moc_coverage(guard, args.moc, scoped_files, cache)
        if "post-move" in checks:
            results["post-move"] = run_post_move(
                guard,
                scoped_files,
                args.move_maps,
                args.map_file,
                not args.no_check_indexes,
                cache,
            )

    report = {
        "read_only": True,
        "checks_run": checks,
        "scope_checked": guard.scanned_scopes,
        "scanned_file_count": len(guard.scanned_files),
        "unchecked": {
            "forbidden_zones_excluded": [
                "00-Inbox/BrAn.KE",
                ".trash",
                ".obsidian",
                ".git",
                "credential files (.env/.pem/.key)",
            ],
            "frozen_zones_excluded": ["40-Archives"],
            "blocked_scopes": guard.blocked_scopes,
            "skipped_entries": guard.skipped_entries,
            "out_of_scope_notice": "仅检查上述显式范围，未执行全库遍历；范围外未匹配的纯文件名双链不伪判死链",
        },
        "results": results,
    }

    if args.compact:
        report = compact_report(report)

    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report), end="")

    if all_scopes_blocked or ("impact" in results and (guard.blocked_scopes or results["impact"]["blocked_targets"])):
        return 2
    if args.fail_on_issues and has_confirmed_issues(results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
