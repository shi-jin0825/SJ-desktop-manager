# -*- coding: utf-8 -*-
"""ai_actions 单元测试：动作的参数校验与失败兜底。

动作有副作用（切主题、开番茄钟、翻页），参数校验是唯一一道闸门：
模型给个「theme=moon」就真去切，用户看到的是界面乱掉。所以这里把每个
非法输入都列出来卡一遍，并确保**非法参数绝不触发 dispatch**。
"""
import json
import unittest

from core import ai_actions


class TestSchemas(unittest.TestCase):
    def test_four_actions(self):
        names = [t["function"]["name"] for t in ai_actions.TOOLS]
        self.assertEqual(names, ["set_theme", "start_pomodoro",
                                 "stop_pomodoro", "open_page"])

    def test_all_tools_merge_queries_and_actions(self):
        from core.ai_tools import TOOLS as QUERIES
        names = [t["function"]["name"] for t in ai_actions.ALL_TOOLS]
        self.assertEqual(len(ai_actions.ALL_TOOLS), len(QUERIES) + len(ai_actions.TOOLS))
        self.assertIn("count_uncategorized", names)
        self.assertIn("set_theme", names)

    def test_enums_limit_model_choices(self):
        by_name = {t["function"]["name"]: t["function"] for t in ai_actions.TOOLS}
        self.assertEqual(by_name["set_theme"]["parameters"]["properties"]["theme"]["enum"],
                         ["light", "dark"])
        self.assertEqual(by_name["open_page"]["parameters"]["properties"]["page"]["enum"],
                         list(ai_actions.PAGES))

    def test_pages_match_ui(self):
        """core 的页面表必须和 gui 的导航一致，否则「打开设置」会跳空。"""
        try:
            from gui.app import PAGE_LABELS
        except Exception as exc:          # 无 tkinter 的环境直接跳过
            self.skipTest("import gui.app failed: %s" % exc)
        self.assertEqual(ai_actions.PAGES, PAGE_LABELS)


class TestToolSchemas(unittest.TestCase):
    """默认时长写进描述，否则模型会自作主张按 25 分钟开。"""

    def test_default_minutes_injected(self):
        tools = ai_actions.tool_schemas(45)
        desc = [t["function"] for t in tools
                if t["function"]["name"] == "start_pomodoro"][0]["description"]
        self.assertIn("45 分钟", desc)
        self.assertIn("不要传 minutes", desc)

    def test_global_schema_not_mutated(self):
        before = [t["function"]["description"] for t in ai_actions.ALL_TOOLS]
        ai_actions.tool_schemas(90)
        after = [t["function"]["description"] for t in ai_actions.ALL_TOOLS]
        self.assertEqual(before, after, "改描述必须深拷贝，别把默认值写死进全局表")

    def test_no_default_leaves_desc_alone(self):
        tools = ai_actions.tool_schemas()
        self.assertEqual(tools, ai_actions.ALL_TOOLS)


class TestValidateTheme(unittest.TestCase):
    def test_accepts_english_and_chinese(self):
        for raw, want in (("light", "light"), ("dark", "dark"),
                          ("深色", "dark"), ("浅色", "light"), ("夜间", "dark")):
            self.assertEqual(ai_actions.validate(ai_actions.SET_THEME,
                                                 {"theme": raw}), {"theme": want})

    def test_rejects_unknown(self):
        for bad in ("moon", "", None, "紫色"):
            with self.assertRaises(ValueError):
                ai_actions.validate(ai_actions.SET_THEME, {"theme": bad})

    def test_missing_arg(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.SET_THEME, {})


class TestValidatePomodoro(unittest.TestCase):
    def test_minutes_optional(self):
        self.assertEqual(ai_actions.validate(ai_actions.START_POMO, {}), {})
        self.assertEqual(ai_actions.validate(ai_actions.START_POMO,
                                             {"minutes": None}), {})
        self.assertEqual(ai_actions.validate(ai_actions.START_POMO,
                                             {"minutes": ""}), {})

    def test_minutes_coerced(self):
        self.assertEqual(ai_actions.validate(ai_actions.START_POMO,
                                             {"minutes": "25"}), {"minutes": 25})
        self.assertEqual(ai_actions.validate(ai_actions.START_POMO,
                                             {"minutes": 25.0}), {"minutes": 25})

    def test_minutes_out_of_range(self):
        for bad in (0, -5, ai_actions.POMO_MAX + 1):
            with self.assertRaises(ValueError):
                ai_actions.validate(ai_actions.START_POMO, {"minutes": bad})

    def test_bool_rejected(self):
        """True 是 int 子类，会被 int() 悄悄吃成 1 分钟——必须挡掉。"""
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.START_POMO, {"minutes": True})

    def test_garbage_rejected(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.START_POMO, {"minutes": "半小时"})

    def test_stop_takes_no_args(self):
        self.assertEqual(ai_actions.validate(ai_actions.STOP_POMO,
                                             {"minutes": 5}), {})


class TestValidatePage(unittest.TestCase):
    def test_accepts_keys_and_labels(self):
        self.assertEqual(ai_actions.validate(ai_actions.OPEN_PAGE,
                                             {"page": "stats"}), {"page": "stats"})
        self.assertEqual(ai_actions.validate(ai_actions.OPEN_PAGE,
                                             {"page": "统计"}), {"page": "stats"})
        self.assertEqual(ai_actions.validate(ai_actions.OPEN_PAGE,
                                             {"page": "设置"}), {"page": "settings"})

    def test_rejects_unknown(self):
        for bad in ("dashboard", "", None):
            with self.assertRaises(ValueError):
                ai_actions.validate(ai_actions.OPEN_PAGE, {"page": bad})


class TestRunner(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def _runner(self, result=None, exc=None):
        def dispatch(name, args):
            self.calls.append((name, args))
            if exc:
                raise exc
            return result if result is not None else {"ok": True}

        return ai_actions.make_runner(dispatch)

    def test_success_passes_clean_args(self):
        run = self._runner({"ok": True, "theme": "dark"})
        out = json.loads(run("set_theme", '{"theme": "深色"}'))
        self.assertTrue(out["ok"])
        self.assertEqual(self.calls, [("set_theme", {"theme": "dark"})])

    def test_invalid_args_never_dispatch(self):
        run = self._runner()
        out = json.loads(run("set_theme", '{"theme": "moon"}'))
        self.assertFalse(out["ok"])
        self.assertIn("light", out["error"])
        self.assertEqual(self.calls, [])          # 闸门拦住了，没碰界面

    def test_broken_json_becomes_validation_error(self):
        run = self._runner()
        out = json.loads(run("start_pomodoro", "{不是 JSON"))
        self.assertTrue(out["ok"])                # 空参数 = 用默认时长，允许
        self.assertEqual(self.calls, [("start_pomodoro", {})])

    def test_dispatch_exception_is_reported(self):
        out = json.loads(self._runner(exc=RuntimeError("界面没了"))
                         ("stop_pomodoro", "{}"))
        self.assertFalse(out["ok"])
        self.assertIn("界面没了", out["error"])

    def test_unknown_name_rejected(self):
        out = json.loads(self._runner()("launch_missile", "{}"))
        self.assertFalse(out["ok"])
        self.assertIn("未知函数", out["error"])

    def test_non_dict_result_wrapped(self):
        out = json.loads(self._runner("done")("stop_pomodoro", ""))
        self.assertTrue(out["ok"])
        self.assertEqual(out["result"], "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
