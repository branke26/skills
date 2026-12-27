#!/usr/bin/env python3
"""Deterministic write kernel for Obsidian vault managed tables and safe file operations.

All destructive or existing-record mutations default to --dry-run and require --apply.
Hard-enforces vault boundaries (BrAn.KE, .obsidian, .git, .trash, 40-Archives, secrets, links).
"""
import argparse
import datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import vault_ops as vo

TREASURE_REL = "00-Inbox/!Treasure.md"
RAW_INDEX_REL = "00-Inbox/!Index-Raw.md"
TREASURE_COLS = ["编号", "类型", "内容", "语境", "关联", "参考"]
RAW_COLS = ["编号", "文件", "主题", "提要"]
TREASURE_ID_RE = re.compile(r"^([TQN])(\d{6})-([1-9]\d*)$")
RAW_ID_RE = re.compile(r"^R(\d{6})-([1-9]\d*)$")
MAX_SEQ_RE = re.compile(r"^<!--\s*max-seq:\s*(.*?)\s*-->$")


def today_yymmdd(date_arg=None):
    if not date_arg:
        return datetime.date.today().strftime("%y%m%d")
    raw = str(date_arg).strip()
    if re.fullmatch(r"\d{6}", raw):
        datetime.datetime.strptime(raw, "%y%m%d")
        return raw
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return datetime.datetime.strptime(raw, "%Y-%m-%d").strftime("%y%m%d")
    raise ValueError(f"无效日期格式: {date_arg}（应为 YYMMDD 或 YYYY-MM-DD）")


def sanitize_cell(value):
    text = "" if value is None else str(value)
    text = text.replace("|", "｜")
    text = " ".join(text.splitlines()).strip()
    return text


def atomic_write_checked(path: Path, original_bytes: bytes, new_text: str):
    """Atomic write with optimistic concurrency check and encoding preservation."""
    encoding = "utf-8-sig" if original_bytes.startswith(b"\xef\xbb\xbf") else "utf-8"
    if path.read_bytes() != original_bytes:
        raise ValueError(f"写入前检测到并发改动，已中止以保护原件: {path.name}")
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding=encoding, newline=""
    ) as tmp:
        tmp_path = Path(tmp.name)
        tmp.write(new_text)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def split_table_row(line: str, expected_cols: int):
    row = line.strip()
    if not (row.startswith("|") and row.endswith("|")):
        raise ValueError(f"表格行格式异常: {row[:80]}")
    cols = [c.strip() for c in re.split(r"(?<!\\)\|", row[1:-1])]
    if len(cols) != expected_cols:
        raise ValueError(f"表格列数异常（期望 {expected_cols}，实际 {len(cols)}）: {row[:80]}")
    return cols


def parse_md_table(path: Path, expected_headers: list):
    if not path.is_file():
        raise ValueError(f"托管表不存在: {path}")
    original = path.read_bytes()
    text = original.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    ncols = len(expected_headers)
    sep_pat = re.compile(rf"^\|(?:\s*:?-{{3,}}:?\s*\|){{{ncols}}}$")
    header_idx = None
    for i in range(len(lines) - 1):
        row = lines[i].strip()
        if not (row.startswith("|") and row.endswith("|")):
            continue
        cols = [re.sub(r"\s+", "", c) for c in row[1:-1].split("|")]
        if cols == expected_headers and sep_pat.fullmatch(lines[i + 1].strip()):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(f"未找到合法的 {ncols} 列表头（{'|'.join(expected_headers)}）: {path.name}")
    eol = "\r\n" if lines[header_idx + 1].endswith("\r\n") else "\n"
    rows = []
    ended = False
    for idx in range(header_idx + 2, len(lines)):
        raw = lines[idx].strip()
        if not raw.startswith("|"):
            if raw:
                ended = True
            continue
        if ended:
            raise ValueError(f"表格下方存在断开的数据行（第 {idx + 1} 行）")
        cols = split_table_row(lines[idx], ncols)
        rows.append({"line_idx": idx, "line_no": idx + 1, "cols": cols})
    return {
        "path": path,
        "original": original,
        "lines": lines,
        "header_idx": header_idx,
        "sep_idx": header_idx + 1,
        "eol": eol,
        "rows": rows,
    }


def scan_max_seq(prefix_lines: list, prefix_letter: str, yymmdd: str):
    """Scan all <!-- max-seq: ... --> comments above table header for a given prefix and date."""
    highest = 0
    comment_indices = []
    pat = re.compile(rf"^{prefix_letter}(\d{{6}})-([1-9]\d*)$")
    for idx, line in enumerate(prefix_lines):
        s = line.strip()
        if "max-seq" not in s:
            continue
        m = MAX_SEQ_RE.fullmatch(s)
        if not m:
            continue
        comment_indices.append(idx)
        for token in m.group(1).split():
            tm = pat.fullmatch(token)
            if tm:
                datetime.datetime.strptime(tm.group(1), "%y%m%d")
                if tm.group(1) == yymmdd:
                    highest = max(highest, int(tm.group(2)))
    return highest, comment_indices


def update_max_seq_comments(lines: list, header_idx: int, prefix_letter: str, token: str, eol: str):
    """Keep a single canonical <!-- max-seq: TOKEN --> comment for the given prefix letter."""
    new_prefix = []
    replaced = False
    prefix_token_re = re.compile(rf"^{prefix_letter}\d{{6}}-[1-9]\d*$")
    for line in lines[:header_idx]:
        s = line.strip()
        m = MAX_SEQ_RE.fullmatch(s) if "max-seq" in s else None
        if m:
            tokens = m.group(1).split()
            other_tokens = [t for t in tokens if not prefix_token_re.fullmatch(t)]
            if other_tokens:
                # Preserve unrelated prefixes in the same comment, update our prefix once.
                if not replaced:
                    merged = " ".join(other_tokens + [token])
                    new_prefix.append(f"<!-- max-seq: {merged} -->{eol}")
                    replaced = True
                else:
                    new_prefix.append(f"<!-- max-seq: {' '.join(other_tokens)} -->{eol}")
            else:
                if not replaced:
                    new_prefix.append(f"<!-- max-seq: {token} -->{eol}")
                    replaced = True
                # Drop duplicate/stale comments of the same prefix
            continue
        new_prefix.append(line)
    if not replaced:
        insert_block = [f"<!-- max-seq: {token} -->{eol}", eol]
        # Avoid extra leading blank lines
        while new_prefix and new_prefix[-1].strip() == "":
            new_prefix.pop()
        if new_prefix:
            new_prefix.append(eol)
        new_prefix.extend(insert_block)
    return new_prefix + lines[header_idx:]


def normalize_for_dedup(text: str):
    cleaned = re.sub(r"[\W_]+", "", vo.norm(text))
    return cleaned


def find_treasure_duplicates(rows: list, content: str):
    target_norm = normalize_for_dedup(content)
    # Extract bold head or keywords (>= 2 chars)
    tokens = set(re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{3,}", vo.norm(content)))
    exact = []
    similar = []
    for r in rows:
        rid, rtype, rcontent = r["cols"][:3]
        rn = normalize_for_dedup(rcontent)
        if target_norm and rn == target_norm:
            exact.append({"id": rid, "type": rtype, "content": rcontent})
            continue
        rtokens = set(re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{3,}", vo.norm(rcontent)))
        if tokens and rtokens:
            overlap = len(tokens & rtokens) / min(len(tokens), len(rtokens))
            if overlap >= 0.6:
                similar.append({"id": rid, "type": rtype, "content": rcontent, "overlap": round(overlap, 2)})
    return exact, similar


def cmd_treasure_add(root: Path, args):
    tpath = vo.checked(root / TREASURE_REL)
    tbl = parse_md_table(tpath, TREASURE_COLS)
    yymmdd = today_yymmdd(args.date)

    rtype = sanitize_cell(args.type)
    content = sanitize_cell(args.content)
    context = sanitize_cell(args.context)
    related = sanitize_cell(args.related)
    ref = sanitize_cell(args.ref)
    if not rtype or not content:
        raise ValueError("type 和 content 不能为空")

    exact, similar = find_treasure_duplicates(tbl["rows"], content)
    if exact and not args.force:
        return {
            "action": "duplicate_found",
            "written": False,
            "existing": exact,
            "similar": similar,
            "path": TREASURE_REL,
        }

    highest, _ = scan_max_seq(tbl["lines"][: tbl["header_idx"]], "T", yymmdd)
    existing_ids = set()
    for r in tbl["rows"]:
        rid = r["cols"][0]
        if rid in existing_ids:
            raise ValueError(f"!Treasure.md 存在重复编号: {rid}")
        existing_ids.add(rid)
        m = TREASURE_ID_RE.fullmatch(rid)
        if m and m.group(1) == "T" and m.group(2) == yymmdd:
            highest = max(highest, int(m.group(3)))

    new_id = f"T{yymmdd}-{highest + 1}"
    if new_id in existing_ids:
        raise ValueError(f"生成的编号冲突: {new_id}")

    eol = tbl["eol"]
    row_text = f"| {new_id} | {rtype} | {content} | {context} | {related} | {ref} |"
    new_lines = list(tbl["lines"])
    sep_idx = tbl["sep_idx"]
    if not new_lines[sep_idx].endswith("\n"):
        new_lines[sep_idx] += eol
    new_lines.insert(sep_idx + 1, row_text + eol)

    if args.dry_run:
        return {
            "action": "dry_run",
            "written": False,
            "id": new_id,
            "type": rtype,
            "row": row_text,
            "similar": similar,
            "path": TREASURE_REL,
        }

    atomic_write_checked(tpath, tbl["original"], "".join(new_lines))
    # Read-back verification
    verify = parse_md_table(tpath, TREASURE_COLS)
    found = [r for r in verify["rows"] if r["cols"][0] == new_id]
    if len(found) != 1 or found[0]["cols"][2] != content:
        raise ValueError("写后回读校验失败")
    return {
        "action": "inserted",
        "written": True,
        "id": new_id,
        "type": rtype,
        "line": found[0]["line_no"],
        "row": row_text,
        "similar": similar,
        "verified": True,
        "path": TREASURE_REL,
    }


def cmd_treasure_update(root: Path, args):
    tpath = vo.checked(root / TREASURE_REL)
    tbl = parse_md_table(tpath, TREASURE_COLS)
    target = next((r for r in tbl["rows"] if r["cols"][0] == args.id), None)
    if not target:
        raise ValueError(f"未在 {TREASURE_REL} 找到编号: {args.id}")

    before = dict(zip(TREASURE_COLS, target["cols"]))
    after_cols = list(target["cols"])
    updates = {
        1: args.type,
        2: args.content,
        3: args.context,
        4: args.related,
        5: args.ref,
    }
    changed = []
    for idx, val in updates.items():
        if val is not None:
            cleaned = sanitize_cell(val)
            if cleaned != after_cols[idx]:
                after_cols[idx] = cleaned
                changed.append(TREASURE_COLS[idx])
    if not changed:
        return {"action": "no_change", "written": False, "id": args.id, "path": TREASURE_REL}

    after = dict(zip(TREASURE_COLS, after_cols))
    new_row = "| " + " | ".join(after_cols) + " |"
    new_lines = list(tbl["lines"])
    new_lines[target["line_idx"]] = new_row + tbl["eol"]

    if not args.apply:
        return {
            "action": "dry_run",
            "written": False,
            "id": args.id,
            "line": target["line_no"],
            "changed_fields": changed,
            "before": before,
            "after": after,
            "path": TREASURE_REL,
        }

    atomic_write_checked(tpath, tbl["original"], "".join(new_lines))
    verify = parse_md_table(tpath, TREASURE_COLS)
    vrow = next((r for r in verify["rows"] if r["cols"][0] == args.id), None)
    if not vrow or vrow["cols"] != after_cols:
        raise ValueError("写后回读校验失败")
    return {
        "action": "updated",
        "written": True,
        "id": args.id,
        "line": vrow["line_no"],
        "changed_fields": changed,
        "before": before,
        "after": after,
        "verified": True,
        "path": TREASURE_REL,
    }


def find_text_mentions(root: Path, token: str, exclude_rel: str = ""):
    mentions = []
    for prefix in vo.ACTIVE:
        for rel in vo.walk(root, prefix):
            if rel == exclude_rel or not rel.lower().endswith(".md"):
                continue
            p = root / rel
            try:
                text = p.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            if token in text:
                for lineno, line in enumerate(text.splitlines(), 1):
                    if token in line:
                        mentions.append({"source": rel, "line": lineno, "text": line.strip()[:160]})
    return mentions


def cmd_treasure_remove(root: Path, args):
    tpath = vo.checked(root / TREASURE_REL)
    tbl = parse_md_table(tpath, TREASURE_COLS)
    target = next((r for r in tbl["rows"] if r["cols"][0] == args.id), None)
    if not target:
        raise ValueError(f"未在 {TREASURE_REL} 找到编号: {args.id}")

    yymmdd = today_yymmdd(args.date)
    mentions = find_text_mentions(root, args.id, exclude_rel=TREASURE_REL)

    # Check if removing today's max T sequence
    m = TREASURE_ID_RE.fullmatch(args.id)
    max_seq_token = None
    if m and m.group(1) == "T" and m.group(2) == yymmdd:
        removed_seq = int(m.group(3))
        other_max = 0
        for r in tbl["rows"]:
            if r["cols"][0] == args.id:
                continue
            rm = TREASURE_ID_RE.fullmatch(r["cols"][0])
            if rm and rm.group(1) == "T" and rm.group(2) == yymmdd:
                other_max = max(other_max, int(rm.group(3)))
        prev_comment_max, _ = scan_max_seq(tbl["lines"][: tbl["header_idx"]], "T", yymmdd)
        if removed_seq >= other_max:
            high = max(removed_seq, prev_comment_max)
            max_seq_token = f"T{yymmdd}-{high}"

    new_lines = list(tbl["lines"])
    del new_lines[target["line_idx"]]
    if max_seq_token:
        new_lines = update_max_seq_comments(new_lines, tbl["header_idx"], "T", max_seq_token, tbl["eol"])

    removed_row = dict(zip(TREASURE_COLS, target["cols"]))
    if not args.apply:
        return {
            "action": "dry_run",
            "written": False,
            "id": args.id,
            "line": target["line_no"],
            "removed_row": removed_row,
            "max_seq_update": max_seq_token,
            "mentions": mentions,
            "path": TREASURE_REL,
        }

    atomic_write_checked(tpath, tbl["original"], "".join(new_lines))
    verify = parse_md_table(tpath, TREASURE_COLS)
    if any(r["cols"][0] == args.id for r in verify["rows"]):
        raise ValueError("写后回读校验失败：目标编号仍存在")
    return {
        "action": "removed",
        "written": True,
        "id": args.id,
        "removed_row": removed_row,
        "max_seq_update": max_seq_token,
        "mentions": mentions,
        "verified": True,
        "path": TREASURE_REL,
    }


def stem_from_arg(file_arg: str):
    raw = str(file_arg).strip().replace("\\", "/")
    if raw.startswith("[[") and raw.endswith("]]"):
        raw = raw[2:-2].split("|", 1)[0].strip()
    p = PurePosixPath(raw)
    return p.stem if p.suffix.lower() == ".md" else p.name


def cmd_raw_add(root: Path, args):
    rpath = vo.checked(root / RAW_INDEX_REL)
    tbl = parse_md_table(rpath, RAW_COLS)
    stem = stem_from_arg(args.file)
    if not stem:
        raise ValueError("file 不能为空")
    raw_file = vo.checked(root / "00-Inbox" / "Raw" / f"{stem}.md")
    if not args.allow_missing and not raw_file.is_file():
        raise ValueError(f"Raw 文件不存在: 00-Inbox/Raw/{stem}.md")

    link = f"[[{sanitize_cell(stem)}]]"
    yymmdd = today_yymmdd(args.date)
    highest, _ = scan_max_seq(tbl["lines"][: tbl["header_idx"]], "R", yymmdd)
    existing_ids = set()
    for r in tbl["rows"]:
        rid, rfile = r["cols"][:2]
        if rfile == link:
            return {
                "action": "dedup_skipped",
                "written": False,
                "id": rid,
                "file": link,
                "path": RAW_INDEX_REL,
            }
        existing_ids.add(rid)
        m = RAW_ID_RE.fullmatch(rid)
        if m and m.group(1) == yymmdd:
            highest = max(highest, int(m.group(2)))

    new_id = f"R{yymmdd}-{highest + 1}"
    if new_id in existing_ids:
        raise ValueError(f"生成的 Raw 编号冲突: {new_id}")

    topic = sanitize_cell(args.topic) or "未分类"
    summary = sanitize_cell(args.summary)
    eol = tbl["eol"]
    row_text = f"| {new_id} | {link} | {topic} | {summary} |"
    new_lines = list(tbl["lines"])
    sep_idx = tbl["sep_idx"]
    if not new_lines[sep_idx].endswith("\n"):
        new_lines[sep_idx] += eol
    new_lines.insert(sep_idx + 1, row_text + eol)

    if args.dry_run:
        return {
            "action": "dry_run",
            "written": False,
            "id": new_id,
            "file": link,
            "row": row_text,
            "path": RAW_INDEX_REL,
        }

    atomic_write_checked(rpath, tbl["original"], "".join(new_lines))
    verify = parse_md_table(rpath, RAW_COLS)
    found = [r for r in verify["rows"] if r["cols"][0] == new_id]
    if len(found) != 1:
        raise ValueError("写后回读校验失败")
    return {
        "action": "inserted",
        "written": True,
        "id": new_id,
        "file": link,
        "line": found[0]["line_no"],
        "row": row_text,
        "verified": True,
        "path": RAW_INDEX_REL,
    }


def plan_raw_remove(root: Path, file_or_id: str, yymmdd: str):
    rpath = vo.checked(root / RAW_INDEX_REL)
    if not rpath.is_file():
        return None
    tbl = parse_md_table(rpath, RAW_COLS)
    stem = stem_from_arg(file_or_id)
    link = f"[[{stem}]]"
    target = next((r for r in tbl["rows"] if r["cols"][0] == file_or_id or r["cols"][1] == link), None)
    if not target:
        return None

    rid = target["cols"][0]
    m = RAW_ID_RE.fullmatch(rid)
    max_seq_token = None
    if m and m.group(1) == yymmdd:
        removed_seq = int(m.group(2))
        other_max = 0
        for r in tbl["rows"]:
            if r["cols"][0] == rid:
                continue
            rm = RAW_ID_RE.fullmatch(r["cols"][0])
            if rm and rm.group(1) == yymmdd:
                other_max = max(other_max, int(rm.group(2)))
        prev_comment_max, _ = scan_max_seq(tbl["lines"][: tbl["header_idx"]], "R", yymmdd)
        if removed_seq >= other_max:
            high = max(removed_seq, prev_comment_max)
            max_seq_token = f"R{yymmdd}-{high}"

    new_lines = list(tbl["lines"])
    del new_lines[target["line_idx"]]
    if max_seq_token:
        new_lines = update_max_seq_comments(new_lines, tbl["header_idx"], "R", max_seq_token, tbl["eol"])
    return {
        "rpath": rpath,
        "original": tbl["original"],
        "new_text": "".join(new_lines),
        "id": rid,
        "removed_row": dict(zip(RAW_COLS, target["cols"])),
        "max_seq_update": max_seq_token,
    }


def plan_raw_rename(root: Path, old_stem: str, new_stem: str):
    rpath = vo.checked(root / RAW_INDEX_REL)
    if not rpath.is_file():
        return None
    tbl = parse_md_table(rpath, RAW_COLS)
    old_link = f"[[{old_stem}]]"
    new_link = f"[[{sanitize_cell(new_stem)}]]"
    target = next((r for r in tbl["rows"] if r["cols"][1] == old_link), None)
    if not target:
        return None
    if any(r["cols"][1] == new_link and r["cols"][0] != target["cols"][0] for r in tbl["rows"]):
        raise ValueError(f"{RAW_INDEX_REL} 已存在目标链接: {new_link}")
    after_cols = list(target["cols"])
    after_cols[1] = new_link
    new_lines = list(tbl["lines"])
    new_lines[target["line_idx"]] = "| " + " | ".join(after_cols) + " |" + tbl["eol"]
    return {
        "rpath": rpath,
        "original": tbl["original"],
        "new_text": "".join(new_lines),
        "id": target["cols"][0],
        "before_link": old_link,
        "after_link": new_link,
    }


def cmd_raw_remove(root: Path, args):
    key = args.id or args.file
    if not key:
        raise ValueError("必须提供 --id 或 --file")
    yymmdd = today_yymmdd(args.date)
    plan = plan_raw_remove(root, key, yymmdd)
    if not plan:
        raise ValueError(f"未在 {RAW_INDEX_REL} 找到对应记录: {key}")
    if not args.apply:
        return {
            "action": "dry_run",
            "written": False,
            "id": plan["id"],
            "removed_row": plan["removed_row"],
            "max_seq_update": plan["max_seq_update"],
            "path": RAW_INDEX_REL,
        }
    atomic_write_checked(plan["rpath"], plan["original"], plan["new_text"])
    return {
        "action": "removed",
        "written": True,
        "id": plan["id"],
        "removed_row": plan["removed_row"],
        "max_seq_update": plan["max_seq_update"],
        "verified": True,
        "path": RAW_INDEX_REL,
    }


def cmd_raw_rename(root: Path, args):
    old_stem = stem_from_arg(args.old_file)
    new_stem = stem_from_arg(args.new_file)
    plan = plan_raw_rename(root, old_stem, new_stem)
    if not plan:
        raise ValueError(f"未在 {RAW_INDEX_REL} 找到原记录: [[{old_stem}]]")
    if not args.apply:
        return {
            "action": "dry_run",
            "written": False,
            "id": plan["id"],
            "before_link": plan["before_link"],
            "after_link": plan["after_link"],
            "path": RAW_INDEX_REL,
        }
    atomic_write_checked(plan["rpath"], plan["original"], plan["new_text"])
    return {
        "action": "renamed",
        "written": True,
        "id": plan["id"],
        "before_link": plan["before_link"],
        "after_link": plan["after_link"],
        "verified": True,
        "path": RAW_INDEX_REL,
    }


def validate_move_path(rel_str: str, allow_archive: bool = False):
    raw = str(rel_str).replace("\\", "/").strip()
    path = PurePosixPath(raw)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"非法相对路径: {rel_str}")
    for idx, part in enumerate(path.parts):
        cf = part.casefold()
        if allow_archive and idx == 0 and cf == "40-archives":
            continue
        if vo.forbidden(part):
            raise ValueError(f"禁止访问受保护路径: {rel_str}")
    return path.as_posix()


def rewrite_wikilink_token(link_text: str, new_target_link: str):
    """Rewrite target inside [[...]] or ![[...]] while keeping !, #anchor, |alias or \\|alias."""
    embed = link_text.startswith("!")
    inner = link_text[3:-2] if embed else link_text[2:-2]
    # Split on first unescaped or escaped pipe
    pipe_match = re.search(r"\\?\|", inner)
    if pipe_match:
        target_part = inner[: pipe_match.start()]
        alias_part = inner[pipe_match.start() :]
    else:
        target_part = inner
        alias_part = ""
    _, hash_sep, anchor_part = target_part.partition("#")
    anchor_str = f"#{anchor_part}" if hash_sep else ""
    prefix = "!" if embed else ""
    return f"{prefix}[[{new_target_link}{anchor_str}{alias_part}]]"


def cmd_safe_move(root: Path, args):
    src_rel = validate_move_path(args.src, allow_archive=False)
    dst_rel = validate_move_path(args.dst, allow_archive=args.allow_archive)
    if src_rel == dst_rel:
        raise ValueError("源路径与目标路径相同")

    src_abs = vo.checked(root / src_rel)
    if not src_abs.is_file():
        raise ValueError(f"源文件不存在或不是普通文件: {src_rel}")

    # Validate dst parent without triggering archive ban when --allow-archive is set
    dst_abs = (root / dst_rel).absolute()
    if not dst_abs.is_relative_to(root):
        raise ValueError("目标路径越界")
    if dst_abs.exists():
        raise ValueError(f"目标路径已存在，禁止覆盖: {dst_rel}")
    if not args.allow_archive:
        vo.checked(dst_abs)

    cat = vo.Catalog(root, list(vo.ACTIVE), src_rel)
    imp = vo.impact(cat, src_rel)

    # Decide shortest unambiguous link target for destination
    dst_p = PurePosixPath(dst_rel)
    dst_stem = dst_p.stem if dst_p.suffix.lower() == ".md" else dst_p.name
    existing_same_stem = [
        f for f in cat.files if f != src_rel and PurePosixPath(f).stem.casefold() == dst_stem.casefold()
    ]
    if existing_same_stem:
        new_link_target = dst_rel[:-3] if dst_rel.lower().endswith(".md") else dst_rel
    else:
        new_link_target = dst_stem

    # Group wikilink updates by source file (skip RAW_INDEX_REL — handled separately)
    by_source = {}
    query_warnings = []
    for ref in imp["references"]:
        if ref["source"] == RAW_INDEX_REL:
            continue
        if ref["kind"] != "wikilink":
            query_warnings.append(ref)
            continue
        by_source.setdefault(ref["source"], []).append(ref)

    link_plan = []
    file_rewrites = {}
    for src_file, refs in sorted(by_source.items()):
        fp = vo.checked(root / src_file)
        orig_bytes = fp.read_bytes()
        lines = orig_bytes.decode("utf-8-sig").splitlines(keepends=True)
        changed_lines = []
        for ref in refs:
            idx = ref["line"] - 1
            old_tok = ref["link"]
            new_tok = rewrite_wikilink_token(old_tok, new_link_target)
            if old_tok != new_tok and old_tok in lines[idx]:
                before_line = lines[idx].rstrip("\r\n")
                lines[idx] = lines[idx].replace(old_tok, new_tok, 1)
                after_line = lines[idx].rstrip("\r\n")
                changed_lines.append({
                    "line": ref["line"],
                    "old_link": old_tok,
                    "new_link": new_tok,
                    "before": before_line,
                    "after": after_line,
                })
        if changed_lines:
            link_plan.append({"source": src_file, "changes": changed_lines})
            file_rewrites[src_file] = (fp, orig_bytes, "".join(lines))

    # Plan Raw index synchronization automatically
    yymmdd = today_yymmdd(args.date)
    in_raw_src = src_rel.startswith("00-Inbox/Raw/") and src_rel.lower().endswith(".md")
    in_raw_dst = dst_rel.startswith("00-Inbox/Raw/") and dst_rel.lower().endswith(".md")
    raw_plan = None
    raw_action_summary = None
    if in_raw_src and not in_raw_dst:
        raw_plan = plan_raw_remove(root, PurePosixPath(src_rel).stem, yymmdd)
        if raw_plan:
            raw_action_summary = {
                "action": "remove_row",
                "id": raw_plan["id"],
                "max_seq_update": raw_plan["max_seq_update"],
            }
    elif in_raw_src and in_raw_dst:
        raw_plan = plan_raw_rename(root, PurePosixPath(src_rel).stem, PurePosixPath(dst_rel).stem)
        if raw_plan:
            raw_action_summary = {
                "action": "rename_link",
                "id": raw_plan["id"],
                "before_link": raw_plan["before_link"],
                "after_link": raw_plan["after_link"],
            }

    preview = {
        "action": "dry_run" if not args.apply else "moved",
        "written": bool(args.apply),
        "src": src_rel,
        "dst": dst_rel,
        "new_link_target": new_link_target,
        "link_updates": link_plan,
        "ambiguous_refs": imp["ambiguous"],
        "query_warnings": query_warnings,
        "raw_index_action": raw_action_summary,
    }

    if not args.apply:
        return preview

    # Apply: move file first, then rewrite links & raw index atomically
    dst_abs.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src_abs), str(dst_abs))
    for _, (fp, orig_bytes, new_text) in file_rewrites.items():
        atomic_write_checked(fp, orig_bytes, new_text)
    if raw_plan:
        atomic_write_checked(raw_plan["rpath"], raw_plan["original"], raw_plan["new_text"])

    # Post-check links
    post_cat = vo.Catalog(root, list(vo.ACTIVE), None)
    post_links = vo.links(post_cat, list(vo.ACTIVE))
    preview["post_check"] = {
        "broken_links": len(post_links["broken_links"]),
        "broken_anchors": len(post_links["broken_anchors"]),
        "raw_missing": post_links["raw_index"].get("missing", []),
        "raw_broken": len(post_links["raw_index"].get("broken", [])),
    }
    return preview


def cmd_safe_trash(root: Path, args):
    target_rel = validate_move_path(args.target, allow_archive=False)
    target_abs = vo.checked(root / target_rel)
    if not target_abs.exists():
        raise ValueError(f"目标不存在: {target_rel}")
    if target_abs.is_dir():
        raise ValueError("安全删除仅支持单个文件，不支持整目录删除")

    cat = vo.Catalog(root, list(vo.ACTIVE), target_rel)
    imp = vo.impact(cat, target_rel)

    # Construct non-colliding .trash destination without ever listing/reading .trash
    trash_root = root / ".trash"
    dst_candidate = trash_root / target_rel
    if dst_candidate.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        dst_candidate = dst_candidate.with_name(f"{dst_candidate.stem}-{stamp}{dst_candidate.suffix}")

    yymmdd = today_yymmdd(args.date)
    raw_plan = None
    raw_summary = None
    if target_rel.startswith("00-Inbox/Raw/") and target_rel.lower().endswith(".md"):
        raw_plan = plan_raw_remove(root, PurePosixPath(target_rel).stem, yymmdd)
        if raw_plan:
            raw_summary = {
                "action": "remove_row",
                "id": raw_plan["id"],
                "max_seq_update": raw_plan["max_seq_update"],
            }

    result = {
        "action": "dry_run" if not args.apply else "trashed",
        "written": bool(args.apply),
        "target": target_rel,
        "trash_dest": dst_candidate.relative_to(root).as_posix(),
        "inbound_references": imp["references"],
        "ambiguous_refs": imp["ambiguous"],
        "raw_index_action": raw_summary,
    }
    if not args.apply:
        return result

    dst_candidate.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target_abs), str(dst_candidate))
    if target_abs.exists():
        raise ValueError("移入回收站后原路径仍存在")
    if raw_plan:
        atomic_write_checked(raw_plan["rpath"], raw_plan["original"], raw_plan["new_text"])
    result["verified_removed"] = not target_abs.exists()
    return result


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)

    def add_common(p, with_apply=False, with_dry_run=False, with_date=False):
        p.add_argument("--vault", default=os.getenv("OBSIDIAN_VAULT_PATH") or str(vo.DEFAULT))
        p.add_argument("--json", action="store_true")
        if with_apply:
            p.add_argument("--apply", action="store_true", help="真正写入磁盘；省略时只做只读预览")
        if with_dry_run:
            p.add_argument("--dry-run", action="store_true", help="只预览不写盘")
        if with_date:
            p.add_argument("--date", default=None, help="测试或补录用日期（YYMMDD 或 YYYY-MM-DD）")

    p_ta = sub.add_parser("treasure-add", help="在 !Treasure.md 顶部安全追加一条记录")
    add_common(p_ta, with_dry_run=True, with_date=True)
    p_ta.add_argument("--type", required=True)
    p_ta.add_argument("--content", required=True)
    p_ta.add_argument("--context", default="")
    p_ta.add_argument("--related", default="")
    p_ta.add_argument("--ref", default="")
    p_ta.add_argument("--force", action="store_true", help="即使命中完全重复内容仍强制写入")

    p_tu = sub.add_parser("treasure-update", help="按编号更新 !Treasure.md 指定列（默认预览）")
    add_common(p_tu, with_apply=True)
    p_tu.add_argument("--id", required=True)
    p_tu.add_argument("--type", default=None)
    p_tu.add_argument("--content", default=None)
    p_tu.add_argument("--context", default=None)
    p_tu.add_argument("--related", default=None)
    p_tu.add_argument("--ref", default=None)

    p_tr = sub.add_parser("treasure-remove", help="按编号撤回 !Treasure.md 记录并保护当日 max-seq（默认预览）")
    add_common(p_tr, with_apply=True, with_date=True)
    p_tr.add_argument("--id", required=True)

    p_ra = sub.add_parser("raw-add", help="在 !Index-Raw.md 顶部安全登记一篇 Raw 文件")
    add_common(p_ra, with_dry_run=True, with_date=True)
    p_ra.add_argument("--file", required=True)
    p_ra.add_argument("--topic", default="未分类")
    p_ra.add_argument("--summary", default="")
    p_ra.add_argument("--allow-missing", action="store_true")

    p_rr = sub.add_parser("raw-remove", help="从 !Index-Raw.md 移除记录并保护当日 max-seq（默认预览）")
    add_common(p_rr, with_apply=True, with_date=True)
    p_rr.add_argument("--id", default=None)
    p_rr.add_argument("--file", default=None)

    p_rn = sub.add_parser("raw-rename", help="更新 !Index-Raw.md 中的文件链接并保留原编号（默认预览）")
    add_common(p_rn, with_apply=True)
    p_rn.add_argument("--old-file", required=True)
    p_rn.add_argument("--new-file", required=True)

    p_mv = sub.add_parser("safe-move", help="安全移动/改名并自动修正全库短链与 Raw 台账（默认预览）")
    add_common(p_mv, with_apply=True, with_date=True)
    p_mv.add_argument("--src", required=True)
    p_mv.add_argument("--dst", required=True)
    p_mv.add_argument("--allow-archive", action="store_true")

    p_dl = sub.add_parser("safe-trash", help="安全移入 .trash/ 并同步清理 Raw 台账（默认预览）")
    add_common(p_dl, with_apply=True, with_date=True)
    p_dl.add_argument("--target", required=True)

    return ap


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        root = vo.checked(args.vault)
        if not root.is_dir() or root.parent == root:
            raise ValueError("无效库根")
        handlers = {
            "treasure-add": cmd_treasure_add,
            "treasure-update": cmd_treasure_update,
            "treasure-remove": cmd_treasure_remove,
            "raw-add": cmd_raw_add,
            "raw-remove": cmd_raw_remove,
            "raw-rename": cmd_raw_rename,
            "safe-move": cmd_safe_move,
            "safe-trash": cmd_safe_trash,
        }
        result = handlers[args.command](root, args)
    except (OSError, ValueError, KeyError, TypeError) as err:
        parser.error(str(err))
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
