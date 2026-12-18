#!/usr/bin/env python3
"""
Deterministic CLI for managing Obsidian's 00-Inbox/Question-Index.md.
Schema v4 (5 columns): | ID | 主题 | 问题 | 情境 / 卡点 | 笔记 |
Standalone notes can live anywhere inside the Obsidian vault and are linked via [[vault-relative-path]].
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

INDEX_REL = Path("00-Inbox") / "Question-Index.md"
DEFAULT_NOTE_DIR_REL = Path("00-Inbox")

HEADER_TEMPLATE = """> 统一记录有价值的发问、当时情境与独立方案笔记（笔记可自由存放在仓库任意目录，由本表统一索引）。

| ID | 主题 | 问题 | 情境 / 卡点 | 笔记 |
|---|---|---|---|---|
"""

COLUMNS_V4 = ("id", "topic", "question", "context", "notes")
HEADER_TO_KEY = {
    "ID": "id",
    "主题": "topic",
    "问题": "question",
    "情境 / 卡点": "context",
    "情境/卡点": "context",
    "过程与方案": "legacy_solution",
    "产出 / 详情": "notes",
    "产出/详情": "notes",
    "笔记": "notes",
    "关联": "legacy_relation",
    "状态": "legacy_status",
    "日期": "legacy_date",
}
EXPECTED_HEADERS_V4 = ["ID", "主题", "问题", "情境 / 卡点", "笔记"]

ID_RE = re.compile(r"^Q(?P<yymmdd>\d{6})-(?P<seq>\d+)$")
REL_REF_RE = re.compile(r"@(?P<idx>\d+)\b")


def is_valid_vault(path: Path) -> bool:
    return path.is_dir() and (path / "AGENTS.md").is_file() and (path / "00-Inbox").is_dir()


def validate_vault(raw_path: str, source: str) -> Path:
    stripped = raw_path.strip()
    if not stripped:
        raise ValueError(f"Invalid Obsidian vault from {source}: empty path")
    resolved = Path(stripped).expanduser().resolve()
    if not is_valid_vault(resolved):
        raise ValueError(
            f"Invalid Obsidian vault from {source}: {resolved} "
            "(must be a directory containing file AGENTS.md and directory 00-Inbox)"
        )
    return resolved


def resolve_vault(vault_arg: str | None) -> Path:
    if vault_arg is not None:
        return validate_vault(vault_arg, "--vault")
    env_vault = os.environ.get("NB_OBSIDIAN_VAULT")
    if env_vault is not None and env_vault != "":
        return validate_vault(env_vault, "NB_OBSIDIAN_VAULT")
    cur = Path.cwd().resolve()
    for candidate in (cur, *cur.parents):
        if is_valid_vault(candidate):
            return candidate
    raise FileNotFoundError(
        f"Obsidian vault not found by searching upward from {cur} "
        "(requires file AGENTS.md and directory 00-Inbox; pass --vault or set NB_OBSIDIAN_VAULT)"
    )


def sanitize_cell(text: str | None) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text.strip())
    tokens: list[str] = []
    pos = 0
    for match in re.finditer(r"\[\[[^\]]+\]\]", cleaned):
        before = cleaned[pos : match.start()].replace("|", "｜")
        tokens.append(before)
        tokens.append(match.group(0).replace("|", r"\|"))
        pos = match.end()
    tokens.append(cleaned[pos:].replace("|", "｜"))
    return "".join(tokens).strip()


def split_markdown_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(stripped):
        ch = stripped[i]
        if ch == "\\" and i + 1 < len(stripped) and stripped[i + 1] == "|":
            buf.append(r"\|")
            i += 2
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def format_row(row: dict[str, str]) -> str:
    vals = [row.get(col, "") or "" for col in COLUMNS_V4]
    return "| " + " | ".join(vals) + " |"


def parse_index(index_path: Path) -> tuple[list[str], list[dict[str, str]], list[str], bool]:
    """Header-aware parser supporting seamless migration from older 7/8-col tables to v4 5-col."""
    if not index_path.exists():
        raise FileNotFoundError(f"Index file not found: {index_path}")
    lines = index_path.read_text(encoding="utf-8-sig").splitlines()
    table_start = -1
    sep_idx = -1
    for idx, line in enumerate(lines):
        if line.strip().startswith("| ID |") and idx + 1 < len(lines) and lines[idx + 1].strip().startswith("|---"):
            table_start = idx
            sep_idx = idx + 1
            break
    if table_start == -1:
        raise ValueError(f"Table header not found in {index_path}")

    header_cells = split_markdown_row(lines[table_start])
    needs_migration = header_cells != EXPECTED_HEADERS_V4
    col_keys = [HEADER_TO_KEY.get(h, h) for h in header_cells]

    prefix = HEADER_TEMPLATE.strip().splitlines() if needs_migration else lines[: sep_idx + 1]
    rows: list[dict[str, str]] = []
    row_end = sep_idx + 1
    while row_end < len(lines) and lines[row_end].strip().startswith("|"):
        cells = split_markdown_row(lines[row_end])
        raw: dict[str, str] = {}
        for i, key in enumerate(col_keys):
            raw[key] = cells[i] if i < len(cells) else ""
        context_val = raw.get("context", "") or raw.get("legacy_solution", "") or "待补"
        row = {
            "id": raw.get("id", ""),
            "topic": raw.get("topic", "") or "待分类",
            "question": raw.get("question", ""),
            "context": context_val,
            "notes": raw.get("notes", "") or "无",
        }
        rows.append(row)
        row_end += 1

    suffix = lines[row_end:]
    return prefix, rows, suffix, needs_migration


def write_index(index_path: Path, prefix: list[str], rows: list[dict[str, str]], suffix: list[str]) -> None:
    out_lines = list(prefix) + [format_row(r) for r in rows] + list(suffix)
    content = "\n".join(out_lines).rstrip("\n") + "\n"
    index_path.write_text(content, encoding="utf-8", newline="\n")


def ensure_index(index_path: Path) -> bool:
    if index_path.exists():
        return False
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(HEADER_TEMPLATE, encoding="utf-8", newline="\n")
    return True


def next_id(rows: list[dict[str, str]], date_obj: dt.date) -> str:
    yymmdd = date_obj.strftime("%y%m%d")
    max_seq = 0
    for row in rows:
        m = ID_RE.match(row.get("id", "").strip())
        if m and m.group("yymmdd") == yymmdd:
            max_seq = max(max_seq, int(m.group("seq")))
    return f"Q{yymmdd}-{max_seq + 1}"


def slugify_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "-", name.strip())
    cleaned = re.sub(r"\s+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned[:48] or "note"


def emit(payload: Any, as_json: bool, fallback_text: str) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(fallback_text)


def write_vault_note(
    vault: Path,
    qid: str,
    title: str,
    body: str,
    note_path: str | None = None,
    overwrite: bool = False,
) -> tuple[Path, str]:
    """Write a standalone note anywhere inside the vault; fallback to 00-Inbox/."""
    vault_root = vault.resolve()
    if note_path:
        rel = Path(note_path.replace("\\", "/"))
        if rel.is_absolute():
            target = rel.resolve()
            rel = target.relative_to(vault_root)
        else:
            if rel.suffix.lower() != ".md":
                rel = rel.with_suffix(".md")
            target = (vault_root / rel).resolve()
        target.relative_to(vault_root)
    else:
        rel = DEFAULT_NOTE_DIR_REL / f"{qid}-{slugify_filename(title)}.md"
        target = (vault_root / rel).resolve()

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not overwrite:
        raise FileExistsError(f"Note already exists: {target}")
    target.write_text(body.rstrip("\n") + "\n", encoding="utf-8", newline="\n")
    link_target = rel.with_suffix("").as_posix()
    return target, f"[[{link_target}]]"


def cmd_init(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    created = ensure_index(index_path)
    emit(
        {"created": created, "index_path": str(index_path)},
        args.json,
        f"{'Created' if created else 'Already exists'}: {index_path}",
    )
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    prefix, rows, suffix, needs_migration = parse_index(index_path)
    if needs_migration or args.force_header:
        prefix = HEADER_TEMPLATE.strip().splitlines()
        write_index(index_path, prefix, rows, suffix)
    emit(
        {"migrated": needs_migration or args.force_header, "row_count": len(rows), "index_path": str(index_path)},
        args.json,
        f"{'Migrated to v4 (5 columns)' if (needs_migration or args.force_header) else 'Already v4'}: {index_path}",
    )
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    ensure_index(index_path)

    date_obj = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    prefix, rows, suffix, _ = parse_index(index_path)
    qid = args.id.strip() if args.id else next_id(rows, date_obj)

    if any(r["id"] == qid for r in rows):
        raise ValueError(f"Duplicate ID: {qid}")

    notes_list: list[str] = []
    if args.notes:
        notes_list.append(sanitize_cell(args.notes))

    created_note: Path | None = None
    note_content: str | None = None
    if args.note_body_file:
        note_content = Path(args.note_body_file).read_text(encoding="utf-8-sig")
    elif args.note_body:
        note_content = args.note_body

    if note_content is not None:
        created_note, wikilink = write_vault_note(
            vault=vault,
            qid=qid,
            title=args.question,
            body=note_content,
            note_path=args.note_path,
            overwrite=args.overwrite_note,
        )
        if not any(wikilink[:-2] in existing for existing in notes_list):
            notes_list.append(wikilink)

    new_row = {
        "id": qid,
        "topic": sanitize_cell(args.topic) or "待分类",
        "question": sanitize_cell(args.question),
        "context": sanitize_cell(args.context) or "待补",
        "notes": "、".join([x for x in notes_list if x]) or "无",
    }

    rows.insert(0, new_row)
    write_index(index_path, prefix, rows, suffix)

    payload: dict[str, Any] = {
        "action": "add",
        "row": new_row,
        "index_path": str(index_path),
    }
    if created_note:
        payload["note_path"] = str(created_note)
    emit(
        payload,
        args.json,
        f"Added {qid} -> {index_path}" + (f" (note: {created_note})" if created_note else ""),
    )
    return 0


def cmd_add_batch(args: argparse.Namespace) -> int:
    """
    Atomically add a group of questions from JSON.
    Supports @1, @2... relative refs in 'context', 'notes', and 'note_body'.
    """
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    ensure_index(index_path)

    raw_json = Path(args.file).read_text(encoding="utf-8-sig") if args.file else args.items_json
    items: list[dict[str, Any]] = json.loads(raw_json)
    if not isinstance(items, list) or not items:
        raise ValueError("Batch input must be a non-empty JSON array of question objects")

    prefix, rows, suffix, _ = parse_index(index_path)
    existing_ids = {r["id"] for r in rows}
    simulated_rows = list(rows)

    assigned_ids: list[str] = []
    for idx, item in enumerate(items, start=1):
        if not item.get("question"):
            raise ValueError(f"Item #{idx}: missing required 'question'")
        date_str = item.get("date") or args.date
        date_obj = dt.date.fromisoformat(date_str) if date_str else dt.date.today()
        qid = item.get("id", "").strip() or next_id(simulated_rows, date_obj)
        if qid in existing_ids:
            raise ValueError(f"Item #{idx}: duplicate ID '{qid}'")
        existing_ids.add(qid)
        simulated_rows.insert(0, {"id": qid})
        assigned_ids.append(qid)

    def resolve_refs(text: str | None) -> str:
        if not text:
            return ""

        def _repl(match: re.Match[str]) -> str:
            ref_idx = int(match.group("idx"))
            if 1 <= ref_idx <= len(assigned_ids):
                return assigned_ids[ref_idx - 1]
            raise ValueError(f"Invalid relative reference @{ref_idx} (valid: @1..@{len(assigned_ids)})")

        return REL_REF_RE.sub(_repl, text)

    created_rows: list[dict[str, str]] = []
    created_notes: list[str] = []
    for idx, item in enumerate(items):
        qid = assigned_ids[idx]
        notes_list: list[str] = []
        raw_notes = resolve_refs(item.get("notes"))
        if raw_notes:
            notes_list.append(sanitize_cell(raw_notes))

        note_body = item.get("note_body")
        if not note_body and item.get("note_body_file"):
            note_body = Path(item["note_body_file"]).read_text(encoding="utf-8-sig")

        if note_body is not None:
            created_note, wikilink = write_vault_note(
                vault=vault,
                qid=qid,
                title=item["question"],
                body=resolve_refs(note_body),
                note_path=item.get("note_path"),
                overwrite=bool(item.get("overwrite_note", False)),
            )
            created_notes.append(str(created_note))
            if not any(wikilink[:-2] in existing for existing in notes_list):
                notes_list.append(wikilink)

        new_row = {
            "id": qid,
            "topic": sanitize_cell(item.get("topic")) or "待分类",
            "question": sanitize_cell(item["question"]),
            "context": sanitize_cell(resolve_refs(item.get("context"))) or "待补",
            "notes": "、".join([x for x in notes_list if x]) or "无",
        }
        created_rows.append(new_row)

    for row in created_rows:
        rows.insert(0, row)

    write_index(index_path, prefix, rows, suffix)
    payload = {
        "action": "add-batch",
        "count": len(created_rows),
        "ids": assigned_ids,
        "rows": created_rows,
        "note_paths": created_notes,
        "index_path": str(index_path),
    }
    emit(
        payload,
        args.json,
        f"Added {len(created_rows)} row(s): {', '.join(assigned_ids)} -> {index_path}",
    )
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    prefix, rows, suffix, _ = parse_index(index_path)

    target: dict[str, str] | None = None
    for row in rows:
        if row["id"] == args.id:
            target = row
            break
    if target is None:
        raise KeyError(f"ID not found: {args.id}")

    if args.topic is not None:
        target["topic"] = sanitize_cell(args.topic) or "待分类"
    if args.question is not None:
        target["question"] = sanitize_cell(args.question)
    if args.context is not None:
        target["context"] = sanitize_cell(args.context) or "待补"
    if args.append_context is not None:
        addition = sanitize_cell(args.append_context)
        target["context"] = (
            f"{target['context']}；{addition}"
            if target["context"] and target["context"] != "待补"
            else addition
        )
    if args.notes is not None:
        target["notes"] = sanitize_cell(args.notes) or "无"
    if args.append_note is not None:
        addition = sanitize_cell(args.append_note)
        if not target["notes"] or target["notes"] == "无":
            target["notes"] = addition
        elif addition not in target["notes"]:
            target["notes"] = f"{target['notes']}、{addition}"

    write_index(index_path, prefix, rows, suffix)
    emit(
        {"action": "update", "row": target, "index_path": str(index_path)},
        args.json,
        f"Updated {args.id} in {index_path}",
    )
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    _, rows, _, _ = parse_index(index_path)

    filtered = rows
    if args.topic:
        filtered = [r for r in filtered if r["topic"] == args.topic]
    if args.search:
        q = args.search.lower()
        filtered = [r for r in filtered if any(q in r[c].lower() for c in COLUMNS_V4)]
    if args.limit and args.limit > 0:
        filtered = filtered[: args.limit]

    if args.json:
        print(json.dumps({"count": len(filtered), "rows": filtered}, ensure_ascii=False, indent=2))
    else:
        if not filtered:
            print("(no matching rows)")
        else:
            for r in filtered:
                print(f"{r['id']} | [{r['topic']}] {r['question']} — {r['context']} ({r['notes']})")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    _, rows, _, _ = parse_index(index_path)

    by_topic: dict[str, int] = {}
    for r in rows:
        by_topic[r["topic"]] = by_topic.get(r["topic"], 0) + 1

    payload = {
        "total": len(rows),
        "unclassified": by_topic.get("待分类", 0) + by_topic.get("未分类", 0),
        "by_topic": by_topic,
        "index_path": str(index_path),
    }
    text = f"Total: {len(rows)} | 主题: " + ", ".join(f"{k}({v})" for k, v in by_topic.items())
    emit(payload, args.json, text)
    return 0


def cmd_retag(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    prefix, rows, suffix, _ = parse_index(index_path)

    raw_map = Path(args.map_file).read_text(encoding="utf-8-sig") if args.map_file else args.map_json
    mapping: dict[str, str] = json.loads(raw_map)

    updated_ids: list[str] = []
    for row in rows:
        if row["id"] in mapping:
            row["topic"] = sanitize_cell(mapping[row["id"]]) or "待分类"
            updated_ids.append(row["id"])

    write_index(index_path, prefix, rows, suffix)
    emit(
        {"action": "retag", "updated_ids": updated_ids, "count": len(updated_ids)},
        args.json,
        f"Retagged {len(updated_ids)} row(s): {', '.join(updated_ids)}",
    )
    return 0


def cmd_sync_link(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    index_path = vault / INDEX_REL
    prefix, rows, suffix, _ = parse_index(index_path)

    old_ref = args.old.strip()
    new_ref = args.new.strip()
    changed_ids: list[str] = []
    for row in rows:
        if old_ref in row["notes"]:
            row["notes"] = row["notes"].replace(old_ref, new_ref)
            changed_ids.append(row["id"])

    if changed_ids:
        write_index(index_path, prefix, rows, suffix)
    emit(
        {"action": "sync-link", "old": old_ref, "new": new_ref, "changed_ids": changed_ids},
        args.json,
        f"Updated links in {len(changed_ids)} row(s): {', '.join(changed_ids) or 'none'}",
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=argparse.SUPPRESS, help="Path to Obsidian vault root")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output JSON")

    parser = argparse.ArgumentParser(description="Manage Obsidian Question-Index.md (v4 5-col)", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", parents=[common], help="Initialize Question-Index.md if missing")
    p_init.set_defaults(func=cmd_init)

    p_mig = sub.add_parser("migrate", parents=[common], help="Upgrade older schema to v4 (5 columns)")
    p_mig.add_argument("--force-header", action="store_true", help="Refresh header lines even if already v4")
    p_mig.set_defaults(func=cmd_migrate)

    p_add = sub.add_parser("add", parents=[common], help="Add a single question entry at the top")
    p_add.add_argument("--id", help="Optional custom ID (default: auto QYYMMDD-N)")
    p_add.add_argument("--date", help="ISO date YYYY-MM-DD used to compute ID (default: today)")
    p_add.add_argument("--topic", default="待分类", help="Short topic tag")
    p_add.add_argument("--question", required=True, help="One-line question title")
    p_add.add_argument("--context", required=True, help="Why this was asked / triggering situation or blocker")
    p_add.add_argument("--notes", help="Wikilinks to produced notes, e.g. [[20-Areas/独立站/笔记]]")
    p_add.add_argument("--note-path", help="Vault-relative path for optional standalone note")
    p_add.add_argument("--note-body", help="Inline markdown body for optional standalone note")
    p_add.add_argument("--note-body-file", help="Path to markdown file for optional standalone note")
    p_add.add_argument("--overwrite-note", action="store_true", help="Overwrite existing note")
    p_add.set_defaults(func=cmd_add)

    p_batch = sub.add_parser(
        "add-batch",
        parents=[common],
        help="Atomically add multiple questions from JSON (supports @1, @2... ID refs)",
    )
    b_group = p_batch.add_mutually_exclusive_group(required=True)
    b_group.add_argument("--file", help="Path to JSON file containing an array of question objects")
    b_group.add_argument("--items-json", help="Inline JSON array string")
    p_batch.add_argument("--date", help="Default ISO date YYYY-MM-DD for items without date")
    p_batch.set_defaults(func=cmd_add_batch)

    p_upd = sub.add_parser("update", parents=[common], help="Update an existing entry by ID")
    p_upd.add_argument("--id", required=True, help="Question ID, e.g. Q261207-1")
    p_upd.add_argument("--topic", help="Update topic")
    p_upd.add_argument("--question", help="Replace question")
    p_upd.add_argument("--context", help="Replace context / blocker")
    p_upd.add_argument("--append-context", help="Append to context / blocker")
    p_upd.add_argument("--notes", help="Replace notes column")
    p_upd.add_argument("--append-note", help="Append a wikilink to notes column")
    p_upd.set_defaults(func=cmd_update)

    p_list = sub.add_parser("list", parents=[common], help="List or search entries")
    p_list.add_argument("--topic", help="Filter by topic")
    p_list.add_argument("--search", help="Case-insensitive substring search")
    p_list.add_argument("--limit", type=int, help="Max rows to return")
    p_list.set_defaults(func=cmd_list)

    p_stats = sub.add_parser("stats", parents=[common], help="Compute live index statistics")
    p_stats.set_defaults(func=cmd_stats)

    p_retag = sub.add_parser("retag", parents=[common], help="Batch update topics from a JSON mapping {id: topic}")
    group = p_retag.add_mutually_exclusive_group(required=True)
    group.add_argument("--map-json", help="Inline JSON object string")
    group.add_argument("--map-file", help="Path to JSON file")
    p_retag.set_defaults(func=cmd_retag)

    p_sync = sub.add_parser("sync-link", parents=[common], help="Replace moved/renamed wikilink targets across notes")
    p_sync.add_argument("--old", required=True, help="Old path or link text to replace")
    p_sync.add_argument("--new", required=True, help="New path or link text")
    p_sync.set_defaults(func=cmd_sync_link)

    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args()
    if not hasattr(args, "vault"):
        args.vault = None
    if not hasattr(args, "json"):
        args.json = False
    try:
        return args.func(args)
    except Exception as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
