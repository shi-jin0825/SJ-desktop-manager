# -*- coding: utf-8 -*-
"""页面实例化冒烟：把每个页面真建出来一遍，带数据跑 refresh()。

test_core / test_design 全是纯逻辑和文本扫描，页面构造期崩溃（比如
v1.12 倒数日 _actions 三元素解包、refresh 在 __init__ 里被调用）完全
测不到 —— 用户点导航时异常被 Tk 回调吞掉，页面永远打不开。这个文件
就是补这个洞：每页实例化 + 造一条真实数据 + 强制重建，任何回归都会
在 CI 直接红。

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


require_tk = unittest.skipIf(
    tk is None or not _probe_display(),
    "当前环境无可用显示（缺 tkinter 或 headless CI），跳过 GUI 用例")


@require_tk
class PageSmokeTest(unittest.TestCase):
    """逐页实例化。数据用独立临时配置，不碰用户的 config.json。"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        from core.config import ConfigManager
        cls._tmp = tempfile.mkdtemp()
        cls.cfg = ConfigManager(os.path.join(cls._tmp, "config.json"))
        # 造数据：没有数据的 refresh 分支（空态）测不出 _card/_focus_card
        cls._cid = cls.cfg.add_countdown("冒烟倒计时", "2099-01-01", note="x")
        cls._pid = cls.cfg.add_plan("冒烟计划", "2099-01-01", note="y")
        # 分类磁贴在首页是「无论有没有桌面项都先画」的，有分类才有磁贴可测
        cls.cfg.add_category("冒烟分类")
        cls.app = None

    @classmethod
    def tearDownClass(cls):
        if cls.app is not None:
            try:
                cls.app.destroy()
            except Exception:
                pass

    def _app(self):
        """延迟建 App（每个用例独立，避免页面缓存互相污染）。"""
        from gui.app import App
        app = App.__new__(App)      # 不走 __init__ 的热键 / 托盘副作用
        tk.Tk.__init__(app)
        app.withdraw()
        app.config_mgr = self.cfg
        app.cfg = self.cfg      # property（pomo_minutes 等）读的是 self.cfg
        app.query = ""
        app._pages = {}
        app.current_page = None
        app.current_key = "home"
        from gui.theme import get_theme
        app.theme_name = self.cfg.get_setting("theme", "light")
        app.pomodoro = None     # SettingsPage / CountdownPage 直接读这个属性
        # SettingsPage 读热键对象的状态字段，给只读桩（不真注册热键）
        stub = type("HkStub", (), {})()
        stub.error = None
        app.hk = stub
        app.hk_auto = ""
        app.C = get_theme(app.theme_name)
        content = tk.Frame(app)
        content.pack(fill="both", expand=True)
        app.content = content
        # update_topbar 在无完整主窗口时会被调用，给个安全桩
        app.update_topbar = lambda *a, **k: None
        return app

    def test_every_page_builds(self):
        from gui.pages import PAGE_BY_KEY
        for key, page_cls in PAGE_BY_KEY.items():
            app = self._app()
            try:
                page = page_cls(app.content, app)     # 构造期就会 refresh
                app.update_idletasks()
                app.update()
                # 再调一次 refresh：构造路径之外的分支也跑到
                refresh = getattr(page, "refresh", None)
                if refresh is not None:
                    try:
                        refresh()
                    except TypeError:
                        refresh(rescan=False)         # DesktopPage.refresh 带参
                app.update_idletasks()
                app.update()
            except Exception as exc:
                self.fail("页面 %s(%s) 实例化/刷新崩溃: %r" % (key, page_cls.__name__, exc))
            finally:
                try:
                    page.destroy()
                except Exception:
                    pass
                app.destroy()


    def test_home_tiles_are_rounded_surfaces(self):
        """首页磁贴必须是圆角底座，不能再退回 tk.Button / tk.Frame。

        那两个只能画直角：阴影按圆角算、本体是方的，四个角就会露出一圈
        半透明的弧。这条同时守住「磁贴和卡片共用同一个圆角令牌」。
        """
        from gui import elevation
        from gui.pages import DesktopPage
        app = self._app()
        page = None
        try:
            page = DesktopPage(app.content, app)
            app.update_idletasks()
            app.update()
            tiles = []
            for slot in page.grid_frame.winfo_children():
                for w in slot.winfo_children():
                    if isinstance(w, elevation.Surface):
                        tiles.append(w)
                    else:
                        self.assertNotIsInstance(
                            w, tk.Button, "磁贴还在用 tk.Button：它画不了圆角")
            self.assertTrue(tiles, "首页一个磁贴都没画出来")
            for t in tiles:
                self.assertEqual(t._radius, elevation.RADIUS["md"],
                                 "磁贴圆角和卡片不一致就是两种曲率")
        finally:
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    @staticmethod
    def _walk(widget):
        out, stack = [], [widget]
        while stack:
            w = stack.pop()
            out.append(w)
            stack.extend(w.winfo_children())
        return out

    def test_category_card_thumb_is_single_icon(self):
        """分类卡缩略图只放一个图标，项目数交给标题旁的文字。

        原来是 2×2 塞四个 20px 图标（间距 2px）：四张彩色图标在 48px 的槽
        里连成一整块色斑，正常距离下既认不出是哪几个应用，也没有留白。
        """
        import sys as _sys
        import gui.pages as pages_mod
        from gui.pages import CategoriesPage
        cat = "冒烟分类"
        Item = type("Item", (), {})
        fakes = []
        for i in range(3):
            it = Item()
            # 用真实可执行文件当路径：图标取得出来才测得到「只放一个」
            it.path = _sys.executable if i == 0 else os.path.join(
                self._tmp, "fake%d.exe" % i)
            it.name = os.path.basename(it.path)
            it.display_name = "假项目 %d" % i
            it.kind = "shortcut"
            fakes.append(it)
            self.cfg.assign(it.path, cat)
        original = pages_mod.scan_desktop
        pages_mod.scan_desktop = lambda *a, **k: fakes
        app = self._app()
        page = None
        try:
            page = CategoriesPage(app.content, app)
            app.update_idletasks()
            app.update()
            holders = page.body.winfo_children()
            self.assertTrue(holders, "分类卡一张都没画出来")
            counts = []
            for holder in holders:
                side = pages_mod.THUMB
                # 窗口是 withdraw 状态，winfo_width 拿不到真实值，用请求尺寸判断
                thumbs = [w for w in self._walk(holder)
                          if isinstance(w, tk.Canvas)
                          and w.winfo_reqwidth() == side
                          and w.winfo_reqheight() == side]
                self.assertEqual(len(thumbs), 1,
                                 "分类卡左侧缩略图不是恰好一块画布")
                pv = thumbs[0]
                icons = []
                for it in pv.find_all():
                    if pv.type(it) != "image":
                        continue
                    bbox = pv.bbox(it)
                    if bbox != (0, 0, side, side):      # 铺满槽的是底板
                        icons.append(bbox)
                self.assertLessEqual(len(icons), 1,
                                     "一个槽里塞了 %d 个图标" % len(icons))
                counts.append([l.cget("text") for l in self._labels(holder)])
            self.assertTrue(any("3 项" in texts for texts in counts),
                            "目标分类卡没有项目数：%r" % (counts,))
        finally:
            pages_mod.scan_desktop = original
            for it in fakes:
                self.cfg.unassign(it.path)
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    @staticmethod
    def _labels(widget):
        out = []
        stack = [widget]
        while stack:
            w = stack.pop()
            if isinstance(w, tk.Label):
                out.append(w)
            stack.extend(w.winfo_children())
        return out

    @staticmethod
    def _plates(widget):
        from gui import elevation
        out = []
        stack = [widget]
        while stack:
            w = stack.pop()
            if isinstance(w, elevation.Plate):
                out.append(w)
            stack.extend(w.winfo_children())
        return out

    def test_stats_overview_is_one_card(self):
        """统计页顶部只能有一张概览卡。

        曾经是 4 张等分整宽的 KPI 卡（桌面项目 / 已归类 / 未归类 / 分类数），
        每个两三位数都独占 1/4 屏宽，且这 4 个数在下面的分布表里又各说一遍。
        现在改为一张「进度」卡：完成率 + 进度条，分项数字只留在条形图里。
        """
        from gui.pages import StatsPage
        app = self._app()
        page = None
        try:
            page = StatsPage(app.content, app)
            app.update_idletasks()
            app.update()
            plates = self._plates(page.body)
            self.assertEqual(len(plates), 1,
                             "概览区又变回多张卡片了：%d 张" % len(plates))
            texts = [l.cget("text") for l in self._labels(plates[0])]
            self.assertIn("整理进度", texts)
            self.assertTrue(any(t.endswith("%") for t in texts),
                            "概览卡缺少完成率数字：%r" % (texts,))
        finally:
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    def test_category_window_paints_once(self):
        """分类窗口首帧就按真实宽度排好，不能先挤 8 列再「啪」地跳成 5 列。

        从首页点开分类磁贴时看到的那一下抽动，就是「先按基准 8 列画一遍、
        等 <Configure> 到了再重排」：第一眼是名字被截成四个字的密排，
        半秒后才跳成正常间距。这里盯住两件事：首帧的列数 / 卡片宽必须等于
        按窗口内宽算出来的值，且首帧之后不许再排一次重排。
        """
        from gui.pages import CategoryWindow
        from gui.tokens import SP, px

        app = self._app()
        win = None
        renders = []
        original = CategoryWindow._render

        def spy(self):
            renders.append((self.frame.winfo_width(), self.cols, self.tile_w))
            return original(self)

        CategoryWindow._render = spy
        try:
            win = CategoryWindow(app, "冒烟分类", [], self.cfg,
                                 on_change=None, theme=app.C)
            for _ in range(8):
                app.update_idletasks()
                app.update()
            want_cols, want_w = CategoryWindow._plan(
                max(1, px(560) - 2 * SP["md"]))
            self.assertEqual((win.cols, win.tile_w), (want_cols, want_w),
                             "首帧没有按窗口真实内宽排版：%r" % (renders,))
            self.assertIsNone(win._relayout_job,
                              "首帧之后还排着重排任务，会再抽一下")
            self.assertEqual(len(renders), 1,
                             "首帧到稳定之间重画了 %d 次：%r"
                             % (len(renders), renders))
        finally:
            CategoryWindow._render = original
            for obj in (win, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    def test_selection_bar_keeps_only_undo(self):
        """多选工具条只保留「撤销上一步」，多选本身不再占一整行。

        这条区以前常驻四颗按钮（移入分类 / 移出分类 / 撤销 / 取消选择），
        前两颗磁贴右键菜单已有同样能力，多选状态由磁贴描边表达。删掉之后
        必须留住的只有撤销——它是唯一没有别处替代的操作。
        """
        import gui.pages as pages_mod
        from core.scanner import DesktopItem
        from gui.pages import DesktopPage
        items = [DesktopItem(name=f"项{i}", path=f"C:/fake/项{i}.lnk",
                             kind="shortcut") for i in range(3)]
        app = self._app()
        original = pages_mod.scan_desktop
        pages_mod.scan_desktop = lambda *a, **k: list(items)
        page = None
        try:
            page = DesktopPage(app.content, app)
            app.update_idletasks()
            app.update()
            self.assertFalse(page.selbar.winfo_manager(),
                             "没整理过就占了位置")
            self.assertFalse(hasattr(page, "sel_menu"),
                             "多选下拉菜单应随按钮一起删掉")
            self.assertTrue(page._esc_bind, "Esc 出口没绑上")

            page.selected.update(i.path for i in items)
            page._refresh_selection()
            app.update()
            self.assertFalse(page.selbar.winfo_manager(),
                             "多选又占了一整行")

            page._snapshot([i.path for i in items])
            page._update_selbar()
            app.update()
            self.assertTrue(page.selbar.winfo_manager(),
                            "有可撤销步骤却看不见撤销按钮")
            texts = [w.text for w in page.selbar.winfo_children()
                     if hasattr(w, "text")]
            self.assertEqual(texts, ["撤销上一步"])
            self.assertIn("3 项", page.sel_label.cget("text"))
        finally:
            pages_mod.scan_desktop = original
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    def test_escape_clears_selection(self):
        """Esc 是删掉「取消选择」按钮之后唯一的多选出口。"""
        from gui.pages import DesktopPage
        app = self._app()
        page = None
        try:
            page = DesktopPage(app.content, app)
            app.update_idletasks()
            app.update()
            self.assertIsNone(page._on_escape(), "没选中时不该吃掉 Esc")
            page.selected.update({"C:/fake/a.lnk", "C:/fake/b.lnk"})
            self.assertEqual(page._on_escape(), "break")
            self.assertFalse(page.selected, "Esc 没清空多选")
        finally:
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    @staticmethod
    def _grid(pages_mod_page):
        """网格里每个磁贴的 (kind, 文字)，按绘制顺序。

        kind = item（单项磁贴）/ folder（分类卡）。文字取画布上的所有 text
        项，搜索态会包含名字下面的分类标签。
        """
        res = []

        def walk(w):
            if isinstance(w, tk.Canvas) and hasattr(w, "find_all"):
                texts = [w.itemcget(t, "text") for t in w.find_all()
                         if w.type(t) == "text"]
                if texts:
                    res.append(("item" if getattr(w, "_item_path", None)
                                else "folder", " | ".join(texts)))
            for ch in w.winfo_children():
                walk(ch)

        for slot in pages_mod_page.grid_frame.winfo_children():
            walk(slot)
        return res

    def test_search_flattens_assigned_items(self):
        """搜索必须把已归类的匹配项直接摆出来，而不是只留一张分类卡。

        首页平时只画未分类项，所以以前搜文件名得到的是「工具 (1)」——
        真正的文件不出现，点进去还得再找一遍，卡上的数字还是匹配数而不是
        总数。搜索态现在平铺匹配项并标出归属。
        """
        import gui.pages as pages_mod
        from core.scanner import DesktopItem
        from gui.pages import DesktopPage
        cat = "冒烟分类"
        items = [DesktopItem(name=f"报表{i}.xlsx", path=f"C:/fake/报表{i}.xlsx",
                             kind="file") for i in range(3)]
        app = self._app()
        original = pages_mod.scan_desktop
        pages_mod.scan_desktop = lambda *a, **k: list(items)
        page = None
        try:
            for it in items:
                self.cfg.assign(it.path, cat)
            page = DesktopPage(app.content, app)
            app.update_idletasks()
            app.update()

            # 平时：分类卡在，单项磁贴不在（共享配置里分类数不定，只查有无）
            pairs = self._grid(page)
            self.assertNotIn("item", [k for k, _ in pairs],
                             "首页不该把已归类项也铺出来")
            card = next(t for _, t in pairs if cat in t)
            self.assertIn("(3)", card, "分类卡计数不对")

            # 搜文件名：三条全部平铺，并各带分类标签
            app.query = "报表"
            page.refresh(rescan=False)
            app.update()
            pairs = self._grid(page)
            self.assertEqual([k for k, _ in pairs], ["item"] * 3,
                             "已归类项没有被平铺出来")
            for _, text in pairs:
                self.assertIn(cat, text, "磁贴没标出所属分类")

            # 搜分类名：卡片保留，计数是总数，同时该类全部项平铺
            app.query = "冒烟"
            page.refresh(rescan=False)
            app.update()
            pairs = self._grid(page)
            self.assertEqual([k for k, _ in pairs], ["folder"] + ["item"] * 3)
            self.assertIn(f"({len(items)})", pairs[0][1],
                          "搜索态卡片显示的是匹配数，不是总数")

            # 搜不到：空态，不出磁贴
            app.query = "zzz-不存在"
            page.refresh(rescan=False)
            app.update()
            self.assertEqual(self._grid(page), [])
        finally:
            app.query = ""
            pages_mod.scan_desktop = original
            for it in items:
                try:
                    self.cfg.unassign(it.path)
                except Exception:
                    pass
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass

    def test_stats_empty_skips_distribution(self):
        """空桌面：概览卡说过「没有可统计的项目」就够了，不再摆两张 0% 的表。"""
        import gui.pages as pages_mod
        from gui.pages import StatsPage
        app = self._app()
        page = None
        original = pages_mod.scan_desktop
        pages_mod.scan_desktop = lambda *a, **k: []
        tops = []
        app.update_topbar = lambda text, source=None: tops.append(text)
        try:
            page = StatsPage(app.content, app)
            app.update_idletasks()
            app.update()
            titles = [l.cget("text") for l in self._labels(page.body)]
            self.assertNotIn("分类分布", titles, "空桌面还画了分类分布表")
            self.assertNotIn("类型分布", titles, "空桌面还画了类型分布表")
            self.assertIn("专注与计划", titles, "番茄 / 计划不依赖桌面项，不该被一起砍掉")
            self.assertEqual(tops, ["暂无桌面项目"])
        finally:
            pages_mod.scan_desktop = original
            for obj in (page, app):
                try:
                    obj.destroy()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
