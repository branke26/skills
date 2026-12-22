"""Read-only Obsidian inventory, link audit and inbound references (Python 3.10+)."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import posixpath
import re
import stat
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("diff", "links", "impact"):
        p = sub.add_parser(cmd)
        p.add_argument("--vault", default=os.getenv("OBSIDIAN_VAULT_PATH") or DEFAULT)
        p.add_argument("--json", action="store_true")
        p.add_argument("--scope", action="append")
        if cmd == "diff":
            p.add_argument("--state-file", required=True)
            p.add_argument("--update-snapshot", action="store_true")
        if cmd == "impact":
            p.add_argument("--target", required=True)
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
        else:
            cat = Catalog(root, scopes, target)
            result = impact(cat, target) if target else links(cat, scopes)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
