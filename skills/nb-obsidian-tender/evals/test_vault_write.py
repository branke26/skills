"""Unit tests for deterministic write kernel vault_write.py (strictly isolated fixtures)."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import vault_ops as vo
import vault_write as vw

TREASURE_HEADER = (
    "| 编号 | 类型 | 内容 | 语境 | 关联 | 参考 |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)
RAW_HEADER = (
    "| 编号 | 文件 | 主题 | 提要 |\n"
    "| --- | --- | --- | --- |\n"
)


class VaultWriteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.base = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.root = self.base / "vault"
        for sub in (*vo.ACTIVE, "00-Inbox/Raw"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.put("00-Inbox/!Treasure.md", TREASURE_HEADER)
        self.put("00-Inbox/!Index-Raw.md", RAW_HEADER)

    def put(self, rel, body="测试正文"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        return p

    def cli(self, cmd, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            vw.main([cmd, "--vault", str(self.root), "--json", *map(str, args)])
        return json.loads(stdout.getvalue())

    def test_treasure_numbering_daily_and_cross_day(self):
        r1 = self.cli("treasure-add", "--type", "概念", "--content", "**过拟合** · 样本巧合当规律", "--date", "261227")
        r2 = self.cli("treasure-add", "--type", "命名", "--content", "**变更传播** · 改一处联动其他处", "--date", "261227")
        r3 = self.cli("treasure-add", "--type", "洞见", "--content", "**边界** · 规则太严会卡死", "--date", "261228")
        self.assertEqual(r1["id"], "T261227-1")
        self.assertEqual(r2["id"], "T261227-2")
        self.assertEqual(r3["id"], "T261228-1")
        self.assertTrue(r1["verified"])
        # Newest on top
        lines = (self.root / "00-Inbox/!Treasure.md").read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[2].startswith("| T261228-1 |"))
        self.assertTrue(lines[3].startswith("| T261227-2 |"))

    def test_treasure_ignores_old_qn_and_escapes_pipes_newlines(self):
        self.put(
            "00-Inbox/!Treasure.md",
            TREASURE_HEADER + "| Q261227-5 | 问题 | 旧问题 | 语境 | 关联 | [[笔记]] |\n",
        )
        r = self.cli(
            "treasure-add",
            "--type", "澄清",
            "--content", "A | B\n第二行",
            "--context", "原话|补充",
            "--date", "261227",
        )
        self.assertEqual(r["id"], "T261227-1")
        self.assertIn("A ｜ B 第二行", r["row"])
        self.assertIn("原话｜补充", r["row"])

    def test_treasure_cross_type_dedup(self):
        self.cli("treasure-add", "--type", "概念", "--content", "过度约束排除了可行方案", "--date", "261227")
        dup = self.cli("treasure-add", "--type", "洞见", "--content", "过度约束排除了可行方案", "--date", "261227")
        self.assertEqual(dup["action"], "duplicate_found")
        self.assertFalse(dup["written"])

    def test_treasure_update_preserves_id_and_requires_apply(self):
        self.cli("treasure-add", "--type", "问题", "--content", "旧内容", "--date", "261227")
        dry = self.cli("treasure-update", "--id", "T261227-1", "--type", "洞见", "--content", "新内容")
        self.assertEqual(dry["action"], "dry_run")
        self.assertIn("旧内容", (self.root / "00-Inbox/!Treasure.md").read_text(encoding="utf-8"))

        done = self.cli("treasure-update", "--id", "T261227-1", "--type", "洞见", "--content", "新内容", "--apply")
        self.assertEqual(done["action"], "updated")
        self.assertEqual(done["id"], "T261227-1")
        self.assertEqual(done["after"]["类型"], "洞见")

    def test_treasure_remove_max_seq_protection_and_no_reuse(self):
        self.cli("treasure-add", "--type", "概念", "--content", "条目一", "--date", "261228")
        self.cli("treasure-add", "--type", "概念", "--content", "条目二", "--date", "261228")
        self.put("20-Areas/note.md", "这里提到了 T261228-2")

        dry = self.cli("treasure-remove", "--id", "T261228-2", "--date", "261228")
        self.assertEqual(dry["action"], "dry_run")
        self.assertEqual(dry["max_seq_update"], "T261228-2")
        self.assertEqual(len(dry["mentions"]), 1)

        rem = self.cli("treasure-remove", "--id", "T261228-2", "--date", "261228", "--apply")
        self.assertEqual(rem["action"], "removed")
        # Next add same day must skip 2 and issue 3
        nxt = self.cli("treasure-add", "--type", "概念", "--content", "条目三", "--date", "261228")
        self.assertEqual(nxt["id"], "T261228-3")

    def test_treasure_remove_non_max_does_not_touch_max_seq(self):
        self.cli("treasure-add", "--type", "概念", "--content", "条目一", "--date", "261228")
        self.cli("treasure-add", "--type", "概念", "--content", "条目二", "--date", "261228")
        rem = self.cli("treasure-remove", "--id", "T261228-1", "--date", "261228", "--apply")
        self.assertIsNone(rem["max_seq_update"])
        self.assertNotIn("max-seq", (self.root / "00-Inbox/!Treasure.md").read_text(encoding="utf-8"))

    def test_raw_add_multi_comment_compat_and_remove_collapses_comments(self):
        self.put(
            "00-Inbox/!Index-Raw.md",
            "<!-- max-seq: R261225-3 -->\n\n<!-- max-seq: R261228-2 -->\n\n" + RAW_HEADER,
        )
        self.put("00-Inbox/Raw/新稿.md", "正文")
        r = self.cli("raw-add", "--file", "新稿", "--topic", "测试", "--summary", "摘要", "--date", "261228")
        self.assertEqual(r["id"], "R261228-3")
        # Dedup check
        dup = self.cli("raw-add", "--file", "新稿", "--topic", "测试", "--summary", "摘要", "--date", "261228")
        self.assertEqual(dup["action"], "dedup_skipped")
        self.assertEqual(dup["id"], "R261228-3")
        # Remove today's max collapses duplicate R max-seq comments into one canonical line
        rem = self.cli("raw-remove", "--file", "新稿", "--date", "261228", "--apply")
        self.assertEqual(rem["max_seq_update"], "R261228-3")
        raw_txt = (self.root / "00-Inbox/!Index-Raw.md").read_text(encoding="utf-8")
        self.assertEqual(raw_txt.count("max-seq"), 1)
        self.assertIn("<!-- max-seq: R261228-3 -->", raw_txt)

    def test_safe_move_from_raw_rewrites_links_and_updates_raw_index(self):
        self.put("00-Inbox/Raw/草稿原题.md", "# 内容\n## 关键节\n正文")
        self.cli("raw-add", "--file", "草稿原题", "--topic", "AI", "--summary", "草稿", "--date", "261228")
        self.put(
            "20-Areas/LRN-测试/引用页.md",
            "普通 [[草稿原题]]，带别名 [[草稿原题|看这里]]，带锚点 [[00-Inbox/Raw/草稿原题#关键节]]\n"
            "| 表内 | [[草稿原题\\|别名]] |\n",
        )
        # Dry run first
        dry = self.cli(
            "safe-move",
            "--src", "00-Inbox/Raw/草稿原题.md",
            "--dst", "20-Areas/LRN-测试/正式新题.md",
            "--date", "261228",
        )
        self.assertEqual(dry["action"], "dry_run")
        self.assertTrue((self.root / "00-Inbox/Raw/草稿原题.md").exists())
        self.assertEqual(dry["raw_index_action"]["action"], "remove_row")
        self.assertEqual(dry["raw_index_action"]["max_seq_update"], "R261228-1")

        # Apply
        done = self.cli(
            "safe-move",
            "--src", "00-Inbox/Raw/草稿原题.md",
            "--dst", "20-Areas/LRN-测试/正式新题.md",
            "--date", "261228",
            "--apply",
        )
        self.assertEqual(done["action"], "moved")
        self.assertFalse((self.root / "00-Inbox/Raw/草稿原题.md").exists())
        self.assertTrue((self.root / "20-Areas/LRN-测试/正式新题.md").exists())
        self.assertEqual(done["post_check"]["broken_links"], 0)
        self.assertEqual(done["post_check"]["broken_anchors"], 0)
        ref_txt = (self.root / "20-Areas/LRN-测试/引用页.md").read_text(encoding="utf-8")
        self.assertIn("[[正式新题]]", ref_txt)
        self.assertIn("[[正式新题|看这里]]", ref_txt)
        self.assertIn("[[正式新题#关键节]]", ref_txt)
        self.assertIn("[[正式新题\\|别名]]", ref_txt)
        raw_txt = (self.root / "00-Inbox/!Index-Raw.md").read_text(encoding="utf-8")
        self.assertNotIn("[[草稿原题]]", raw_txt)
        self.assertIn("<!-- max-seq: R261228-1 -->", raw_txt)

    def test_safe_move_rename_inside_raw_keeps_id(self):
        self.put("00-Inbox/Raw/旧名.md", "正文")
        self.cli("raw-add", "--file", "旧名", "--topic", "AI", "--summary", "提要", "--date", "261228")
        done = self.cli(
            "safe-move",
            "--src", "00-Inbox/Raw/旧名.md",
            "--dst", "00-Inbox/Raw/新名.md",
            "--apply",
        )
        self.assertEqual(done["raw_index_action"]["action"], "rename_link")
        raw_txt = (self.root / "00-Inbox/!Index-Raw.md").read_text(encoding="utf-8")
        self.assertIn("| R261228-1 | [[新名]] |", raw_txt)

    def test_safe_trash_moves_to_trash_and_cleans_raw_index(self):
        self.put("00-Inbox/Raw/废弃稿.md", "内容")
        self.cli("raw-add", "--file", "废弃稿", "--topic", "杂项", "--summary", "待删", "--date", "261228")
        dry = self.cli("safe-trash", "--target", "00-Inbox/Raw/废弃稿.md", "--date", "261228")
        self.assertEqual(dry["action"], "dry_run")
        self.assertTrue((self.root / "00-Inbox/Raw/废弃稿.md").exists())

        done = self.cli("safe-trash", "--target", "00-Inbox/Raw/废弃稿.md", "--date", "261228", "--apply")
        self.assertTrue(done["verified_removed"])
        self.assertFalse((self.root / "00-Inbox/Raw/废弃稿.md").exists())
        self.assertTrue((self.root / done["trash_dest"]).exists())
        self.assertNotIn("[[废弃稿]]", (self.root / "00-Inbox/!Index-Raw.md").read_text(encoding="utf-8"))

    def test_forbidden_paths_are_hard_blocked(self):
        self.put("00-Inbox/BrAn.KE/secret.md", "私密")
        self.put("00-Inbox/Raw/normal.md", "正常")
        for bad_args in [
            ["safe-trash", "--target", "00-Inbox/BrAn.KE/secret.md", "--apply"],
            ["safe-move", "--src", "00-Inbox/Raw/normal.md", "--dst", "00-Inbox/BrAn.KE/x.md", "--apply"],
            ["safe-move", "--src", "00-Inbox/Raw/normal.md", "--dst", "40-Archives/x.md", "--apply"],
            ["safe-move", "--src", "00-Inbox/Raw/normal.md", "--dst", ".obsidian/x.md", "--apply"],
        ]:
            with self.assertRaises(SystemExit):
                self.cli(*bad_args)


if __name__ == "__main__":
    unittest.main()
