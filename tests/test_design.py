# -*- coding: utf-8 -*-
"""设计令牌守护测试：防止间距 / 字号 / 圆角 / 配色又散落成孤值。

v1.7 之前间距 177 处用了 18 个值、字号 93 处用了 13 个值，统一到
gui/tokens.py 之后，用文件扫描锁住「页面代码里不许再写裸数字」。

v2 把守护范围扩到配色：所有文字色在所有表面上都必须过 WCAG AA（4.5:1），
表面之间必须有可辨的明度差。这条一旦进 CI，「配色是否合格」就不再依赖
人肉评审，换主题、加配色项都不会悄悄掉出标准。
"""
import io
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui.tokens import BAR_H, FS, R, SP, UI_SCALE, px   # noqa: E402
from gui.theme import (ALIASES, SURFACE_KEYS, TEXT_KEYS,  # noqa: E402
                       THEMES)

try:
    # gui.pages 顶层 import tkinter：无 tk 的环境（CI Linux / 精简 Python）
    # 导入即崩，连不依赖 GUI 的文本扫描用例也一起被拖下水，所以包一层
    from gui.pages import (TILE_SIZE, TILE_PRESETS, plan_button_rows,  # noqa: E402
                           tile_scale)
    _HAS_PAGES = True
except ImportError:
    _HAS_PAGES = False
    TILE_SIZE = TILE_PRESETS = tile_scale = plan_button_rows = None

require_pages = unittest.skipUnless(
    _HAS_PAGES, "当前 Python 没有 tkinter，跳过 gui.pages 相关用例")

GUI_FILES = ["gui/pages.py", "gui/app.py", "gui/widgets.py", "gui/pet.py"]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(p):
    return io.open(os.path.join(ROOT, p), encoding="utf-8").read()


class TokenTest(unittest.TestCase):
    def test_spacing_only_via_tokens(self):
        """padx/pady 不许再写裸数字（SP 字典本身除外）。"""
        pat = re.compile(r"\b(?:ipad[xy]|pad[xy])=(-?\d+)\b")
        bad = []
        for p in GUI_FILES:
            for m in pat.finditer(read(p)):
                # tokens.py 的定义文件不在扫描范围，命中即违规
                bad.append((p, m.group(0)))
        self.assertEqual(bad, [])

    def test_font_sizes_only_via_tokens(self):
        """font() / fonts.font() 的第一个参数不许是裸数字。"""
        pat = re.compile(r"(?<![\w.])\bfonts?\.font\((\d+)")
        bad = [(p, m.group(0)) for p in GUI_FILES
               for m in pat.finditer(read(p))]
        self.assertEqual(bad, [])

    def test_scales_are_finite(self):
        self.assertLessEqual(len(SP), 8)
        self.assertLessEqual(len(FS), 8)
        self.assertEqual(BAR_H, px(10))
        self.assertGreaterEqual(min(FS.values()), 10)   # 可读下限

    def test_radius_is_one_scale(self):
        """圆角四档必须严格递增，且 pill 只作为「按高度一半」的语义存在。"""
        self.assertEqual(sorted(R), ["lg", "md", "none", "pill", "sm"])
        self.assertEqual(R["none"], 0)
        self.assertLess(R["sm"], R["md"])
        self.assertLess(R["md"], R["lg"])
        self.assertGreater(R["pill"], R["lg"] * 10)


# ---------------------------------------------------------------- 配色契约
def _srgb(u: float) -> float:
    return u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    h = color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return 0.2126 * _srgb(r) + 0.7152 * _srgb(g) + 0.0722 * _srgb(b)


def contrast(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


class ContrastTest(unittest.TestCase):
    """WCAG 2.1 AA：正文 4.5:1，非文本边界 / 大字 3:1。"""

    def test_text_on_every_surface_is_aa(self):
        for name, c in THEMES.items():
            for t in TEXT_KEYS:
                for s in SURFACE_KEYS:
                    r = contrast(c[t], c[s])
                    self.assertGreaterEqual(
                        round(r, 2), 4.5, "%s: %s on %s = %.2f" % (name, t, s, r))

    def test_legacy_muted_keys_are_fixed(self):
        """旧的次要文字键不能再是 2.52:1 那种灰。"""
        for name, c in THEMES.items():
            for key in ("text_muted", "sidebar_muted", "nav_icon"):
                for s in SURFACE_KEYS:
                    r = contrast(c[key], c[s])
                    self.assertGreaterEqual(
                        round(r, 2), 4.5, "%s: %s on %s = %.2f" % (name, key, s, r))

    def test_text4_is_decorative_only(self):
        """第四档只允许大字/装饰：能看见（≥3:1），但不许拿来当正文。"""
        for name, c in THEMES.items():
            r = contrast(c["text_4"], c["card"])
            self.assertGreaterEqual(round(r, 2), 3.0, name)
            self.assertLess(r, 4.5, name)

    def test_accent_on_accent_soft(self):
        """选中态是「强调色文字 + 浅强调底」，这一对最容易漏，之前是 3.77:1。"""
        for name, c in THEMES.items():
            r = contrast(c["accent"], c["accent_soft"])
            self.assertGreaterEqual(round(r, 2), 4.5,
                                    "%s: accent on accent_soft = %.2f" % (name, r))
            r2 = contrast(c["accent_fg"], c["accent"])
            self.assertGreaterEqual(round(r2, 2), 4.5, name)

    def test_surfaces_are_perceivably_different(self):
        """卡片和画布必须能被眼睛分开：之前只有 1.13:1，且靠 1.07:1 的发丝线撑。"""
        for name, c in THEMES.items():
            r = contrast(c["card"], c["canvas"])
            self.assertGreaterEqual(round(r, 2), 1.15,
                                    "%s: card/canvas = %.2f" % (name, r))

    def test_control_border_is_visible(self):
        """勾选框 / 单选圈的描边必须能从画布上认出来（≥3:1）。

        border 那一档（浅 1.32 / 深 1.65:1）是给卡片用的发丝线，拿去画
        20pt 的小图形等于没画——屏幕上只剩一团糊影，这就是 v1.18.10 之前
        「勾选框很糊」的根因之一。
        """
        for name, c in THEMES.items():
            r = contrast(c["control_border"], c["canvas"])
            self.assertGreaterEqual(round(r, 2), 3.0,
                                    "%s: control_border/canvas = %.2f" % (name, r))

    def test_progress_bar_track_is_visible(self):
        """进度条直接画在画布上：底槽必须能从画布上认出来，填充与底槽要分得开。"""
        for name, c in THEMES.items():
            track_on_canvas = contrast(c["stat_bar_bg"], c["canvas"])
            self.assertGreaterEqual(round(track_on_canvas, 2), 1.10,
                                    "%s: track/canvas = %.2f" % (name, track_on_canvas))
            fill_on_track = contrast(c["stat_bar"], c["stat_bar_bg"])
            self.assertGreaterEqual(round(fill_on_track, 2), 3.0,
                                    "%s: fill/track = %.2f" % (name, fill_on_track))

    def test_danger_text_is_aa(self):
        """删除按钮的红色文字是靠色相表态的，明度必须先过 AA 才算合格。

        浅色 danger 8.08:1 / 深色 7.44:1（卡片上）——换主题、调色板时这条
        不达标，就说明红色被调得太亮或太淡，字会糊在底色里。
        """
        for name, c in THEMES.items():
            for s in SURFACE_KEYS:
                r = contrast(c["danger"], c[s])
                self.assertGreaterEqual(
                    round(r, 2), 4.5, "%s: danger on %s = %.2f" % (name, s, r))

    def test_danger_outranks_ok_and_warn(self):
        """语义优先级不能被主题翻转掉：danger 永远是最醒目的一档。"""
        for name, c in THEMES.items():
            d = contrast(c["danger"], c["card"])
            self.assertGreater(d, contrast(c["ok"], c["card"]), name)
            self.assertGreater(d, contrast(c["warn"], c["card"]), name)

    def test_aliases_point_at_same_value(self):
        for name, c in THEMES.items():
            for old, new in ALIASES.items():
                self.assertIn(old, c, "%s 缺少兼容键 %s" % (name, old))
                self.assertEqual(c[old], c[new], "%s: %s≠%s" % (name, old, new))


@require_pages
class TileScaleTest(unittest.TestCase):
    def test_monotonic_and_bounded(self):
        prev = 0.0
        for w in range(300, 3400, 25):
            s = tile_scale(w)
            self.assertGreaterEqual(s, prev, w)
            self.assertGreaterEqual(s, 0.72)
            self.assertLessEqual(s, 1.75)
            prev = s

    def test_presets_are_multiples(self):
        """手动档位应是基准的倍数，不再是孤值。"""
        for name, v in TILE_PRESETS.items():
            ratio = v / float(TILE_SIZE)
            # 允许 1/8 步进的倍数（0.875 = 7/8 也算「基准的倍数」）
            self.assertAlmostEqual(ratio * 8, round(ratio * 8),
                                   places=2, msg=name)
            self.assertTrue(0.7 <= ratio <= 1.5, name)

    def test_category_card_follows_same_curve(self):
        """分类卡片和首页磁贴共用 tile_scale：卡片不该比磁贴还大。"""
        from gui.pages import CAT_TILE_W, CategoryWindow
        for w in (400, 560, 800, 1100, 1600, 2400):
            _, card = CategoryWindow._plan(w - 300)      # 分类窗口通常比主窗口小
            tile = int(round(TILE_SIZE * tile_scale(w)))
            self.assertLessEqual(card, tile, w)


@require_pages
class ThumbCandidateTest(unittest.TestCase):
    """分类卡缩略图选图：只挑在槽底色上看得见的那个代表图标。

    纯白线稿图标（ChatGPT）放进浅色卡片，位置尺寸都对但整块看不见。
    以前四个图标挤在一起只是糊在色斑里；现在槽里只有一个，选中谁就得
    保证谁看得见，所以按对比度筛。
    """

    PLATE_LIGHT = "#e8ecf4"     # theme.light["subtle"]：缩略图底板
    PLATE_DARK = "#141822"      # theme.dark["subtle"]

    def _pick(self, lums, plate):
        from types import SimpleNamespace
        import gui.pages as pages_mod
        items = [SimpleNamespace(path="p%d" % i) for i in range(len(lums))]
        table = {"p%d" % i: v for i, v in enumerate(lums)}
        orig = pages_mod.icon_luminance
        pages_mod.icon_luminance = lambda path, size=56: table[path]
        try:
            got = pages_mod.thumb_candidate(items, plate, 56)
        finally:
            pages_mod.icon_luminance = orig
        return None if got is None else got.path

    def test_skips_white_icon_on_light_plate(self):
        """白图标跳过，换成后面看得清的那个（不是整槽空着）。"""
        self.assertEqual(self._pick([1.0, 0.05], self.PLATE_LIGHT), "p1")

    def test_all_white_falls_back(self):
        self.assertIsNone(self._pick([0.98, 0.95, 1.0], self.PLATE_LIGHT))

    def test_same_white_icon_ok_on_dark_plate(self):
        """深色槽上白图标是清楚的，同一个图标不该被一刀切掉。"""
        self.assertEqual(self._pick([1.0], self.PLATE_DARK), "p0")

    def test_dark_icon_skipped_on_dark_plate(self):
        self.assertIsNone(self._pick([0.02], self.PLATE_DARK))

    def test_missing_icon_is_skipped(self):
        self.assertEqual(self._pick([None, 0.05], self.PLATE_LIGHT), "p1")

    def test_mid_tone_icon_is_kept(self):
        """哨兵：阈值别定太狠。中等亮度、但确实分得开的图标要能选上。

        阈值 1.35 落在「白图标 ≈1.15」和「真正的低对比（柠檬黄 ≈1.31）」之间：
        前者是看不见，后者本来就该让位给下一个候选。
        """
        self.assertEqual(self._pick([0.45], self.PLATE_LIGHT), "p0")

    def test_attempts_are_capped(self):
        """全是白图标时不能一路扫完整个分类（9 个图标 = 9 次提取）。"""
        self.assertIsNone(self._pick([1.0] * 6 + [0.05], self.PLATE_LIGHT))

    def test_empty_category(self):
        self.assertIsNone(self._pick([], self.PLATE_LIGHT))


@require_pages
class ButtonRowPlanTest(unittest.TestCase):
    """工具栏分行：核心约束是「每行总宽不超过容器」。

    溢出的按钮不是报错而是静默消失——它仍存在于控件树里，只是画在容器
    外面，用户看不见也点不到。这个位置连着出过两次问题（固定 pack、
    固定估宽），所以锁住这条。
    """

    def _check(self, widths, gap, avail):
        rows = plan_button_rows(widths, gap, avail)
        flat = sorted(i for r in rows for i in r)
        self.assertEqual(flat, list(range(len(widths))), "每个按钮必须恰好出现一次")
        for r in rows:
            self.assertTrue(r, "不允许空行")
            total = sum(widths[i] for i in r) + gap * (len(r) - 1)
            self.assertLessEqual(total, avail,
                                 "行宽 %d 超出容器 %d，按钮会被裁掉" % (total, avail))
        return rows

    def test_fits_in_one_row(self):
        rows = self._check([125] * 5, 16, 1008)
        self.assertEqual(len(rows), 1)

    def test_wide_buttons_wrap_without_overflow(self):
        """1280 宽窗口 + 折叠侧栏的真实尺寸：主按钮 240+，5 个放不下。"""
        rows = self._check([246, 246, 235, 249, 110], 16, 1087)
        self.assertEqual(len(rows), 2)

    def test_balanced_not_orphan(self):
        """折成两行时应该是 3+2，不该让第二行只剩一个按钮。"""
        rows = self._check([246] * 5, 16, 1087)
        self.assertEqual([len(r) for r in rows], [3, 2])

    def test_narrow_container_one_per_row(self):
        rows = self._check([200, 200, 200], 16, 250)
        self.assertEqual([len(r) for r in rows], [1, 1, 1])

    def test_single_button_wider_than_container(self):
        """单个按钮比容器还宽也要返回它，不能丢（宁可裁一点，不能不显示）。"""
        rows = plan_button_rows([900], 16, 400)
        self.assertEqual(rows, [[0]])

    def test_empty(self):
        self.assertEqual(plan_button_rows([], 16, 800), [])


class ScrollOwnershipTest(unittest.TestCase):
    """首页与滚动容器共用同一个 <Configure> 事件。

    Tk 的 widget.bind(seq, func) 不带 add 时会顶掉同一控件上的既有绑定：
    首页一旦覆盖 <Configure>，ScrolledFrame 的布局同步（窗口项宽度、位置、
    滚动区）就再也不会跑——页面位置从此由首页自己算，换个容器实现立刻失效。
    """

    def test_home_binds_additively(self):
        src = read("gui/pages.py")
        for handler in ("_on_grid_configure", "_on_canvas_resize"):
            self.assertIn('bind("<Configure>", self.%s, add="+")' % handler, src,
                          "%s 必须用 add=\"+\" 附加绑定" % handler)


class AiEntryTest(unittest.TestCase):
    """AI 入口只放一处：顶栏常驻按钮。设置页只交代模型与可用状态。

    上一版入口埋在「设置 → AI 助手」，要滚一屏多才找得到；如果现在只在
    顶栏加一颗按钮、把设置页那颗留着，同一件事就有了两个入口，用户会
    以为是两个功能。用源码扫描锁住「只有一处」。
    """

    def test_spark_icon_registered(self):
        from gui.navicons import ICONS
        self.assertIn("spark", ICONS, "顶栏 AI 按钮的图标必须已注册")

    def test_topbar_has_ai_button(self):
        src = read("gui/app.py")
        self.assertIn('name="spark"', src)
        self.assertIn("command=self.open_ai_chat", src)

    def test_settings_no_second_entry(self):
        src = read("gui/pages.py")
        self.assertNotIn('text="打开对话"', src,
                         "设置页不该再有第二个「打开对话」按钮")
        self.assertNotIn("_open_ai_chat", src)

    def test_chat_window_is_singleton(self):
        """连点顶栏按钮不能开出一叠窗口：靠 winfo_exists() 判，而不是标记位。"""
        src = read("gui/app.py")
        body = src.split("def open_ai_chat", 1)[1].split("def ask_momo", 1)[0]
        self.assertIn("winfo_exists()", body)
        self.assertIn("AIChatDialog(self, self)", body)


if __name__ == "__main__":
    unittest.main()
