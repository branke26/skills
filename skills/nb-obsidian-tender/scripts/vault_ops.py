"""Read-only Obsidian inventory, link audit and inbound references (Python 3.10+)."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import posixpath
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections import defaultdict
from urllib.parse import unquote

DEFAULT = Path(os.environ.get("OBSIDIAN_VAULT_PATH") or (Path.home() / "Desktop" / "Obsidian"))
ACTIVE = ("00-Inbox", "10-Projects", "20-Areas", "30-MOC")
MEDIA = "90 Attachments"
EXCLUDED = {"bran.ke", "40-archives", ".obsidian", ".trash", ".git"}
SECRET = re.compile(r"(?i)(?:\.env|.*\.(?:pem|key|pfx|p12|kdbx)$|.*(?:credentials?|passwords?|"
                    r"api[-_ ]?keys?|secrets?|private[-_ ]?key|access[-_ ]?token|密钥|凭证|密码)|id_(?:rsa|ed25519))")
DOC = {".md", ".base"}
WIKI = re.compile(r"(?<!\\)!?\[\[([^\[\]\n]+?)\]\]")
FENCE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})(.*)")
QUERY = re.compile(r"""(?i)(?:\bfrom\s+|\b(?:file\.(?:path|folder|inFolder)|contains|startsWith|link)\s*
                       (?:==?|\.contains|\.startsWith)?\s*\(?\s*)["']([^"'\n]+)["']""", re.X)


def forbidden(name):
    return (name.casefold() in EXCLUDED or SECRET.match(name) or name.endswith((" ", "."))
            or ":" in name or re.search(r"~\d+(?:\.|$)", name) or PureWindowsPath(name).is_reserved())


def relative(value):
    raw = str(value).replace("\\", "/")
    path = PurePosixPath(raw)
    if (not path.parts or PureWindowsPath(raw).anchor or any(forbidden(n) for n in path.parts)):
        raise ValueError("不允许的相对路径")
    return path.as_posix()


def indirect(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400


def checked(path):
    """Check every component before descending. Never resolve through a reparse point."""
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("路径越界")
    path = path.absolute()
    if path.drive.startswith("\\\\"):
        raise ValueError("不支持网络或设备路径")
    for p in reversed([path, *path.parents]):
        if p.name and forbidden(p.name):
            raise ValueError("禁止访问受保护路径")
        try:
            info = p.lstat()
        except FileNotFoundError:
            if p != path:
                raise
            break
        if indirect(info) or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
            raise ValueError("不允许联接或多重链接")
    return path


def walk(root, prefix):
    start = checked(root / prefix)
    if not start.exists():
        return
    if start.is_file():
        yield prefix
        return
    stack = [start]
    while stack:
        with os.scandir(stack.pop()) as items:
            for item in items:
                if forbidden(item.name):
                    continue
                info = item.stat(follow_symlinks=False)
                if indirect(info):
                    continue
                p = Path(item.path)
                if stat.S_ISDIR(info.st_mode):
                    stack.append(p)
                elif stat.S_ISREG(info.st_mode) and p.lstat().st_nlink == 1:
                    yield p.relative_to(root).as_posix()


def under(name, prefixes):
    return any(name == p or name.startswith(p + "/") for p in prefixes)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def diff(root, scopes, args):
    dest = Path(args.state_file).absolute()
    if dest.is_relative_to(root) or dest.is_relative_to(DEFAULT) or dest.suffix.lower() != ".json":
        raise ValueError("快照必须是库外 JSON 文件")
    dest = checked(dest)
    identity = {"version": 1, "vault": str(root), "scopes": scopes}
    first = not dest.exists()
    old = {}
    if not first:
        data = json.loads(dest.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or any(data.get(k) != v for k, v in identity.items()):
            raise ValueError("快照库或范围不一致，请另选快照")
        old = data["files"]
    now = {}
    for name in sorted({n for p in scopes for n in walk(root, p)}):
        path = root / name
        info = path.stat()
        sha = digest(path)
        if path.stat().st_mtime_ns != info.st_mtime_ns:
            raise ValueError("扫描期间文件发生变化，请重试")
        now[name] = dict(size=info.st_size, mtime_ns=info.st_mtime_ns, sha256=sha)
    if args.update_snapshot:
        # The temporary file is always on the same volume as the destination.
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False, mode="w", encoding="utf-8") as f:
            temp = Path(f.name)
            json.dump(dict(identity, files=now), f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
    return dict(baseline_initialized=first, snapshot_updated=args.update_snapshot, total=len(now),
                added=[] if first else sorted(now.keys() - old.keys()),
                deleted=sorted(old.keys() - now.keys()),
                modified=sorted(n for n in now.keys() & old.keys() if now[n]["sha256"] != old[n]["sha256"]))


def aliases(lines):
    if not lines or lines[0].strip() != "---":
        return
    active = False
    for raw in lines[1:]:
        line = raw.strip()
        if line in ("---", "..."):
            return
        if not line or line.startswith("#"):
            continue
        if active and line.startswith("- "):
            yield line[2:].strip().strip("'\"")
            continue
        key, _, value = line.partition(":")
        active = key.lower() in ("alias", "aliases")
        if active and value.strip():
            value = value.strip()
            values = next(csv.reader([value[1:-1]], skipinitialspace=True)) if value.startswith("[") else [value]
            for item in values:
                yield item.strip().strip("'\"")


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def parse(name, lines):
    """Keep original line numbers. Query literals count only for impact."""
    anchors, refs = set(), []
    fence = None
    base = query = name.lower().endswith(".base")
    for num, line in enumerate(lines, 1):
        m = FENCE.match(line)
        if fence:
            if m and m[1].startswith(fence) and not m[2].strip():
                fence, query = None, base
                continue
        elif m:
            fence = m[1]
            query = m[2].strip().lower() in {"dataview", "dataviewjs"}
            continue
        if query:
            for q in QUERY.finditer(line):
                refs.append((num, q[0], q[1], "", True))
        if fence:
            continue
        line = re.sub(r"(`+).*?\1", "", line)
        if base:
            for literal in re.finditer(r"""["']([^"'\[\]]+\.(?:md|base)(?:#[^"']*)?)["']""", line, re.I):
                if not any(q.start() <= literal.start() < q.end() for q in QUERY.finditer(line)):
                    target, _, anchor = literal[1].partition("#")
                    refs.append((num, literal[0], target, anchor, True))
        if m := re.match(r"^\s*(?:>\s*)*#{1,6}\s+(.+?)\s*$", line):
            anchors.add(norm(re.sub(r"\s+#+$", "", m[1])))
        if m := re.search(r"(?:^|\s)(\^[\w-]+)\s*$", line):
            anchors.add(norm(m[1]))
        for link in WIKI.finditer(line):
            raw = link[1].split("|", 1)[0].removesuffix("\\").strip()
            target, _, anchor = raw.partition("#")
            refs.append((num, link[0], unquote(target).strip(), unquote(anchor).strip(), False))
    return anchors, refs


class Catalog:
    def __init__(self, root, scopes, target):
        self.root = root
        self.names = defaultdict(set)
        self.alias = defaultdict(set)
        self.anchors, self.refs = {}, {}
        # Scope bounds report sources, not resolution of links to other domains.
        prefixes = set(ACTIVE) | {MEDIA} | set(scopes)
        if target:
            prefixes.add(target)
        self.files = sorted({n for p in prefixes for n in walk(root, p)})
        for n in self.files:
            path = PurePosixPath(n)
            keys = {n, path.name}
            if path.suffix.lower() == ".md":
                keys.update([path.stem, n[:-3]])
            for key in keys:
                self.names[norm(key)].add(n)
            if path.suffix.lower() not in DOC or n.startswith(MEDIA + "/"):
                continue
            lines = (root / n).read_text(encoding="utf-8-sig").splitlines()
            for key in aliases(lines):
                self.alias[norm(key)].add(n)
            anchors, refs = parse(n, lines)
            self.anchors[n] = anchors
            if under(n, scopes):
                self.refs[n] = refs

    def resolve(self, src, raw):
        if not raw:
            return [src]
        raw = raw.replace("\\", "/")
        parent = posixpath.dirname(src)
        local = posixpath.normpath(posixpath.join(parent, raw))
        explicit = raw.startswith(("./", "../"))
        try:
            key = norm(relative(local if explicit else raw))
        except ValueError:
            return None
        matches = self.names.get(key)
        if not matches and not explicit:
            matches = self.names.get(norm(local))
        if not matches and "/" in key:
            matches = {n for n in self.files if norm(n).endswith(("/" + key, "/" + key + ".md"))}
        if not matches and not explicit:
            matches = self.alias.get(key)
        choices = sorted(matches or [])
        if len(choices) > 1:
            local_hits = [n for n in choices if posixpath.dirname(n) == parent]
            if len(local_hits) == 1:
                return local_hits
        return choices

    def records(self):
        for src, refs in self.refs.items():
            for line, link, raw, anchor, query in refs:
                info = dict(source=src, line=line, link=link, anchor=anchor)
                yield info, raw, query, self.resolve(src, raw)

def duplicates(names, scopes):
    groups = defaultdict(list)
    for name in names:
        if name.lower().endswith(".md"):
            stem = re.sub(r"\s*\(\d+\)$", "", norm(PurePosixPath(name).stem))
            key = re.sub(r"[\W_]+", "", stem)
            key = re.sub(r"(?:副本|copy|抖音文案|文稿梳理)$", "", key)
            groups[key].append(name)
    return [dict(files=g, same_directory=len({posixpath.dirname(n) for n in g}) < len(g))
            for g in groups.values() if len(g) > 1 and any(under(n, scopes) for n in g)]


def links(cat, scopes):
    broken, anchors, ambiguous, unverified = [], [], [], []
    linked = defaultdict(set)
    for info, raw, query, hits in cat.records():
        if query:
            continue
        src = info["source"]
        if hits is None:
            unverified.append(dict(source=src, line=info["line"], reason="protected_or_external"))
        elif not hits:
            # Bare names may exist in an unscanned directory. Never call them dead.
            if "/" not in raw.replace("\\", "/") and (not info["link"].startswith("!") or set(scopes) != set(ACTIVE)):
                unverified.append(dict(info, reason="unresolved_basename"))
            else:
                broken.append(info)
        elif len(hits) > 1:
            ambiguous.append(dict(info, candidates=hits))
        else:
            dest = hits[0]
            linked[src].add(dest)
            anchor = info["anchor"].split("#")[-1] if info["anchor"] else ""
            if anchor and dest in cat.anchors and norm(anchor) not in cat.anchors[dest]:
                anchors.append(dict(info, target=dest))

    indexes = {}
    for src in cat.refs:
        if re.fullmatch(r"20-Areas/[^/]+/!Index-[^/]+\.md", src, re.I):
            indexes[src] = posixpath.dirname(src)
        if src == "00-Inbox/!Index-Raw.md":
            indexes[src] = "00-Inbox/Raw"
    pending, stale, uncertain = {}, {}, {}
    for idx, parent in indexes.items():
        actual = {n for n in cat.anchors if n.startswith(parent + "/") and n.lower().endswith(".md")
                  and not posixpath.basename(n).startswith("!Index-")}
        pending[idx] = sorted(actual - linked[idx])
        stale[idx] = [i for i in broken + anchors if i["source"] == idx]
        uncertain[idx] = [i for i in unverified + ambiguous if i["source"] == idx]
    raw_idx = "00-Inbox/!Index-Raw.md"
    raw_files = [n for n in cat.anchors if n.startswith("00-Inbox/Raw/") and n.lower().endswith(".md")]
    raw = {}
    if under(raw_idx, scopes):
        raw = dict(index_missing=raw_idx not in indexes, missing=pending.pop(raw_idx, raw_files),
                   broken=stale.pop(raw_idx, []), unresolved=uncertain.pop(raw_idx, []),
                   outside=sorted(n for n in linked[raw_idx] if not n.startswith("00-Inbox/Raw/")))
    return dict(scanned=len(cat.refs), broken_links=broken, broken_anchors=anchors,
                unverified=unverified, ambiguous=ambiguous, near_duplicates=duplicates(cat.files, scopes),
                uncurated_index_notes=pending, index_dead_links=stale, index_unverified=uncertain,
                raw_index=raw)


def impact(cat, target):
    refs, uncertain, hashes = [], [], {}
    for info, raw, query, hits in cat.records():
        if query and hits == [] and under(raw.rstrip("/"), [target]):
            folder = raw.rstrip("/")
            if any(n.startswith(folder + "/") for n in cat.files):
                refs.append(dict(info, target=folder, sha256=None, kind="directory_query"))
        for name in hits or []:
            if not under(name, [target]):
                continue
            if name not in hashes:
                hashes[name] = digest(cat.root / name)
            row = dict(info, target=name, sha256=hashes[name], kind="query" if query else "wikilink")
            (refs if len(hits) == 1 else uncertain).append(row)
    return dict(target=target, scanned=len(cat.refs), references=refs, ambiguous=uncertain)


DEFAULT_RECALL_DB = Path.home() / ".orca" / "bots" / "binder" / "memory" / "vault-recall.db"


def tokenize_cjk(text):
    """Segment CJK runs into bigrams + keep ASCII alphanumeric words for SQLite FTS5."""
    if not text:
        return ""
    tokens = []
    for part in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9_]+", unicodedata.normalize("NFKC", text).casefold()):
        if "\u4e00" <= part[0] <= "\u9fff":
            if len(part) == 1:
                tokens.append(part)
            else:
                tokens.extend(part[i : i + 2] for i in range(len(part) - 1))
        else:
            tokens.append(part)
    return " ".join(tokens)


def parse_treasure_rows(path):
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    rows = []
    in_body = False
    for line in lines:
        s = line.strip()
        if not in_body:
            if re.fullmatch(r"\|(?:\s*:?-{3,}:?\s*\|){6}", s):
                in_body = True
            continue
        if not s.startswith("|") or not s.endswith("|"):
            continue
        cols = [c.strip() for c in re.split(r"(?<!\\)\|", s[1:-1])]
        if len(cols) == 6 and cols[0]:
            rows.append(dict(id=cols[0], type=cols[1], content=cols[2],
                             context=cols[3], related=cols[4], ref=cols[5]))
    return rows


def extract_snippet(text, query_terms, width=160):
    clean = " ".join(text.splitlines())
    if not clean:
        return ""
    low = clean.casefold()
    pos = -1
    for term in query_terms:
        idx = low.find(term)
        if idx != -1:
            pos = idx
            break
    if pos == -1:
        return clean[:width] + ("..." if len(clean) > width else "")
    start = max(0, pos - 40)
    end = min(len(clean), start + width)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def recall(root, scopes, args):
    db_path = Path(args.index_file).absolute()
    if db_path.is_relative_to(root):
        raise ValueError("召回索引数据库必须位于库外")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS docs ("
            "doc_id TEXT PRIMARY KEY, kind TEXT, path TEXT, title TEXT, "
            "extra_json TEXT, raw_text TEXT)"
        )
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5("
            "doc_id UNINDEXED, kind UNINDEXED, title_tok, body_tok)"
        )
        stored_vault = conn.execute("SELECT value FROM meta WHERE key='vault'").fetchone()
        if not stored_vault or stored_vault[0] != str(root):
            conn.execute("DELETE FROM files")
            conn.execute("DELETE FROM docs")
            conn.execute("DELETE FROM docs_fts")
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('vault', ?)", (str(root),))

        existing = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT path, mtime_ns, size FROM files")}
        current_paths = {}
        for rel in sorted({n for p in scopes for n in walk(root, p)}):
            if not rel.lower().endswith(".md"):
                continue
            p = root / rel
            st = p.stat()
            current_paths[rel] = (st.st_mtime_ns, st.st_size)

        # Remove deleted files
        deleted = set(existing) - set(current_paths)
        rebuilt = 0
        for rel in deleted:
            doc_ids = [r[0] for r in conn.execute("SELECT doc_id FROM docs WHERE path=?", (rel,))]
            for did in doc_ids:
                conn.execute("DELETE FROM docs_fts WHERE doc_id=?", (did,))
            conn.execute("DELETE FROM docs WHERE path=?", (rel,))
            conn.execute("DELETE FROM files WHERE path=?", (rel,))
            rebuilt += 1

        # Upsert new/modified files
        for rel, (mtime_ns, size) in current_paths.items():
            if existing.get(rel) == (mtime_ns, size) and not args.rebuild:
                continue
            old_ids = [r[0] for r in conn.execute("SELECT doc_id FROM docs WHERE path=?", (rel,))]
            for did in old_ids:
                conn.execute("DELETE FROM docs_fts WHERE doc_id=?", (did,))
            conn.execute("DELETE FROM docs WHERE path=?", (rel,))

            full_path = root / rel
            if rel == "00-Inbox/!Treasure.md":
                for row in parse_treasure_rows(full_path):
                    did = f"treasure:{row['id']}"
                    title = f"{row['id']} [{row['type']}] {row['content'][:60]}"
                    body = " ".join([row["content"], row["context"], row["related"], row["ref"]])
                    conn.execute(
                        "INSERT INTO docs(doc_id, kind, path, title, extra_json, raw_text) VALUES(?,?,?,?,?,?)",
                        (did, "treasure", rel, title, json.dumps(row, ensure_ascii=False), body),
                    )
                    conn.execute(
                        "INSERT INTO docs_fts(doc_id, kind, title_tok, body_tok) VALUES(?,?,?,?)",
                        (did, "treasure", tokenize_cjk(title + " " + row["related"]), tokenize_cjk(body)),
                    )
            elif not PurePosixPath(rel).name.startswith("!Index-"):
                text = full_path.read_text(encoding="utf-8-sig")
                lines = text.splitlines()
                stem = PurePosixPath(rel).stem
                al = list(aliases(lines))
                title = stem + (" " + " ".join(al) if al else "")
                did = f"note:{rel}"
                conn.execute(
                    "INSERT INTO docs(doc_id, kind, path, title, extra_json, raw_text) VALUES(?,?,?,?,?,?)",
                    (did, "note", rel, stem, json.dumps({"aliases": al}, ensure_ascii=False), text),
                )
                conn.execute(
                    "INSERT INTO docs_fts(doc_id, kind, title_tok, body_tok) VALUES(?,?,?,?)",
                    (did, "note", tokenize_cjk(title), tokenize_cjk(text)),
                )
            conn.execute("INSERT OR REPLACE INTO files(path, mtime_ns, size) VALUES(?,?,?)",
                         (rel, mtime_ns, size))
            rebuilt += 1
        conn.commit()

        q_tokens = list(dict.fromkeys(tokenize_cjk(args.query).split()))
        if not q_tokens:
            raise ValueError("查询词不能为空")
        fts_query = " OR ".join(f'"{t}"' for t in q_tokens[:24])
        raw_terms = [t.casefold() for t in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9_]{2,}", args.query)] or q_tokens

        def query_kind(kind, limit):
            rows = conn.execute(
                "SELECT d.doc_id, d.path, d.title, d.extra_json, d.raw_text, "
                "bm25(docs_fts, 3.0, 1.0) AS score "
                "FROM docs_fts JOIN docs d ON d.doc_id = docs_fts.doc_id "
                "WHERE docs_fts.kind = ? AND docs_fts MATCH ? "
                "ORDER BY score ASC LIMIT ?",
                (kind, fts_query, limit),
            ).fetchall()
            out = []
            for did, path, title, extra_json, raw_text, score in rows:
                extra = json.loads(extra_json) if extra_json else {}
                if kind == "treasure":
                    out.append({**extra, "score": round(-score, 3)})
                else:
                    out.append({
                        "path": path,
                        "title": title,
                        "aliases": extra.get("aliases", []),
                        "score": round(-score, 3),
                        "snippet": extract_snippet(raw_text, raw_terms),
                    })
            return out

        t_count = conn.execute("SELECT COUNT(*) FROM docs WHERE kind='treasure'").fetchone()[0]
        n_count = conn.execute("SELECT COUNT(*) FROM docs WHERE kind='note'").fetchone()[0]
        top = max(1, int(args.top))
        return {
            "query": args.query,
            "indexed_treasure": t_count,
            "indexed_notes": n_count,
            "rebuilt_files": rebuilt,
            "treasure_hits": query_kind("treasure", top),
            "note_hits": query_kind("note", top),
        }
    finally:
        conn.close()


def git_changes(root):
    if not (root / ".git").exists():
        return {"git_enabled": False, "rule_changes": [], "note_changes": [], "other_changes": []}
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", str(root), "status", "--porcelain", "-uall"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as err:
        return {"git_enabled": True, "error": str(err), "rule_changes": [], "note_changes": [], "other_changes": []}
    if proc.returncode != 0:
        return {"git_enabled": True, "error": proc.stderr.strip(), "rule_changes": [], "note_changes": [], "other_changes": []}
    rules, notes, others = [], [], []
    for raw in proc.stdout.splitlines():
        if len(raw) < 4:
            continue
        status = raw[:2].strip()
        rel = raw[3:].strip().strip('"').replace("\\", "/")
        entry = {"status": status, "path": rel}
        if "/" not in rel and rel.lower().endswith(".md"):
            rules.append(entry)
        elif any(rel.startswith(p + "/") for p in ACTIVE):
            notes.append(entry)
        else:
            others.append(entry)
    return {"git_enabled": True, "rule_changes": rules, "note_changes": notes, "other_changes": others}


def check_binder_junctions(binder_dir=None):
    bdir = Path(binder_dir) if binder_dir else (Path.home() / ".orca" / "bots" / "binder")
    if not bdir.is_dir():
        return {"present": False, "issues": []}
    src_root = bdir / "skills"
    issues = []
    for sub in (".agents/skills", ".claude/skills"):
        p = bdir / sub
        if not p.exists():
            continue
        if indirect(p.lstat()):
            continue
        # Orca may materialize .agents/skills as a copy; verify byte-level parity against skills/
        if src_root.is_dir():
            src_map = {
                f.relative_to(src_root).as_posix(): digest(f)
                for f in src_root.rglob("*")
                if f.is_file() and "__pycache__" not in f.parts
            }
            dst_map = {
                f.relative_to(p).as_posix(): digest(f)
                for f in p.rglob("*")
                if f.is_file() and "__pycache__" not in f.parts
            }
            drifted = sorted(k for k in (set(src_map) | set(dst_map)) if src_map.get(k) != dst_map.get(k))
            if drifted:
                issues.append({"path": str(p), "issue": "stale_copy_drift", "drifted_files": drifted})
        else:
            issues.append({"path": str(p), "issue": "not_a_junction_or_symlink"})
    return {"present": True, "issues": issues}


def sync_check(root, scopes, args):
    git_info = git_changes(root)
    cat = Catalog(root, scopes, None)
    link_audit = links(cat, scopes)
    junc = check_binder_junctions(args.binder_dir)

    term_hits = []
    if args.term:
        scan_script = Path(args.binder_dir or (Path.home() / ".orca" / "bots" / "binder")) / "skills" / "update-log" / "rule_scan.py"
        if scan_script.is_file():
            cmd = [sys.executable, "-B", str(scan_script), "--json"]
            for t in args.term:
                cmd.extend(["--term", t])
            env = dict(os.environ, OBSIDIAN_VAULT_PATH=str(root))
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
            if proc.stdout.strip():
                try:
                    term_hits = json.loads(proc.stdout).get("hits", [])
                except json.JSONDecodeError:
                    term_hits = []

    actions = []
    if link_audit["broken_links"]:
        actions.append(f"发现 {len(link_audit['broken_links'])} 条断链需修复")
    if link_audit["broken_anchors"]:
        actions.append(f"发现 {len(link_audit['broken_anchors'])} 条断锚点需修复")
    raw_idx = link_audit.get("raw_index", {})
    if raw_idx.get("missing"):
        actions.append(f"Raw 有 {len(raw_idx['missing'])} 篇未登记到 !Index-Raw.md")
    if raw_idx.get("broken"):
        actions.append(f"!Index-Raw.md 有 {len(raw_idx['broken'])} 条失效链接需同步移除")
    if raw_idx.get("outside"):
        actions.append(f"!Index-Raw.md 有 {len(raw_idx['outside'])} 条指向 Raw 外部，应撤下登记")
    dead_idx = sum(len(v) for v in link_audit.get("index_dead_links", {}).values())
    if dead_idx:
        actions.append(f"领域导读有 {dead_idx} 条死链")
    if junc["issues"]:
        actions.append(f"Binder 技能目录存在 {len(junc['issues'])} 处非联接副本风险")
    if git_info.get("rule_changes"):
        actions.append(f"检测到 {len(git_info['rule_changes'])} 份库根规则文档有未提交微调，建议核对是否需变更传播")
    if term_hits:
        actions.append(f"旧词扫描命中 {len(term_hits)} 处残留")

    return {
        "needs_action": bool(actions),
        "action_items": actions,
        "git": git_info,
        "links_summary": {
            "scanned": link_audit["scanned"],
            "broken_links": link_audit["broken_links"],
            "broken_anchors": link_audit["broken_anchors"],
            "index_dead_links": {k: v for k, v in link_audit["index_dead_links"].items() if v},
            "raw_index": raw_idx,
            "near_duplicates": link_audit["near_duplicates"],
        },
        "junctions": junc,
        "term_hits": term_hits,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("diff", "links", "impact", "recall", "sync-check"):
        p = sub.add_parser(cmd)
        p.add_argument("--vault", default=os.getenv("OBSIDIAN_VAULT_PATH") or DEFAULT)
        p.add_argument("--json", action="store_true")
        p.add_argument("--scope", action="append")
        if cmd == "diff":
            p.add_argument("--state-file", required=True)
            p.add_argument("--update-snapshot", action="store_true")
        if cmd == "impact":
            p.add_argument("--target", required=True)
        if cmd == "recall":
            p.add_argument("query", help="要检索的主题、问题或关键词")
            p.add_argument("--top", type=int, default=5)
            p.add_argument("--index-file", default=str(DEFAULT_RECALL_DB))
            p.add_argument("--rebuild", action="store_true")
        if cmd == "sync-check":
            p.add_argument("--term", action="append", default=[])
            p.add_argument("--binder-dir", default=None)
    args = parser.parse_args(argv)
    try:
        root = checked(args.vault)
        if not root.is_dir() or root.parent == root or DEFAULT in root.parents:
            raise ValueError("无效库根")
        scopes = sorted({relative(s) for s in (args.scope or ACTIVE)})
        target = relative(args.target) if args.command == "impact" else None
        if target and not checked(root / target).exists():
            raise ValueError("目标不存在")
        if args.command == "diff":
            result = diff(root, scopes, args)
        elif args.command == "recall":
            result = recall(root, scopes, args)
        elif args.command == "sync-check":
            result = sync_check(root, scopes, args)
        else:
            cat = Catalog(root, scopes, target)
            result = impact(cat, target) if target else links(cat, scopes)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
