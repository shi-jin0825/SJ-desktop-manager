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

    def test_on_progress_reports_monotonic_0_to_1(self):
        """旁边的数字跟着条走：进度必须只增不减，且最后一帧正好是 1。"""
        seen = []
        sink = []
        self.w.stat_bar(self.frame, 0.5, self.C, width=200, height=10,
                        stretch=True, animate=True, anim_sink=sink,
                        on_progress=seen.append)
        self.root.update()
        self.w.play_bar_animations(sink, duration=120)
        self._pump(320)
        self.assertGreaterEqual(len(seen), 4, "回调没按帧触发：%r" % (seen,))
        self.assertEqual(seen, sorted(seen), "进度回跳过：%r" % (seen,))
        self.assertAlmostEqual(seen[-1], 1.0, places=6)

    def test_anim_ms_overrides_batch_duration(self):
        """单条可以比批次慢（统计页大卡跑 1s，其余行 560ms）。"""
        sink = []
        self.w.stat_bar(self.frame, 0.5, self.C, width=200, height=10,
                        stretch=True, animate=True, anim_sink=sink,
                        anim_ms=600)
        self.root.update()
        self.w.play_bar_animations(sink, duration=60)
        self._pump(200)
        self.assertFalse(sink[0]._bar_done, "anim_ms 没生效，条按批次时长跑完了")
        self._pump(600)
        self.assertTrue(sink[0]._bar_done)


@require_tk
class _StatsPageFixture(unittest.TestCase):
    """统计页的公共装置：真窗口 + 假桌面（6 项 / 归类 4 项）。"""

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

class StatsLayoutTest(_StatsPageFixture):
    """真实窗口下量：四列共用一条竖线、长名截断、0 值折叠、未归类警示色。"""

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


@require_tk
class _AnimFixture(_StatsPageFixture):
    """动画类用例的公共装置：强制播动画、泵事件、取大卡上的三个数字。"""

    def setUp(self):
        super().setUp()
        from gui import widgets
        self.widgets = widgets
        self._motion = widgets._ANIM_MOTION
        widgets._ANIM_MOTION = True       # 强制播，否则批量跳帧到终值

    def tearDown(self):
        self.widgets._ANIM_MOTION = self._motion
        super().tearDown()

    def _pump(self, ms):
        t0 = time.time()
        while time.time() - t0 < ms / 1000.0:
            self.app.update()
            time.sleep(0.01)

    def _hero(self):
        """返回 (百分比标签, 已归类标签, 评语标签 or None)。"""
        card = None
        for w in self._walk(self.page.body):
            if isinstance(w, tk.Label) and (w.cget("text") or "") == "整理进度":
                card = w.master
                break
        self.assertIsNotNone(card, "概览卡没找到")
        pct = done = hint = None
        for w in self._walk(card):
            if not isinstance(w, tk.Label):
                continue
            t = w.cget("text") or ""
            if t.endswith("%") or t == "—":
                pct = w
            elif t.startswith("已归类"):
                done = w
            elif "归类完毕" in t or t == "":
                hint = w
        return pct, done, hint

    def _table_cells(self):
        """分布行里的「N 项 / N%」两列（column 2 / 3）。"""
        out = []
        for w in self._walk(self.page._table):
            if not isinstance(w, tk.Label):
                continue
            info = w.grid_info()
            if info and int(info.get("column", -1)) in (2, 3):
                out.append(w)
        return out


@require_tk
class HeroCountUpTest(_AnimFixture):
    """大卡上的数字要跟着条一起「数」上去，而且数的时候不许把布局挤动。"""

    def test_starts_from_zero_then_lands_on_final(self):
        self.page.refresh()                       # 当前页刷新 → 播动画
        pct, done, _ = self._hero()
        self.assertEqual(pct.cget("text"), "0%", "起帧不是 0，等于先给结论")
        self.assertEqual(done.cget("text"), "已归类 0 / 6 项")
        self._pump(90)
        mid = int(pct.cget("text").rstrip("%"))
        self.assertTrue(0 < mid < 100, "90ms 就数完了：%s" % pct.cget("text"))
        self._pump(1200)
        self.assertEqual(pct.cget("text"), "67%")
        self.assertEqual(done.cget("text"), "已归类 4 / 6 项")

    def test_percent_slot_keeps_done_label_fixed(self):
        """"0%" 换成 "100%" 时，右边那行不能被推着走（那看着就是页面在抖）。"""
        pct, done, _ = self._hero()
        pct.config(text="0%")
        self.app.update()
        x0 = done.winfo_rootx()
        pct.config(text="100%")
        self.app.update()
        self.assertEqual(done.winfo_rootx(), x0,
                         "百分比没预留宽度，数数的过程会推着右边的字走")

    def test_hint_appears_only_when_count_finishes(self):
        for it in self.fakes:                     # 全部归满，评语才会出现
            if not self.cfg.get_category(it.path, it.name):
                self.cfg.assign(it.path, "工具")
        self.page.refresh()
        _, _, hint = self._hero()
        self.assertIsNotNone(hint, "全归满却没建评语标签")
        self.assertEqual(hint.cget("text"), "", "0% 旁边就写着「全部归类完毕」")
        self._pump(1300)
        self.assertIn("全部归类完毕", hint.cget("text"))

    def test_row_numbers_count_up_with_their_bars(self):
        """每行的「N 项 / N%」也要走同一个时钟，不能条在长、数字已是终值。"""
        self.page.refresh()
        self._pump(80)
        mid = [w.cget("text") for w in self._table_cells()]
        self._pump(1300)
        final = [w.cget("text") for w in self._table_cells()]
        self.assertGreaterEqual(len(final), 4, "没有量到分布行")
        self.assertEqual(len(mid), len(final), "重建导致标签对不上")
        self.assertNotEqual(mid, final, "行的数字没跟着条一起数")
        for m, f in zip(mid, final):
            self.assertLessEqual(int(m.rstrip("%项 ")), int(f.rstrip("%项 ")),
                                 "数出来的值比终值还大：%r -> %r" % (m, f))
        self.assertTrue(any(f != "0 项" and f != "0%" for f in final),
                        "落定之后还是全 0：%r" % (final,))


@require_tk
class AnimLifecycleTest(_AnimFixture):
    """取消 / 销毁：动画的尾巴不能落到已经不存在的控件上。"""

    def test_second_visit_with_same_data_does_not_replay(self):
        """签名没变就别再播：每次点导航都交 1s 动画税是另一种烦。"""
        self.page.refresh()
        self._pump(1300)
        pct, done, _ = self._hero()
        self.assertEqual(pct.cget("text"), "67%")
        self.page.refresh()                      # 同一份数据，第二次进
        pct, done, _ = self._hero()
        self.assertEqual(pct.cget("text"), "67%", "数据没变还从 0 重播")
        self.assertEqual(self.page._bars, [], "数据没变却登记了动画")

    def test_changed_data_replays(self):
        self.page.refresh()
        self._pump(1300)
        spare = [it for it in self.fakes
                 if not self.cfg.get_category(it.path, it.name)][0]
        self.cfg.assign(spare.path, "工具")      # 归类数变了
        self.page.refresh()
        pct, _, _ = self._hero()
        self.assertEqual(pct.cget("text"), "0%", "数据变了却不重播")
        self._pump(1400)
        self.assertEqual(self._hero()[0].cget("text"), "83%")

    def test_manual_refresh_always_plays(self):
        """工具栏那颗「刷新」是显式动作：数据没变也要看见它重算。"""
        self.page.refresh()
        self._pump(1300)
        self.page.refresh(animate=True)
        self.assertEqual(self._hero()[0].cget("text"), "0%")

    def test_hide_mid_animation_cancels_and_freezes(self):
        self.page.refresh()
        self._pump(120)
        pct, done, _ = self._hero()
        before = (pct.cget("text"), done.cget("text"))
        self.page.on_hide()
        for cv in self.page._bars:
            self.assertIsNone(cv._bar_job, "切页没把排队中的 after 取消掉")
        self._pump(800)
        self.assertEqual((pct.cget("text"), done.cget("text")), before,
                         "切页之后还在继续数")

    def test_destroy_mid_animation_raises_nothing(self):
        """页面在动画中途被销毁（换主题 / 强制重建）：回调必须自己闭嘴。"""
        errors = []
        self.app.report_callback_exception = lambda *a: errors.append(a[-1])
        self.page.refresh()
        self._pump(150)
        bars = list(self.page._bars)
        self.assertTrue(bars, "没登记到动画，这条用例空转")
        self.page.destroy()
        self._pump(1000)                         # 让残留的 after 全部跑到点
        self.assertEqual(errors, [], "动画回调碰到已销毁的控件：%r" % errors[:1])
        for cv in bars:
            self.assertFalse(cv.winfo_exists(), "条没跟着页面一起销毁")

    def test_refresh_mid_animation_leaves_no_old_job(self):
        self.page.refresh()
        self._pump(150)
        old = list(self.page._bars)
        self.page.refresh()                      # 同一页再建一次
        for cv in old:
            self.assertFalse(cv.winfo_exists(), "旧一轮的条没销毁")
        self._pump(1400)
        pct, done, _ = self._hero()
        self.assertEqual(pct.cget("text"), "67%", "第二轮没落定")


if __name__ == "__main__":
    unittest.main(verbosity=2)
