# -*- coding: utf-8 -*-
"""ai_assign 单元测试：归类提案的匹配、跳过、拒绝。

这块逻辑的风险点全在「名字怎么对上项目」和「哪些不该改」上，而这两件事
错了会直接写错用户的 config.json，所以规则要一条条钉死。

运行：
    python -m unittest tests.test_ai_assign -v
"""
import os
import unittest

from core import ai_assign


class Item:
    """最小桌面项替身（只要 path / name）。"""

    def __init__(self, path, name=None, category=""):
        self.path = path
        self.name = name if name is not None else os.path.basename(path)
        self.category = category        # 故意留着：用来验证提案不吃这个缓存


class FakeCfg:
    def __init__(self, cats, mapping=None):
        self.categories = list(cats)
        self._m = dict(mapping or {})

    def get_category(self, path, name=""):
        return self._m.get(path, "")


def items(*names, d="/desk"):
    # 刻意不用 os.path.join：Windows 下它会拼出 "/desk\\a.txt" 这种混合分隔符，
    # 和测试里写的 posix 路径 key 对不上（本测试关心的是匹配规则，不是平台差异）
    return [Item("%s/%s" % (d, n)) for n in names]


class TestProposal(unittest.TestCase):
    def test_all_uncategorized(self):
        """items 留空 = 把没整理的都归到这类（最常见的意图）。"""
        cfg = FakeCfg(["办公"])
        its = items("a.txt", "b.docx", "c.mp4")
        cfg._m["/desk/c.mp4"] = "娱乐"
        cfg.categories.append("娱乐")

        prop = ai_assign.build_proposal(cfg, its, "办公")
        self.assertEqual(prop["category"], "办公")
        self.assertEqual(prop["total"], 2)
        self.assertEqual([c["name"] for c in prop["changes"]], ["a.txt", "b.docx"])

    def test_only_uncategorized_is_picked(self):
        """不传 names 时，已归类的不能被动。"""
        cfg = FakeCfg(["办公"], {"/desk/a.txt": "办公"})
        prop = ai_assign.build_proposal(cfg, items("a.txt", "b.txt"), "办公")
        self.assertEqual([c["name"] for c in prop["changes"]], ["b.txt"])

    def test_explicit_names(self):
        cfg = FakeCfg(["娱乐"])
        prop = ai_assign.build_proposal(cfg, items("a.txt", "b.docx", "c.mp4"),
                                        "娱乐", ["a.txt", "c.mp4"])
        self.assertEqual([c["name"] for c in prop["changes"]], ["a.txt", "c.mp4"])

    def test_stem_matching(self):
        """模型 / 用户常说「QQ」，项目实际叫「QQ.lnk」。"""
        cfg = FakeCfg(["工具"])
        prop = ai_assign.build_proposal(cfg, items("QQ.lnk", "WeChat.lnk"),
                                        "工具", ["QQ"])
        self.assertEqual([c["name"] for c in prop["changes"]], ["QQ.lnk"])

    def test_unknown_names_reported(self):
        cfg = FakeCfg(["工具"])
        prop = ai_assign.build_proposal(cfg, items("QQ.lnk"), "工具",
                                        ["QQ.lnk", "不存在的软件"])
        self.assertEqual(prop["unknown"], ["不存在的软件"])
        self.assertEqual(prop["total"], 1)

    def test_already_in_category_is_skipped(self):
        cfg = FakeCfg(["办公"], {"/desk/a.txt": "办公"})
        prop = ai_assign.build_proposal(cfg, items("a.txt"), "办公", ["a.txt"])
        self.assertEqual(prop["total"], 0)
        self.assertIn("已经在", prop["skipped"][0]["reason"])

    def test_old_is_recorded_for_undo(self):
        """撤销要靠 old：原来在「娱乐」的，回退时必须回到娱乐而不是未分类。"""
        cfg = FakeCfg(["办公", "娱乐"], {"/desk/a.mp4": "娱乐"})
        prop = ai_assign.build_proposal(cfg, items("a.mp4"), "办公", ["a.mp4"])
        self.assertEqual(prop["changes"][0]["old"], "娱乐")

    def test_old_is_empty_when_uncategorized(self):
        cfg = FakeCfg(["办公"])
        prop = ai_assign.build_proposal(cfg, items("a.txt"), "办公")
        self.assertEqual(prop["changes"][0]["old"], "")

    def test_duplicate_names_collapse(self):
        cfg = FakeCfg(["办公"])
        prop = ai_assign.build_proposal(cfg, items("a.txt"), "办公",
                                        ["a.txt", " a.txt ", "A.TXT"])
        self.assertEqual(prop["total"], 1)

    def test_ambiguous_name_is_skipped(self):
        """两个不同目录下的同名文件：宁可不改，也不能猜一个。"""
        cfg = FakeCfg(["办公"])
        its = [Item("/desk1/report.pdf"), Item("/desk2/report.pdf")]
        prop = ai_assign.build_proposal(cfg, its, "办公", ["report.pdf"])
        self.assertEqual(prop["total"], 0)
        self.assertIn("2 个项目", prop["skipped"][0]["reason"])

    def test_item_category_cache_is_ignored(self):
        """提案必须问配置，不能吃 item.category —— 那是页面刷新时的缓存。

        缓存是旧值时若被采信，会把「该改的」误判成「已经在目标分类里」。
        """
        cfg = FakeCfg(["办公"])
        stale = Item("/desk/a.txt", category="办公")     # 缓存说已在办公
        prop = ai_assign.build_proposal(cfg, [stale], "办公")
        self.assertEqual(prop["total"], 1, "应以配置为准：实际是未分类")

    def test_single_string_name_tolerated(self):
        cfg = FakeCfg(["办公"])
        prop = ai_assign.build_proposal(cfg, items("a.txt"), "办公", "a.txt")
        self.assertEqual(prop["total"], 1)

    def test_empty_items_list(self):
        cfg = FakeCfg(["办公"])
        self.assertEqual(ai_assign.build_proposal(cfg, [], "办公")["total"], 0)
        self.assertEqual(ai_assign.build_proposal(cfg, items("a.txt"),
                                                  "办公", [])["total"], 1)

    def test_unknown_category_rejected(self):
        cfg = FakeCfg(["工具", "办公"])
        with self.assertRaises(ValueError) as ctx:
            ai_assign.build_proposal(cfg, items("a.txt"), "开发工具")
        msg = str(ctx.exception)
        self.assertIn("工具", msg)      # 把可用分类告诉模型，让它自纠
        self.assertIn("办公", msg)

    def test_no_categories_at_all(self):
        with self.assertRaises(ValueError) as ctx:
            ai_assign.build_proposal(FakeCfg([]), items("a.txt"), "办公")
        self.assertIn("还没有任何分类", str(ctx.exception))

    def test_blank_category_rejected(self):
        for blank in ("", "  ", None):
            with self.assertRaises(ValueError):
                ai_assign.build_proposal(FakeCfg(["办公"]), items("a.txt"), blank)

    def test_items_limit(self):
        cfg = FakeCfg(["办公"])
        many = items(*["f%d.txt" % i for i in range(ai_assign.MAX_ITEMS + 5)])
        with self.assertRaises(ValueError) as ctx:
            ai_assign.build_proposal(cfg, many, "办公")
        self.assertIn("分批", str(ctx.exception))

    def test_items_without_path_ignored(self):
        cfg = FakeCfg(["办公"])
        its = [Item("", name="空路径"), Item("/desk/a.txt")]
        prop = ai_assign.build_proposal(cfg, its, "办公")
        self.assertEqual([c["name"] for c in prop["changes"]], ["a.txt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
