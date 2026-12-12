# -*- coding: utf-8 -*-
"""ai_context 单元测试：上下文快照的数字、截断与退化分支。

快照是要喂给模型的「事实来源」，一旦数字和界面不一致，
模型就会答出一个看起来很像样的错数——所以这里逐条卡。
"""
import unittest

from core.ai_context import build_context


class FakeItem:
    def __init__(self, name, category=""):
        self.name = name
        self.path = "C:/Users/x/Desktop/" + name
        self.category = category

    @property
    def display_name(self):
        return self.name[:-4] if self.name.lower().endswith(".lnk") else self.name


class FakeCfg:
    def __init__(self, categories=None, unresolved=0, cds=0, plans=None):
        self.categories = ["工具", "办公"] if categories is None else categories
        self.unresolved_count = unresolved
        self._cds = [{"id": str(i)} for i in range(cds)]
        self._plans = plans or []

    def category_counts(self, items):
        out = {}
        for it in items:
            if it.category:
                out[it.category] = out.get(it.category, 0) + 1
        return out

    def get_category(self, path, name=""):
        return ""

    def countdowns(self):
        return self._cds

    def plans(self):
        return self._plans


class TestSnapshot(unittest.TestCase):
    def test_counts_match_items(self):
        items = [FakeItem("a.lnk", "工具"), FakeItem("b", "工具"),
                 FakeItem("c", "办公"), FakeItem("d")]
        ctx = build_context(FakeCfg(), items, "首页", stamp="T")
        self.assertIn("共 4 个，其中未分类 1 个", ctx)
        self.assertIn("工具 2", ctx)
        self.assertIn("办公 1", ctx)
        self.assertIn("未分类项目：d", ctx)
        self.assertIn("用户所在页面：首页", ctx)

    def test_uncategorized_is_truncated(self):
        items = [FakeItem("name%02d" % i) for i in range(20)]
        ctx = build_context(FakeCfg(), items, uncat_limit=15, stamp="T")
        self.assertIn("另有 5 个未列出", ctx)
        self.assertNotIn("name19", ctx)         # 只列前 15 个

    def test_no_uncategorized_line_when_all_sorted(self):
        items = [FakeItem("a", "工具")]
        ctx = build_context(FakeCfg(), items, stamp="T")
        self.assertNotIn("未分类项目", ctx)
        self.assertIn("未分类 0 个", ctx)

    def test_empty_desktop_does_not_crash(self):
        ctx = build_context(FakeCfg(categories=[]), [], stamp="T")
        self.assertIn("共 0 个", ctx)
        self.assertIn("还没有建过任何分类", ctx)

    def test_unresolved_and_plans(self):
        plans = [{"done": False}, {"done": False}, {"done": True}]
        cfg = FakeCfg(unresolved=3, cds=2, plans=plans)
        ctx = build_context(cfg, [FakeItem("a")], stamp="T")
        self.assertIn("待重新关联的归类：3 项", ctx)
        self.assertIn("专属倒计时：2 个", ctx)
        self.assertIn("共 3 项，未完成 2 项", ctx)

    def test_cfg_errors_degrade_to_basic(self):
        class Broken:
            categories = ["工具"]

            def category_counts(self, items):
                raise RuntimeError("boom")

            def get_category(self, path, name=""):
                raise RuntimeError("boom")

            def countdowns(self):
                raise RuntimeError("boom")

            def plans(self):
                raise RuntimeError("boom")

        ctx = build_context(Broken(), [FakeItem("a")], stamp="T")
        self.assertIn("共 1 个，其中未分类 1 个", ctx)   # 计数失败也照样给总数


class StateCfg(FakeCfg):
    """带设置项的 cfg：主题 / 番茄钟状态要进快照。"""

    def __init__(self, theme="light", pomodoro=None, pet_visible=False, **kw):
        super().__init__(**kw)
        self._settings = {"theme": theme, "pomodoro": pomodoro,
                          "pet_visible": pet_visible}

    def get_setting(self, key, default=None):
        return self._settings.get(key, default)


class TestAppState(unittest.TestCase):
    """动作类提问的前提：模型得先知道现在是什么主题、番茄钟开没开。"""

    def test_theme_line(self):
        self.assertIn("主题：浅色",
                      build_context(StateCfg(theme="light"), [], stamp="T"))
        self.assertIn("主题：深色",
                      build_context(StateCfg(theme="dark"), [], stamp="T"))

    def test_pomodoro_idle(self):
        self.assertIn("番茄钟：未在运行",
                      build_context(StateCfg(pomodoro=None), [], stamp="T"))

    def test_pomodoro_running_shows_remaining(self):
        import time
        p = {"phase": "focus", "end": time.time() + 754, "minutes": 25,
             "paused": False}
        ctx = build_context(StateCfg(pomodoro=p), [], stamp="T")
        self.assertIn("专注中", ctx)
        self.assertRegex(ctx, r"剩余 12:3\d")

    def test_pomodoro_paused_and_rest(self):
        p = {"phase": "rest", "end": 0, "minutes": 5, "paused": True,
             "pause_left": 300}
        ctx = build_context(StateCfg(pomodoro=p), [], stamp="T")
        self.assertIn("休息中（已暂停）", ctx)
        self.assertIn("剩余 05:00", ctx)

    def test_pet_line(self):
        """桌宠开关状态要进快照：否则「打开桌宠」在已开时也会照说一遍。"""
        self.assertIn("桌宠：已召唤",
                      build_context(StateCfg(pet_visible=True), [], stamp="T"))
        self.assertIn("桌宠：未召唤",
                      build_context(StateCfg(pet_visible=False), [], stamp="T"))

    def test_cfg_without_settings_still_works(self):
        """老 FakeCfg（没有 get_setting）不能因为缺这个接口就整段失败。"""
        ctx = build_context(FakeCfg(), [FakeItem("a")], stamp="T")
        self.assertNotIn("主题：", ctx)
        self.assertIn("共 1 个", ctx)


class TitleCfg(FakeCfg):
    """带标题的倒计时 / 计划：模型要能对上「把考研那个删了」。"""

    def __init__(self, cds=None, plans=None):
        super().__init__()
        self._cds = cds or []
        self._plans = plans or []

    def countdowns(self):
        return self._cds

    def plans(self):
        return self._plans


class TestTitlesInSnapshot(unittest.TestCase):
    def test_countdown_titles_with_short_date(self):
        cfg = TitleCfg(cds=[{"id": "1", "title": "考研", "date": "2027-12-20"},
                            {"id": "2", "title": "生日", "date": "2027-03-05",
                             "repeat": True}])
        ctx = build_context(cfg, [], stamp="T")
        self.assertIn("专属倒计时：2 个", ctx)
        self.assertIn("考研 12-20", ctx)
        self.assertIn("生日 03-05", ctx)

    def test_plan_titles_only_undone(self):
        cfg = TitleCfg(plans=[{"id": "1", "title": "交周报", "done": False},
                              {"id": "2", "title": "买菜", "done": True}])
        ctx = build_context(cfg, [], stamp="T")
        self.assertIn("日程计划：共 2 项，未完成 1 项", ctx)
        self.assertIn("交周报", ctx)
        self.assertNotIn("买菜", ctx)

    def test_titles_truncated(self):
        cfg = TitleCfg(cds=[{"id": str(i), "title": "cd%02d" % i,
                             "date": "2027-01-01"} for i in range(12)])
        ctx = build_context(cfg, [], stamp="T")
        self.assertIn("另有 4 个未列出", ctx)
        self.assertNotIn("cd10", ctx)


class TestRealConfig(unittest.TestCase):
    """用**真的** ConfigManager 跑一遍，防止替身与真实对象行为不一致。

    上一版快照把 `countdowns` / `plans` 当方法调用（它们在 ConfigManager 上
    其实是 @property），`cfg.countdowns()` 抛 TypeError 又被外层 except 吞掉，
    于是真实运行时这两行从来没出现过——而 FakeCfg 恰好写成了方法，测试全绿。
    """

    def setUp(self):
        import os
        import tempfile
        from core.config import ConfigManager
        self.path = os.path.join(tempfile.mkdtemp(), "cfg.json")
        self.cfg = ConfigManager(self.path)

    def test_real_cfg_shows_countdowns_and_plans(self):
        self.cfg.add_countdown("考研", "2027-12-20")
        self.cfg.add_plan("交周报", "2026-11-07")
        ctx = build_context(self.cfg, [], stamp="T")
        self.assertIn("专属倒计时：1 个", ctx)
        self.assertIn("考研", ctx)
        self.assertIn("日程计划：共 1 项，未完成 1 项", ctx)
        self.assertIn("交周报", ctx)


if __name__ == "__main__":
    unittest.main(verbosity=2)
