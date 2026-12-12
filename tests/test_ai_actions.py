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
    def test_action_list(self):
        names = [t["function"]["name"] for t in ai_actions.TOOLS]
        self.assertEqual(names, ["set_theme", "start_pomodoro",
                                 "stop_pomodoro", "open_page",
                                 "show_pet", "hide_pet",
                                 "set_pomodoro_defaults", "add_countdown",
                                 "add_plan", "set_plan_done", "remove_item",
                                 "add_category", "rename_category",
                                 "propose_assign"])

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


class TestValidatePet(unittest.TestCase):
    """桌宠必须是「打开 / 收起」两个幂等动作，不能做成一个开关。

    做成 toggle 的话，桌宠已经开着时「打开桌宠」反而会把它关掉——
    同一句话两种结果，比不支持这个功能更让人困惑。
    """

    def test_both_take_no_args(self):
        self.assertEqual(ai_actions.validate(ai_actions.SHOW_PET, {}), {})
        self.assertEqual(ai_actions.validate(ai_actions.HIDE_PET, {}), {})
        # 模型偶尔会多塞参数，无参动作一律忽略
        self.assertEqual(ai_actions.validate(ai_actions.SHOW_PET,
                                             {"visible": True}), {})

    def test_no_toggle_action(self):
        names = [t["function"]["name"] for t in ai_actions.TOOLS]
        self.assertNotIn("toggle_pet", names)
        self.assertTrue(ai_actions.is_action(ai_actions.SHOW_PET))
        self.assertTrue(ai_actions.is_action(ai_actions.HIDE_PET))

    def test_descriptions_are_distinct(self):
        """两个描述得各说各的，否则模型分不清该调哪个。"""
        by_name = {t["function"]["name"]: t["function"]["description"]
                   for t in ai_actions.TOOLS}
        self.assertIn("打开", by_name[ai_actions.SHOW_PET])
        self.assertIn("收起", by_name[ai_actions.HIDE_PET])


class TestValidateCountdown(unittest.TestCase):
    def test_date_forms(self):
        for raw, want in (("2027-12-20", "2027-12-20"),
                          ("2027/12/20", "2027-12-20"),
                          ("2027年12月20日", "2027-12-20")):
            out = ai_actions.validate(ai_actions.ADD_COUNTDOWN,
                                      {"title": "考研", "date": raw})
            self.assertEqual(out["date"], want)
            self.assertFalse(out["repeat"])

    def test_month_day_fills_year(self):
        """生日 / 纪念日用户只说月日：循环的要顺延到下一次。"""
        out = ai_actions.validate(ai_actions.ADD_COUNTDOWN,
                                  {"title": "生日", "date": "3-5", "repeat": True})
        self.assertTrue(out["date"].endswith("-03-05"))
        self.assertTrue(out["repeat"])
        # 非循环的按今年补，不擅自推到明年
        out2 = ai_actions.validate(ai_actions.ADD_COUNTDOWN,
                                   {"title": "会议", "date": "12-20"})
        self.assertTrue(out2["date"].endswith("-12-20"))

    def test_relative_date_rejected(self):
        """「明天」不在这里换算：模型看得到快照时间，让它自己算。"""
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.ADD_COUNTDOWN,
                                {"title": "x", "date": "明天"})

    def test_title_required_and_no_newline(self):
        for bad in ({}, {"title": "  ", "date": "2026-12-20"},
                    {"title": "a\nb", "date": "2026-12-20"}):
            with self.assertRaises(ValueError):
                ai_actions.validate(ai_actions.ADD_COUNTDOWN, bad)

    def test_long_title_rejected(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.ADD_COUNTDOWN,
                                {"title": "x" * 41, "date": "2026-12-20"})


class TestValidatePlan(unittest.TestCase):
    def test_date_optional(self):
        out = ai_actions.validate(ai_actions.ADD_PLAN, {"title": "买菜"})
        self.assertEqual(out["date"], "")

    def test_bad_date_rejected(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.ADD_PLAN,
                                {"title": "买菜", "date": "下周"})

    def test_done_variants(self):
        for raw, want in ((True, True), ("false", False), ("否", False),
                          ("0", False), (False, False)):
            out = ai_actions.validate(ai_actions.SET_PLAN_DONE,
                                      {"title": "周报", "done": raw})
            self.assertEqual(out["done"], want)
        self.assertTrue(ai_actions.validate(ai_actions.SET_PLAN_DONE,
                                            {"title": "周报"})["done"])


class TestValidateRemove(unittest.TestCase):
    def test_kind_aliases(self):
        for raw, want in (("countdown", "countdown"), ("倒计时", "countdown"),
                          ("plan", "plan"), ("日程", "plan"),
                          ("category", "category"), ("分类", "category")):
            out = ai_actions.validate(ai_actions.REMOVE_ITEM,
                                      {"kind": raw, "title": "考研"})
            self.assertEqual(out["kind"], want)

    def test_bad_kind(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.REMOVE_ITEM,
                                {"kind": "file", "title": "x"})

    def test_category_name_limit(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.REMOVE_ITEM,
                                {"kind": "category", "title": "x" * 21})


class TestValidateCategory(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(ai_actions.validate(ai_actions.ADD_CATEGORY,
                                             {"name": " 学习 "}), {"name": "学习"})
        self.assertEqual(ai_actions.validate(ai_actions.RENAME_CATEGORY,
                                             {"old": "工具", "new": "开发"}),
                         {"old": "工具", "new": "开发"})

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.ADD_CATEGORY, {"name": ""})
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.RENAME_CATEGORY, {"old": "工具"})


class TestValidatePomoDefaults(unittest.TestCase):
    def test_one_or_both(self):
        self.assertEqual(ai_actions.validate(ai_actions.SET_POMO_DEFAULTS,
                                             {"focus_minutes": 30}),
                         {"focus_minutes": 30})
        self.assertEqual(ai_actions.validate(ai_actions.SET_POMO_DEFAULTS,
                                             {"break_minutes": "10"}),
                         {"break_minutes": 10})

    def test_requires_one(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.SET_POMO_DEFAULTS, {})

    def test_bool_and_range(self):
        for bad in (True, 0, ai_actions.POMO_MAX + 1, "半小时"):
            with self.assertRaises(ValueError):
                ai_actions.validate(ai_actions.SET_POMO_DEFAULTS,
                                    {"focus_minutes": bad})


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


class TestProposeAssign(unittest.TestCase):
    """归类提案的入口校验。这里是唯一闸门：参数不对就绝不进 dispatch。"""

    def test_category_required(self):
        for blank in ({}, {"category": ""}, {"category": "   "},
                      {"items": ["a.txt"]}):
            with self.assertRaises(ValueError) as ctx:
                ai_actions.validate(ai_actions.PROPOSE_ASSIGN, blank)
            self.assertIn("category", str(ctx.exception))

    def test_items_default_to_none(self):
        """不传 items = 所有未分类项，校验层统一成 None 交给 ai_assign 处理。"""
        for args in ({"category": "办公"},
                     {"category": "办公", "items": []},
                     {"category": "办公", "items": ""},
                     {"category": "办公", "items": None}):
            clean = ai_actions.validate(ai_actions.PROPOSE_ASSIGN, args)
            self.assertEqual(clean, {"category": "办公", "items": None})

    def test_single_string_tolerated(self):
        clean = ai_actions.validate(ai_actions.PROPOSE_ASSIGN,
                                    {"category": "办公", "items": "QQ"})
        self.assertEqual(clean["items"], ["QQ"])

    def test_names_trimmed_and_deduped(self):
        clean = ai_actions.validate(ai_actions.PROPOSE_ASSIGN, {
            "category": " 办公 ", "items": [" QQ ", "QQ", "", "WeChat"]})
        self.assertEqual(clean["category"], "办公")
        self.assertEqual(clean["items"], ["QQ", "WeChat"])

    def test_bad_items_type_rejected(self):
        with self.assertRaises(ValueError):
            ai_actions.validate(ai_actions.PROPOSE_ASSIGN,
                                {"category": "办公", "items": 42})

    def test_runner_reports_validation_error_as_json(self):
        """校验失败要变成 ok=false 喂回模型，不能让整轮对话炸掉。"""
        def dispatch(_n, _a):
            raise AssertionError("校验没拦住，dispatch 不该被调用")

        run = ai_actions.make_runner(dispatch)
        out = json.loads(run(ai_actions.PROPOSE_ASSIGN, '{"items": ["a"]}'))
        self.assertFalse(out["ok"])
        self.assertIn("category", out["error"])

    def test_schema_includes_categories_as_enum(self):
        """把用户现有分类注入 enum：模型才不会现编「开发工具」这种名字。"""
        tools = ai_actions.tool_schemas(45, ["工具", "办公"])
        tool = [t for t in tools
                if t["function"]["name"] == ai_actions.PROPOSE_ASSIGN][0]
        prop = tool["function"]["parameters"]["properties"]["category"]
        self.assertEqual(prop["enum"], ["工具", "办公"])
        self.assertIn("工具 / 办公", tool["function"]["description"])

    def test_schema_without_categories_has_no_enum(self):
        """没有分类时不能塞空 enum —— 那会让整个 schema 非法。"""
        tools = ai_actions.tool_schemas(45, [])
        tool = [t for t in tools
                if t["function"]["name"] == ai_actions.PROPOSE_ASSIGN][0]
        self.assertNotIn("enum",
                         tool["function"]["parameters"]["properties"]["category"])

    def test_global_tools_not_polluted(self):
        """tool_schemas 必须深拷贝：改它不能污染 ALL_TOOLS（下次请求就带错了）。"""
        ai_actions.tool_schemas(45, ["办公"])
        tool = [t for t in ai_actions.ALL_TOOLS
                if t["function"]["name"] == ai_actions.PROPOSE_ASSIGN][0]
        self.assertNotIn("enum",
                         tool["function"]["parameters"]["properties"]["category"])

    def test_is_action_recognizes_propose_assign(self):
        self.assertTrue(ai_actions.is_action(ai_actions.PROPOSE_ASSIGN))


if __name__ == "__main__":
    unittest.main(verbosity=2)
