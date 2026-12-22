#!/usr/bin/env python3
"""抓取解析与加权逻辑的轻量回归测试，不访问外网。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_leaderboard as fl  # noqa: E402


def aa_html(rows: int = 12) -> str:
    body = []
    for i in range(rows):
        score = 70 - i
        body.append(
            "<tr>"
            f"<td>{i + 1}</td>"
            f"<td><a>Model {chr(65 + i)}</a></td>"
            f"<td>Vendor {i % 2}</td>"
            f"<td>{score}</td>"
            "<td>2026-12-01</td>"
            "<td>闭源</td>"
            "</tr>"
        )
    return f"""
    <html><body>
      <table><tr><td>这是页面布局表，不包含榜单字段</td></tr></table>
      <table>
        <thead><tr>
          <th>排名</th><th>模型</th><th>厂商</th><th>智能指数</th>
          <th>发布日期</th><th>开源状态</th>
        </tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table>
      <p>数据更新于 2026年12月20日</p>
    </body></html>
    """


def arena_html(rows: int = 12) -> str:
    body = []
    for i in range(rows):
        elo = 1600 - i * 5
        body.append(
            "<tr>"
            f"<td>{i + 1}</td><td>Model {chr(65 + i)}</td>"
            f"<td>Vendor</td><td>{elo}</td>"
            "</tr>"
        )
    return f"""
    <table>
      <tr><th>排名</th><th>模型</th><th>厂商</th><th>Elo 评分</th></tr>
      {''.join(body)}
    </table>
    """


class ParseTests(unittest.TestCase):
    def test_parse_skips_layout_table_and_reads_snapshot(self):
        rows, snapshot = fl.parse_aa(aa_html())
        self.assertEqual(12, len(rows))
        self.assertEqual("2026-12-20", snapshot)
        self.assertEqual("Model A", rows[0]["name"])
        self.assertEqual(70.0, rows[0]["index"])
        self.assertEqual("model a", rows[0]["slug"])

    def test_parse_arena(self):
        rows, snapshot = fl.parse_arena(arena_html())
        self.assertEqual(12, len(rows))
        self.assertIsNone(snapshot)
        self.assertEqual(1600, rows[0]["elo"])

    def test_changed_header_raises_instead_of_silent_empty(self):
        bad = "<table><tr><th>名称</th><th>分值</th></tr><tr><td>x</td><td>1</td></tr></table>"
        with self.assertRaisesRegex(RuntimeError, "AA 表头无法识别"):
            fl.parse_aa(bad)

    def test_too_few_rows_raises(self):
        with self.assertRaisesRegex(RuntimeError, "有效数据行过少"):
            fl.parse_aa(aa_html(rows=2))


class RankingTests(unittest.TestCase):
    def test_full_and_aa_only_coverage(self):
        aa_rows, _ = fl.parse_aa(aa_html())
        arena_rows, _ = fl.parse_arena(arena_html())
        arena_rows = arena_rows[:1]  # 只让第一名跨源匹配，其余走 aa-only

        ranking = fl.build_ranking(aa_rows, arena_rows)
        self.assertEqual(min(fl.TOP_N, len(aa_rows)), len(ranking))
        self.assertEqual(1, ranking[0]["rank"])
        self.assertEqual("full", ranking[0]["coverage"])
        self.assertIsNotNone(ranking[0]["arena"])
        self.assertEqual("aa-only", ranking[1]["coverage"])
        self.assertIsNone(ranking[1]["arena"])
        self.assertTrue(all(0 <= item["score"] <= 100 for item in ranking))

    def test_model_id_removes_reasoning_tier(self):
        self.assertEqual(
            "gpt-test-model",
            fl.model_id_of("GPT Test Model (max)"),
        )


if __name__ == "__main__":
    unittest.main()
