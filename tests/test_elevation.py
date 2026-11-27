# -*- coding: utf-8 -*-
"""阴影渲染的守护测试。

gui/elevation 是纯计算（距离场 → alpha → PNG），不需要 Tk 就能验：
9-slice 拼出来的图必须和逐像素算出来的**完全一致**，否则圆角或边缘会出
断层；alpha 必须在边界上取半、在内部饱和、在余量边缘归零。
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui import elevation as el                       # noqa: E402
from gui.tokens import ELEV, RADIUS, SHADOW_BLUR      # noqa: E402


def _alphas(rgba, w, h):
    """抽出 alpha 通道（第 4 字节），返回二维列表。"""
    return [[rgba[(y * w + x) * 4 + 3] for x in range(w)] for y in range(h)]


def _png_size(png):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


class NineSliceTest(unittest.TestCase):
    """9-slice 拼装 vs 逐像素距离场：两条路径必须给出同一张图。"""

    CASES = ((200, 120, 0), (120, 90, RADIUS["md"]), (300, 80, RADIUS["sm"]),
             (90, 220, RADIUS["lg"]), (60, 40, RADIUS["md"]))

    def test_matches_direct_sdf(self):
        m = el.MARGIN
        for w, h, r in self.CASES:
            W, H = w + 2 * m, h + 2 * m
            nine = _alphas(el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", 56), W, H)
            direct = _alphas(el._rgba_direct(w, h, r, SHADOW_BLUR, m, "#000000", 56), W, H)
            worst = max(abs(nine[y][x] - direct[y][x])
                        for y in range(H) for x in range(W))
            self.assertLessEqual(worst, 1,
                                 "%dx%d r=%d: 9-slice 与逐像素最多差 %d"
                                 % (w, h, r, worst))

    def test_center_is_opaque(self):
        """中间必须是实心的：不饱和的话整张阴影会发灰。"""
        m = el.MARGIN
        for w, h, r in self.CASES:
            W, H = w + 2 * m, h + 2 * m
            a = _alphas(el._rgba(w, h, r, SHADOW_BLUR, m, "#000000", 56), W, H)
            self.assertEqual(a[m + h // 2][m + w // 2], 56,
                             "%dx%d r=%d 中心没有到峰值" % (w, h, r))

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

    def test_card_returns_holder_and_card(self):
        holder, card = el.card(self.root, self.c, level="sm", radius=0,
                               bg=self.c["card"], padx=8, pady=8)
        self.assertIsInstance(holder, tk.Frame)
        self.assertIsInstance(card, tk.Frame)
        self.assertIs(card.master, holder)
        self.assertTrue(hasattr(holder, "shadow"))


if __name__ == "__main__":
    unittest.main()
