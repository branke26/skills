"""Unit tests for recall (SQLite FTS5) and sync-check in vault_ops.py."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import vault_ops as vo


class RecallAndSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.base = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.root = self.base / "vault"
        self.db = self.base / "recall.db"
        for sub in (*vo.ACTIVE, "00-Inbox/Raw"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.put(
            "00-Inbox/!Treasure.md",
            "| 编号 | 类型 | 内容 | 语境 | 关联 | 参考 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| T261227-3 | 概念 | **过度约束**（Overconstraint）· 规则排除了本来能达成目标的做法 | 探店文案卡死 | 规则与目标、过拟合 | [[过度约束]] |\n"
            "| T261227-1 | 命名 | **变更传播**（Change Propagation）· 改一处联动修改其他副本 | 改模板怕漏改 | 单一事实来源 | 2026-12-27 |\n",
        )
        self.put(
            "00-Inbox/!Index-Raw.md",
            "| 编号 | 文件 | 主题 | 提要 |\n| --- | --- | --- | --- |\n",
        )
        self.put("20-Areas/THK-认知资产/过度约束.md", "规则过多会排除本来能完成目标的可行路径，造成过度约束。")
        self.put("00-Inbox/BrAn.KE/private.md", "绝对禁止召回的机密关键词：XYZSECRET999")

    def put(self, rel, body="测试"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        return p

    def cli(self, cmd, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            vo.main([cmd, "--vault", str(self.root), "--json", *map(str, args)])
        return json.loads(stdout.getvalue())

    def test_recall_chinese_and_english_and_excludes_forbidden(self):
        r1 = self.cli("recall", "规则排除可行做法", "--index-file", self.db)
        self.assertEqual(r1["indexed_treasure"], 2)
        self.assertEqual(r1["indexed_notes"], 1)
        self.assertEqual(r1["treasure_hits"][0]["id"], "T261227-3")
        self.assertEqual(r1["note_hits"][0]["title"], "过度约束")

        # Incremental run should rebuild 0 files
        r2 = self.cli("recall", "Change Propagation", "--index-file", self.db)
        self.assertEqual(r2["rebuilt_files"], 0)
        self.assertEqual(r2["treasure_hits"][0]["id"], "T261227-1")

        # Forbidden folder must NEVER be indexed
        r3 = self.cli("recall", "XYZSECRET999", "--index-file", self.db)
        self.assertEqual(r3["note_hits"], [])
        self.assertEqual(r3["treasure_hits"], [])

    def test_recall_rejects_db_inside_vault(self):
        with self.assertRaises(SystemExit):
            self.cli("recall", "过度约束", "--index-file", self.root / "bad.db")

    def test_sync_check_detects_git_rule_change_and_unregistered_raw(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "test@local"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Test"], check=True)
        self.put("AGENTS.md", "# 初始规则\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-q", "-m", "init"], check=True)

        # Simulate manual tweaks: edit AGENTS.md + drop an unregistered file into Raw
        self.put("AGENTS.md", "# 微调后的规则\n")
        self.put("00-Inbox/Raw/手放新文件.md", "新内容")
        res = self.cli("sync-check", "--binder-dir", self.base / "nonexistent-binder")
        self.assertTrue(res["needs_action"])
        self.assertEqual(res["git"]["rule_changes"][0]["path"], "AGENTS.md")
        self.assertEqual(res["links_summary"]["raw_index"]["missing"], ["00-Inbox/Raw/手放新文件.md"])


if __name__ == "__main__":
    unittest.main()
