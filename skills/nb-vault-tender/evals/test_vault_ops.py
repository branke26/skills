#!/usr/bin/env python3
"""Isolated regression test suite for scripts/vault_ops.py.

All fixtures are created strictly inside temporary directories outside any real vault.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = SKILL_ROOT / "scripts" / "vault_ops.py"

# Import module directly without writing bytecode.
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPT_PATH.parent))
import vault_ops  # noqa: E402


def run_cli(*cli_args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT_PATH), *cli_args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def snapshot_tree(root: Path) -> dict[str, tuple[int, int]]:
    """Record (size, mtime_ns) for every real file under root without following symlinks/junctions."""
    snap: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Prune symlinks/junctions before descending.
        kept_dirs: list[str] = []
        for d in dirnames:
            dp = Path(dirpath) / d
            if not vault_ops.is_symlink_or_junction(dp):
                kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in filenames:
            fp = Path(dirpath) / fname
            if not vault_ops.is_symlink_or_junction(fp):
                st = os.lstat(fp)
                snap[fp.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return snap


class TestVaultOpsStaticSafety(unittest.TestCase):
    """Verify scripts/vault_ops.py is strictly read-only with zero external/network calls."""

    def test_no_forbidden_imports_or_write_calls(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(SCRIPT_PATH))

        forbidden_modules = {
            "subprocess",
            "shutil",
            "urllib",
            "http",
            "socket",
            "requests",
            "ftplib",
            "smtplib",
            "ctypes",
        }
        forbidden_attrs = {
            "write_text",
            "write_bytes",
            "unlink",
            "rmdir",
            "mkdir",
            "rename",
            "remove",
            "makedirs",
            "system",
            "popen",
            "chmod",
            "open",
        }
        forbidden_os_attrs = {"replace", "link", "symlink", "truncate", "utime"}

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    self.assertNotIn(root_mod, forbidden_modules, f"Forbidden import: {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                root_mod = node.module.split(".")[0]
                self.assertNotIn(root_mod, forbidden_modules, f"Forbidden from-import: {node.module}")
            elif isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, forbidden_attrs, f"Forbidden attribute call: {node.attr}")
                if isinstance(node.value, ast.Name) and node.value.id == "os":
                    self.assertNotIn(node.attr, forbidden_os_attrs, f"Forbidden os.{node.attr}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "open", "Should use read_text() only, never raw open()")


class TestVaultOpsIsolatedTempVault(unittest.TestCase):
    """End-to-end tests on an isolated temporary vault covering all checks & security boundaries."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="nb_vault_tender_test_")
        self.base = Path(self._tmp.name)
        self.vault = self.base / "temp_vault"
        self.outside = self.base / "outside_secret_dir"
        self.vault.mkdir()
        self.outside.mkdir()
        (self.outside / "secret_note.md").write_text("# Outside\nDo not read\n", encoding="utf-8")

        # Forbidden zones inside vault
        self._write("00-Inbox/BrAn.KE/private_memo.md", "top secret [[broken/link]]\n")
        self._write(".trash/deleted_note.md", "deleted [[broken/trash]]\n")
        self._write(".obsidian/plugins.md", "internal\n")
        self._write("40-Archives/old_project.md", "# Old\n[[nonexistent/path]]\n")
        self._write("20-Areas/主题A/.env", "TOKEN=placeholder\n")

        # Allowed domain A (links, aliases, anchors, embeds, code blocks, headings)
        self._write(
            "20-Areas/主题A/目标笔记.md",
            (
                "---\nstatus: active\n---\n"
                "## 一、核心原则\n\n"
                "### 子原则 Alpha\n\n"
                "这是一段带块标识的说明 ^blk-alpha\n\n"
                "## 二、边界与反例\n\n"
                "正文内锚点：[[#一、核心原则|回到原则]] 与 [[#^blk-alpha]]\n"
            ),
        )
        self._write(
            "20-Areas/主题A/索引测试.md",
            (
                "# 索引测试\n\n"
                "#### 跳级标题\n\n"
                "- 别名链接：[[20-Areas/主题A/目标笔记|自定义别名]]\n"
                "- 嵌套锚点：[[20-Areas/主题A/目标笔记#一、核心原则#子原则 Alpha|嵌套别名]]\n"
                "- 表格转义别名：| 列 | [[20-Areas/主题A/目标笔记#二、边界与反例\\|表格别名]] |\n"
                "- 块引用：[[目标笔记#^blk-alpha]]\n"
                "- 嵌入：![[目标笔记]]\n"
                "- 缺失锚点：[[20-Areas/主题A/目标笔记#不存在的章节]]\n"
                "- 显式断链：[[20-Areas/主题A/确实不存在]]\n"
                "- 范围外纯文件名（不应伪判死链）：[[范围外概念]]\n"
                "- 指向冻结区（不应判死链）：[[40-Archives/old_project]]\n"
                "- 指向敏感目录（应拦截）：[[00-Inbox/BrAn.KE/private_memo]]\n"
                "- 行内代码假链：`[[20-Areas/主题A/行内假链]]`\n\n"
                "```markdown\n"
                "[[20-Areas/主题A/代码块假链]]\n"
                "```\n"
            ),
        )

        # Duplicate names across two allowed folders + near-duplicate name
        self._write("20-Areas/主题A/条件前置.md", "领域A中的条件前置。\n")
        self._write("20-Areas/主题B/条件前置.md", "领域B中的条件前置。\n")
        self._write("20-Areas/主题B/条件-前置.md", "近似名测试。\n")
        self._write("20-Areas/主题B/范围外概念.md", "位于主题B，扫描主题A时不在范围内。\n")

        # Local MOC for 主题A
        self._write(
            "20-Areas/主题A/主题A-MOC.md",
            (
                "# 主题A MOC\n\n"
                "- [[20-Areas/主题A/目标笔记]] — 核心原则与边界定义\n"
                "- [[20-Areas/主题A/条件前置]]\n"
                "- [[20-Areas/主题A/缺失条目]] — 测试 MOC 显式断链\n"
            ),
        )

        # Raw & Raw-Index.md
        self._write("00-Inbox/Raw/素材一.md", "素材一正文\n")
        self._write("00-Inbox/Raw/素材二未入表.md", "素材二正文\n")
        self._write(
            "00-Inbox/Raw-Index.md",
            (
                "## 统计\n\n"
                "| 维度 | 数量 |\n"
                "|---|---|\n"
                "| 笔记数量 | 2 |\n\n"
                "## 完整文件清单\n\n"
                "| 文件 | 主题聚类 | 录入日期 |\n"
                "|---|---|---|\n"
                "| [[素材一]] | 测试主题 | 2026-12-18 |\n"
                "| [[已迁出素材]] | 测试主题 | 2026-12-17 |\n\n"
                "## 按主题聚类\n\n"
                "### 测试主题\n\n"
                "- [[素材一]] — 摘要\n"
                "- [[仅在聚类中]] — 摘要\n"
            ),
        )

        # Question-Index.md
        self._write(
            "00-Inbox/Question-Index.md",
            (
                "> 问题台账\n\n"
                "| ID | 主题 | 问题 | 情境 / 卡点 | 笔记 |\n"
                "|---|---|---|---|---|\n"
                "| Q261218-1 | 主题A | 如何写原则？ | 需要核对锚点 | [[20-Areas/主题A/目标笔记#一、核心原则\\|别名]] |\n"
                "| Q261218-2 | 主题A | 锚点缺失测试 | 锚点写错 | [[20-Areas/主题A/目标笔记#错锚点]] |\n"
                "| Q261218-3 | 主题A | 路径缺失测试 | 路径写错 | [[20-Areas/主题A/不存在]] |\n"
                "| Q261218-1 | 主题A | 重复ID测试 | 重复ID | [[20-Areas/主题A/目标笔记]] |\n"
            ),
        )

    def tearDown(self) -> None:
        # Remove any NTFS junction before TemporaryDirectory cleanup so Windows rmtree never chokes.
        for candidate in (
            self.vault / "20-Areas" / "主题A" / "junction_to_outside",
            self.vault / "20-Areas" / "主题A" / "symlink_to_outside",
        ):
            if candidate.exists() or vault_ops.is_symlink_or_junction(candidate):
                try:
                    os.rmdir(candidate)
                except OSError:
                    try:
                        candidate.unlink()
                    except OSError:
                        pass
        self._tmp.cleanup()

    def _write(self, rel: str, content: str) -> Path:
        p = self.vault / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_requires_explicit_scope_no_default_full_vault(self) -> None:
        code, _out, err = run_cli("--vault", str(self.vault), "--checks", "links-headings")
        self.assertEqual(code, 2)
        self.assertIn("--scope", err)

    def test_blocks_forbidden_frozen_and_out_of_vault_scopes(self) -> None:
        for bad_scope, expected_reason in (
            ("00-Inbox/BrAn.KE", "forbidden_sensitive_dir"),
            ("00-Inbox/bran.ke/private_memo.md", "forbidden_sensitive_dir"),
            (".trash", "forbidden_system_or_trash"),
            (".obsidian", "forbidden_system_or_trash"),
            ("40-Archives", "frozen_archive_zone"),
            ("../outside_secret_dir", "out_of_vault_path"),
            ("20-Areas/主题A/.env", "forbidden_credential_file"),
        ):
            code, out, _err = run_cli(
                "--vault",
                str(self.vault),
                "--checks",
                "links-headings",
                "--scope",
                bad_scope,
                "--format",
                "json",
            )
            self.assertEqual(code, 2, f"Expected exit 2 for blocked scope {bad_scope}")
            data = json.loads(out)
            self.assertEqual(data["scanned_file_count"], 0)
            self.assertEqual(data["unchecked"]["blocked_scopes"][0]["reason"], expected_reason)

    def test_skips_nested_forbidden_and_windows_junction_or_symlink(self) -> None:
        # Create a real directory junction on Windows (requires no elevation) or symlink on POSIX.
        link_dir = self.vault / "20-Areas" / "主题A" / "junction_to_outside"
        created_link = False
        if os.name == "nt":
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_dir), str(self.outside)],
                capture_output=True,
                text=True,
                check=False,
            )
            created_link = proc.returncode == 0
        else:
            os.symlink(self.outside, link_dir)
            created_link = True

        self.assertTrue(created_link, "Failed to create temp junction/symlink for security test")
        self.assertTrue(vault_ops.is_symlink_or_junction(link_dir))

        # Direct scope pointing at the junction or through it must be blocked.
        for j_scope in (
            "20-Areas/主题A/junction_to_outside",
            "20-Areas/主题A/junction_to_outside/secret_note.md",
        ):
            code_direct, out_direct, _ = run_cli(
                "--vault",
                str(self.vault),
                "--checks",
                "links-headings",
                "--scope",
                j_scope,
                "--format",
                "json",
            )
            self.assertEqual(code_direct, 2)
            direct_data = json.loads(out_direct)
            self.assertEqual(
                direct_data["unchecked"]["blocked_scopes"][0]["reason"],
                "symlink_or_junction_blocked",
            )

        code, out, _ = run_cli(
            "--vault", str(self.vault), "--checks", "impact",
            "--target", "20-Areas/主题A/junction_to_outside/secret_note.md",
            "--scope", "20-Areas/主题A/junction_to_outside",
            "--format", "json",
        )
        self.assertEqual(code, 2)
        impact_report = json.loads(out)
        self.assertEqual(impact_report["results"]["impact"]["blocked_targets"][0]["reason"], "symlink_or_junction_blocked")
        self.assertEqual(impact_report["unchecked"]["blocked_scopes"][0]["reason"], "symlink_or_junction_blocked")

        # Scanning parent scope must skip the junction AND .env without reading outside_secret_dir.
        code_parent, out_parent, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "links-headings",
            "--scope",
            "20-Areas/主题A",
            "--format",
            "json",
        )
        self.assertEqual(code_parent, 0)
        parent_data = json.loads(out_parent)
        skipped_map = {s["path"]: s["reason"] for s in parent_data["unchecked"]["skipped_entries"]}
        self.assertEqual(skipped_map.get("20-Areas/主题A/junction_to_outside"), "symlink_or_junction_blocked")
        self.assertEqual(skipped_map.get("20-Areas/主题A/.env"), "forbidden_credential_file")
        self.assertNotIn("20-Areas/主题A/junction_to_outside/secret_note.md", json.dumps(parent_data))

        # Also verify scanning 00-Inbox skips BrAn.KE completely.
        code_inbox, out_inbox, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "links-headings",
            "--scope",
            "00-Inbox",
            "--format",
            "json",
        )
        self.assertEqual(code_inbox, 0)
        inbox_data = json.loads(out_inbox)
        inbox_skipped = {s["path"]: s["reason"] for s in inbox_data["unchecked"]["skipped_entries"]}
        self.assertEqual(inbox_skipped.get("00-Inbox/BrAn.KE"), "forbidden_sensitive_dir")
        self.assertNotIn("private_memo", out_inbox)

    def test_is_symlink_or_junction_reparse_tag_unit(self) -> None:
        fake_st = mock.Mock()
        fake_st.st_reparse_tag = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
        fake_st.st_file_attributes = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        with mock.patch.object(Path, "is_symlink", return_value=False), mock.patch.object(
            os, "lstat", return_value=fake_st
        ):
            if os.name == "nt":
                self.assertTrue(vault_ops.is_symlink_or_junction(self.vault / "fake"))

    def test_impact_scoped_inbound_links_hashes_and_uncertainty(self) -> None:
        target = "20-Areas/主题A/目标 # 一.md"
        raw = "00-Inbox/Raw/素材一.md"
        index = "20-Areas/主题A/!Index-主题A.md"
        base = "20-Areas/主题A/视图.base"
        duplicate = "20-Areas/主题B/目标 # 一.md"
        target_file = self._write(
            target,
            '---\naliases: ["别称, 一", "另一别称"]\n---\n## Main Heading\n\n块文字 ^block-x\n',
        )
        self._write(duplicate, "# 同名\n")
        self._write("不在范围的来链.md", f"[[{target}]]\n")
        self._write(
            index,
            '---\nrelated: "[[目标 %23 一#Main Heading]]"\n---\n'
            "- ![[目标 %23 一#^block-x\\|表格别名]]\n"
            "- [[20-Areas/主题A/目标 %23 一#不存在]]\n"
            "- [Markdown 锚点](<目标 %23 一.md#main-heading>)\n"
            "- ![嵌入](./目标%20%23%20一.md#%5Eblock-x)\n"
            "- [[另一别称]]\n"
            "- [[别称, 一]]\n"
            "- [[主题A/目标 %23 一]]\n"
            "- \x60[[另一别称]]\x60\n"
            "<!--\n[[另一别称]]\n-->\n"
            "%% [[另一别称]] %%\n"
            "\x60\x60\x60dataview\n[[另一别称]]\n\x60\x60\x60\n"
            "[定义]: <目标 %23 一.md>\n"
            "[网页](https://example.com/目标%20%23%20一.md)\n"
            "[跨根](../../../../目标%20%23%20一.md)\n",
        )
        self._write(
            base,
            "filters:\n"
            f"  - 'file.path == \"{target}\"'\n"
            "  - 'file.inFolder(\"20-Areas/主题A\")'\n"
            "  - 'file.name == \"素材一.md\"'\n"
            "  - 'link(\"20-Areas/主题A/目标 %23 一.md\")'\n"
            "  - 'file.path.startsWith(\"20-Areas/主题A/\")'\n"
            "  - 'file.path.contains(this.file.name)'\n",
        )
        self._write(
            "00-Inbox/Question-Index.md",
            "| Q1 | 主题 | 问题 | 情境 | [问题引用](../20-Areas/主题A/目标%20%23%20一.md) |\n",
        )
        before = snapshot_tree(self.vault)
        code, out, err = run_cli(
            "--vault", str(self.vault), "--checks", "impact",
            "--target", target, "--target", raw,
            "--scope", index, "--scope", base, "--scope", duplicate,
            "--scope", "00-Inbox/Raw-Index.md", "--scope", "00-Inbox/Question-Index.md",
            "--format", "json", "--fail-on-issues",
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)["results"]["impact"]
        self.assertEqual(snapshot_tree(self.vault), before)
        self.assertEqual(data["targets"][0]["sha256"], hashlib.sha256(target_file.read_bytes()).hexdigest())
        self.assertEqual(data["targets"][0]["aliases"], ["别称, 一", "另一别称"])
        self.assertEqual(len(data["sources_checked"]), 5)
        self.assertNotIn(target, data["sources_checked"])
        self.assertNotIn(raw, data["sources_checked"])
        by_line = {item["line"]: item for item in data["references"] if item["source"] == index}
        self.assertEqual(set(by_line), {2, 4, 5, 6, 7, 8, 9, 10, 19})
        self.assertTrue(by_line[2]["frontmatter"])
        self.assertEqual(by_line[4]["status"], "ambiguous_within_known_paths")
        self.assertEqual(set(by_line[4]["known_matches"]), {target, duplicate})
        self.assertEqual(by_line[4]["alias"], "表格别名")
        self.assertEqual(by_line[4]["anchor_status"], "anchor_found")
        self.assertEqual(by_line[5]["anchor_status"], "anchor_not_found_by_static_parser")
        self.assertEqual(by_line[6]["anchor_status"], "possible_heading_slug")
        self.assertTrue(by_line[7]["is_embed"])
        self.assertEqual(by_line[7]["anchor_status"], "anchor_found")
        self.assertEqual(by_line[8]["match_kind"], "frontmatter_alias_candidate")
        self.assertEqual(by_line[8]["status"], "resolution_unverified")
        self.assertEqual(by_line[10]["match_kind"], "path_suffix_candidate")
        self.assertEqual(by_line[19]["kind"], "markdown_definition")
        self.assertEqual(len([item for item in data["references"] if item["source"] == base]), 5)
        self.assertEqual({item["reason"] for item in data["unverified_sources"]}, {
            "base_queries_not_evaluated", "inline_query_not_evaluated",
        })
        self.assertTrue(any(item["source"] == "00-Inbox/Question-Index.md" for item in data["references"]))
        self.assertTrue(any(item["source"] == "00-Inbox/Raw-Index.md" and item["target"] == raw for item in data["references"]))
        self.assertNotIn("不在范围的来链.md", out)

    def test_impact_requires_scope_and_rejects_unsafe_or_missing_inputs(self) -> None:
        target = "20-Areas/主题A/目标笔记.md"
        for options, missing in ((("--target", target), "--scope"), (("--scope", target), "--target")):
            code, _, err = run_cli("--vault", str(self.vault), "--checks", "impact", *options)
            self.assertEqual(code, 2)
            self.assertIn(missing, err)
        self._write(".hidden/placeholder.md", f"[[{target}]]")
        bad_targets = {
            "../outside_secret_dir/secret_note.md": "out_of_vault_path",
            str(self.outside / "secret_note.md"): "out_of_vault_path",
            "40-Archives/old_project.md": "frozen_archive_zone",
            "00-Inbox/BrAn.KE/private_memo.md": "forbidden_sensitive_dir",
            ".hidden/placeholder.md": "forbidden_system_or_trash",
            "20-Areas/主题A/.env": "forbidden_credential_file",
            "20-Areas/主题A": "target_not_found_or_not_file",
            "不存在.md": "target_not_found_or_not_file",
        }
        target_args = [arg for path in [target, *bad_targets] for arg in ("--target", path)]
        code, out, _ = run_cli(
            "--vault", str(self.vault), "--checks", "impact", *target_args,
            "--scope", target, "--scope", ".hidden", "--scope", "40-Archives",
            "--scope", ".", "--format", "json",
        )
        self.assertEqual(code, 2)
        data = json.loads(out)
        self.assertEqual(
            {item["target"]: item["reason"] for item in data["results"]["impact"]["blocked_targets"]},
            bad_targets,
        )
        self.assertEqual(data["results"]["impact"]["sources_checked"], [target])
        self.assertEqual(len(data["unchecked"]["blocked_scopes"]), 3)
        self.assertEqual(
            {item["match_kind"] for item in data["results"]["impact"]["references"]}, {"same_file_anchor"},
        )

    def test_impact_reports_unreadable_sources_and_binary_target(self) -> None:
        attachment = "90 Attachments/图像.png"
        self._write(attachment, "").write_bytes(b"\xff\x00")
        source = "20-Areas/主题A/bad.base"
        self._write(source, "").write_bytes(b"\xff\x00")
        index = "20-Areas/主题A/隔离测试.md"
        self._write(index, "![[90 Attachments/图像.png#page=2]]\n")
        code, out, err = run_cli(
            "--vault", str(self.vault), "--checks", "impact", "--target", attachment,
            "--scope", source, "--scope", index, "--format", "json",
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertIn({"path": source, "reason": "unreadable_source"}, data["unchecked"]["skipped_entries"])
        impact = data["results"]["impact"]
        self.assertEqual(impact["sources_checked"], [index])
        self.assertEqual(impact["targets"][0]["sha256"], hashlib.sha256(b"\xff\x00").hexdigest())
        self.assertEqual(impact["references"][0]["anchor_status"], "anchor_not_verified")

    def test_impact_folder_scope_reads_only_supported_sources(self) -> None:
        target = "目标.md"
        self._write(target, "# 目标")
        self._write("明确范围/记录.md", "[显式引用](/目标.md)")
        self._write("明确范围/嵌套/视图.base", 'filters:\n  - \'file.path == "目标.md"\'')
        self._write("明确范围/.hidden/记录.md", "[[目标]]")
        self._write("明确范围/说明.txt", "[[目标]]")
        self._write("范围外/记录.md", "[[目标]]")
        code, out, err = run_cli(
            "--vault", str(self.vault), "--checks", "impact", "--target", target, "--scope", "明确范围",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("已读取来源 2 个，发现相关引用或候选 2 条", out)
        self.assertIn("明确范围/记录.md", out)
        self.assertIn("明确范围/嵌套/视图.base", out)
        self.assertNotIn("范围外/记录.md", out)
        self.assertNotIn(".hidden/记录.md", out)
        self.assertNotIn("说明.txt", out)

    def test_links_aliases_anchors_code_blocks_and_anti_false_positive(self) -> None:
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "links-headings",
            "--scope",
            "20-Areas/主题A",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        lh = data["results"]["links-headings"]

        # Confirmed issues: 1 missing_anchor, 1 broken_path (索引测试), 1 broken_path (MOC), 1 forbidden_target.
        issues_by_raw = {item["raw"]: item["status"] for item in lh["link_issues"]}
        self.assertEqual(issues_by_raw.get("[[20-Areas/主题A/目标笔记#不存在的章节]]"), "missing_anchor")
        self.assertEqual(issues_by_raw.get("[[20-Areas/主题A/确实不存在]]"), "broken_path")
        self.assertEqual(issues_by_raw.get("[[00-Inbox/BrAn.KE/private_memo]]"), "forbidden_target")

        # Code block and inline code fake links must NOT appear anywhere.
        all_raws = {i["raw"] for i in lh["link_issues"]} | {i["raw"] for i in lh["unverified_links"]}
        self.assertNotIn("[[20-Areas/主题A/行内假链]]", all_raws)
        self.assertNotIn("[[20-Areas/主题A/代码块假链]]", all_raws)

        # Aliases, escaped table pipe, nested heading anchor, block-id, same-file anchor, embed must succeed (not in issues).
        for ok_raw in (
            "[[20-Areas/主题A/目标笔记|自定义别名]]",
            "[[20-Areas/主题A/目标笔记#一、核心原则#子原则 Alpha|嵌套别名]]",
            "[[20-Areas/主题A/目标笔记#二、边界与反例\\|表格别名]]",
            "[[目标笔记#^blk-alpha]]",
            "![[目标笔记]]",
            "[[#一、核心原则|回到原则]]",
            "[[#^blk-alpha]]",
        ):
            self.assertNotIn(ok_raw, issues_by_raw, f"Valid link falsely flagged: {ok_raw}")

        # Out-of-scope basename & frozen archive links must be unverified, NOT dead links.
        unverified_by_raw = {item["raw"]: item["status"] for item in lh["unverified_links"]}
        self.assertEqual(unverified_by_raw.get("[[范围外概念]]"), "unverified_out_of_scope")
        self.assertEqual(unverified_by_raw.get("[[40-Archives/old_project]]"), "frozen_target_unchecked")
        self.assertNotIn("[[范围外概念]]", issues_by_raw)
        self.assertNotIn("[[40-Archives/old_project]]", issues_by_raw)

        # Heading lint checks: H1 duplicating filename & heading level skip.
        h_kinds = {(h["file"], h["kind"]) for h in lh["heading_issues"]}
        self.assertIn(("20-Areas/主题A/索引测试.md", "h1_duplicates_filename"), h_kinds)
        self.assertIn(("20-Areas/主题A/索引测试.md", "heading_level_skip"), h_kinds)

    def test_duplicates_exact_and_near(self) -> None:
        self._write("20-Areas/主题B/歧义引用.md", "同名歧义：[[条件前置]]\n")
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "duplicates,links-headings",
            "--scope",
            "20-Areas/主题A",
            "--scope",
            "20-Areas/主题B",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        dup = payload["results"]["duplicates"]
        self.assertEqual(len(dup["exact_duplicates"]), 1)
        self.assertEqual(
            dup["exact_duplicates"][0]["files"],
            ["20-Areas/主题A/条件前置.md", "20-Areas/主题B/条件前置.md"],
        )
        self.assertEqual(len(dup["near_duplicates"]), 1)
        self.assertIn("20-Areas/主题B/条件-前置.md", dup["near_duplicates"][0]["files"])
        ambig = [
            i for i in payload["results"]["links-headings"]["link_issues"]
            if i["status"] == "ambiguous_duplicate"
        ]
        self.assertEqual(len(ambig), 1)
        self.assertEqual(
            ambig[0]["matches"],
            ["20-Areas/主题A/条件前置.md", "20-Areas/主题B/条件前置.md"],
        )

    def test_raw_index_reconciliation_without_touching_sensitive_sibling(self) -> None:
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "raw-index",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["scanned_file_count"], 3)
        ri = data["results"]["raw-index"]
        self.assertEqual(ri["status"], "ok")
        self.assertEqual(ri["declared_count"], 2)
        self.assertEqual(ri["unindexed_in_raw"], ["00-Inbox/Raw/素材二未入表.md"])
        self.assertEqual(ri["missing_in_raw"], ["已迁出素材"])
        self.assertEqual(ri["table_only_entries"], ["已迁出素材"])
        self.assertEqual(ri["cluster_only_entries"], ["仅在聚类中"])
        self.assertNotIn("BrAn.KE", json.dumps(data["scope_checked"]))
        self.assertNotIn("private_memo", out)

    def test_question_index_table_and_anchors(self) -> None:
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "question-index",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["scanned_file_count"], 1)
        qi = data["results"]["question-index"]
        self.assertEqual(qi["rows_checked"], 4)
        self.assertEqual(len(qi["structure_issues"]), 1)
        self.assertEqual(qi["structure_issues"][0]["kind"], "duplicate_id")
        issue_map = {item["question_id"]: item["status"] for item in qi["link_issues"]}
        self.assertNotIn("Q261218-1", issue_map)
        self.assertEqual(issue_map.get("Q261218-2"), "missing_anchor")
        self.assertEqual(issue_map.get("Q261218-3"), "broken_path")

    def test_moc_coverage_and_bare_links(self) -> None:
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "moc-coverage",
            "--moc",
            "20-Areas/主题A/主题A-MOC.md",
            "--scope",
            "20-Areas/主题A",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        mc = json.loads(out)["results"]["moc-coverage"]
        self.assertEqual(mc["covered_count"], 2)
        self.assertEqual(mc["uncovered_notes"], ["20-Areas/主题A/索引测试.md"])
        self.assertEqual(len(mc["bare_links"]), 1)
        self.assertIn("条件前置", mc["bare_links"][0]["text"])
        self.assertEqual(len(mc["moc_link_issues"]), 1)
        self.assertEqual(mc["moc_link_issues"][0]["status"], "broken_path")

    def test_post_move_with_cli_map_and_map_file_and_read_only_guarantee(self) -> None:
        # Simulate moved note: 00-Inbox/Raw/已迁出素材.md -> 20-Areas/主题B/新名称素材.md
        self._write("20-Areas/主题B/新名称素材.md", "引用目标：[[20-Areas/主题A/目标笔记#一、核心原则]]\n")
        self._write(
            "20-Areas/主题B/引用残留.md",
            "旧路径：[[00-Inbox/Raw/已迁出素材]]，旧短名：[[已迁出素材]]\n",
        )
        self._write(
            "00-Inbox/Question-Index.md",
            (
                "| ID | 主题 | 问题 | 情境 / 卡点 | 笔记 |\n"
                "|---|---|---|---|---|\n"
                "| Q261218-9 | 主题B | 移文后未更新 | 残留 | [[00-Inbox/Raw/已迁出素材]] |\n"
            ),
        )

        map_json = self.base / "move_map.json"
        map_json.write_text(
            json.dumps({"00-Inbox/Raw/已迁出素材.md": "20-Areas/主题B/新名称素材.md"}, ensure_ascii=False),
            encoding="utf-8",
        )

        before_snap = snapshot_tree(self.vault)

        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "post-move",
            "--scope",
            "20-Areas/主题B",
            "--map-file",
            str(map_json),
            "--map",
            "00-Inbox/BrAn.KE/x.md=20-Areas/主题B/y.md",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        pm = json.loads(out)["results"]["post-move"]
        self.assertEqual(len(pm["blocked_mappings"]), 1)
        self.assertIn("forbidden_sensitive_dir", pm["blocked_mappings"][0]["reason"])
        self.assertEqual(pm["missing_new_paths"], [])
        self.assertGreaterEqual(len(pm["residual_references"]), 3)
        self.assertGreaterEqual(len(pm["raw_index_stale_entries"]), 1)
        self.assertEqual(len(pm["question_index_stale_entries"]), 1)
        self.assertEqual(pm["moved_file_link_issues"], [])

        # Confirm text format also renders cleanly with scope & unchecked sections.
        code_txt, out_txt, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "links-headings,duplicates,raw-index,question-index,moc-coverage,post-move",
            "--scope",
            "20-Areas/主题A",
            "--moc",
            "20-Areas/主题A/主题A-MOC.md",
            "--map-file",
            str(map_json),
            "--format",
            "text",
        )
        self.assertEqual(code_txt, 0)
        self.assertIn("## 检查范围", out_txt)
        self.assertIn("## 未检项与跳过说明", out_txt)

        # Guarantee zero mutation to the temporary vault across all checks.
        after_snap = snapshot_tree(self.vault)
        self.assertEqual(before_snap, after_snap)

    def test_dotted_filenames_in_path_qualified_wikilinks(self) -> None:
        self._write("20-Areas/主题A/Opus 5.5 实战.md", "## 一、流程\n内容\n")
        self._write("20-Areas/主题A/db-双Markdown策略（CLAUDE.md+SOT）.md", "## 说明\n内容\n")
        self._write(
            "20-Areas/主题A/带点文件名引用.md",
            "- [[20-Areas/主题A/Opus 5.5 实战#一、流程]]\n"
            "- [[20-Areas/主题A/db-双Markdown策略（CLAUDE.md+SOT）]]\n",
        )
        code, out, _ = run_cli(
            "--vault",
            str(self.vault),
            "--checks",
            "links-headings",
            "--scope",
            "20-Areas/主题A/带点文件名引用.md",
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        lh = json.loads(out)["results"]["links-headings"]
        self.assertEqual(lh["link_issues"], [])
        self.assertEqual(lh["summary"]["ok"], 2)

    def test_domain_discovery_is_shallow_dynamic_and_read_only(self) -> None:
        self._write("20-Areas/NEW-EX-未知领域/ABC-XY-子层/文件.md", "hello")
        self._write("20-Areas/.hidden/不可见.md", "")
        self._write("WRK-EX-独立领域/X.md", "x")
        self._write("Scripts/XXX-AA-非领域/x.md", "")
        before = snapshot_tree(self.vault)
        code, out, _ = run_cli("--vault", str(self.vault), "--checks", "domains",
                               "--format", "json", "--fail-on-issues")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["scanned_file_count"], 0)
        domains = report["results"]["domains"]
        self.assertEqual({d["name"] for d in domains["domains"]}, {"主题A", "主题B", "未知领域", "独立领域"})
        self.assertEqual(domains["code_conflicts"], {"EX": ["20-Areas/NEW-EX-未知领域", "WRK-EX-独立领域"]})
        self.assertEqual(before, snapshot_tree(self.vault))

    def test_domain_discovery_custom_root_and_forbidden_scopes(self) -> None:
        self._write("Areas/TEST-DES-设计/笔记.md", "")
        args = ("--vault", str(self.vault), "--checks", "domains", "--areas-root")
        code, out, _ = run_cli(*args, "Areas")
        self.assertEqual(code, 0)
        self.assertIn("TEST-DES-设计", out)
        self.assertNotIn("主题A", out)
        for invalid in (".", "00-Inbox/BrAn.KE", "40-Archives", "../outside_secret_dir"):
            self.assertEqual(run_cli(*args, invalid)[0], 2)

    def test_area_index_counts_links_and_queries_without_executing(self) -> None:
        area = "20-Areas/NEW-X-测试"
        index = f"{area}/!Index-测试.md"
        self._write(f"{area}/子目录/!Opus 5.5 #1.md", "## 说明\n")
        self._write(index, (
            f"[[{area}/子目录/!Opus 5.5 %231#说明|导航]]\n"
            f"![[{area}/子目录/!Opus 5.5 \\#1#说明]]\n"
            "[[40-Archives/前项目]]\n[[未核验]]\n"
            + ("\x60\x60\x60dataview\nLIST WHERE file.folder=this.file.folder\n\x60\x60\x60\n" * 3)
        ))
        args = ("--vault", str(self.vault), "--checks", "area-index", "--scope", area,
                "--format", "json", "--fail-on-issues")
        before = snapshot_tree(self.vault)
        code, out, _ = run_cli(*args)
        self.assertEqual(code, 0, out)
        data = json.loads(out)["results"]["area-index"]
        self.assertEqual(data["issues"], [])
        self.assertEqual(len(data["unverified_links"]), 2)
        self.assertEqual(data["areas"][0]["notes"], 1)
        self.assertEqual(data["areas"][0]["links"], 4)
        self.assertEqual(data["areas"][0]["dataview_blocks"], 3)
        self.assertEqual(snapshot_tree(self.vault), before)
        self._write(index, f"[[{area}/子目录/!Opus 5.5 %231#缺失]]")
        code, out, _ = run_cli(*args)
        self.assertEqual(code, 1)
        self.assertIn("missing_anchor", out)

    def test_area_index_missing_multiple_and_unnumbered(self) -> None:
        args = ("--vault", str(self.vault), "--checks", "area-index")
        self.assertEqual(run_cli(*args)[0], 2)
        self._write("20-Areas/主题A/!Index-主题A.md", "领域导航")
        self._write("20-Areas/主题A/!Index-重复.md", "重复")
        code, out, _ = run_cli(*args, "--scope", "20-Areas/主题A", "--scope", "20-Areas/主题B",
                               "--fail-on-issues")
        self.assertEqual(code, 1)
        self.assertIn("multiple_indexes", out)
        self.assertIn("missing_index", out)
        self._write("20-Areas/主题B/!Index-主题B.md", "普通 Markdown 索引")
        self.assertEqual(run_cli(*args, "--scope", "20-Areas/主题B", "--fail-on-issues")[0], 0)

    def test_post_move_ignores_binary_contents_but_checks_destination(self) -> None:
        destination = "20-Areas/主题A/资源.lnk"
        self._write(destination, "[[20-Areas/不应当解析]]")
        code, out, _ = run_cli("--vault", str(self.vault), "--checks", "post-move",
                               "--map", f"20-Areas/旧/资源.lnk={destination}",
                               "--no-check-indexes", "--format", "json", "--fail-on-issues")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["scanned_file_count"], 0)
        self.assertEqual(len(json.loads(out)["results"]["post-move"]["mappings_checked"]), 1)

    def test_protected_mapping_file_is_rejected_before_read(self) -> None:
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("unexpected read")):
            for rel in ("00-Inbox/BrAn.KE/map.json", "40-Archives/map.json", ".obsidian/map.json"):
                _, errors = vault_ops.load_move_mappings([], str(self.vault / rel))
                self.assertEqual(errors, ["map_file_protected_path"])

    def test_segment_info_permission_error_triggers_resolve_fallback(self) -> None:
        guard = vault_ops.GuardState(vault_root=self.vault, vault_resolved=self.vault.resolve())
        with mock.patch.object(os, "lstat", side_effect=PermissionError("denied")):
            with mock.patch.object(Path, "resolve", side_effect=PermissionError("denied")):
                path, _rel, reason = vault_ops.validate_vault_rel_path(guard, "20-Areas/主题A/目标笔记.md")
        self.assertIsNone(path)
        self.assertEqual(reason, "path_resolution_error")

    def test_inbox_queue_inventory_and_security_boundaries(self) -> None:
        import time

        # inbox-queue must reject --scope.
        code_bad, _, err_bad = run_cli(
            "--vault", str(self.vault), "--checks", "inbox-queue", "--scope", "00-Inbox"
        )
        self.assertEqual(code_bad, 2)
        self.assertIn("--scope", err_bad)

        now = time.time()
        raw1 = self.vault / "00-Inbox/Raw/素材一.md"
        raw2 = self.vault / "00-Inbox/Raw/素材二未入表.md"
        os.utime(raw1, (now - 10 * 86400, now - 10 * 86400))
        os.utime(raw2, (now - 1 * 86400, now - 1 * 86400))
        self._write("00-Inbox/Raw/.env", "SECRET=1\n")

        # Dialogue capture files in 00-Inbox root + sensitive trap inside BrAn.KE
        self._write(
            "00-Inbox/2026-12-10 交流捕获.md",
            (
                "---\ntype: capture\n---\n"
                "## 10:00 · 种子一\n"
                "📎 去向：待并入（交 nb-vault-tender）\n"
                "## 11:00 · 种子二\n"
                "📎 去向：已并入 [[20-Areas/主题A/目标笔记]]\n"
                "## 12:00 · 种子三\n"
                "📎 去向：待升级（交 nb-vault-tender）\n"
                "```markdown\n"
                "📎 去向：待并入（代码块示例不应计入）\n"
                "```\n"
            ),
        )
        self._write("00-Inbox/2026-12-11 交流捕获.md", "## 09:00 · 已归档\n📎 去向：种子\n")
        self._write("00-Inbox/BrAn.KE/2026-12-12 交流捕获.md", "📎 去向：待并入\n")

        # 10-Projects: two subdirs (one with nested fresh file) + one loose file + one junction
        old_proj = self._write("10-Projects/项目老/旧文档.md", "old\n")
        os.utime(old_proj, (now - 12 * 86400, now - 12 * 86400))
        os.utime(old_proj.parent, (now - 12 * 86400, now - 12 * 86400))

        new_proj_nested = self._write("10-Projects/项目新/子目录/新进展.md", "fresh\n")
        os.utime(new_proj_nested.parent.parent, (now - 20 * 86400, now - 20 * 86400))
        os.utime(new_proj_nested.parent, (now - 20 * 86400, now - 20 * 86400))
        os.utime(new_proj_nested, (now - 0.5 * 86400, now - 0.5 * 86400))
        self._write("10-Projects/根层散落文件.md", "not a subdir\n")

        proj_junction = self.vault / "10-Projects" / "外链项目"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(proj_junction), str(self.outside)],
                           capture_output=True, check=False)
        else:
            os.symlink(self.outside, proj_junction)

        try:
            before = snapshot_tree(self.vault)
            code, out, err = run_cli(
                "--vault", str(self.vault), "--checks", "inbox-queue", "--format", "json"
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(snapshot_tree(self.vault), before)

            data = json.loads(out)
            iq = data["results"]["inbox-queue"]

            # Raw queue sorted oldest-first and skips .env
            rq = iq["raw_queue"]
            self.assertEqual(rq["status"], "ok")
            self.assertEqual(rq["file_count"], 2)
            self.assertEqual(rq["files"][0]["path"], "00-Inbox/Raw/素材一.md")
            self.assertGreaterEqual(rq["files"][0]["age_days"], 9.9)
            self.assertEqual(rq["files"][1]["path"], "00-Inbox/Raw/素材二未入表.md")

            # Capture pending finds exact lines (5 and 9), ignores code block & BrAn.KE
            cp = iq["capture_pending"]
            self.assertEqual(cp["status"], "ok")
            self.assertEqual(cp["files_scanned"], 2)
            self.assertEqual(cp["total_pending_count"], 2)
            self.assertEqual(len(cp["files"]), 1)
            self.assertEqual(cp["files"][0]["path"], "00-Inbox/2026-12-10 交流捕获.md")
            self.assertEqual(cp["files"][0]["count"], 2)
            self.assertEqual(cp["files"][0]["lines"], [5, 9])
            self.assertNotIn("2026-12-12 交流捕获", out)

            # Projects reports only direct subdirs, respects nested mtime, skips junction
            pj = iq["projects"]
            self.assertEqual(pj["status"], "ok")
            self.assertEqual(pj["dir_count"], 2)
            self.assertEqual([d["name"] for d in pj["dirs"]], ["项目老", "项目新"])
            self.assertGreaterEqual(pj["dirs"][0]["stale_days"], 11.9)
            self.assertLess(pj["dirs"][1]["stale_days"], 1.0)

            skipped = {s["path"]: s["reason"] for s in data["unchecked"]["skipped_entries"]}
            self.assertEqual(skipped.get("00-Inbox/BrAn.KE"), "forbidden_sensitive_dir")
            self.assertEqual(skipped.get("00-Inbox/Raw/.env"), "forbidden_credential_file")
            self.assertEqual(skipped.get("10-Projects/外链项目"), "symlink_or_junction_blocked")

            # Text output renders cleanly
            code_txt, out_txt, err_txt = run_cli("--vault", str(self.vault), "--checks", "inbox-queue")
            self.assertEqual(code_txt, 0, err_txt)
            self.assertIn("收件箱与项目积压盘点", out_txt)
            self.assertIn("00-Inbox/2026-12-10 交流捕获.md", out_txt)
            self.assertIn("10-Projects/项目老", out_txt)
        finally:
            if proj_junction.exists() or vault_ops.is_symlink_or_junction(proj_junction):
                try:
                    os.rmdir(proj_junction)
                except OSError:
                    proj_junction.unlink(missing_ok=True)

    def test_changed_since_filters_sources_and_keeps_full_stem_index(self) -> None:
        import time

        now = time.time()
        old_ts = now - 20 * 86400
        for rel in (
            "20-Areas/主题A/目标笔记.md",
            "20-Areas/主题A/索引测试.md",
            "20-Areas/主题A/条件前置.md",
            "20-Areas/主题A/主题A-MOC.md",
        ):
            os.utime(self.vault / rel, (old_ts, old_ts))

        # Fresh note references old basename [[目标笔记]] (needs full stem index) + one broken path
        self._write(
            "20-Areas/主题A/近期新笔记.md",
            "有效短链：[[目标笔记]]\n显式断链：[[20-Areas/主题A/新断链]]\n",
        )

        # Relative Nd format
        code, out, err = run_cli(
            "--vault", str(self.vault),
            "--checks", "links-headings",
            "--scope", "20-Areas/主题A",
            "--changed-since", "7d",
            "--format", "json",
        )
        self.assertEqual(code, 0, err)
        lh = json.loads(out)["results"]["links-headings"]
        self.assertEqual(lh["changed_since"]["checked_files"], 1)
        self.assertEqual(lh["changed_since"]["skipped_unchanged_files"], 4)
        self.assertIn("改标题/移文后的正式验收仍须用完整 links-headings 或 post-move", lh["changed_since"]["note"])
        self.assertEqual(lh["summary"]["total_links"], 2)
        self.assertEqual(lh["summary"]["ok"], 1)
        self.assertEqual(lh["summary"]["broken_path"], 1)
        self.assertEqual([i["raw"] for i in lh["link_issues"]], ["[[20-Areas/主题A/新断链]]"])

        # ISO date format + text output contains formal notice
        from datetime import datetime, timezone
        iso_cutoff = datetime.fromtimestamp(now - 5 * 86400, tz=timezone.utc).astimezone().strftime("%Y-%m-%d")
        code_txt, out_txt, err_txt = run_cli(
            "--vault", str(self.vault),
            "--checks", "links-headings",
            "--scope", "20-Areas/主题A",
            "--changed-since", iso_cutoff,
        )
        self.assertEqual(code_txt, 0, err_txt)
        self.assertIn("改标题/移文后的正式验收仍须用完整 links-headings 或 post-move", out_txt)
        self.assertIn("已检 1 篇，跳过未变更 4 篇", out_txt)

        # --help includes formal notice
        code_h, out_h, _ = run_cli("--help")
        self.assertEqual(code_h, 0)
        self.assertIn("改标题/移文后的正式验收仍须用完整 links-headings 或 post-move", out_h)

        # Validation errors: invalid format or wrong check
        self.assertEqual(
            run_cli("--vault", str(self.vault), "--checks", "links-headings", "--scope", "20-Areas/主题A",
                    "--changed-since", "not-a-date")[0],
            2,
        )
        self.assertEqual(
            run_cli("--vault", str(self.vault), "--checks", "duplicates", "--scope", "20-Areas/主题A",
                    "--changed-since", "7d")[0],
            2,
        )

    def test_compact_mode_omits_long_lists_and_preserves_issues(self) -> None:
        code_full, out_full, err_full = run_cli(
            "--vault", str(self.vault),
            "--checks", "links-headings,duplicates,moc-coverage,question-index",
            "--scope", "20-Areas/主题A",
            "--scope", "20-Areas/主题B",
            "--moc", "20-Areas/主题A/主题A-MOC.md",
            "--format", "json",
            "--fail-on-issues",
        )
        code_cmp, out_cmp, err_cmp = run_cli(
            "--vault", str(self.vault),
            "--checks", "links-headings,duplicates,moc-coverage,question-index",
            "--scope", "20-Areas/主题A",
            "--scope", "20-Areas/主题B",
            "--moc", "20-Areas/主题A/主题A-MOC.md",
            "--format", "json",
            "--compact",
            "--fail-on-issues",
        )
        self.assertEqual(code_full, 1, err_full)
        self.assertEqual(code_cmp, 1, err_cmp)

        full_data = json.loads(out_full)
        cmp_data = json.loads(out_cmp)
        self.assertNotIn("compact", full_data)
        self.assertTrue(cmp_data["compact"])
        self.assertLess(len(out_cmp), len(out_full))

        # links-headings: unverified_links omitted, count & confirmed issues preserved
        lh_full = full_data["results"]["links-headings"]
        lh_cmp = cmp_data["results"]["links-headings"]
        self.assertNotIn("unverified_links", lh_cmp)
        self.assertEqual(lh_cmp["unverified_links_count"], len(lh_full["unverified_links"]))
        self.assertEqual(lh_cmp["link_issues"], lh_full["link_issues"])
        self.assertEqual(lh_cmp["heading_issues"], lh_full["heading_issues"])
        self.assertEqual(lh_cmp["summary"], lh_full["summary"])

        # duplicates: exact kept, near omitted with count
        dup_cmp = cmp_data["results"]["duplicates"]
        self.assertNotIn("near_duplicates", dup_cmp)
        self.assertEqual(dup_cmp["near_duplicates_count"], len(full_data["results"]["duplicates"]["near_duplicates"]))
        self.assertEqual(dup_cmp["exact_duplicates"], full_data["results"]["duplicates"]["exact_duplicates"])

        # moc-coverage: uncovered_notes & moc_unverified_links omitted, bare_links & moc_link_issues kept
        mc_cmp = cmp_data["results"]["moc-coverage"]
        self.assertNotIn("uncovered_notes", mc_cmp)
        self.assertNotIn("moc_unverified_links", mc_cmp)
        self.assertEqual(mc_cmp["bare_links"], full_data["results"]["moc-coverage"]["bare_links"])
        self.assertEqual(mc_cmp["moc_link_issues"], full_data["results"]["moc-coverage"]["moc_link_issues"])

        # Compact text mode omits unverified detail lines but keeps confirmed issues
        _, txt_full, _ = run_cli(
            "--vault", str(self.vault), "--checks", "links-headings", "--scope", "20-Areas/主题A",
        )
        _, txt_cmp, _ = run_cli(
            "--vault", str(self.vault), "--checks", "links-headings", "--scope", "20-Areas/主题A", "--compact",
        )
        self.assertIn("范围外/冻结区未核验链接", txt_full)
        self.assertNotIn("范围外/冻结区未核验链接", txt_cmp)
        self.assertIn("已确认链接问题", txt_cmp)
        self.assertLess(len(txt_cmp), len(txt_full))


if __name__ == "__main__":
    unittest.main()
