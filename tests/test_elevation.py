# -*- coding: utf-8 -*-
"""阴影与圆角底板的守护测试。

gui/elevation 是纯计算（距离场 → RGBA → PNG），不需要 Tk 就能验：

* 9-slice 拼出来的图必须和逐像素算出来的**逐字节一致**，否则圆角或边缘会出断层
* 圆角是 squircle（连续曲率超椭圆角），不是正圆弧：接缝处曲率必须连续，
  45° 上要比圆弧更鼓；阴影带宽不能因为拐角变窄
* 投影下移不能让顶边跟着变——镜像顶边会把「往下挪」翻成「往上挪」
"""
import math
import os
import struct
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui import elevation as el                                # noqa: E402
from gui.tokens import ELEV, RADIUS, SHADOW_BLUR, SHADOW_MARGIN  # noqa: E402

WHITE = (255, 255, 255)
HAIRLINE = (213, 219, 233)


def _alphas(rgba, w, h):
    """抽出 alpha 通道（第 4 字节），返回二维列表。"""
    return [[rgba[(y * w + x) * 4 + 3] for x in range(w)] for y in range(h)]


def _pixel(rgba, w, x, y):
    i = (y * w + x) * 4
    return tuple(rgba[i:i + 4])


def _png_size(png):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


class NineSliceTest(unittest.TestCase):
    """9-slice 拼装 vs 逐像素距离场：两条路径必须给出同一张图。"""

    CASES = ((240, 120), (300, 80), (80, 60), (52, 52), (400, 60))

    def test_matches_direct_sdf(self):
        m = el.MARGIN
        for w, h in self.CASES:
            for r in (0, RADIUS["sm"], RADIUS["md"], RADIUS["lg"]):
                for dy in (0, ELEV["sm"][1], ELEV["md"][1]):
                    W, H = w + 2 * m, h + 2 * m
                    kw = dict(fill=WHITE, border=HAIRLINE, bw=1, dy=dy)
                    nine = el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", 200, **kw)
                    direct = el._rgba_direct(w, h, r, SHADOW_BLUR, m,
                                             "#000000", 200, **kw)
                    worst = max(abs(nine[i] - direct[i]) for i in range(len(nine)))
                    self.assertLessEqual(
                        worst, 1, "%dx%d r=%d dy=%d: 9-slice 与逐像素差 %d"
                        % (w, h, r, dy, worst))

    def test_center_is_opaque(self):
        """中间必须是实心的：不饱和的话整张阴影会发灰。"""
        m = el.MARGIN
        for w, h in self.CASES:
            W, H = w + 2 * m, h + 2 * m
            a = _alphas(el._rgba(w, h, 0, SHADOW_BLUR, m, "#000000", 56), W, H)
            self.assertEqual(a[m + h // 2][m + w // 2], 56,
                             "%dx%d 中心没有到峰值" % (w, h))

    def test_edges_fade_to_zero(self):
        """四周边界（余量最外圈）必须完全透明，否则会看到一圈方框。"""
        m = el.MARGIN
        w = h = 160
        W, H = w + 2 * m, h + 2 * m
        a = _alphas(el._rgba(w, h, 0, SHADOW_BLUR, m, "#000000", 255), W, H)
        for i in range(W):
            self.assertEqual(a[0][i], 0)
            self.assertEqual(a[H - 1][i], 0)
        for i in range(H):
            self.assertEqual(a[i][0], 0)
            self.assertEqual(a[i][W - 1], 0)

    def test_boundary_is_half(self):
        """矩形边缘应该落在模糊带中间（约 50%），不是硬切。"""
        m = el.MARGIN
        w = h = 160
        W = H = 160 + 2 * m
        a = _alphas(el._rgba(w, h, 0, SHADOW_BLUR, m, "#000000", 255), W, H)
        edge = a[m][W // 2]          # 上边界正中的那一个像素
        self.assertGreater(edge, 100)
        self.assertLess(edge, 175)

    def test_small_surface_falls_back(self):
        """小尺寸放不下两个角块时要走兜底路径，且不能崩。"""
        for w, h in ((1, 1), (3, 40), (40, 3)):
            png = el.shadow_png(w, h, RADIUS["md"], SHADOW_BLUR, "#000000", 56)
            self.assertEqual(_png_size(png), (w + 2 * el.MARGIN, h + 2 * el.MARGIN))


class _Exponent:
    """临时把 squircle 指数换成 p，退出时还原。

    缓存里的角块是按默认指数渲染的，不还原的话后面渲染用例会拿到错的图。
    """

    def __init__(self, p):
        self._p = p

    def __enter__(self):
        self._old = el.SQUIRCLE
        el.SQUIRCLE = self._p
        return self

    def __exit__(self, *exc):
        el.SQUIRCLE = self._old
        return False


def _kappa(r, gy, p, h=None):
    """接缝点 (gx=r, gy) 处的曲率：κ = |fxx fy² - 2fxy fx fy + fyy fx²| / |∇f|³。

    接缝点就是直边（gy<0）与角部（gy>0）的交界。曲率在这里跳变，说明圆角是
    「贴」在方框上的；连续，说明是一条曲线自己拐过去的。
    """
    h = 0.001 * r if h is None else h
    with _Exponent(p):
        f = lambda dx, dy: el._sdf(r + dx, gy + dy, r)
        fx = (f(h, 0) - f(-h, 0)) / (2 * h)
        fy = (f(0, h) - f(0, -h)) / (2 * h)
        fxx = (f(h, 0) - 2 * f(0, 0) + f(-h, 0)) / h ** 2
        fyy = (f(0, h) - 2 * f(0, 0) + f(0, -h)) / h ** 2
        fxy = (f(h, h) - f(h, -h) - f(-h, h) + f(-h, -h)) / (4 * h ** 2)
    num = abs(fxx * fy * fy - 2 * fxy * fx * fy + fyy * fx * fx)
    den = (fx * fx + fy * fy) ** 1.5
    return num / den if den > 1e-12 else 0.0


class SquircleTest(unittest.TestCase):
    """圆角是 squircle（连续曲率超椭圆角），不是正圆弧。"""

    def test_exponent_two_reproduces_round_rect(self):
        """p=2 必须逐位退化成 hypot-r：圆弧是这条曲线的特例，不是另一套代码。"""
        def plain(gx, gy, r):
            return (min(max(gx, gy), 0.0)
                    + math.hypot(max(gx, 0.0), max(gy, 0.0)) - r)

        with _Exponent(2.0):
            for r in (0, RADIUS["sm"], RADIUS["md"], RADIUS["lg"]):
                for i in range(-30, 31):
                    for j in range(-30, 31):
                        gx, gy = i * 0.37, j * 0.37
                        self.assertAlmostEqual(el._sdf(gx, gy, r),
                                               plain(gx, gy, r), places=9,
                                               msg="r=%d (%g,%g)" % (r, gx, gy))

    def test_corner_is_fuller_than_arc(self):
        """45° 上的边界必须比正圆弧更靠外：t = r/2^(1/4)，圆弧是 r/√2。

        正圆弧的 45° 边界点要落在 squircle 的**内部**——那点鼓出来的面积就是
        「连续曲率」看得见的部分。没鼓，说明指数根本没生效。
        """
        for r in (RADIUS["sm"], RADIUS["md"], RADIUS["lg"]):
            arc = r / math.sqrt(2)
            self.assertLess(el._sdf(arc, arc, r), -0.5,
                            "r=%d：45° 边界还压在圆弧上，没鼓出来" % r)
            tip = r / 2 ** 0.25
            self.assertAlmostEqual(el._sdf(tip, tip, r), 0.0, places=9)

    def test_distance_is_normalized(self):
        """直边外 3px 和 45° 边界外 3px，距离场都必须正好是 3。

        p 次范数本身不是欧氏距离（角部 |∇| 只有 0.84），直接拿它当距离，
        模糊带在拐角会比直边窄 16%，看过去像角上被捏了一把。
        """
        for r in (RADIUS["sm"], RADIUS["md"], RADIUS["lg"]):
            tip = r / 2 ** 0.25
            off = 3.0 / math.sqrt(2)          # 沿 45° 外移 3px 的分量
            self.assertAlmostEqual(el._sdf(tip + off, tip + off, r), 3.0,
                                   places=6, msg="r=%d 拐角" % r)
            self.assertAlmostEqual(el._sdf(r + 3.0, 0.0, r), 3.0,
                                   places=9, msg="r=%d 直边" % r)

    def test_curvature_is_continuous_at_the_seam(self):
        """接缝点的曲率必须是 0，不是 1/r。

        正圆弧在接缝处从 0 一步跳到 1/r（中心差分给 0.5/r），屏幕上就是一道
        能看出来的折点；squircle 从 0 起、连续长上去。
        """
        r = RADIUS["md"]
        one = 1.0 / r
        self.assertAlmostEqual(_kappa(r, 0.0, 2.0), 0.5 * one, delta=0.02 * one)
        self.assertLess(_kappa(r, 0.0, 4.0), 0.02 * one,
                        "接缝处还有曲率，圆角是贴上去的")
        # 往角部里挪 0.4% 个半径：圆弧立刻到 1/r，squircle 还几乎为 0
        self.assertAlmostEqual(_kappa(r, 0.004 * r, 2.0), one, delta=0.02 * one)
        self.assertLess(_kappa(r, 0.004 * r, 4.0), 0.02 * one)

    def test_zero_radius_stays_rectangular(self):
        """radius=0 是直角矩形，不能跟着变成超椭圆：欧氏距离原样返回。"""
        self.assertAlmostEqual(el._sdf(5.0, 3.0, 0), math.hypot(5.0, 3.0),
                               places=9)
        self.assertAlmostEqual(el._sdf(-5.0, -3.0, 0), -3.0, places=9)

    def test_corner_is_cut_not_square(self):
        """卡片四角必须被切掉：直角的话像素会一直是实心白。"""
        m = el.MARGIN
        r = RADIUS["md"]
        w = h = 240
        W = H = w + 2 * m
        kw = dict(fill=WHITE, border=HAIRLINE, bw=1, dy=0)
        a = _alphas(el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", 255, **kw), W, H)
        corner = a[m][m]                      # 表面矩形的直角点上
        self.assertLess(corner, 255, "圆角没切进去：包里还是实心")
        # 圆心（往内收 r）必须已经是实心
        self.assertEqual(a[m + r][m + r], 255)



class PlateTest(unittest.TestCase):
    """卡片底板：表面是圆的、描边只有 1px、投影只往下走。"""

    def _plate(self, w=240, h=120, r=RADIUS["md"], dy=0, peak=255):
        m = el.MARGIN
        return el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", peak,
                        fill=WHITE, border=HAIRLINE, bw=1, dy=dy), w + 2 * m

    def test_fill_and_hairline(self):
        rgba, W = self._plate()
        m = el.MARGIN
        self.assertEqual(_pixel(rgba, W, m, 60), HAIRLINE + (255,))     # 边缘是描边
        self.assertEqual(_pixel(rgba, W, m + 3, 60), WHITE + (255,))    # 往里是填色

    def test_shadow_only_below(self):
        """下移量必须只体现在下方：顶边外侧的影要比底边外侧淡。"""
        m = el.MARGIN
        dy = ELEV["md"][1]
        rgba, W = self._plate(dy=dy)
        H = 120 + 2 * m
        above = _pixel(rgba, W, W // 2, m - 2)[3]
        below = _pixel(rgba, W, W // 2, H - m + 2)[3]
        self.assertGreater(below, above,
                           "阴影没往下走：上 %d / 下 %d" % (above, below))

    def test_fill_alpha_is_binary(self):
        """表面必须是不透明的：半透明的白卡会把后面的东西透出来。"""
        rgba, W = self._plate()
        m = el.MARGIN
        for x in range(m + 4, 200, 17):
            for y in range(m + 4, 100, 13):
                self.assertEqual(_pixel(rgba, W, x, y)[3], 255)


class CacheTest(unittest.TestCase):
    def setUp(self):
        el._pngs.clear()

    def test_reuses_render(self):
        a = el.shadow_png(120, 80, 0, SHADOW_BLUR, "#4a5670", 56)
        b = el.shadow_png(120, 80, 0, SHADOW_BLUR, "#4a5670", 56)
        self.assertIs(a, b)          # 同一对象：30 个磁贴只渲染一次

    def test_key_covers_color_and_size(self):
        base = el.shadow_png(120, 80, 0, SHADOW_BLUR, "#4a5670", 56)
        self.assertIsNot(base, el.shadow_png(120, 81, 0, SHADOW_BLUR, "#4a5670", 56))
        self.assertIsNot(base, el.shadow_png(120, 80, 0, SHADOW_BLUR, "#05070b", 56))
        self.assertIsNot(base, el.shadow_png(120, 80, 0, SHADOW_BLUR, "#4a5670", 20))

    def test_plate_key_covers_surface(self):
        """换填色 / 描边 / 圆角必须是不同的图，否则主题一换卡片颜色对不上。"""
        rgba = el._rgba(120, 80, RADIUS["md"], SHADOW_BLUR, el.MARGIN, "#000000",
                        56, fill=WHITE, border=HAIRLINE, bw=1, dy=3)
        other = el._rgba(120, 80, RADIUS["md"], SHADOW_BLUR, el.MARGIN, "#000000",
                         56, fill=(20, 20, 20), border=HAIRLINE, bw=1, dy=3)
        self.assertNotEqual(rgba, other)


class TokenTest(unittest.TestCase):
    def test_levels_are_three(self):
        """抬升只留三档：多一档就没人记得住该用哪个。"""
        self.assertEqual(sorted(ELEV), ["md", "none", "sm"])
        self.assertEqual(ELEV["none"][2], 0.0)     # 静止态不画阴影
        self.assertGreater(ELEV["md"][1], ELEV["sm"][1])   # hover 抬得更高

    def test_no_negative_geometry(self):
        for name, (blur, dy, strength) in ELEV.items():
            self.assertGreaterEqual(blur, 0, name)
            self.assertGreaterEqual(dy, 0, name)
            self.assertLessEqual(strength, 1.0, name)

    def test_margin_covers_blur_and_drop(self):
        """余量盖不住「扩散半径 + 下移量」的话，最外面那截阴影会被切掉。"""
        widest = max(blur for blur, _, _ in ELEV.values())
        drop = max(dy for _, dy, _ in ELEV.values())
        self.assertGreaterEqual(SHADOW_MARGIN, widest // 2 + drop,
                                "SHADOW_MARGIN=%d 不够：需要 ≥ %d"
                                % (SHADOW_MARGIN, widest // 2 + drop))

    def test_peak_follows_theme_lightness(self):
        from gui.theme import THEMES
        light = el.peak_alpha(THEMES["light"])
        dark = el.peak_alpha(THEMES["dark"])
        self.assertLess(light, dark, "深色底上的阴影必须更重，否则看不见")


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


require_tk = unittest.skipIf(tk is None or not _probe_display(),
                             "当前环境无可用显示，跳过 GUI 用例")


@require_tk
class SurfaceTest(unittest.TestCase):
    """磁贴底座：固定尺寸的圆角表面，换色只换图、选中只换描边。

    Surface 之所以不是 Plate：Plate 的内容装在内嵌 Frame 里、要内缩一个
    圆角半径，磁贴只有 96×108，内缩完就没地方放图标了。所以磁贴的内容
    直接画在 Canvas 上，这里守住「底座本身」的几何和状态切换。
    """

    def setUp(self):
        from gui.theme import get_theme
        self.root = tk.Tk()
        self.root.withdraw()
        self.c = get_theme("light")

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _surface(self, pad=8, **kw):
        return el.Surface(self.root, self.c, 96, 108, pad=pad, **kw)

    def test_defaults_to_the_same_radius_as_card(self):
        """不传 radius 时跟卡片一个值：同一屏不允许两种曲率。"""
        self.assertEqual(self._surface()._radius, RADIUS["md"])

    def test_size_includes_pad(self):
        """画布要比磁贴大一圈 pad，圆角外的透明区才有地方放。"""
        s = self._surface(pad=8)
        self.assertEqual(int(s.cget("width")), 96 + 16)
        self.assertEqual(int(s.cget("height")), 108 + 16)

    def test_corners_are_cut_away(self):
        """磁贴的四个角必须真的被切掉——直角底座会把白方块压在圆角阴影上。"""
        m = 8
        W, H = 96 + 2 * m, 108 + 2 * m
        rgba = el._rgba(96, 108, RADIUS["md"], 1, m, "#000000", 0,
                        fill=self.c["card"], border=self.c["border"], bw=1,
                        dy=0)
        self.assertEqual(_pixel(rgba, W, 0, 0)[3], 0)          # 图角透明
        self.assertEqual(_pixel(rgba, W, m, m)[3], 0)          # 表面直角点被切掉
        self.assertEqual(_pixel(rgba, W, W // 2, m)[3], 255)   # 顶边中点是实心

    def test_fill_switch_keeps_geometry(self):
        """hover 只换一张缓存图：不重排内容，磁贴不会闪。"""
        s = self._surface()
        before = s._photo
        s.set_fill(self.c["panel_active"])
        self.assertIsNot(s._photo, before)
        self.assertEqual(int(s.cget("width")), 96 + 16)
        self.assertEqual(int(s.cget("height")), 108 + 16)

    def test_selected_swaps_border_only(self):
        """选中态换的是描边那张图，不是 tk 的 highlightthickness（那是方的）。"""
        s = self._surface()
        plain = s._photo
        s.set_selected(True)
        self.assertIsNot(s._photo, plain)
        s.set_selected(True)               # 幂等：同值不重画
        self.assertIsNotNone(s._photo)
        s.set_selected(False)
        self.assertIsNotNone(s._photo)


@require_tk
class ShadowWidgetTest(unittest.TestCase):
    """Shadow 是个 Label，换档只换图、fit 只换尺寸，都不能改变自己的几何。"""

    def setUp(self):
        from gui.theme import get_theme
        self.root = tk.Tk()
        self.root.withdraw()
        self.c = get_theme("light")

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_level_switches_image(self):
        sh = el.Shadow(self.root, self.c, 100, 60, level="none", radius=0)
        self.assertEqual(sh.cget("image"), "")        # 静止态不占位
        sh.set("md")
        self.assertNotEqual(sh.cget("image"), "")
        sh.set("none")
        self.assertEqual(sh.cget("image"), "")

    def test_fit_rerenders(self):
        sh = el.Shadow(self.root, self.c, 100, 60, level="sm", radius=0)
        first = sh.cget("image")
        sh.fit(100, 60)                                # 尺寸没变：不重渲染
        self.assertEqual(sh.cget("image"), first)
        sh.fit(140, 60)                                # 变了：换一张
        self.assertNotEqual(sh.cget("image"), first)

    def test_card_returns_holder_and_content(self):
        holder, content = el.card(self.root, self.c, level="sm",
                                  fill=self.c["card"], padx=8, pady=8)
        self.assertIsInstance(holder, tk.Frame)
        self.assertIsInstance(content, tk.Frame)
        self.assertIsInstance(content.master, el.Plate)
        self.assertIs(content.master.master, holder)
        self.assertTrue(hasattr(holder, "plate"))

    def test_plate_matches_content_height(self):
        """卡片高度必须跟着内容长：Canvas 不像 Frame 会自动撑开。

        必须用**已映射**的窗口：Canvas 只有 1px 高时内嵌窗口落在可视区外，
        根本没被映射，量不到真实高度——那正是这条用例要防的坑。
        """
        self.root.deiconify()
        self.root.geometry("360x240+40+40")
        self.root.update()
        holder, content = el.card(self.root, self.c, level="sm",
                                  fill=self.c["card"], padx=8, pady=6)
        holder.pack(fill="x")
        tk.Label(content, text="一行", bg=self.c["card"]).pack()
        for _ in range(4):                 # 布局要收敛几轮
            self.root.update()
        # 重绘是防抖后的定时任务，update() 不会把还没到点的定时器跑掉
        self.root.after(40)
        time.sleep(0.05)
        self.root.update()
        plate = holder.plate
        want = content.winfo_reqheight() + 2 * (el.MARGIN + 6)
        self.assertEqual(int(plate.cget("height")), want)
        self.assertGreaterEqual(content.winfo_width(), 1)
        self.assertIsNotNone(plate._photo, "底板图没画出来")


if __name__ == "__main__":
    unittest.main()
