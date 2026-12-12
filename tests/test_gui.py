# -*- coding: utf-8 -*-
"""gui 层里不需要人眼就能验证的部分（字体解析 / 胶囊按钮像素）。

会临时建一个隐藏的 Tk 根窗口 —— tkinter 的字体表必须有根窗口才能查。
运行：python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import tkinter as tk          # noqa: E402
except ImportError:               # 精简版 Python / 无 GUI 的 CI 环境
    tk = None

_ROOT = None
_NO_DISPLAY = False


def _probe_display():
    """探测能否真正创建 Tk 根窗口（ubuntu CI 装了 tkinter 但无 DISPLAY）。"""
    if tk is None:
        return False
    try:
        r = tk.Tk()
        r.withdraw()
        r.destroy()
        return True
    except tk.TclError:
        return False


_NO_DISPLAY = not _probe_display()


def _root():
    """全局共用一个隐藏根窗口（建多个 Tk 实例在部分环境下会崩）。"""
    global _ROOT
    if _ROOT is None:
        _ROOT = tk.Tk()
        _ROOT.withdraw()
    return _ROOT

require_tk = unittest.skipIf(
    tk is None or _NO_DISPLAY,
    "当前环境无可用显示（缺 tkinter 或 headless CI），跳过 GUI 用例")


@require_tk
class FontTest(unittest.TestCase):
    def test_family_resolves_to_something_installed(self):
        from tkinter import font as tkfont
        from gui import fonts
        _root()
        fam = fonts.family()
        self.assertTrue(fam)
        available = set(tkfont.families(_root()))
        self.assertTrue(fam in available or fam == fonts.FALLBACK,
                        "%s 不在系统字体表里" % fam)

    def test_font_tuple_shape(self):
        from gui import fonts
        _root()
        fam = fonts.family()
        self.assertEqual(fonts.font(9), (fam, 9))
        self.assertEqual(fonts.font(11, "bold"), (fam, 11, "bold"))

    def test_size_is_int(self):
        from gui import fonts
        _root()
        self.assertIsInstance(fonts.font(10.0)[1], int)


@require_tk
class CapsuleButtonTest(unittest.TestCase):
    """胶囊按钮：两端圆形不能有"轮廓框"（曾经用 create_oval 描边导致）。"""

    def test_no_oval_items_on_canvas(self):
        from gui.widgets import ModernButton
        from gui.theme import get_theme
        root = _root()
        btn = ModernButton(root, text="新建分类", c=get_theme("light"),
                           primary=True, icon="folder")
        btn.update_idletasks()
        kinds = set()
        for item in btn.find_all():
            kinds.add(btn.type(item))
        self.assertIn("image", kinds)          # 胶囊位图
        self.assertNotIn("oval", kinds)        # 圆不能再是独立的椭圆图元
        btn.destroy()

    def test_danger_variant_uses_danger_color(self):
        """破坏性按钮（删除）必须是红色语义，不能被当成普通/主操作按钮。"""
        from gui.widgets import ModernButton
        from gui.theme import get_theme
        c = get_theme("light")
        root = _root()
        normal = ModernButton(root, text="删除", c=c, bg=c["card"])
        danger = ModernButton(root, text="删除", c=c, bg=c["card"], danger=True)
        primary = ModernButton(root, text="删除", c=c, bg=c["card"], primary=True)
        self.assertEqual(normal._colors()[2], c["text"])      # 普通：正文色
        self.assertNotEqual(danger._colors()[2], c["text"])   # 危险：不再用正文色
        self.assertNotEqual(danger._colors()[2], c["accent"]) # 也不是强调色
        # 描边往 danger 偏，和主操作（往 accent 偏）能分开
        self.assertNotEqual(danger._colors()[3], primary._colors()[3])
        # hover 时底色往 danger 渗，不是往 accent 渗
        danger._hover = True
        top, bot, fg, _ = danger._colors()
        self.assertNotEqual(top, bot)                          # 仍是渐变胶囊
        self.assertEqual(fg, c["danger"])                      # hover 走满色红
        for b in (normal, danger, primary):
            b.destroy()


@require_tk
class ButtonKeyboardTest(unittest.TestCase):
    """胶囊按钮的键盘路径：进 Tab 链、焦点环只给键盘画、空格能按。

    以前 Canvas 的 takefocus 是空的，Tab 遍历直接跳过所有主操作按钮——
    全站「刷新 / 召唤宠物 / 开始番茄钟 / 删除」都只能用鼠标点。
    """

    def _btn(self, **kw):
        from gui.widgets import ModernButton
        from gui.theme import get_theme
        root = _root()
        c = get_theme("light")
        btn = ModernButton(root, text="召唤宠物", c=c, **kw)
        btn.update_idletasks()
        return btn, c

    @staticmethod
    def _ring_point(btn, where="left"):
        """环带中心上的一个像素（几何与 _capsule 里的 ring 计算一致）。"""
        from gui.tokens import px
        h, w = int(btn.H), int(btn.W)
        r = min(h, w) / 2.0
        cy = h / 2.0
        d = r - px(3.0) - px(1.6) / 2.0
        if where == "left":
            return int(r - d), int(cy)
        if where == "top":
            return int(w // 2), int(cy - d)
        return int(w - r + d), int(cy)

    def test_button_enters_tab_order(self):
        btn, _ = self._btn()
        self.assertEqual(str(btn.cget("takefocus")), "1")
        btn.destroy()

    def test_disabled_button_leaves_tab_order(self):
        btn, _ = self._btn()
        btn.set_enabled(False)
        self.assertEqual(str(btn.cget("takefocus")), "0")
        btn.destroy()

    def test_focus_ring_skipped_for_mouse_focus(self):
        from gui import widgets
        btn, _ = self._btn(primary=True)
        widgets.note_input(widgets.INPUT_POINTER)   # 点了一下 = 鼠标焦点
        btn._set_focus_ring(True)
        self.assertFalse(btn._focus_ring)
        widgets.note_input(widgets.INPUT_KEYBOARD)  # Tab 进来 = 键盘焦点
        btn._set_focus_ring(True)
        self.assertTrue(btn._focus_ring)
        btn._set_focus_ring(False)
        self.assertFalse(btn._focus_ring)
        btn.destroy()

    def test_focus_ring_survives_window_focus_blip(self):
        """回归：点「打开桌面 / 管理分类」后焦点会离开主窗再回来。

        旧实现按「按下鼠标后 0.4 秒内不画」判，跳去资源管理器或弹个对话框
        再回来早过了时限，焦点落回按钮就亮一圈蓝框，像被选中了。
        现在按输入来源判，隔多久回来都不该亮；按过 Tab 才亮。
        """
        from gui import widgets
        btn, _ = self._btn()
        widgets.note_input(widgets.INPUT_POINTER)
        btn._set_focus_ring(True)          # 鼠标按下，Canvas 拿到焦点
        btn._set_focus_ring(False)         # 弹窗 / 资源管理器抢走焦点
        btn._set_focus_ring(True)          # 关掉后焦点回到按钮（可能已在几秒之后）
        self.assertFalse(btn._focus_ring, "鼠标点出来的焦点回来时不该画环")

        widgets.note_input(widgets.INPUT_KEYBOARD)   # 用户改用 Tab
        btn._set_focus_ring(False)
        btn._set_focus_ring(True)
        self.assertTrue(btn._focus_ring, "Tab 进来的焦点必须画环")
        btn.destroy()

    def test_press_switches_input_mode_to_pointer(self):
        """鼠标按下按钮时先切到 pointer 再 focus_set，FocusIn 才不会误画。"""
        from gui import widgets
        btn, _ = self._btn()
        widgets.note_input(widgets.INPUT_KEYBOARD)
        btn._on_press()
        self.assertEqual(widgets._input_mode, widgets.INPUT_POINTER)
        self.assertFalse(btn._focus_ring)
        btn.destroy()

    def test_focus_ring_is_drawn_all_round(self):
        """环必须绕一圈，不能只在两端画出两段断弧；大按钮和小按钮都要有。"""
        from gui.widgets import hex_rgb
        from gui.tokens import BTN_H_LG, BTN_H_SM
        for height in (BTN_H_LG, BTN_H_SM):
            btn, c = self._btn(primary=True, height=height)
            ring = hex_rgb(c["accent_fg"])
            pts = [self._ring_point(btn, w) for w in ("left", "top", "right")]
            before = [btn._img.get(x, y) for x, y in pts]
            btn._focus_ring = True
            btn._paint()
            after = [btn._img.get(x, y) for x, y in pts]
            for p0, p1 in zip(before, after):
                self.assertNotEqual(p0, p1)
                d0 = sum(abs(a - b) for a, b in zip(p0, ring))
                d1 = sum(abs(a - b) for a, b in zip(p1, ring))
                self.assertLess(d1, d0)
            btn.destroy()

    def test_key_activation(self):
        fired = []
        btn, _ = self._btn()
        btn.set_command(lambda: fired.append(1))
        self.assertTrue(btn.bind("<space>"))
        self.assertTrue(btn.bind("<Return>"))
        btn._on_key_activate()
        self.assertEqual(len(fired), 1)
        self.assertTrue(btn._pressed)          # 按下态先留着给一眼反馈
        btn._release_later()
        self.assertFalse(btn._pressed)
        btn.destroy()

    def test_disabled_ignores_key(self):
        fired = []
        btn, _ = self._btn()
        btn.set_command(lambda: fired.append(1))
        btn.set_enabled(False)
        btn._on_key_activate()
        self.assertEqual(fired, [])
        btn.destroy()


class NameLineTest(unittest.TestCase):
    """分类卡那行项目名摘要：整名优先，只允许一处省略号。

    旧实现是「每个名字先按字数砍到 10 字符 → 拼起来 → wraplength 折行 →
    折出来的行被卡片裁」，一行能出现三个省略号，既看不出是哪些项目，
    也数不清一共几个。这个用例锁住新的单次截断语义。
    """

    @staticmethod
    def _font(per=8):
        class _F:
            def measure(self, s):
                return len(s) * per
        return _F()

    def _line(self, names, max_w, per=8):
        from gui.widgets import name_line
        return name_line(names, self._font(per), max_w)

    def test_all_names_fit_keeps_every_name(self):
        names = ["微信", "QQ", "钉钉"]
        out = self._line(names, 999)
        self.assertEqual(out, "微信、QQ、钉钉")
        self.assertNotIn("…", out)
        self.assertNotIn("等", out)

    def test_overflow_folds_into_count(self):
        names = ["微信", "QQ", "钉钉", "飞书", "Steam"]
        out = self._line(names, 100)         # 只放得下两个整名
        self.assertEqual(out, "微信、QQ 等 3 项")

    def test_long_name_is_skipped_not_truncated(self):
        """第 2 个名字超长时跳过去装后面的短名，而不是只显示 1 个白扔半行。"""
        names = ["Adobe Acrobat", "legacy-v1.12.3-local-fixes.patch",
                 "OBS Studio", "Steam"]
        out = self._line(names, 300)          # 8px/字符 ≈ 37 个字符
        self.assertIn("OBS Studio", out, "长名字把后面的整名全挤掉了：%r" % (out,))
        self.assertNotIn("legacy-v1", out, "把长名字截一段贴进行里了：%r" % (out,))
        self.assertEqual(out.count("…"), 0)
        head, sep, tail = out.partition(" 等 ")
        shown = [x for x in head.split("、") if x]
        self.assertTrue(all(n in names for n in shown), out)
        if sep:
            self.assertEqual(len(shown) + int(tail.split(" 项")[0]), len(names),
                             "显示数量 + 等 N 项 ≠ 总数：%r" % (out,))

    def test_at_most_one_ellipsis(self):
        """连一个名字都放不下时也只截那一个，且绝不吞掉「等 N 项」。"""
        names = ["Adobe Acrobat Reader", "legacy-v1.0", "OBS Studio"]
        narrow = self._line(names, 24)
        self.assertEqual(narrow.count("…"), 1)
        self.assertIn("等", narrow)
        wide = self._line(names, 200)        # 一个半名字的宽度
        self.assertLessEqual(wide.count("…"), 1)
        self.assertNotIn("Ado…", wide, "又回到按名字逐个截断了：%r" % (wide,))

    def test_empty_category(self):
        self.assertEqual(self._line([], 100), "（空分类）")
        self.assertEqual(self._line(["", ""], 100), "（空分类）")


@require_tk
class TileScaleTest(unittest.TestCase):
    """首页磁贴随窗口放大：尺寸单调变大、列数合理、不超出网格宽度。

    只用到 _plan 这个纯计算，不需要真的建窗口。
    """

    @staticmethod
    def _plan(width, preset=None):
        from gui.pages import DesktopPage

        class _Cfg(object):
            def __init__(self, p):
                self.p = p

            def get_setting(self, key, default=None):
                return self.p if key == "tile_size" else default

        class _Page(object):
            cfg = _Cfg(preset)
            cols = 8
            tile_w = 96

        return DesktopPage._plan(_Page, width)

    def test_tile_grows_with_window(self):
        small = self._plan(640)
        big = self._plan(1280)
        self.assertGreater(big[1], small[1] + 20,
                           "窗口宽度翻倍，磁贴应该明显变大")
        self.assertGreaterEqual(self._plan(1920)[1], big[1])

    def test_monotonic_no_shrink(self):
        """拖动窗口时磁贴不该出现「拉宽反而变小」的回落。"""
        prev = 0
        for w in range(500, 2600, 10):
            _, tile = self._plan(w)
            self.assertGreaterEqual(tile, prev,
                                    "宽度 %d 时磁贴从 %d 缩到 %d" % (w, prev, tile))
            prev = tile

    def test_row_fits_grid(self):
        for w in range(500, 3000, 25):
            cols, tile = self._plan(w)
            self.assertLessEqual(cols * (tile + 20), w + 8,
                                 "宽度 %d 下 %d 列 × %dpx 放不下" % (w, cols, tile))
            self.assertTrue(4 <= cols <= 16)

    def test_preset_is_fixed(self):
        """手动档位：尺寸定死，只按宽度加减列数。

        期望值跟着 TILE_SIZE 基准走（v1.15.0 把基准从 96 提到 104）：
        small = 104 × 0.88 ≈ 91，large = 104 × 1.38 ≈ 143。
        """
        self.assertEqual(self._plan(640, "small")[1], 91)
        self.assertEqual(self._plan(1600, "small")[1], 91)
        self.assertEqual(self._plan(640, "large")[1], 143)
        self.assertGreater(self._plan(1600, "small")[0],
                           self._plan(640, "small")[0])


@require_tk
class FirstPaintTest(unittest.TestCase):
    """首帧不能按基准尺寸画大了再缩回去（换主题时磁贴会「撑大→缩回」）。

    外壳重建时画布宽度还是 1，靠上一轮记住的宽度先把度量定准。这里只验证
    _first_paint 的接线，不真的建页面：_plan / _apply_metrics / refresh 全打桩。
    """

    @staticmethod
    def _stub(canvas_w, cached):
        from gui.pages import DesktopPage

        class _Cfg(object):
            def get_setting(self, key, default=None):
                return default

        class _Stub(DesktopPage):
            _last_canvas_w = cached

            def __init__(self):
                self.cfg = _Cfg()
                self.cols = 8
                self.tile_w = 208
                self._relayout_job = None
                self._grid_win = "grid"
                self.applied = []
                self.painted = 0
                self.cancelled = []
                self.canvas = type("C", (), {
                    "winfo_width": lambda s: canvas_w,
                    "itemconfigure": lambda s, *a, **k: None})()

            def _apply_metrics(self, tile_w):
                self.applied.append(tile_w)
                self.tile_w = tile_w

            def refresh(self, rescan=True):
                # Configure 在重建过程中排的那次重排（150ms 后才跑）
                self.painted += 1
                self._relayout_job = "relayout"

            def after_cancel(self, job):
                self.cancelled.append(job)

            def after(self, delay, fn=None):
                return "job-next"

        return _Stub()

    def test_uses_cached_width_before_canvas_is_ready(self):
        """画布还没宽度时按上一轮的宽度定尺寸，磁贴首帧就是最终大小。"""
        page = self._stub(canvas_w=1, cached=1052)
        page._first_paint()
        self.assertEqual(page.applied, [page._plan(1052)[1]])
        self.assertEqual(page.cols, page._plan(1052)[0])
        self.assertEqual(page.painted, 1)

    def test_no_cache_falls_back_to_base_size(self):
        """首次启动没有历史宽度：仍然要画出来，只是尺寸可能跟着再调一次。"""
        page = self._stub(canvas_w=1, cached=0)
        page._first_paint()
        self.assertEqual(page.applied, [])
        self.assertEqual(page.painted, 1)

    def test_cancels_redundant_relayout(self):
        """首帧已经按最终尺寸画过了，Configure 排的那次重排必须撤掉，
        否则 150ms 后再整表重建一次——又是一次闪烁。"""
        page = self._stub(canvas_w=1, cached=1052)
        page._first_paint()
        self.assertIsNone(page._relayout_job)
        self.assertEqual(page.cancelled, ["relayout"])

    def test_resize_records_width_for_next_rebuild(self):
        page = self._stub(canvas_w=1, cached=0)
        event = type("E", (), {"width": 980})()
        page._on_canvas_resize(event)
        self.assertEqual(type(page)._last_canvas_w, 980)


@require_tk
class ChoiceControlTest(unittest.TestCase):
    """勾选框 / 单选：同一套度量，尺寸不能压过正文，键盘也要能用。"""

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        from gui.theme import get_theme
        self.c = get_theme("light")

    def tearDown(self):
        self.root.destroy()

    def test_box_not_bigger_than_text(self):
        """CHECKBOX 曾经是 26（正文汉字的 1.8 倍），压在设置页里像块色卡。"""
        from gui.tokens import CHECKBOX
        self.assertLessEqual(CHECKBOX, 22)

    def test_controls_are_drawn_as_antialiased_images(self):
        """勾选框 / 单选是一张抗锯齿 PNG，不是 create_oval / create_polygon。

        Tk 画圆和圆角矩形都不做抗锯齿：20pt 的框在 200% 下只剩一圈台阶，
        未选态那条 1px 描边更是糊成一团。这里守住「每个状态一张图」。
        """
        from gui.widgets import RoundedCheck, RoundedRadio
        var = tk.BooleanVar(master=self.root, value=False)
        cb = RoundedCheck(self.root, self.c, text="x", variable=var)
        self.assertEqual(len(cb._cv.find_all()), 1, "勾选框应该只画一张图")
        off = cb._img
        self.assertIsNotNone(off, "没画图 = 退回了矢量画法")
        # 图要让开 Canvas 的焦点环：Tk 的 highlight 压在原点那圈上，
        # 从 (0,0) 画图会被盖掉左上角（圆看着像被切了一刀）
        hl = int(cb._cv.cget("highlightthickness"))
        self.assertGreater(hl, 0, "焦点环靠 highlight，厚度不能是 0")
        ix, iy = cb._cv.coords(cb._cv.find_all()[0])
        self.assertEqual((int(ix), int(iy)), (hl, hl), "图像被焦点环压住了")
        cb._toggle()
        self.assertIsNot(cb._img, off, "选中态要换成另一张图")

        svar = tk.StringVar(master=self.root, value="a")
        ra = RoundedRadio(self.root, self.c, text="A", value="a",
                          variable=svar)
        self.assertEqual(len(ra._cv.find_all()), 1, "单选应该只画一张图")
        self.assertIsNotNone(ra._img)

    def test_control_art_has_soft_edges_and_a_full_check(self):
        """像素级：边缘要有半透明过渡，勾要是一整条而不是一个点。"""
        from gui import elevation
        c = self.c
        kw = (elevation._rgb(c["panel_bg"]), elevation._rgb(c["control_border"]),
              elevation._rgb(c["accent"]), elevation._rgb(c["accent_fg"]))
        size = 40
        radio = elevation._control_rgba(size, "radio", False, *kw)
        alphas = [radio[i * 4 + 3] for i in range(size * size)]
        self.assertTrue(any(0 < a < 255 for a in alphas),
                        "圆圈边缘没有半透明像素 = 没有抗锯齿")

        mark = elevation._rgb(c["accent_fg"])
        check = elevation._control_rgba(size, "check", True, *kw)
        dark = 0
        for i in range(size * size):
            px = check[i * 4:i * 4 + 3]
            if all(abs(px[k] - mark[k]) < 14 for k in range(3)):
                dark += 1
        # 40pt 的框里勾约占 200 个像素；只画出拐点那个点时只有十几个
        self.assertGreater(dark, 80, "勾缩成了一个墨点（两段笔画取错了交并）")

    def test_checkbox_toggles_and_is_focusable(self):
        from gui.widgets import RoundedCheck
        var = tk.BooleanVar(master=self.root, value=False)
        calls = []
        cb = RoundedCheck(self.root, self.c, text="x", variable=var,
                          command=lambda: calls.append(1))
        self.assertEqual(int(cb._cv.cget("takefocus")), 1)
        self.assertTrue(cb._cv.bind("<space>"), "空格键要能切换")
        cb._toggle()
        self.assertEqual(var.get(), True)
        self.assertEqual(calls, [1])
        cb._toggle()
        self.assertEqual(var.get(), False)

    def test_radio_sets_value_and_draws_dot(self):
        from gui.widgets import RoundedRadio
        var = tk.StringVar(master=self.root, value="a")
        hits = []
        ra = RoundedRadio(self.root, self.c, text="A", value="a", variable=var)
        rb = RoundedRadio(self.root, self.c, text="B", value="b",
                          variable=var, command=lambda: hits.append(var.get()))
        self.assertEqual(int(rb._cv.cget("takefocus")), 1)
        self.assertTrue(rb._cv.bind("<space>"), "空格键要能选中")
        # 单选现在是**一张抗锯齿 PNG**（环 + 内点合在一张图里），不再是
        # create_oval 的「矢量环 + 矢量点」：Tk 的圆没有抗锯齿，20pt 下是台阶
        self.assertEqual(len(ra._cv.find_all()), 1, "单选应该只画一张图")
        img_on = ra._img
        self.assertIsNotNone(img_on, "没画图说明退回了矢量画法")
        rb._select()
        self.assertEqual(var.get(), "b")
        self.assertEqual(hits, ["b"])
        self.assertIsNot(ra._img, img_on, "未选中态应该换成空心环那张图")
        self.assertEqual(len(ra._cv.find_all()), 1)


@require_tk
class TileGapTest(unittest.TestCase):
    """磁贴列宽必须固定，否则 grid 均分容器会把间距撑到接近一个磁贴宽。"""

    def test_tile_columns_are_fixed_and_spacers_flex(self):
        from gui.pages import DesktopPage, TILE_PADX

        root = tk.Tk()
        root.withdraw()
        frame = tk.Frame(root)
        stub = type("Stub", (), {"grid_frame": frame, "tile_w": 100,
                                 "_cols_cfg": 0,
                                 "_configure_columns": DesktopPage._configure_columns})()
        stub._configure_columns(3)
        # 两侧占位列吃剩余宽度，磁贴列宽度固定成槽位宽
        from gui.pages import COLS
        self.assertEqual(frame.grid_columnconfigure(0)["weight"], 1)
        self.assertEqual(frame.grid_columnconfigure(COLS + 1)["weight"], 1)
        for i in (1, 2, 3):
            cfg = frame.grid_columnconfigure(i)
            self.assertEqual(cfg["weight"], 0, "磁贴列不能有 weight")
            self.assertEqual(cfg["minsize"], 100 + TILE_PADX * 2)
        # 这一轮用不到的列（4..COLS）宽度归零，不占地方
        self.assertEqual(frame.grid_columnconfigure(5)["minsize"], 0)
        root.destroy()

    def test_shrinking_clears_old_columns(self):
        """窗口变窄后，上一轮多出来的列必须归零，不能在右边留一排空列。"""
        from gui.pages import DesktopPage
        root = tk.Tk()
        root.withdraw()
        frame = tk.Frame(root)
        stub = type("Stub", (), {"grid_frame": frame, "tile_w": 100,
                                 "_cols_cfg": 0,
                                 "_configure_columns": DesktopPage._configure_columns})()
        stub._configure_columns(6)
        stub._configure_columns(2)
        self.assertEqual(frame.grid_columnconfigure(4)["minsize"], 0)
        root.destroy()


@require_tk
class SlimScrollbarTest(unittest.TestCase):
    """自绘滚动条：不再靠 tk.Scrollbar（Windows 下忽略 -bg，深色主题里是白条）。"""

    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("160x400+40+40")
        from gui.widgets import SlimScrollbar
        self.calls = []
        self.sb = SlimScrollbar(
            self.root,
            {"app_bg": "#0b0e14", "scroll_thumb": "#3d4557",
             "scroll_thumb_active": "#525d72"},
            lambda *a: self.calls.append(a))
        self.sb.pack(side="right", fill="y")
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def test_hidden_until_scrollable(self):
        """内容不需要滚动时什么都不画——否则深色页面边上挂一条灰线。"""
        self.assertEqual(self.sb.find_all(), ())
        self.sb.set_enabled(True)
        self.sb.set(0.0, 1.0)
        self.assertTrue(len(self.sb.find_all()) > 0)

    def test_thumb_matches_fraction(self):
        self.sb.set_enabled(True)
        self.sb.set(0.25, 0.50)
        top, bh = self.sb._thumb()
        h = self.sb.winfo_height()
        self.assertAlmostEqual(top, 0.25 * h, delta=2)
        self.assertAlmostEqual(bh, 0.25 * h, delta=2)

    def test_thumb_has_min_height(self):
        """内容极长时拇指不能细成一根针，得留可拖的最小高度。"""
        self.sb.set_enabled(True)
        self.sb.set(0.0, 0.001)
        _, bh = self.sb._thumb()
        self.assertGreaterEqual(bh, 24)

    def test_drag_moves_view(self):
        self.sb.set_enabled(True)
        self.sb.set(0.2, 0.4)
        self.root.update()
        top, bh = self.sb._thumb()
        ev = type("E", (), {"y": int(top + bh / 2)})()
        self.sb._press(ev)
        self.assertIsNotNone(self.sb._drag)
        # 往下拖到 90% 高度：first 应该跟着走，并且不超过 1-span
        self.sb._motion(type("E", (), {"y": int(self.sb.winfo_height() * 0.9)})())
        self.assertEqual(self.calls[-1][0], "moveto")
        self.assertGreater(self.calls[-1][1], 0.3)
        self.assertLessEqual(self.calls[-1][1], 0.8)

    def test_trough_click_pages(self):
        self.sb.set_enabled(True)
        self.sb.set(0.5, 0.75)
        self.root.update()
        self.sb._press(type("E", (), {"y": 2})())
        self.assertEqual(self.calls[-1], ("scroll", -1, "pages"))


@require_tk
class ThemeToggleTest(unittest.TestCase):
    """顶栏深浅色切换：图标跟着主题走，按钮能真的画出东西。"""

    def test_icon_follows_theme(self):
        """浅色显示月亮（点了变深色），深色显示太阳——图标不能反。"""
        from gui.app import App
        for theme, icon in (("light", "moon"), ("dark", "sun")):
            stub = type("Stub", (), {"theme_name": theme,
                                     "THEME_ICONS": App.THEME_ICONS})()
            self.assertEqual(App._theme_icon(stub), icon, theme)

    def test_icon_button_paints(self):
        from gui.widgets import IconButton
        from gui.theme import get_theme
        root = _root()
        btn = IconButton(root, c=get_theme("light"), name="moon",
                         tooltip="切换到深色模式")
        btn.update_idletasks()
        kinds = {btn.type(i) for i in btn.find_all()}
        self.assertIn("image", kinds)                   # 圆角底是位图
        self.assertTrue(kinds & {"arc", "line"})        # 图标笔触
        btn.set_icon("sun")
        btn.update_idletasks()
        self.assertEqual(btn.name, "sun")
        btn.destroy()


@require_tk
class ToolbarRelayoutTest(unittest.TestCase):
    """工具栏按钮：容器量到宽度后必须建出来，且宽度不变时不能反复重建。

    回归：按钮是靠 <Configure> 触发 relayout 才创建的，量不到宽度时原来
    直接 return —— 换主题重建整个外壳时，Configure 有几率早于实际布局
    派发，工具栏就整条空着。用户看到的是「有顶栏、没按钮」的首页，而且
    不报错、重启也一样（网格记录下的宽度是 1）。
    """

    ITEMS = [(None, "刷新", lambda: None, False, True),
             (None, "打开桌面", lambda: None, False, False)]

    def test_buttons_appear_and_stay(self):
        from gui.pages import BasePage
        from gui.theme import get_theme
        root = _root()
        root.deiconify()                     # 隐藏窗口的宽度永远是 1
        holder = tk.Frame(root)
        holder.pack(fill="x")
        stub = type("Stub", (), {"C": get_theme("light"),
                                 "_button_row": BasePage._button_row})()
        grid = stub._button_row(holder, self.ITEMS)
        try:
            root.update()
            first = grid.winfo_children()
            self.assertEqual(len(first), 2, "容器有宽度后按钮必须建出来")
            root.update()
            self.assertEqual(grid.winfo_children(), first,
                             "宽度没变还重建按钮的话，每次重绘都会新建一批控件")
        finally:
            grid.destroy()
            holder.destroy()
            root.withdraw()

    def test_holder_is_refilled_and_on_built_fires(self):
        """状态按钮靠 holder 定位：每次重排都要换成当前这批按钮的引用。

        番茄钟三颗按钮要就地改文案 / 禁用态，如果 holder 拿的还是上一批
        已被销毁的按钮，改到的是幽灵控件（set_text 在死 widget 上抛
        TclError，或者更糟：什么都不报，界面就是不动）。
        """
        from gui.pages import BasePage
        from gui.theme import get_theme
        root = _root()
        root.deiconify()
        frame = tk.Frame(root)
        frame.pack(fill="x")
        refs, calls = {}, []
        stub = type("Stub", (), {"C": get_theme("light"),
                                 "_button_row": BasePage._button_row})()
        grid = stub._button_row(frame, self.ITEMS, holder=refs,
                                on_built=lambda: calls.append(len(refs)))
        try:
            root.update()
            self.assertEqual(sorted(refs), [0, 1], "holder 没按原始下标填满")
            self.assertEqual([b.text for b in refs.values()],
                             ["刷新", "打开桌面"], "holder 里的按钮顺序错了")
            self.assertTrue(calls, "按钮建好那一刻要回调，页面才能立刻上状态")
            self.assertEqual(calls[-1], 2)
        finally:
            grid.destroy()
            frame.destroy()
            root.withdraw()


@require_tk
class PomoToolbarStateTest(unittest.TestCase):
    """时间管理页：番茄钟三颗按钮必须长成「当前能做什么」的样子。

    回归：三颗按钮原来一律同权重、一律可点，没有番茄钟在跑时点「暂停」
    只会弹一句「当前没有正在进行的番茄钟」——状态明明已知，却要用户先
    点错一次才知道。另外「开始」在跑着的时候必须禁掉：它确认后会重启
    一轮，把已经专注的时间丢掉。
    """

    def setUp(self):
        import tempfile
        from core.config import ConfigManager
        from gui.app import App
        from gui.theme import get_theme
        from gui.pages import CountdownPage

        self.tmp = tempfile.mkdtemp()
        self.cfg = ConfigManager(os.path.join(self.tmp, "config.json"))
        app = App.__new__(App)
        tk.Tk.__init__(app)
        app.geometry("1200x800+40+40")
        app.config_mgr = self.cfg
        app.cfg = self.cfg
        app.query = ""
        app._pages = {}
        app.current_key = "countdowns"
        app.current_page = None
        app.theme_name = "light"
        app.C = get_theme("light")
        app.pomodoro = None
        app.update_topbar = lambda *a, **k: None
        content = tk.Frame(app, bg=app.C["app_bg"])
        content.pack(fill="both", expand=True)
        app.content = content
        app.deiconify()
        self.app = app
        self.page = CountdownPage(content, app)
        self.page.pack(fill="both", expand=True)
        for _ in range(3):          # 按钮要等 grid 量到宽度才建出来
            app.update()

    def tearDown(self):
        for w in (getattr(self, "page", None), getattr(self, "app", None)):
            try:
                if w is not None:
                    w.destroy()
            except tk.TclError:
                pass

    def _btns(self):
        t = self.page._toolbar_btns
        self.assertIn(self.page._IDX_START, t, "工具栏按钮没建出来")
        return (t[self.page._IDX_START], t[self.page._IDX_PAUSE],
                t[self.page._IDX_STOP])

    def test_idle_disables_pause_and_stop(self):
        start, pause, stop = self._btns()
        self.assertTrue(start._enabled and start.primary, "开始该是唯一可点的强调操作")
        self.assertFalse(pause._enabled, "没在跑时「暂停」不该可点")
        self.assertFalse(stop._enabled, "没在跑时「结束」不该可点")
        self.assertEqual(int(pause.cget("takefocus") or 0), 0,
                         "禁用的按钮不该被 Tab 停住")

    def test_running_drops_primary_from_start(self):
        self.app.pomodoro = {"phase": "focus", "paused": False}
        self.page._sync_pomo_buttons()
        start, pause, stop = self._btns()
        self.assertFalse(start._enabled, "跑着的时候「开始」会重启一轮，必须禁掉")
        self.assertFalse(start.primary, "强调色不该留在已经禁用的按钮上")
        self.assertTrue(pause._enabled and stop._enabled)
        self.assertEqual(pause.text, "暂停番茄钟")

    def test_paused_switches_to_resume_with_play_icon(self):
        self.app.pomodoro = {"phase": "focus", "paused": True}
        self.page._sync_pomo_buttons()
        _, pause, _ = self._btns()
        self.assertEqual(pause.text, "继续番茄钟")
        self.assertEqual(pause.icon, "play", "写着「继续」却画着暂停符，状态对不上")
        self.assertTrue(pause.primary and pause._enabled)

    def test_stop_returns_to_idle_layout(self):
        self.app.pomodoro = {"phase": "focus", "paused": False}
        self.page._sync_pomo_buttons()
        self.app.pomodoro = None
        self.page._sync_pomo_buttons()
        start, pause, stop = self._btns()
        self.assertTrue(start._enabled and start.primary)
        self.assertFalse(pause._enabled or stop._enabled)
        self.assertEqual(pause.text, "暂停番茄钟")
        self.assertEqual(pause.icon, "pause")


@require_tk
class SettingsPomoRowTest(unittest.TestCase):
    """设置页番茄钟那一行：启停只就地改控件，不重建整页、不挤动别人。

    回归：`_toggle_pomodoro` 收尾原来是 `_show_page("settings", force=True)`
    —— 设置页高 1600 多像素、靠 Canvas 滚动，整页 destroy 再建会把滚动位置
    和焦点一起丢，观感是页面先塌一下再撑回来（v1.18.11 桌宠那次同款）；
    而且按钮被重建后原来的引用全成了幽灵控件。
    """

    def setUp(self):
        import tempfile
        from core.config import ConfigManager
        from gui.app import App
        from gui.pages import SettingsPage
        from gui.theme import get_theme

        self.tmp = tempfile.mkdtemp()
        cfg = ConfigManager(os.path.join(self.tmp, "config.json"))
        app = App.__new__(App)
        tk.Tk.__init__(app)
        app.geometry("1024x760+40+40")
        app.config_mgr = cfg
        app.cfg = cfg
        app.query = ""
        app._pages = {}
        app.current_key = "settings"
        app.current_page = None
        app.theme_name = "light"
        app.C = get_theme("light")
        app.pomodoro = None
        app.update_topbar = lambda *a, **k: None
        app.hk = type("Hotkey", (), {"error": ""})()      # 设置页要看热键注册状态
        content = tk.Frame(app, bg=app.C["app_bg"])
        content.pack(fill="both", expand=True)
        app.content = content
        app.deiconify()
        self.app = app
        self.cfg = cfg
        self.page = SettingsPage(content, app)
        self.page.pack(fill="both", expand=True)
        app._pages["settings"] = self.page
        # 真启停要落盘 + 起计时心跳，这里只关心 UI，换掉副作用
        app.set_pomo_minutes = lambda *a, **k: None
        app.start_pomodoro = self._fake_start
        app.stop_pomodoro = self._fake_stop
        for _ in range(3):
            app.update()

    def _fake_start(self, minutes=None, rest=None):
        self.app.pomodoro = {"phase": "focus", "paused": False,
                             "minutes": int(minutes or self.app.pomo_minutes),
                             "break": int(rest or self.app.pomo_break)}

    def _fake_stop(self):
        self.app.pomodoro = None

    def tearDown(self):
        for w in (getattr(self, "page", None), getattr(self, "app", None)):
            try:
                if w is not None:
                    w.destroy()
            except tk.TclError:
                pass

    def _paths(self, w=None, acc=None):
        w = self.page if w is None else w
        acc = [] if acc is None else acc
        for ch in w.winfo_children():
            acc.append(str(ch))
            self._paths(ch, acc)
        return acc

    def _state(self):
        p = self.page
        return dict(set=set(self._paths()), x=p._pomo_btn.winfo_rootx(),
                    y=p._pomo_btn.winfo_rooty(),
                    reqh=p.body.winfo_reqheight(),
                    text=p._pomo_btn.text, primary=p._pomo_btn.primary,
                    spin=p.spin_pomo.cget("state"),
                    focus=int(p.spin_pomo.cget("takefocus") or 0),
                    var=(p.var_pomo.get(), p.var_pomo_break.get()))

    def test_toggle_does_not_rebuild_or_shift(self):
        before = self._state()
        self.page._pomo_btn.command()
        self.app.update()
        running = self._state()
        self.assertEqual(running["set"], before["set"],
                         "启停番茄钟不该重建设置页")
        self.assertEqual((running["x"] - before["x"], running["y"] - before["y"]),
                         (0, 0), "按钮不该在点完就滑走（要重新瞄一次才点得到）")
        self.assertEqual(running["reqh"], before["reqh"], "整页高度被挤动了")
        self.assertEqual(running["text"], "结束番茄钟")
        self.assertFalse(running["primary"], "已经在跑，按钮不该还是强调色")
        self.assertEqual(running["spin"], "disabled", "跑着时时长框该置灰只读")
        self.assertEqual(running["focus"], 0, "置灰的数字框不该被 Tab 停住")

        self.page._pomo_btn.command()
        self.app.update()
        after = self._state()
        self.assertEqual(after["set"], before["set"])
        self.assertEqual((after["x"], after["y"]), (before["x"], before["y"]))
        self.assertEqual(after["text"], "开始番茄钟")
        self.assertTrue(after["primary"])
        self.assertEqual(after["spin"], "normal")
        self.assertEqual(after["focus"], 1)

    def test_running_shows_this_sessions_durations(self):
        """本轮可能是在别处（时间管理页的时长框）开的，数字要显示真正在跑的。"""
        self.cfg.set_setting("pomodoro_minutes", 25)
        self.cfg.set_setting("pomodoro_break", 5)
        self.app.pomodoro = {"phase": "focus", "paused": False,
                             "minutes": 40, "break": 8}
        self.page.sync_pomo()
        self.assertEqual(self._state()["var"], (40, 8))

    def test_stop_returns_to_default_durations(self):
        self.app.pomodoro = {"phase": "focus", "paused": False,
                             "minutes": 40, "break": 8}
        self.page.sync_pomo()
        self.cfg.set_setting("pomodoro_minutes", 30)
        self.cfg.set_setting("pomodoro_break", 10)
        self.app.pomodoro = None
        self.page.sync_pomo()
        self.assertEqual(self._state()["var"], (30, 10),
                         "结束后该回到「下次开始用什么时长」")

    def test_build_while_running_picks_up_session(self):
        """番茄钟已经在跑时打开这一页：按钮、时长、只读态一次就位。"""
        from gui.pages import SettingsPage
        self.cfg.set_setting("pomodoro_minutes", 25)
        self.cfg.set_setting("pomodoro_break", 5)
        self.app.pomodoro = {"phase": "focus", "paused": False,
                             "minutes": 40, "break": 8}
        self.page.destroy()
        self.page = SettingsPage(self.app.content, self.app)
        self.page.pack(fill="both", expand=True)
        self.app.update()
        st = self._state()
        self.assertEqual(st["text"], "结束番茄钟")
        self.assertFalse(st["primary"])
        self.assertEqual(st["var"], (40, 8), "该显示这一轮真正在跑的值")
        self.assertEqual(st["spin"], "disabled")

    def test_on_show_keeps_uncommitted_edit(self):
        """还没开始就切页回来，用户刚输入的时长不能被抹掉。"""
        self.page.var_pomo.set(33)
        self.page.var_pomo_break.set(9)
        self.page.on_show()
        self.assertEqual((self.page.var_pomo.get(),
                          self.page.var_pomo_break.get()), (33, 9))


@require_tk
class WheelRoutingTest(unittest.TestCase):
    """滚轮全局入口只能有一个。

    回归：ScrolledFrame 以前在 Enter 时 canvas.bind_all 抢滚轮、Leave 时
    unbind_all 放开，而 unbind_all 删的是「all」标签上的绑定本身 —— 把 App
    挂在同一标签上的全局处理器一起删了。表现是逛过一次设置页，回首页网格
    就再也滚不动。
    """

    def setUp(self):
        self.root = _root()
        self.root.bind_all("<MouseWheel>", lambda e: None)   # 模拟 App 的全局入口

    def tearDown(self):
        try:
            self.root.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass

    def test_scrolled_frame_keeps_global_binding(self):
        from gui.widgets import ScrolledFrame
        from gui.theme import get_theme
        sc = ScrolledFrame(self.root, get_theme("light"))
        sc.pack()
        self.root.update_idletasks()
        sc.canvas.event_generate("<Enter>")
        self.root.update()
        sc.canvas.event_generate("<Leave>")
        self.root.update()
        self.assertTrue(self.root.bind_all("<MouseWheel>"),
                        "ScrolledFrame 进出一次，全局滚轮绑定就被删掉了")
        sc.destroy()

    def test_on_wheel_reports_whether_it_handled(self):
        from gui.widgets import ScrolledFrame
        from gui.theme import get_theme

        class _Ev(object):
            delta = -120

        sc = ScrolledFrame(self.root, get_theme("light"))
        self.root.update_idletasks()
        sc._scrollable = False
        self.assertFalse(sc.on_wheel(_Ev()), "滚不动时不能声称自己处理了")
        sc._scrollable = True
        self.assertTrue(sc.on_wheel(_Ev()))
        sc.destroy()


@require_tk
class PetDragClampTest(unittest.TestCase):
    """桌宠拖拽必须钳在屏幕内，否则拖出边缘就拿不回来。"""

    class _Stub(object):
        _dragging = (0, 0, 100, 100)      # 从 (100,100) 起拖
        _sw, _sh = 1920, 1080
        _win_w, _win_h = 200, 200
        _bubble = None
        _last_geo = None

        def __init__(self):
            self.x = self.y = 100.0
            self._hist = []

        def geometry(self, spec):
            self.geo = spec

    def test_drag_stays_inside_screen(self):
        import types
        from gui.pet import DesktopPet
        max_x, max_y = 1920 - 200, 1080 - 200
        cases = [(-9999, -9999, 0, 0),
                 (9999, 9999, max_x, max_y),
                 (9999, -9999, max_x, 0),
                 (-9999, 9999, 0, max_y)]
        for fx, fy, ex, ey in cases:
            stub = self._Stub()
            DesktopPet._on_move(stub, types.SimpleNamespace(x_root=fx, y_root=fy))
            self.assertEqual((stub.x, stub.y), (ex, ey),
                             "拖到 (%d,%d) 应钳到 (%d,%d)" % (fx, fy, ex, ey))


@require_tk
class ScrollTopGapTest(unittest.TestCase):
    """滚动容器：内容从顶部固定留白处开始排，滚动区必须从 0 起算。

    回归：首页原来用「内容少就垂直居中」，1169 高的画布里放 264 高的三个
    磁贴，上下各空 450，第一眼像还没加载完。改成 top_gap 后还要保证滚动区
    从 0 起算——从留白处起算的话，滚到顶时那段留白会被吃掉，内容像往上
    跳了一截。
    """

    def _build(self, top_gap, rows):
        from gui.widgets import ScrolledFrame
        from gui.theme import get_theme
        root = _root()
        root.deiconify()
        root.geometry("900x700")
        sc = ScrolledFrame(root, get_theme("light"), top_gap=top_gap)
        sc.pack(fill="both", expand=True)
        for i in range(rows):
            tk.Label(sc.body, text="tile %d" % i, width=8, height=3).grid(
                row=i, column=0)
        root.update()
        return sc

    def test_content_starts_at_top_gap(self):
        sc = self._build(16, 1)
        self.assertEqual(int(sc.canvas.coords(sc._win)[1]), 16)
        sr = [int(v) for v in sc.canvas.cget("scrollregion").split()]
        self.assertEqual(sr[0], 0)
        self.assertEqual(sr[1], 0, "滚动区从留白处起算会把那段空白吃掉")
        self.assertGreaterEqual(sr[3], sc.canvas.winfo_height(),
                                "内容不满一屏时滚动区也要撑满可视区")
        self.assertFalse(sc._scrollable)
        sc.destroy()

    def test_tall_content_ends_exactly_at_content(self):
        sc = self._build(16, 30)
        sr = [int(v) for v in sc.canvas.cget("scrollregion").split()]
        self.assertEqual(sr[3], 16 + sc.body.winfo_reqheight())
        self.assertTrue(sc._scrollable, "内容超出一屏必须能滚")
        sc.destroy()

    def test_no_gap_means_flush_top(self):
        sc = self._build(0, 1)
        self.assertEqual(int(sc.canvas.coords(sc._win)[1]), 0)
        sc.destroy()


@require_tk
class TopbarOwnerTest(unittest.TestCase):
    """顶栏副标题只认当前页的写入。

    回归：页面实例是缓存的，切走只是 pack_forget，它的延迟重排（150ms）和
    补图标的 after 照样到点执行。refresh 里的 update_topbar 于是把新页面
    的副标题盖成旧文案——切到「时间管理」后时不时显示首页的「共 24 项」。
    """

    class _Sub(object):
        def __init__(self):
            self.texts = []

        def config(self, **kw):
            self.texts.append(kw.get("text"))

    def _stub(self, current):
        sub = self._Sub()
        stub = type("S", (), {
            "page_sub": sub,
            "current_page": current,
            "_update_topbar_density": lambda self: None,
        })()
        return stub, sub

    def test_stale_page_write_is_dropped(self):
        from gui.app import App
        home, other = object(), object()
        stub, sub = self._stub(other)
        ok = App.update_topbar(stub, "桌面首页 · 共 24 项", source=home)
        self.assertFalse(ok)
        self.assertEqual(sub.texts, [], "非当前页不得改写副标题")

    def test_current_page_write_passes(self):
        from gui.app import App
        page = object()
        stub, sub = self._stub(page)
        self.assertTrue(App.update_topbar(stub, "3 个待办 / 共 5 个计划", source=page))
        self.assertEqual(sub.texts, ["3 个待办 / 共 5 个计划"])

    def test_ownerless_write_still_works(self):
        """App 自己写入不传 source，不受这条限制。"""
        from gui.app import App
        stub, sub = self._stub(object())
        self.assertTrue(App.update_topbar(stub, "正在读取桌面…"))
        self.assertEqual(sub.texts, ["正在读取桌面…"])

    def test_hide_cancels_pending_jobs(self):
        """切走时延迟重排 / 补图标要停掉，别再跑到新页面上。"""
        from gui.pages import DesktopPage
        cancelled = []
        stub = type("S", (), {
            "_relayout_job": "job-a",
            "_icon_job": "job-b",
            "after_cancel": lambda self, job: cancelled.append(job),
        })()
        DesktopPage.on_hide(stub)
        self.assertEqual(cancelled, ["job-a", "job-b"])
        self.assertIsNone(stub._relayout_job)
        self.assertIsNone(stub._icon_job)

    def test_hide_skips_empty_slots(self):
        from gui.pages import DesktopPage
        cancelled = []
        stub = type("S", (), {
            "_relayout_job": None,
            "_icon_job": None,
            "after_cancel": lambda self, job: cancelled.append(job),
        })()
        DesktopPage.on_hide(stub)
        self.assertEqual(cancelled, [])


@require_tk
class IconButtonKeyboardTest(unittest.TestCase):
    """顶栏两颗图标按钮（AI / 主题）的键盘路径。

    它们和胶囊按钮一样是自绘 Canvas：以前没有 takefocus，Tab 直接跳过，
    主题切换和 AI 只能鼠标点。焦点环同样只认键盘进来的焦点。
    """

    def _btn(self, command=None, theme="light"):
        from gui.theme import get_theme
        from gui.widgets import IconButton
        btn = IconButton(_root(), get_theme(theme), "spark", command=command)
        btn.update_idletasks()
        return btn

    def test_in_tab_order(self):
        btn = self._btn()
        self.assertEqual(str(btn.cget("takefocus")), "1")
        btn.destroy()

    def test_ring_only_for_keyboard(self):
        from gui import widgets
        btn = self._btn()
        widgets.note_input(widgets.INPUT_POINTER)
        btn._set_focus_ring(True)
        self.assertFalse(btn._focus_ring, "鼠标点出来的焦点不该画环")

        widgets.note_input(widgets.INPUT_KEYBOARD)
        before = btn._face.get(4, btn.size // 2)
        btn._set_focus_ring(True)
        self.assertTrue(btn._focus_ring)
        after = btn._face.get(4, btn.size // 2)
        self.assertNotEqual(before, after, "左中应在环带上，环画出来后颜色变了")
        btn.destroy()

    def test_ring_is_antialiased_image(self):
        """环用位图而不是 polygon outline：34px 上矢量描边全是台阶。"""
        from gui.theme import get_theme
        c = get_theme("light")
        btn = self._btn()
        btn._focus_ring = True
        btn._paint()
        imgs = [i for i in btn.find_all() if btn.type(i) == "image"]
        self.assertTrue(imgs, "焦点环应作为位图叠在底色上")
        acc = tuple(int(c["accent"].lstrip("#")[i:i + 2], 16)
                    for i in (0, 2, 4))
        got = btn._face.get(4, btn.size // 2)   # 左中，环带中心
        self.assertLess(sum(abs(a - b) for a, b in zip(got, acc)), 60,
                        "环带的颜色应接近强调色")
        btn.destroy()

    def test_space_activates(self):
        fired = []
        btn = self._btn(lambda: fired.append(1))
        btn._on_key_activate()
        self.assertEqual(fired, [1])
        btn.destroy()

    def test_key_activate_survives_self_destroy(self):
        """主题切换会重建整个 shell，按钮自己被销毁；90ms 后的复位不能炸。"""
        import time
        btn = self._btn()
        btn.command = btn.destroy
        btn._on_key_activate()
        root = _root()
        root.update()
        time.sleep(0.15)
        root.update()


if __name__ == "__main__":
    unittest.main()
