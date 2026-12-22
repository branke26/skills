"""Isolated fixtures live beside these tests. Never use the user's vault."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import vault_ops as vo


class VaultTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.base = Path(tmp.name)
        self.assertEqual(self.base.resolve().parent, HERE)
        self.addCleanup(tmp.cleanup)
        self.root = self.base / "vault"
        self.state = self.base / "scan-state.json"
        for sub in vo.ACTIVE:
            (self.root / sub).mkdir(parents=True)

    def put(self, name, body="测试"):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        return p

    def cli(self, cmd, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            vo.main([cmd, "--vault", str(self.root), "--json", *map(str, args)])
        return json.loads(stdout.getvalue())

    def diff(self, *args):
        return self.cli("diff", "--state-file", self.state, *args)

    def test_changes_and_read_only(self):
        a = self.put("00-Inbox/a.md", "aa")
        b = self.put("20-Areas/b.md")
        self.assertTrue(self.diff()["baseline_initialized"])
        self.assertFalse(self.state.exists())
        self.assertEqual(self.diff("--update-snapshot")["total"], 2)
        original = self.state.read_bytes()
        self.assertFalse(original.startswith(b"\xef\xbb\xbf"))
        before = a.stat()
        a.write_text("bb", encoding="utf-8")
        os.utime(a, ns=(before.st_atime_ns, before.st_mtime_ns))
        b.unlink()
        c = self.put("10-Projects/c.base")
        result = self.diff()
        self.assertEqual(result["added"], ["10-Projects/c.base"])
        self.assertEqual(result["modified"], ["00-Inbox/a.md"])
        self.assertEqual(result["deleted"], ["20-Areas/b.md"])
        self.assertEqual(original, self.state.read_bytes())
        self.diff("--update-snapshot")
        os.utime(c, (1000000000, 1000000000))
        self.assertEqual(self.diff()["modified"], [])
        self.assertEqual(len(list(self.base.iterdir())), 2)

    def test_snapshot_integrity(self):
        self.diff("--update-snapshot")
        previous = self.state.read_bytes()
        self.put("00-Inbox/a.md")
        with patch.object(vo.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(SystemExit):
                self.diff("--update-snapshot")
        self.assertEqual(self.state.read_bytes(), previous)
        with self.assertRaises(SystemExit):
            self.diff("--scope", "00-Inbox", "--update-snapshot")
        self.assertEqual(self.state.read_bytes(), previous)

    def test_scopes(self):
        self.put("00-Inbox/a.md", "[[域外]] [[可能在别处]] [[20-Areas/缺失]]")
        self.put("20-Areas/域外.md")
        self.put("10-Projects/a.base", "[[00-Inbox/a]]")
        r = self.cli("links", "--scope", "00-Inbox", "--scope", "10-Projects")
        self.assertEqual(r["scanned"], 2)
        self.assertEqual([i["link"] for i in r["broken_links"]], ["[[20-Areas/缺失]]"])
        self.assertEqual([i["link"] for i in r["unverified"]], ["[[可能在别处]]"])
        self.assertEqual(self.diff("--scope", "00-Inbox", "--scope", "00-Inbox/a.md")["total"], 1)

    def test_markdown(self):
        self.put("20-Areas/概念.md", "---\naliases: [同义, '简称']\n---\n## 实例 ##\n正文 ^ok\n"
                 "```python\n# 伪标题\n[[00-Inbox/假]]\n```\n~~~\n^fake\n~~~")
        self.put("90 Attachments/相册/一.png")
        self.put("00-Inbox/a.md", "## 开头\n[[#开头]] [[同义#实例|显示]] [[简称#^ok]]\n"
                 "![[一.png|400]] ![[90 Attachments/相册/一.png]]\n"
                 "[[概念#伪标题]] [[概念#^fake]]\n![[失效.png]] [[20-Areas/缺失]]\n"
                 "`[[20-Areas/忽略]]`\n[[../20-Areas/概念#实例]]")
        r = self.cli("links")
        self.assertEqual([i["link"] for i in r["broken_links"]], ["![[失效.png]]", "[[20-Areas/缺失]]"])
        self.assertEqual([i["anchor"] for i in r["broken_anchors"]], ["伪标题", "^fake"])
        self.assertFalse(r["unverified"])

    def test_indexes(self):
        idx = "20-Areas/视频/!Index-视频.md"
        self.put(idx, "[[已收]] [[20-Areas/视频/已移除]]\n```dataview\n[[未收]]\n```")
        self.put("20-Areas/视频/剪辑/已收.md")
        self.put("20-Areas/视频/剪辑/未收.md")
        self.put("00-Inbox/Raw/a.md")
        self.put("00-Inbox/Raw/b.md")
        self.put("00-Inbox/!Index-Raw.md", "| [[a]] | 示例 | 文字 | 2026-12-22 |")
        r = self.cli("links")
        self.assertEqual(r["uncurated_index_notes"][idx], ["20-Areas/视频/剪辑/未收.md"])
        self.assertEqual(r["index_dead_links"][idx][0]["line"], 1)
        self.assertEqual(r["raw_index"]["missing"], ["00-Inbox/Raw/b.md"])

    def test_rename_leaves_short_links_unverified(self):
        target = "20-Areas/领域/原题.md"
        note = self.put(target)
        index = "20-Areas/领域/!Index-领域.md"
        source = "10-Projects/计划.md"
        for path in (index, source):
            self.put(path, "[[原题]]")
        before = self.cli("impact", "--target", target)["references"]
        self.assertCountEqual([item["source"] for item in before], [index, source])

        note.rename(note.with_name("新题.md"))
        with self.assertRaises(SystemExit):
            self.cli("impact", "--target", target)
        result = self.cli("links")
        self.assertFalse(result["broken_links"])
        self.assertCountEqual(
            [item["source"] for item in result["unverified"]], [index, source]
        )
        self.assertEqual(result["index_unverified"][index][0]["link"], "[[原题]]")

    def test_raw_audit_requires_index_in_scope(self):
        raw = "00-Inbox/Raw/未登记.md"
        index = "00-Inbox/!Index-Raw.md"
        self.put(raw)
        self.put(index, "# Raw")
        self.assertEqual(self.cli("links", "--scope", "00-Inbox/Raw")["raw_index"], {})
        result = self.cli("links", "--scope", "00-Inbox/Raw", "--scope", index)
        self.assertEqual(result["raw_index"]["missing"], [raw])

    def test_impact(self):
        dest = "20-Areas/域/笔记.md"
        note = self.put(dest, "---\naliases:\n  - 原题\n---\n## 标题")
        self.put("20-Areas/域/另篇.md")
        self.put("00-Inbox/a.md", "\n[[原题#标题\\|显示]]\n![[另篇]]\n```dataview\nFROM \"20-Areas/域\"\n```")
        self.put("30-MOC/map.base", 'x: "[[笔记]]"\ny: "20-Areas/域/笔记.md"')
        items = self.cli("impact", "--target", dest)["references"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["line"], 2)
        self.assertEqual(items[0]["anchor"], "标题")
        self.assertEqual(items[0]["sha256"], hashlib.sha256(note.read_bytes()).hexdigest())
        scope = self.cli("impact", "--target", "20-Areas/域", "--scope", "00-Inbox")
        self.assertEqual([i["line"] for i in scope["references"]], [2, 3, 5])
        query = scope["references"][-1]
        self.assertEqual(query["kind"], "directory_query")
        self.assertIsNone(query["sha256"])

    def test_ambiguity(self):
        self.put("20-Areas/A/原句.md")
        self.put("20-Areas/A/原句 (1).md")
        self.put("20-Areas/B/原句.md")
        self.put("00-Inbox/示例.md", "[[原句]]")
        r = self.cli("links")
        self.assertTrue(r["near_duplicates"][0]["same_directory"])
        self.assertEqual(len(r["ambiguous"]), 1)

    def test_forbidden(self):
        bad = ["00-Inbox/BrAn.KE", "40-Archives", ".trash", ".obsidian", ".git"]
        for prefix in bad:
            self.put(prefix + "/trap.md")
        for name in ["a.pem", "b.KEY", ".env.local", "credentials.json", "API-key.md"]:
            self.put("00-Inbox/" + name)
        self.put("00-Inbox/可见.md")
        self.assertEqual(self.diff()["total"], 1)
        self.assertEqual(self.cli("links")["scanned"], 1)
        for value in bad + ["../other", "00-Inbox/../.trash", "C:\\", "/outside", "00-Inbox/b.KEY",
                            "00-Inbox/bran.ke./trap.md", "00-Inbox/.env.local", "00-Inbox/a.md:stream"]:
            with self.subTest(path=value):
                with self.assertRaises(SystemExit):
                    self.cli("links", "--scope", value)
                with self.assertRaises(SystemExit):
                    self.cli("impact", "--target", value)
        for p in [self.root / "state.json", self.base / "x.pem", self.base / ".env.json"]:
            with self.assertRaises(SystemExit):
                self.cli("diff", "--state-file", p, "--update-snapshot")
            self.assertFalse(p.exists())

    def test_reparse_and_hardlinks(self):
        external = self.base / "external"
        external.mkdir()
        note = external / "hidden.md"
        note.write_text("[[00-Inbox/missing]]", encoding="utf-8")
        link = self.root / "00-Inbox/junction"
        os.link(note, self.root / "00-Inbox/hard.md")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(external), str(link))
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(external, target_is_directory=True)
        self.assertEqual(self.diff()["total"], 0)
        self.assertEqual(self.cli("links")["scanned"], 0)
        with self.assertRaises(SystemExit):
            self.cli("impact", "--target", "00-Inbox/junction/hidden.md")
        with self.assertRaises(SystemExit):
            self.cli("links", "--scope", "00-Inbox/junction")
        self.assertTrue(note.exists())


if __name__ == "__main__":
    unittest.main()
