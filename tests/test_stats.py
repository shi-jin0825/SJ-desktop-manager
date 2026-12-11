# -*- coding: utf-8 -*-
"""统计页：百分比取整、四列对齐、0 值折叠、警示色、条形入场动画。

对齐和动画都是「量出来才算数」的东西：改了 grid 列 / 动画调度，眼睛未必
看得出来，但条长不再可比、条被打回 0 这类回归会直接毁掉这一页的可信度。
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import tkinter as tk
except ImportError:
    tk = None


def _probe_display():
    if tk is None:
        return False
    try:
        r = tk.Tk()
        r.withdraw()
        r.destroy()
        return True
    except tk.TclError:
        return False


require_tk = unittest.skipIf(
    tk is None or not _probe_display(),
    "当前环境无可用显示（缺 tkinter 或 headless CI），跳过 GUI 用例")


class SharesTest(unittest.TestCase):
    """百分比必须合计 100：逐个 round 会出现 33+33+33=99。"""

    def setUp(self):
        from gui.pages import _shares
        self.shares = _shares

    def test_thirds_sum_to_100(self):
        self.assertEqual(sum(self.shares([1, 1, 1], 3)), 100)

    def test_keeps_order_and_values(self):
        out = self.shares([11, 9, 6], 26)
        self.assertEqual(out, [42, 35, 23])
        self.assertEqual(sum(out), 100)

    def test_all_zero(self):
        self.assertEqual(self.shares([0, 0], 0), [0, 0])

    def test_ties_are_deterministic(self):
        # 余数相同时按原顺序补分，结果必须稳定（否则同一份数据刷两次会跳数）
        a = self.shares([1, 1, 1], 3)
        self.assertEqual(a, self.shares([1, 1, 1], 3))
        self.assertEqual(a[0], 34)


@require_tk
class BarAnimationTest(unittest.TestCase):
    """入场动画：起跑、落点、只播一次、可取消。"""

    def setUp(self):
        from gui.theme import get_theme
        from gui import widgets
        self.w = widgets
        self.C = get_theme("light")
        self.root = tk.Tk()
        self.root.geometry("520x200+40+40")
        self.root.configure(bg=self.C["app_bg"])
        self.frame = tk.Frame(self.root, bg=self.C["app_bg"])
        self.frame.pack(fill="both", expand=True)
        self.sink = []
        self.wrap = widgets.stat_bar(self.frame, 0.5, self.C, width=200,
                                     height=10, stretch=True,
                                     animate=True, anim_sink=self.sink)
        self.root.update()

    def tearDown(self):
        self.w.cancel_bar_animations(self.sink)
        try:
            self.root.destroy()
        except Exception:
            pass

    def _pump(self, ms):
        t0 = time.time()
        while time.time() - t0 < ms / 1000.0:
            self.root.update()
            time.sleep(0.008)

    def _fill(self):
        cv = self.sink[0]
        items = cv.find_all()
        if not items:
            return 0, cv.winfo_width()
        b = cv.bbox(items[0])
        return b[2] - b[0], cv.winfo_width()

    def test_animates_to_target(self):
        self.assertEqual(len(self.sink), 1)
        fw0, _ = self._fill()
        self.w.play_bar_animations(self.sink, duration=120)
        self._pump(60)
        mid, width = self._fill()
        self.assertGreater(mid, fw0, "动画没有任何生长")
        self._pump(320)
        fw, width = self._fill()
        self.assertTrue(self.sink[0]._bar_done, "动画没有落到终态")
        self.assertAlmostEqual(fw / float(width), 0.5, delta=0.03)

    def test_no_replay_on_resize(self):
        self.w.play_bar_animations(self.sink, duration=80)
        self._pump(400)
        fw, width = self._fill()
        cv = self.sink[0]
        # 改窗口宽度 -> Configure 再次触发：只该按新宽度重画满，不能从 0 重播
        self.root.geometry("420x200+40+40")
        self._pump(120)
        fw2, width2 = self._fill()
        self.assertNotEqual(width2, width, "窗口宽度没变，这条用例没验证到东西")
        self.assertAlmostEqual(fw2 / float(width2), 0.5, delta=0.05,
                               msg="Configure 把条打回 0 了：%d/%d" % (fw2, width2))

    def test_cancel_leaves_bar_unpainted(self):
        self.w.play_bar_animations(self.sink, duration=300)
        self.w.cancel_bar_animations(self.sink)
        self._pump(120)
        fw, _ = self._fill()
        self.assertEqual(fw, 0, "取消之后还在继续画")
        self.assertIsNone(self.sink[0]._bar_job)

    def test_warn_tone_fills_with_warn(self):
        wrap = self.w.stat_bar(self.frame, 0.4, self.C, width=200, height=10,
                               tone="warn")
        self.root.update()
        cv = wrap.winfo_children()[0]
        items = cv.find_all()
        self.assertTrue(items)
        self.assertEqual(cv.itemcget(items[0], "fill"), self.C["warn"])


@require_tk
class StatsLayoutTest(unittest.TestCase):
    """真实窗口下量：四列共用一条竖线、长名截断、0 值折叠、未归类警示色。"""

    LONG = "设计资源与素材库"

    def setUp(self):
        import tempfile
        from core.config import ConfigManager
        from gui.app import App
        from gui.theme import get_theme
        import gui.pages as pages_mod

        self.pages = pages_mod
        self.tmp = tempfile.mkdtemp()
        self.cfg = ConfigManager(os.path.join(self.tmp, "config.json"))
        self.cfg.add_category(self.LONG)          # 空分类：应折成脚注
        self.cfg.add_category("临时")

        app = App.__new__(App)
        tk.Tk.__init__(app)
        app.geometry("1000x700+40+40")
        app.config_mgr = self.cfg
        app.cfg = self.cfg
        app.query = ""
        app._pages = {}
        app.current_page = None
        app.current_key = "stats"
        app.theme_name = "light"
        app.C = get_theme("light")
        app.pomodoro = None
        app.update_topbar = lambda *a, **k: None
        content = tk.Frame(app, bg=app.C["app_bg"])
        content.pack(fill="both", expand=True)
        app.content = content
        app.deiconify()
        self.app = app

        # 造 6 个桌面项：3 个归类、3 个未归类，另有一个长名分类只放 1 个
        Item = type("Item", (), {})
        self.fakes = []
        for i in range(6):
            it = Item()
            it.path = os.path.join(self.tmp, "fake%d.exe" % i)
            it.name = os.path.basename(it.path)
            it.display_name = "假项目 %d" % i
            it.kind = "shortcut" if i % 2 else "dir"
            self.fakes.append(it)
        self.cfg.add_category("工具")
        for it in self.fakes[:3]:
            self.cfg.assign(it.path, "工具")
        self.cfg.assign(self.fakes[5].path, self.LONG)
        self.cfg.save()

        self.original = pages_mod.scan_desktop
        pages_mod.scan_desktop = lambda *a, **k: list(self.fakes)
        app.update()
        self.page = pages_mod.StatsPage(app.content, app)
        app.current_page = self.page
        app.update()
        for _ in range(30):
            app.update()
            time.sleep(0.01)

    def tearDown(self):
        self.pages.scan_desktop = self.original
        for obj in (getattr(self, "page", None), getattr(self, "app", None)):
            try:
                obj.destroy()
            except Exception:
                pass

    def _walk(self, widget):
        out, stack = [], [widget]
        while stack:
            w = stack.pop()
            out.append(w)
            stack.extend(w.winfo_children())
        return out

    def _table_bars(self):
        from gui.tokens import BAR_H
        return [w for w in self._walk(self.page._table)
                if isinstance(w, tk.Canvas) and w.winfo_height() == BAR_H]

    def test_all_rails_share_two_vertical_edges(self):
        bars = self._table_bars()
        self.assertGreaterEqual(len(bars), 3, "分布行没画出来")
        left = {b.winfo_rootx() for b in bars}
        right = {b.winfo_rootx() + b.winfo_width() for b in bars}
        self.assertEqual(len(left), 1, "轨道起点不在同一条竖线上：%s" % sorted(left))
        self.assertEqual(len(right), 1, "轨道终点不在同一条竖线上：%s" % sorted(right))

    def test_value_columns_are_right_aligned(self):
        labels = [w for w in self._walk(self.page._table) if isinstance(w, tk.Label)]

        def col(w):
            try:
                return int(w.grid_info().get("column", -1))
            except (tk.TclError, ValueError):
                return -1

        count_labels = [l for l in labels if col(l) == 2]
        pct_labels = [l for l in labels if col(l) == 3]
        self.assertGreaterEqual(len(count_labels), 2, "没有量到分布行")
        counts = {l.winfo_rootx() + l.winfo_width() for l in count_labels}
        pcts = {l.winfo_rootx() + l.winfo_width() for l in pct_labels}
        self.assertEqual(len(counts), 1, "数量列右端参差：%s" % sorted(counts))
        self.assertEqual(len(pcts), 1, "占比列右端参差：%s" % sorted(pcts))

    def test_percentages_match_bar_lengths(self):
        """42% 的条必须比 35% 的长——这正是旧版反过来的地方。"""
        rows = []
        for cv in self._table_bars():
            wrap = cv.master
            try:
                row = int(wrap.grid_info()["row"])
            except (tk.TclError, KeyError, ValueError):
                continue
            cells = self.page._table.grid_slaves(row=row)
            pct = [l for l in cells if isinstance(l, tk.Label)
                   and (l.cget("text") or "").endswith("%")]
            if not pct:
                continue
            items = cv.find_all()
            fill = 0 if not items else cv.bbox(items[0])[2] - cv.bbox(items[0])[0]
            rows.append((int(pct[0].cget("text").rstrip("%")), fill))
        self.assertGreaterEqual(len(rows), 3, "没有量到分布行：%r" % (rows,))
        rows.sort()
        fills = [f for _, f in rows]
        self.assertEqual(fills, sorted(fills), "占比越大条越短：%r" % (rows,))

    def test_long_name_truncated_not_pushed(self):
        labels = [l.cget("text") for l in self._walk(self.page._table)
                  if isinstance(l, tk.Label)]
        row_names = [t for t in labels if t and t != self.LONG]
        self.assertTrue(any(t.endswith("…") for t in row_names),
                        "超长分类名没有被省略号截断：%r" % (row_names,))
        self.assertLessEqual(self.page._name_w, self.pages.StatsPage.NAME_CAP)
        # 名称列不能宽到把轨道推到屏幕中间
        self.assertLessEqual(self.page._name_w, self.pages.StatsPage.NAME_CAP,
                            )

    def test_zero_categories_become_footnote(self):
        labels = [l.cget("text") or "" for l in self._walk(self.page.body)
                  if isinstance(l, tk.Label)]
        self.assertNotIn("临时", [t for t in labels if t.endswith(" 项") or t == "临时"],
                         "0 项的分类还占着一整行")
        self.assertTrue(any("空分类" in t and "临时" in t for t in labels),
                        "0 值分类没有折成脚注：%r" % (labels,))

    def test_unclassified_row_is_warn_colored(self):
        from gui.theme import get_theme
        c = get_theme("light")
        labels = [l for l in self._walk(self.page._table) if isinstance(l, tk.Label)]
        un = [l for l in labels if (l.cget("text") or "") == "未归类"]
        self.assertTrue(un, "有未归类项却没有对应行")
        self.assertEqual(un[0].cget("fg"), c["warn"],
                         "未归类是待办，不是普通分类，应该用警示色")

    def test_bar_right_edge_stays_off_window_edge(self):
        """占比列贴着窗口右边线时，数字会顶到滚动条上。"""
        labels = [l for l in self._walk(self.page.body) if isinstance(l, tk.Label)
                  and (l.cget("text") or "").endswith("%")]
        body_right = self.page.body.winfo_rootx() + self.page.body.winfo_width()
        for l in labels:
            self.assertLess(l.winfo_rootx() + l.winfo_width(), body_right - 24,
                            "占比列顶到滚动区右边线了：%r" % (l.cget("text"),))


if __name__ == "__main__":
    unittest.main(verbosity=2)
