# -*- coding: utf-8 -*-
"""ai_tools 单元测试：两个只读函数的数量、截断与错误分支。

工具返回的内容会直接变成模型的「事实」，所以这里的数字错一位，
用户看到的就是一个自信的错误答案——逐条卡死。
"""
import json
import unittest

from core import ai_tools


class FakeItem:
    def __init__(self, name, category=""):
        self.name = name
        self.path = "C:/Users/x/Desktop/" + name
        self.category = category

    @property
    def display_name(self):
        return self.name[:-4] if self.name.lower().endswith(".lnk") else self.name


class FakeCfg:
    def __init__(self, categories=None):
        self.categories = ["工具", "办公"] if categories is None else categories

    def category_counts(self, items):
        out = {}
        for it in items:
            if it.category:
                out[it.category] = out.get(it.category, 0) + 1
        return out

    def get_category(self, path, name=""):
        return ""


def items_fixture():
    return [FakeItem("a.lnk", "工具"), FakeItem("b", "工具"),
            FakeItem("c", "办公"), FakeItem("d"), FakeItem("e")]


class TestSchemas(unittest.TestCase):
    def test_schema_shape(self):
        names = [t["function"]["name"] for t in ai_tools.TOOLS]
        self.assertEqual(names, ["count_uncategorized", "list_by_category"])
        for t in ai_tools.TOOLS:
            self.assertEqual(t["type"], "function")
            self.assertTrue(t["function"]["description"])
            self.assertEqual(t["function"]["parameters"]["type"], "object")

    def test_list_by_category_requires_arg(self):
        fn = [t for t in ai_tools.TOOLS
              if t["function"]["name"] == "list_by_category"][0]["function"]
        self.assertEqual(fn["parameters"]["required"], ["category"])


class TestCountUncategorized(unittest.TestCase):
    def test_counts(self):
        run = ai_tools.make_runner(FakeCfg(), items_fixture())
        got = json.loads(run("count_uncategorized", "{}"))
        self.assertEqual(got["total"], 5)
        self.assertEqual(got["uncategorized"], 2)
        self.assertEqual(got["categories"], {"工具": 2, "办公": 1})

    def test_empty_desktop(self):
        got = json.loads(ai_tools.make_runner(FakeCfg(), [])(ai_tools.COUNT_UNCAT))
        self.assertEqual(got["total"], 0)
        self.assertEqual(got["uncategorized"], 0)

    def test_broken_cfg_still_reports_totals(self):
        class Broken(FakeCfg):
            def category_counts(self, items):
                raise RuntimeError("boom")

        got = json.loads(ai_tools.make_runner(Broken(), items_fixture())
                         (ai_tools.COUNT_UNCAT))
        self.assertEqual(got["total"], 5)
        self.assertEqual(got["categories"], {"工具": 0, "办公": 0})


class TestListByCategory(unittest.TestCase):
    def test_lists_names_without_extension(self):
        run = ai_tools.make_runner(FakeCfg(), items_fixture())
        got = json.loads(run(ai_tools.LIST_BY_CAT, '{"category": "工具"}'))
        self.assertEqual(got["category"], "工具")
        self.assertEqual(got["count"], 2)
        self.assertEqual(got["items"], ["a", "b"])
        self.assertFalse(got["truncated"])

    def test_unknown_category_returns_options(self):
        run = ai_tools.make_runner(FakeCfg(), items_fixture())
        got = json.loads(run(ai_tools.LIST_BY_CAT, '{"category": "游戏"}'))
        self.assertIn("没有这个分类", got["error"])
        self.assertEqual(got["categories"], ["工具", "办公"])

    def test_missing_arg(self):
        got = json.loads(ai_tools.make_runner(FakeCfg(), items_fixture())
                         (ai_tools.LIST_BY_CAT, "{}"))
        self.assertIn("category", got["error"])

    def test_truncation_reports_omitted(self):
        many = [FakeItem("n%03d" % i, "工具")
                for i in range(ai_tools.ITEMS_LIMIT + 3)]
        got = json.loads(ai_tools.make_runner(FakeCfg(), many)
                         (ai_tools.LIST_BY_CAT, '{"category": "工具"}'))
        self.assertEqual(got["count"], ai_tools.ITEMS_LIMIT + 3)
        self.assertTrue(got["truncated"])
        self.assertEqual(got["omitted"], 3)
        self.assertEqual(len(got["items"]), ai_tools.ITEMS_LIMIT)


class TestRunnerRobustness(unittest.TestCase):
    def test_bad_json_arguments(self):
        run = ai_tools.make_runner(FakeCfg(), items_fixture())
        got = json.loads(run(ai_tools.LIST_BY_CAT, "{不是 JSON"))
        self.assertIn("error", got)          # 缺参数而不是抛异常

    def test_unknown_tool_name(self):
        got = json.loads(ai_tools.make_runner(FakeCfg(), items_fixture())
                         ("rm_rf", "{}"))
        self.assertIn("未知函数", got["error"])

    def test_runner_does_not_mutate_items(self):
        items = items_fixture()
        before = [(i.name, i.category) for i in items]
        ai_tools.make_runner(FakeCfg(), items)("count_uncategorized", "{}")
        self.assertEqual(before, [(i.name, i.category) for i in items])


if __name__ == "__main__":
    unittest.main(verbosity=2)
