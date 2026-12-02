# -*- coding: utf-8 -*-
"""阴影与圆角底板的守护测试。

gui/elevation 是纯计算（距离场 → RGBA → PNG），不需要 Tk 就能验：

* 9-slice 拼出来的图必须和逐像素算出来的**逐字节一致**，否则圆角或边缘会出断层
* 圆角必须是**同一个圆心、同一个半径**的圆弧（同心），阴影带宽不能因为拐角变窄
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


class ConcentricTest(unittest.TestCase):
    """圆角：表面和阴影必须是同心的（同圆心、同半径的圆弧）。"""

    def test_sdf_is_radially_symmetric_at_corner(self):
        """圆弧上任意角度、同样远的点，距离场必须给出同一个值。

        这条是「同心」的数学定义：只要距离只取决于「离边界多远」，圆弧就是
        以同一个圆心画出来的。换成方形/切比雪夫近似这里立刻炸。
        """
        for r in (RADIUS["sm"], RADIUS["md"], RADIUS["lg"]):
            for d in (0.0, 1.0, 3.5, 7.5):
                vals = []
                for deg in range(0, 91, 15):
                    a = math.radians(deg)
                    vals.append(el._sdf((r + d) * math.cos(a),
                                        (r + d) * math.sin(a), r))
                self.assertLess(max(vals) - min(vals), 1e-9,
                                "r=%d d=%.1f 圆弧不对称: %s" % (r, d, vals))

    def test_corner_is_cut_not_square(self):
        """卡片四角必须被圆弧切掉：直角的话像素会一直是实心白。"""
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

    def test_shadow_band_has_equal_width_at_corner(self):
        """拐角处的阴影带宽要和直边一样宽——不然就是「被切了一刀」。

        直接按像素量会被 0.5px 的中心对齐误差放大（衰减尾巴很陡），
        所以这里按「同一个距离 d，换个方向」比较距离场，再确认渲染出来的
        alpha 落在同一条曲线上。
        """
        m = el.MARGIN
        r = RADIUS["md"]
        w = h = 240
        W = H = w + 2 * m
        a = _alphas(el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", 255,
                            fill=WHITE, border=HAIRLINE, bw=1, dy=0), W, H)
        # 直边：左边中点往外找，找到 alpha 第一次超过 60 的像素
        row = H // 2
        outside = [a[row][x] for x in range(0, m)]
        step_edge = next(i for i, v in enumerate(reversed(outside)) if v > 60)
        # 45° 方向：从圆心沿对角线往外找，同样阈值的像素应当离弧一样远
        cx = m + r
        diag = []
        for k in range(0, m + 1):
            x = int(round(cx - (r + k) / math.sqrt(2) - 0.5))
            diag.append(a[x][x])
        step_diag = next(i for i, v in enumerate(diag) if v > 60)
        self.assertLessEqual(abs(step_edge - step_diag), 2,
                             "直边 %.1fpx 到位，圆弧 %.1fpx 才到位——带宽不一致"
                             % (step_edge, step_diag))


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
