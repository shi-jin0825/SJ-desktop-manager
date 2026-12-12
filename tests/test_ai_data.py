# -*- coding: utf-8 -*-
"""ai_data 单元测试：标题匹配与删除提案。

删除是不可逆的，所以这里的重点是「宁可报错、绝不猜」：
匹配不到要有清单，命中多条要回候选，同一个函数不能被两句不同的话
指向同一条记录。
"""
import os
import tempfile
import unittest

from core import ai_data
from core.config import ConfigManager


class TestMatchTitle(unittest.TestCase):
    def setUp(self):
        self.items = [{"id": "1", "title": "考研"},
                      {"id": "2", "title": "周报A"},
                      {"id": "3", "title": "周报B"}]

    def test_exact_wins(self):
        item, err = ai_data.match_title(self.items, "考研", "倒计时")
        self.assertIsNone(err)
        self.assertEqual(item["id"], "1")

    def test_whitespace_and_case_ignored(self):
        item, err = ai_data.match_title(self.items, "  考研 ", "倒计时")
        self.assertIsNone(err)
        self.assertEqual(item["id"], "1")

    def test_single_contains(self):
        """模型常把整句话塞进来，包含匹配要能接住。"""
        item, err = ai_data.match_title(self.items, "帮我把考研那个删了", "倒计时")
        self.assertIsNone(err)
        self.assertEqual(item["id"], "1")

    def test_ambiguous_returns_candidates(self):
        item, err = ai_data.match_title(self.items, "周报", "倒计时")
        self.assertIsNone(item)
        self.assertIn("多个", err["error"])
        self.assertEqual(err["candidates"], ["周报A", "周报B"])

    def test_missing_lists_existing(self):
        item, err = ai_data.match_title(self.items, "买菜", "倒计时")
        self.assertIsNone(item)
        self.assertIn("考研", err["error"])

    def test_empty_name(self):
        item, err = ai_data.match_title(self.items, "  ", "倒计时")
        self.assertIsNone(item)
        self.assertIn("哪一条", err["error"])


class TestProposal(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "cfg.json")
        self.cfg = ConfigManager(self.path)
        for c in ("工具", "办公", "娱乐"):
            self.cfg.add_category(c)

    def test_countdown_proposal(self):
        self.cfg.add_countdown("考研", "2027-12-20", note="加油")
        prop = ai_data.build_delete_proposal(ai_data.KIND_COUNTDOWN,
                                            self.cfg, "考研")
        self.assertEqual(prop["kind"], ai_data.KIND_COUNTDOWN)
        self.assertEqual(prop["label"], "倒计时")
        self.assertEqual(prop["state"], "pending")
        self.assertEqual(prop["title"], "考研")
        self.assertIn("2027-12-20", prop["desc"])
        self.assertIn("加油", prop["desc"])

    def test_plan_proposal_nodate(self):
        self.cfg.add_plan("买菜")
        prop = ai_data.build_delete_proposal(ai_data.KIND_PLAN,
                                            self.cfg, "买菜")
        self.assertIn("未设日期", prop["desc"])

    def test_plan_proposal_done(self):
        pid = self.cfg.add_plan("交周报", "2026-11-07")
        self.cfg.update_plan(pid, done=True)
        prop = ai_data.build_delete_proposal(ai_data.KIND_PLAN,
                                            self.cfg, "交周报")
        self.assertIn("已标记完成", prop["desc"])

    def test_category_counts_assignments(self):
        self.cfg.assign("/d/a.lnk", "娱乐")
        self.cfg.assign("/d/b.lnk", "娱乐")
        prop = ai_data.build_delete_proposal(ai_data.KIND_CATEGORY,
                                            self.cfg, "娱乐")
        self.assertIn("2 个项目", prop["desc"])
        self.assertEqual(prop["target"], "娱乐")

    def test_category_missing(self):
        with self.assertRaises(ValueError) as ctx:
            ai_data.build_delete_proposal(ai_data.KIND_CATEGORY,
                                          self.cfg, "不存在")
        self.assertIn("现有分类", str(ctx.exception))

    def test_short_kind_accepted(self):
        """工具层传的是短名（countdown），卡片 payload 用完整名，两者都得认。"""
        self.cfg.add_countdown("考研", "2027-12-20")
        prop = ai_data.build_delete_proposal("countdown", self.cfg, "考研")
        self.assertEqual(prop["kind"], ai_data.KIND_COUNTDOWN)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            ai_data.build_delete_proposal("file_delete", self.cfg, "x")


class TestNormalizeDate(unittest.TestCase):
    def test_optional_empty(self):
        self.assertEqual(ai_data.normalize_date(""), "")
        with self.assertRaises(ValueError):
            ai_data.normalize_date("", required=True)

    def test_month_day_rolls_forward_only_when_asked(self):
        a = ai_data.normalize_date("1-1", future_if_past=True)
        b = ai_data.normalize_date("1-1")
        self.assertTrue(a.endswith("-01-01"))
        self.assertTrue(b.endswith("-01-01"))
        self.assertNotEqual(a, b, "循环的应顺延到明年，普通的不该顺延")

    def test_garbage(self):
        with self.assertRaises(ValueError):
            ai_data.normalize_date("明天")

    def test_chinese_units(self):
        """口语「2027 年 12 月 20 号」——「号」是最常见的写法，不能卡在这。"""
        for raw in ("2027年12月20号", "2027年12月20日", "2027/12/20"):
            self.assertEqual(ai_data.normalize_date(raw), "2027-12-20")


if __name__ == "__main__":
    unittest.main(verbosity=2)
