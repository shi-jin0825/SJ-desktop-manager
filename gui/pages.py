# -*- coding: utf-8 -*-
"""右侧主内容区的页面：首页（桌面网格）/ 分类 / 统计 / 设置。

每个页面都是 tk.Frame，由 gui.app.App（主框架）按需创建并切换。
页面统一通过 self.app 访问主题配色、配置和桌宠等全局能力。
"""
import calendar
import datetime as dt
import json
import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox

from core.scanner import scan_desktop, get_desktop_paths
from core.icons import icon_png, icon_luminance
from core import countdown as cd
from core import hotkey
from core.undo import UndoStack
from gui import category_ops, elevation
from gui.theme import (DEFAULT_THEME, THEMES, THEME_NAMES, get_theme, style_menu)
from gui.fonts import font
from gui.navicons import draw_icon
from gui.tokens import (BAR_H, BTN_H_SM, FS, ICON_SLOT, ICON_SLOT_R, RADIUS,
                        SP, TILE_FONT, px)
from gui.widgets import (open_target, make_photo, rounded_rect,
                         center_window, dialog_header, fit_text, fit_name_line,
                         hline, stat_bar, shrink, ModernButton, hover_card,
                         play_bar_animations, cancel_bar_animations,
                         RoundedCheck, RoundedRadio, RoundedEntry, ScrolledFrame)

# ---- 磁贴尺寸（基准值；网格变宽时整体按倍率放大） ----
# 全部过 px()：高 DPI 下 Tk 把字号放大了，磁贴 / 图标不同步的话文字装不下
TILE_SIZE = px(104)     # 磁贴基准宽度（px）
TILE_H = px(116)        # 磁贴基准高度（px）（磁贴统一尺寸，hover 放大不会推挤邻居）
COLS = 8            # 默认每行数量（窗口宽度变化时会自适应）
MIN_COLS = 4        # 每行最少数量
MAX_COLS = 16       # 每行最多数量（窗口放大时自动增加）
TILE_PADX = px(8)
TILE_PADY = px(8)
GRID_TOP_GAP = SP["lg"]  # 网格与工具栏之间的呼吸位（顶部对齐，不再垂直居中）
ICON_SIZE = px(48)      # 磁贴图标基准尺寸（px）
ICONS_PER_TICK = 6  # 每帧最多提取几个系统图标（懒加载，防止首屏卡顿）
TILE_LIFT = px(2)       # 鼠标悬停时磁贴抬起的像素数（不是放大——放大要重排子控件）

# 自适应缩放：窗口放大时磁贴跟着长大（以前只加列数，磁贴永远 96px）
REF_GRID_W = px(640)    # 基准网格宽度：这个宽度下磁贴正好是基准尺寸
TILE_SCALE_POW = 0.75   # 宽度→倍率曲线：1.0=完全线性，越小越偏向「多排几列」
TILE_GROW = 1.75        # 磁贴最大放大倍率（顶到上限后就只加列、不再变大）
TILE_SHRINK = 0.72      # 窗口缩到最小时磁贴的最小倍率（再小就看不清图标了）
# 手动档位：写成基准的倍数（以前 normal=100 比基准 96 还大 4px，是孤值）
TILE_PRESETS = {"small": int(TILE_SIZE * 0.88),    # 84
                "normal": TILE_SIZE,               # 96
                "large": int(TILE_SIZE * 1.38)}    # 132


def tile_scale(width: int) -> float:
    """磁贴放大倍率：宽度比的 0.75 次方，封顶 TILE_GROW。

    首页磁贴和分类窗口卡片共用这一条曲线。以前各算各的（首页 0.75 次方
    上限 1.75x，分类窗口是线性、上限 1.4x、基准 560），结果两个窗口同时
    开着时分类卡片反而比首页磁贴还大——明明该是「首页 > 分类」的层级。
    """
    s = (max(240.0, float(width)) / REF_GRID_W) ** TILE_SCALE_POW
    return max(TILE_SHRINK, min(TILE_GROW, s))

# ---- 分类文件夹窗口内的卡片 ----
CAT_TILE_W = px(90)         # 卡片基准宽度（px）
CAT_TILE_H = px(86)         # 卡片基准高度（px）
CAT_COLS = 8            # 基准列数
CAT_MIN_COLS = 3
CAT_MAX_COLS = 12

# ---- 分类文件夹 3×3 预览 ----
FOLDER_PREVIEW = px(70)
PREVIEW_ICON = px(20)
PREVIEW_GAP = px(2)
PREVIEW_PAD = 3
PREVIEW_COLS = 3
MAX_PREVIEW = PREVIEW_COLS ** 2

UNDO_DEPTH = 10         # 「撤销上一步」最多记住几步整理操作

APP_VERSION = "v1.18.28"     # 设置页「关于」显示；发版时跟着更新日志一起改
KIND_LABEL = {"shortcut": "快捷方式", "dir": "文件夹", "file": "文件"}


def plan_button_rows(widths, gap, avail):
    """把工具栏按钮分到若干行，返回每行的下标列表。

    规则：先按总宽算出最少要几行，再把按钮数均分到这些行，避免出现
    「4+1」这种折行后尾巴只剩一个按钮的排布；分完之后仍逐行校验宽度，
    某行放不下就提前换行（按钮宽度不均时兜底）。

    抽成纯函数是因为这里连着出过两次问题：最早固定一行 pack，窗口一窄
    右边的按钮就被挤出可视区；后来改成按固定估宽算列数，估宽跟不上真实
    宽度，最后一个按钮仍然溢出容器。溢出是静默的——按钮还在、就是看不见
    也点不到，所以必须有测试守着。
    """
    n = len(widths)
    if n == 0:
        return []
    if avail <= 1:
        return [list(range(n))]

    total = sum(widths) + gap * (n - 1)
    n_rows = max(1, -(-total // int(avail)))
    per_row = max(1, -(-n // n_rows))

    rows, cur, row_w = [], [], 0
    for i, bw in enumerate(widths):
        need = bw + (gap if cur else 0)
        if cur and (row_w + need > avail or len(cur) >= per_row):
            rows.append(cur)
            cur, row_w = [], 0
            need = bw
        cur.append(i)
        row_w += need
    if cur:
        rows.append(cur)
    return rows


class CategoryWindow(tk.Toplevel):
    """某个分类文件夹的内容窗口。"""

    def __init__(self, master, category, items, config, on_change, theme=None):
        super().__init__(master)
        # 先藏：列数和卡片尺寸要按真实内宽算，算完再露面，否则会先以默认
        # 尺寸出现在屏幕角上，再「啪」地跳到位
        self.withdraw()
        c = theme or get_theme(DEFAULT_THEME)
        self.C = c
        self.title(f"📁 {category}")
        self.configure(bg=c["dialog_bg"])
        self.category = category
        self.cfg = config
        self.on_change = on_change
        self._photos = []
        self.items = list(items)
        self.cols = CAT_COLS
        self.tile_w = CAT_TILE_W
        self.tile_h = CAT_TILE_H
        self._relayout_job = None
        # 窗口大小跟着主窗口：主窗口放大后这个窗口还是小窗口那点尺寸会很突兀
        mw = mh = 0
        try:
            if master is not None and master.winfo_ismapped():
                mw, mh = master.winfo_width(), master.winfo_height()
        except tk.TclError:
            pass
        win_w = max(px(560), min(px(1100),
                                  int(mw * 0.72) if mw else px(560)))
        win_h = max(px(400), min(px(820),
                                  int(mh * 0.78) if mh else px(400)))
        # 先把列数 / 卡片尺寸按这个窗口的**真实内宽**算好，再画第一遍。
        # 按基准 8 列先画、等 Configure 到了再重排，看到的是内容先挤成 8 列
        # （名字只剩四个字）再「啪」地跳成 5 列——从首页点开分类磁贴时那一下
        # 抽动就是这个。内宽 = 窗口宽 - 两侧 padx（frame 的 pack padx）。
        self._plan_for(max(1, win_w - 2 * SP["md"]))
        center_window(self, win_w, win_h, master)

        self.head = tk.Label(self, text="", font=font(FS["lg"], "bold"),
                             bg=c["dialog_bg"], fg=c["text"])
        self.head.pack(pady=SP["md"])
        self.frame = tk.Frame(self, bg=c["dialog_bg"])
        self.frame.pack(fill="both", expand=True, padx=SP["md"], pady=SP["xs"])
        self.frame.bind("<Configure>", self._on_resize)
        self._render()
        self.deiconify()        # 内容按内宽排好版才露面（见开头 withdraw）

    def _plan_for(self, width):
        """按内容区宽度定列数与卡片尺寸：首帧和后续 resize 走同一条路。"""
        cols, tile_w = self._plan(width)
        self.cols, self.tile_w = cols, tile_w
        self.tile_h = int(round(CAT_TILE_H * tile_w / float(CAT_TILE_W)))

    def _on_resize(self, event=None):
        """分类窗口被拉大：内容跟着重排（列数 + 卡片尺寸），不再固定 8 列。"""
        w = event.width if event is not None and event.width > 1 \
            else self.frame.winfo_width()
        if w <= 1:
            return
        cols, tile_w = self._plan(w)
        if cols == self.cols and tile_w == self.tile_w:
            return
        self._plan_for(w)
        if self._relayout_job is not None:
            self.after_cancel(self._relayout_job)
        self._relayout_job = self.after(150, self._do_relayout)

    @staticmethod
    def _plan(width):
        """和首页磁贴共用 tile_scale 曲线（见模块顶部说明）。"""
        tile_w = int(round(CAT_TILE_W * tile_scale(width)))
        per = tile_w + SP["md"]
        cols = max(CAT_MIN_COLS, min(CAT_MAX_COLS, width // per))
        return cols, tile_w

    def _do_relayout(self):
        self._relayout_job = None
        self._render()

    def _render(self):
        """重建网格内容（移出某项后原地刷新，不再直接关窗）。"""
        c = self.C
        for w in self.frame.winfo_children():
            w.destroy()
        self._photos = []
        items = self.items
        self.head.config(text=f"📁 {self.category}（{len(items)} 项）")
        cols = self.cols
        icon_size = max(32, int(round(ICON_SIZE * self.tile_w / float(CAT_TILE_W)
                                      / 2.0)) * 2)
        fs = max(FS["xs"], min(FS["md"],
                               int(round(FS["xs"] * self.tile_w
                                         / float(CAT_TILE_W)))))
        self.frame.grid_columnconfigure(tuple(range(cols)), weight=1)

        if not items:
            tk.Label(self.frame, text="暂无项目",
                     bg=c["dialog_bg"], fg=c["text_muted"]).grid(
                row=0, column=0, columnspan=cols, pady=SP["xxl"])
            return

        for idx, item in enumerate(items):
            icon = make_photo(icon_png(item.path, icon_size), self._photos,
                              master=self.frame)
            # 名字按磁贴像素宽截断；不给 Button 传字符单位的 width/height
            #（塞像素值会撑大内容画布，文字两边被裁），尺寸由 grid 槽位管
            tname = fit_text(item.display_name,
                             tkfont.Font(font=font(fs)),
                             max(px(20), self.tile_w - px(16)))
            if icon:
                btn = tk.Button(self.frame, image=icon,
                                text=tname,
                                compound="top", font=font(fs),
                                relief="flat",
                                bg=c["panel_bg"], fg=c["text"],
                                activebackground=c["panel_active"],
                                command=lambda p=item.path: open_target(p))
            else:
                btn = tk.Button(self.frame, text=f"📄\n{tname}",
                                font=font(fs),
                                relief="flat",
                                bg=c["panel_bg"], fg=c["text"],
                                activebackground=c["panel_active"],
                                command=lambda p=item.path: open_target(p))
            btn.grid(row=idx // cols, column=idx % cols, padx=SP["sm"], pady=SP["sm"])
            menu = tk.Menu(btn, tearoff=0)
            menu.add_command(label="打开", command=lambda p=item.path: open_target(p))
            menu.add_command(label="移出分类",
                             command=lambda p=item.path: self._remove(p))
            style_menu(menu, c)
            btn.bind("<Button-3>", lambda e, m=menu: m.tk_popup(e.x_root, e.y_root))

    def _remove(self, item_path: str):
        """把项目移出当前分类：窗口留着，方便继续整理下一项。"""
        self.cfg.unassign(item_path)
        self.items = [i for i in self.items if i.path != item_path]
        self._render()
        if self.on_change:
            self.on_change()


class BasePage(tk.Frame):
    """页面基类：统一背景、主题、配置入口。"""

    key = "base"
    title = ""
    # 标题条第二行只写实时数据（共 24 项 / 3 个待办），由 refresh 调
    # update_topbar 写入。页面不再用一句话介绍自己是干什么的：功能就摆在
    # 页面上，多一行小字解释只会让界面读起来像说明书。
    subtitle = ""

    def __init__(self, master, app):
        self.app = app
        self.C = app.C
        super().__init__(master, bg=self.C["app_bg"])
        self.cfg = app.config_mgr
        self._photos = []
        self._build()

    # 子类实现
    def _build(self):
        pass

    def refresh(self):
        pass

    # 页面被切走 / 切回时的钩子：默认就是刷新一次，
    # 子类可以改成更省的做法（比如首页不重扫桌面、监控页停掉定时器）。
    def on_show(self):
        self.refresh()

    def on_hide(self):
        pass

    def _card_buttons(self, parent, actions, side="right"):
        """卡片里的按钮：和工具栏同一套胶囊按钮语言，只是小一号。

        以前卡片里用的是原生 tk.Button（直角、纯色、9 号字），和工具栏的
        渐变胶囊并排出现时，同一个界面里像两个不同的 App。
        actions: [(文字, 命令)] 或 [(文字, 命令, 样式)]
        样式：True / "primary" 主操作；"danger" 删除这类破坏性操作；
        其余（含省略）为普通表面胶囊。
        """
        c = self.C
        row = tk.Frame(parent, bg=c["card_bg"])
        row.pack(side=side, anchor="n")
        for item in actions:
            text, cmd = item[0], item[1]
            style = item[2] if len(item) > 2 else None
            ModernButton(row, text=text, command=cmd, c=c,
                         primary=style is True or style == "primary",
                         danger=style == "danger",
                         height=BTN_H_SM, padx=SP["md"],
                         font=font(FS["sm"]), icon_size=16,
                         bg=c["card_bg"]).pack(side="left", padx=SP["xs"])
        return row

    def _scroll_body(self, padx=SP["lg"], pady=(SP["none"], SP["md"]),
                     top_gap=0):
        """建一个可滚动的内容区，返回容器（真正的内容往它的 .body 里塞）。

        长页面（设置 / 倒计时 / 分类 / 统计 / 监控）内容超过一屏时，
        以前是直接被切掉且滚不动——只有首页自己带了一套 Canvas 滚动。
        """
        sc = ScrolledFrame(self, self.C, top_gap=top_gap, padx=padx, pady=pady)
        sc.pack(fill="both", expand=True)
        return sc

    def _toolbar(self, buttons, primary=None, weak=None, holder=None,
                 on_built=None):
        """页面顶部的一条胶囊按钮（(文字, 命令) 或 (图标, 文字, 命令)）。

        分三级，靠视觉重量而不是位置来区分：

            primary  强调色渐变填充 —— 这一页真正要用户做的事
            （默认） 表面色胶囊     —— 常见但不高频的操作
            weak     无填充纯文字   —— 刷新这类随时可做、不该抢视线的动作

        primary / weak 都接受单个字符串或字符串序列：一页有多个主操作时
        两者都该拿满视觉权重；但同屏两个强调色胶囊会互相抵消（首页曾经
        「新建分类」和「桌面宠物」并排都是 accent，看不出哪个是主线）。

        holder 传入一个 dict 时，每次重排（按钮会被销毁重建）后按原始下标
        写入当前这批按钮的引用，供页面在状态变化时就地改文案 / 启用态。
        """
        def _as_set(v):
            if not v:
                return set()
            return {v} if isinstance(v, str) else set(v)

        primaries, weaks = _as_set(primary), _as_set(weak)
        c = self.C
        host = tk.Frame(self, bg=c["app_bg"])
        host.pack(fill="x", padx=SP["lg"], pady=(SP["md"], SP["sm"]))
        items = []
        for item in buttons:
            if len(item) == 3:
                icon, text, cmd = item
            else:
                text, cmd = item
                icon = None
            items.append((icon, text, cmd,
                          text in primaries, text in weaks))
        self._button_row(host, items, holder=holder, on_built=on_built)
        return host

    def _button_row(self, parent, items, holder=None, on_built=None):
        """一排会自动换行的按钮：(图标, 文字, 命令, 是否主操作[, 是否弱操作])。

        以前固定一行 pack 到底，窗口缩小时右边的按钮直接被挤出可视区；
        后来改成按固定估宽算列数，但估宽永远追不上真实宽度——主操作按钮
        内边距更大，「新建分类」实测 240+，按 156 估会多算一列，最后一个
        按钮被推出容器：看不见、也点不到（1280 宽窗口下「刷新」就是这么
        丢的）。现在先建按钮、量出各自真实宽度，再分行。
        """
        grid = tk.Frame(parent, bg=self.C["app_bg"])
        # 必须 expand：空容器请求宽度是 0，不撑开的话它永远量不到宽度，
        # 按钮也就永远不会创建（先有宽度才有按钮，不是先有按钮才有宽度）
        grid.pack(side="left", fill="x", expand=True)
        state = {"w": 0, "tries": 0}

        def relayout(_=None):
            try:
                if not grid.winfo_exists():
                    return
                w = grid.winfo_width()
                if w <= 1:
                    # Configure 只来一次，此刻量不到宽度就得自己再排一轮：
                    # 直接 return 的话按钮永远不会被创建。换主题时整个外壳
                    # 重建，个别时刻 Configure 会早于实际布局派发，工具栏就
                    # 整条空掉。最多等 1s，之后不再重试。
                    if state["tries"] < 60:
                        state["tries"] += 1
                        grid.after(16, relayout)
                    return
                state["tries"] = 0
                if w == state["w"] and grid.winfo_children():
                    return
                state["w"] = w
                for child in grid.winfo_children():
                    child.destroy()

                btns = []
                for spec in items:
                    icon, text, cmd, primary = spec[:4]
                    ghost = spec[4] if len(spec) > 4 else False
                    btns.append(ModernButton(grid, text=text, command=cmd,
                                             c=self.C, icon=icon,
                                             primary=primary, ghost=ghost))

                gap = SP["md"]
                rows = plan_button_rows([b.W for b in btns], gap, w)
                for row, idxs in enumerate(rows):
                    for col, i in enumerate(idxs):
                        # 弱操作（无底色纯文字）前面多让一格：紧挨着胶囊时
                        # 它读起来像少画了底的那个按钮，不是一个独立动作。
                        # 行首不加，否则整行会比别处多缩进一点。
                        left = SP["lg"] if (btns[i].ghost and col) else SP["none"]
                        btns[i].grid(row=row, column=col,
                                     padx=(left, gap),
                                     pady=(SP["none"], SP["sm"]), sticky="w")
                if holder is not None:
                    # 重排会销毁重建按钮，引用必须每次刷新；按原始下标存，
                    # 页面用「第几个」定位语义按钮（见 CountdownsPage）。
                    holder.clear()
                    for i, b in enumerate(btns):
                        holder[i] = b
                if on_built is not None:
                    # 按钮刚建出来就回调一次：让页面把「禁用 / 强调」这类
                    # 状态直接画上去，不必自己排队等 after（页面销毁后
                    # 悬空的 after 回调会打印 invalid command name）。
                    on_built()
            except tk.TclError:
                return

        grid.bind("<Configure>", relayout)
        return grid


# ======================================================================
# 1. 首页：桌面网格
# ======================================================================
class DesktopPage(BasePage):
    key = "home"
    title = "桌面首页"

    # 上一轮布局算出的画布宽度：换主题重建外壳时几何还没落实，靠它先把
    # 磁贴尺寸定准，避免首帧按基准尺寸画大了再缩回去（见 _first_paint）
    _last_canvas_w = 0

    def __init__(self, master, app):
        self.items = []
        self.cols = COLS
        self._cols_cfg = 0
        self._relayout_job = None
        self._scrollable = False
        # 当前这一轮渲染实际用的尺寸（随网格宽度缩放，见 _apply_metrics）
        self.tile_w = TILE_SIZE
        self.tile_h = TILE_H
        self.icon_size = ICON_SIZE
        self.tile_lift = TILE_LIFT
        self.preview = FOLDER_PREVIEW
        self.preview_icon = PREVIEW_ICON
        self.preview_gap = PREVIEW_GAP
        self.preview_pad = PREVIEW_PAD
        self.preview_r = 12
        self.tile_font = TILE_FONT
        self.icon_slot = ICON_SLOT
        # 名字行高：磁贴内容要按它垂直居中（_apply_metrics 会换成真实行高，
        # 这里只是首帧、宽度还没量出来时的兜底）
        self.tile_line = px(12)
        # 分类标签行（只在搜索结果里出现）：字号比名字低一档，行高同样要
        # 真实值参与垂直居中，否则小磁贴上标签会被挤出底边
        self.tile_tag_font = 9
        self.tile_tag_line = px(11)
        self._tag_font_obj = None
        self.selected = set()      # 多选：存桌面项路径
        self._anchor = None        # Shift 连选的起点
        self._undo_stack = UndoStack(UNDO_DEPTH)   # 最近几步整理（可连续撤销）
        self._visible_items = []   # 当前过滤后真正显示在网格里的项
        self._icon_queue = []      # 待加载图标队列（懒加载，避免首屏卡顿）
        self._icon_job = None
        super().__init__(master, app)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event=None):
        """销毁时把排队中的定时器撤掉。

        不撤的话，页面已经没了，after 回调还会跑一次，Tk 打印
        invalid command name "..._pump_icons"（换主题、退出时每次一串）。
        """
        if event is not None and event.widget is not self:
            return
        # 换主题会重建整个外壳，旧页面的 Esc 绑定必须撤销，否则每次切主题
        # 就多一条指向已销毁控件的回调
        bind_id = getattr(self, "_esc_bind", None)
        if bind_id:
            try:
                self.winfo_toplevel().unbind("<Escape>", bind_id)
            except tk.TclError:
                pass
            self._esc_bind = None
        for attr in ("_icon_job", "_relayout_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, attr, None)

    def _build(self):
        c = self.C
        self._toolbar([
            # 顺序即层级：唯一的主操作在前，常用但不高频的居中，刷新退到最后
            # 且去掉填充——它随时可做（F5 也行），不该和「新建分类」抢视线。
            #
            # 强调色只给一个：之前「桌面宠物」也是 primary，两个紫色胶囊并排
            # 互相抵消，看不出这一页的主线是整理（新建分类）。桌面宠物是可选
            # 装饰，和「管理分类 / 打开桌面」一样是普通动作。
            ("folder", "新建分类", self._add_category),
            ("pet", "桌面宠物" if not self.app.pet_active() else "收起宠物",
             self._pet_cmd),
            ("grid", "管理分类", self._manage_categories),
            ("monitor", "打开桌面", self._open_desktop),
            ("refresh", "刷新 (F5)", self.refresh),
        ], primary="新建分类", weak="刷新 (F5)")
        # 批量操作条：有选中时才显形（占位框常驻，保证 pack 顺序稳定）
        self.sel_host = tk.Frame(self, bg=c["app_bg"])
        self.sel_host.pack(fill="x", padx=SP["lg"], after=self.winfo_children()[0])
        self._build_selbar()
        # Esc 清空多选。绑在顶层窗口上，不能绑在本页：磁贴是不可聚焦的
        # Canvas，按键沿 widget → class → toplevel → all 冒泡，中间的祖先
        # Frame 收不到。弹窗是另一个 Toplevel，所以不会跟着触发。
        self._esc_bind = self.winfo_toplevel().bind(
            "<Escape>", self._on_escape, add="+")
        # 内容区：可滚动（和设置 / 统计等长页面共用一套滚动容器）
        sc = ScrolledFrame(self, c, top_gap=GRID_TOP_GAP,
                           padx=SP["lg"], pady=(SP["none"], SP["md"]))
        sc.pack(fill="both", expand=True)
        self.canvas = sc.canvas
        self.scrollbar = sc.scrollbar
        self.grid_frame = sc.body
        self._grid_win = sc._win
        # add="+"：这里只做自己的事（同步滚动条 / 重算列数），容器还要靠
        # 同一个 <Configure> 同步窗口项宽度与位置。直接 bind 会顶掉容器的
        # 处理器——以前首页自己算位置，所以看不出问题；一交给容器就再也不动了。
        self.grid_frame.bind("<Configure>", self._on_grid_configure, add="+")
        self.canvas.bind("<Configure>", self._on_canvas_resize, add="+")
        # 首帧先定尺寸再画：这时候画布宽度还是 1（ScrolledFrame 刚 pack，几何
        # 要等一轮 idle 才算得出来），按基准尺寸直接 refresh 会先画一遍大磁贴，
        # 等 Configure 到齐再缩回真实尺寸——换主题重建外壳时看到的就是中间那
        # 几个磁贴先撑大再缩回。交给 _first_paint 处理。
        self._first_paint()

    def on_show(self):
        """切回首页只重排已有数据，不重新扫描桌面（F5 / 刷新按钮才重扫）。"""
        self.refresh(rescan=not self.items)

    def on_hide(self):
        """切走时把还排着的活停掉。

        延迟重排（150ms）和补图标（after 30ms）在页面切走后仍会到点执行：
        白跑一整轮整表重建，重排里还会写回顶栏副标题，把新页面的文案盖成
        首页的。停掉之后切回来 on_show 会重新排一次，不会漏画。
        """
        for attr in ("_relayout_job", "_icon_job"):
            job = getattr(self, attr, None)
            if job is None:
                continue
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
            setattr(self, attr, None)

    def _pet_cmd(self):
        self.app._toggle_pet()

    # ---- 多选 / 批量整理 ----
    def _build_selbar(self):
        """整理后的撤销条：只在还有可撤销步骤时出现，一行放完。

        这里原来常驻四颗按钮（移入分类 / 移出分类 / 撤销上一步 / 取消选择），
        一到多选就多占一整行，而前两颗磁贴右键菜单已经有一样的能力：
        单项右键有「移入『X』」「移出当前分类」，多选右键有「把选中的 N 项
        移入『X』」。多选本身用磁贴描边表达，退出改按 Esc。所以这条只留
        撤销——它是唯一没有别处替代的操作。
        """
        c = self.C
        bar = tk.Frame(self.sel_host, bg=c["app_bg"])
        self.selbar = bar
        self.undo_btn = ModernButton(bar, text="撤销上一步", command=self._undo,
                                     c=c, icon="refresh", bg=c["app_bg"])
        self.undo_btn.pack(side="left")
        # 文案跟着按钮同一行排在右边：单独一行标题会让这条区变成两行高，
        # 而它承载的信息只有「上次动了什么、还能退几步」
        self.sel_label = tk.Label(bar, text="", bg=c["app_bg"], fg=c["text_3"],
                                  font=font(FS["sm"]))
        self.sel_label.pack(side="left", padx=(SP["md"], SP["none"]))

    def _update_selbar(self):
        """只有「还有可撤销的步骤」时才显形。

        多选状态不再占用这条：选中与否由磁贴描边表达，退出按 Esc。
        """
        undo = len(self._undo_stack)
        shown = getattr(self, "_selbar_shown", False)
        if undo:
            self.sel_label.config(
                text=f"上次整理了 {self._undo_stack.last_size} 项 · 可撤销 {undo} 步")
        if undo and not shown:
            self.selbar.pack(fill="x", pady=(SP["none"], SP["sm"]))
            self._selbar_shown = True
        elif not undo and shown:
            self.selbar.pack_forget()
            self._selbar_shown = False

    def _on_escape(self, event=None):
        """Esc 清空多选。

        原来退出多选只有工具条上的「取消选择」，那条收掉之后需要一个出口。
        只在真有选中时接手并吃掉事件，不在多选时让 Esc 穿过去给别的绑定。
        """
        if not self.selected:
            return None
        self._clear_selection()
        return "break"

    def _toggle_select(self, path, on=None):
        """Ctrl + 点击：把一项加入 / 移出选择。"""
        if on is None:
            on = path not in self.selected
        if on:
            self.selected.add(path)
            self._anchor = path
        else:
            self.selected.discard(path)
        self._refresh_selection()

    def _range_select(self, path):
        """Shift + 点击：从上一个锚点连选到这一项。

        区间只能在「当前可见」的项里算：搜索过滤掉的项不在网格上，把它们
        悄悄加进选中集会让「已选 N 项」和实际看到的高亮对不上。
        """
        paths = [i.path for i in (self._visible_items or self.items)]
        if self._anchor in paths and path in paths:
            a, b = paths.index(self._anchor), paths.index(path)
            for p in paths[min(a, b):max(a, b) + 1]:
                self.selected.add(p)
        else:
            self.selected.add(path)
        self._anchor = path
        self._refresh_selection()

    def _clear_selection(self):
        self.selected.clear()
        self._anchor = None
        self._refresh_selection()

    def _drop_from_selection(self, *paths):
        """单项操作后把这一项移出选中集：它已经不在未分类网格里了，
        留着会让「已选 N 项」虚高。
        """
        for p in paths:
            self.selected.discard(p)
        if self._anchor in paths:
            self._anchor = None

    def _refresh_selection(self):
        """只改磁贴的选中描边，不整页重建（避免闪烁、也保住滚动位置）。"""
        for slot in self.grid_frame.winfo_children():
            for w in slot.winfo_children():
                path = getattr(w, "_item_path", None)
                if not path:
                    continue
                try:
                    # 选中描边画在圆角表面图里；tk 的 highlightthickness
                    # 只能画矩形，套在圆角磁贴上就是四个角露出来的方框
                    w.set_selected(path in self.selected)
                except (AttributeError, tk.TclError):
                    pass
        self._update_selbar()

    def _snapshot(self, paths):
        """记一步可撤销的操作（各项操作前的旧分类），见 core/undo.py。"""
        self._undo_stack.push([(p, self.cfg.get_category(p)) for p in paths])

    def _assign_selected(self, category):
        paths = list(self.selected)
        if not paths:
            return
        self._snapshot(paths)
        self.cfg.assign_batch(paths, category)
        self._clear_selection()
        self.refresh(rescan=False)

    def _undo(self):
        """撤销上一步操作（把各项恢复成原来的分类），可连续多步。"""
        step = self._undo_stack.pop()
        if step is None:
            messagebox.showinfo("撤销", "还没有可撤销的操作～", parent=self.app)
            return
        for cat, paths in self._undo_stack.group(step).items():
            if cat:
                self.cfg.assign_batch(paths, cat)
            else:
                self.cfg.unassign_batch(paths)
        self.selected.clear()
        self._anchor = None
        self.refresh(rescan=False)
        self._update_selbar()

    # ---- 自适应布局 ----
    def _first_paint(self):
        """首帧：先定好磁贴尺寸，再画第一遍。

        ScrolledFrame 刚 pack 时画布宽度还是 1，几何要等一轮 idle 才算得出来
        （换主题重建外壳时 update_idletasks 也拿不到）。这时按基准尺寸画一遍，
        等 Configure 到齐再缩回真实尺寸——看到的就是磁贴先撑大再缩回。
        趁壳子重建时窗口尺寸不会变，直接沿用上一轮算出的画布宽度先把度量定好，
        磁贴就一次到位；真拿不到才退回基准尺寸（只在首次启动时发生）。
        """
        had_job = self._relayout_job is not None
        w = self.canvas.winfo_width()
        if w <= 1:
            w = type(self)._last_canvas_w
        if w > 1:
            cols, tile_w = self._plan(w)
            self.cols = cols
            self._apply_metrics(tile_w)
        self.refresh()
        # 这次 refresh 已经按最终尺寸画过了，Configure 顺带排的那次重排作废
        if not had_job and self._relayout_job is not None:
            try:
                self.after_cancel(self._relayout_job)
            except (tk.TclError, ValueError):
                pass
            self._relayout_job = None

    def _on_grid_configure(self, event=None):
        """网格重建后同步一次滚动条状态。

        窗口项的位置与滚动区归 ScrolledFrame._place 管（顶部固定留白，
        不再垂直居中：三个磁贴被顶到画面正中、上下各空 450px 时，第一眼
        像「还在加载」。桌面图标本来就是从左上角开始铺的）。
        这里只更新首页自己的 _scrollable 标记，滚轮路由要用。
        """
        self._update_scrollbar()

    def _on_canvas_resize(self, event=None):
        w = event.width if event is not None and event.width > 1 \
            else self.canvas.winfo_width()
        if w <= 1:
            return
        type(self)._last_canvas_w = w       # 给下一次重建留个宽度（见 _first_paint）
        self.canvas.itemconfigure(self._grid_win, width=w)
        cols, tile_w = self._plan(w)
        # 列数或磁贴尺寸变了才重排：拖动窗口时每次像素变化都重建网格会卡
        if cols != self.cols or tile_w != self.tile_w:
            self.cols = cols
            self._apply_metrics(tile_w)
            if self._relayout_job is not None:
                self.after_cancel(self._relayout_job)
            self._relayout_job = self.after(150, self._do_relayout)

    def _do_relayout(self):
        self._relayout_job = None
        self.refresh(rescan=False)      # 只是换列数/尺寸，桌面内容没变，不用重扫

    def _plan(self, width):
        """按网格可用宽度算 (每行几列, 磁贴宽度)。

        窗口放大时磁贴要跟着长大，而不是只多排几列、磁贴还是小窗口那点尺寸：
          1. 先按宽度算放大倍率（宽度比的 0.75 次方，大屏上不至于夸张）——
             磁贴尺寸只跟宽度有关，所以拖动窗口时它是单调变大的；
          2. 再按这个尺寸算能排几列，多余宽度由 grid 均分成磁贴间的均匀间距，
             不会挤在右边留一大块空白；
          3. 间距大到看着太散时才多加一列（列数变了磁贴尺寸不变，
             所以不会出现「窗口拉宽、磁贴反而变小」的回落）。
        """
        pad = TILE_PADX * 2 + 4
        avail = max(MIN_COLS * (TILE_SIZE + TILE_PADX * 2), width - 4)
        preset = str(self.cfg.get_setting("tile_size", "auto") or "auto").lower()
        if preset in TILE_PRESETS:
            # 手动档位：尺寸定死，只按宽度决定排几列
            tile_w = TILE_PRESETS[preset]
        else:
            tile_w = int(round(TILE_SIZE * tile_scale(avail)))
        tile_w = int(min(TILE_SIZE * TILE_GROW,
                         max(TILE_SIZE * TILE_SHRINK, tile_w)))
        cols = max(MIN_COLS, min(MAX_COLS, avail // (tile_w + pad)))
        while cols < MAX_COLS and avail // cols - pad > int(tile_w * 1.3):
            cols += 1
        return cols, tile_w

    def _apply_metrics(self, tile_w):
        """磁贴宽定了，图标 / 预览 / 字号等比跟着变。"""
        s = tile_w / float(TILE_SIZE)
        self.tile_w = tile_w
        self.tile_h = int(round(TILE_H * s))
        self.icon_size = max(24, int(round(ICON_SIZE * s / 2.0)) * 2)
        self.tile_lift = max(2, int(round(TILE_LIFT * s)))
        self.preview = int(round(FOLDER_PREVIEW * s))
        self.preview_icon = max(8, int(round(PREVIEW_ICON * s)))
        self.preview_gap = max(1, int(round(PREVIEW_GAP * s)))
        self.preview_pad = max(2, int(round(PREVIEW_PAD * s)))
        # 和外框同曲率：外框的半径是 RADIUS["md"] 且不随磁贴放大，预览块
        # 要是跟着 s 一起变大，就会出现「里面的角比外面的角还圆」——嵌套
        # 圆角要么同心（r - 内缩）、要么同值，绝不能内大外小
        self.preview_r = RADIUS["md"]
        # 磁贴名称：基准 10pt（原 9pt 在 1080p 上已经接近下限），上限放到 15
        # 让大屏上放大后的磁贴不至于还是小字
        self.tile_font = max(9, min(15, int(round(TILE_FONT * s))))
        # 图标槽等比跟着磁贴走。对齐到偶数：奇数边长居中后会差半像素，
        # PNG 缩放出来的图标边缘会发糊
        self.icon_slot = max(40, int(round(ICON_SLOT * s / 2.0)) * 2)
        # 磁贴里「图标 + 名字」整体垂直居中要算实际行高：字号是点数、随 DPI
        # 放大，估一个 1.35 倍会在高分屏上把文字顶出磁贴底边
        self.tile_line = tkfont.Font(
            font=font(self.tile_font)).metrics("linespace")
        # 分类标签比名字低一档，但最小 9pt（再小在高分屏上读不出来）。
        # 字体对象存下来：搜索态一次要画几十个磁贴，每个都新建 Font 太浪费
        self.tile_tag_font = max(9, self.tile_font - 1)
        self._tag_font_obj = tkfont.Font(font=font(self.tile_tag_font))
        self.tile_tag_line = self._tag_font_obj.metrics("linespace")

    def _configure_columns(self, cols: int):
        """列宽固定成「槽位宽」，多出来的宽度交给两侧占位列吸收。

        以前每列 weight=1 均分容器：1052 宽的画布排 4 列，每列 263，而槽位
        只有 195，于是磁贴之间空出 226px（实测 0.84 个磁贴宽）——三个磁贴
        散成三张孤立卡片。改成固定列宽 + 两侧弹性占位：间距恒等于
        TILE_PADX×2，整块居中，磁贴才成组。

        列索引 +1 是给左侧占位列让位，见 _slot()。
        """
        top = max(cols, self._cols_cfg, COLS)
        slot_w = self.tile_w + TILE_PADX * 2
        self.grid_frame.grid_columnconfigure(0, weight=1, minsize=0)
        for i in range(1, top + 1):
            # 这一轮用不到的旧列必须清成 0，否则窗口变窄后右边留一排空列
            self.grid_frame.grid_columnconfigure(
                i, weight=0, minsize=slot_w if i <= cols else 0)
        self.grid_frame.grid_columnconfigure(top + 1, weight=1, minsize=0)
        self._cols_cfg = cols

    @staticmethod
    def _cell(idx: int, cols: int, total: int):
        """第 idx 个磁贴的 (行, 列)。

        排不满一行时整行居中；够排满一行就从左往右排，后续行顶到最前面。
        """
        if total <= 0:
            return 0, 0
        if total < cols:
            return 0, (cols - total) // 2 + idx
        return idx // cols, idx % cols

    def _update_scrollbar(self):
        sb = getattr(self, "scrollbar", None)
        if sb is None:
            return
        ch = self.canvas.winfo_height()
        fh = self.grid_frame.winfo_reqheight()
        self._scrollable = ch > 1 and fh > ch
        sb.set_enabled(self._scrollable)

    def _hover_scrollbar(self, on: bool):
        if getattr(self, "_scrollable", False):
            self.scrollbar.set_hover(on)

    # ---- 渲染 ----
    def refresh(self, rescan=True):
        # 重建网格：旧队列作废（磁贴已经没了，别再往销毁的控件上塞图标）
        self._icon_queue = []
        if self._icon_job is not None:
            try:
                self.after_cancel(self._icon_job)
            except tk.TclError:
                pass
            self._icon_job = None
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self._photos = []
        if rescan or not self.items:
            self.items = scan_desktop()
        # 旧配置（按文件名归类）就地升级成按路径；把路径对不上的归类按
        # basename 重关联，实在对不上的计入待重新关联（拒绝静默失效）。
        # 不再调用 prune_assignments 删死条目——reconcile 会把对不上的
        # 归类保留并计数提示，而不是静默删除（OneDrive 未同步 / 外接盘
        # 没插时文件暂时不可见，此时删归类 = 误删用户多年积累）。
        self.cfg.migrate_assignments(self.items)
        self.cfg.reconcile_assignments(self.items)
        for item in self.items:
            item.category = self.cfg.get_category(item.path, item.name)

        # 全局搜索：按名称 / 分类过滤（搜索时不重新扫描桌面，避免卡顿）
        query = (getattr(self.app, "query", "") or "").strip().lower()
        search_mode = bool(query)
        items = self.items
        if search_mode:
            items = [i for i in items
                     if query in (i.name or "").lower()
                     or query in (i.display_name or "").lower()
                     or query in (i.category or "").lower()]
        # 记下这一轮真正画出来的项：Shift 连选的区间以它为准
        self._visible_items = items
        # 分类计数的唯一事实来源（对当前可见 items 统计，搜索时随之收窄）
        counts = self.cfg.category_counts(items)
        if search_mode:
            # 搜索态的分类卡只是「你搜的是分类名」的结果：以前还按
            # counts > 0 保留，于是搜一个文件名会剩下「工具 (1)」，
            # 点进去却是 13 项——数字对不上，而且真正的文件根本不出现。
            # 现在卡片只认名字匹配，计数用全量（与点进去看到的一致）。
            all_counts = self.cfg.category_counts(self.items)
            categories = [cat for cat in self.cfg.categories
                          if query in cat.lower()]
        else:
            # 平时全部分类都要在：空分类也得看得见，否则新建完找不到入口
            all_counts = counts
            categories = list(self.cfg.categories)

        w = self.canvas.winfo_width()
        if w > 1:
            self.canvas.itemconfigure(self._grid_win, width=w)
            self.cols, tile_w = self._plan(w)
            self._apply_metrics(tile_w)

        # 搜索态把匹配项（含已归类的）全部平铺：搜索的目的就是「直接找到它」，
        # 只画分类卡等于让人再点一层进去翻
        drawn = len(items) if search_mode \
            else sum(1 for i in items if not i.category)
        total = len(categories) + drawn
        # 排不满一行时按实际个数排：列数就是磁贴数，整块由两侧占位列居中，
        # 不会出现「4 列只放 3 个、右边空一列」的偏左
        cols = self.cols
        layout_cols = max(1, min(cols, total)) if total else cols
        self._configure_columns(layout_cols)

        if total == 0 and query:
            box = tk.Frame(self.grid_frame, bg=self.C["app_bg"])
            box.pack(pady=SP["xxl"])
            tk.Label(box, text="🔍", bg=self.C["app_bg"], fg=self.C["text"],
                     font=font(FS["hero"])).pack()
            tk.Label(box, text=f"没有找到与「{self.app.query}」匹配的项目",
                     bg=self.C["app_bg"], fg=self.C["sidebar_muted"],
                     font=font(FS["sm"])).pack(pady=(SP["sm"], SP["none"]))
            self._on_grid_configure()
            self.app.update_topbar(f"搜索「{self.app.query}」· 0 个结果",
                                   source=self)
            return

        idx = 0
        for cat in categories:
            count = all_counts.get(cat, 0)
            row, col = self._cell(idx, layout_cols, total)
            self._make_folder_tile(row, col, cat, count)
            idx += 1
        for item in items:
            if item.category and not search_mode:
                continue
            row, col = self._cell(idx, layout_cols, total)
            # 搜索态标出归属：这些项平时藏在分类卡里，不标就不知道它为什么
            # 不出现在首页；未分类项没有归属可标
            self._make_item_tile(row, col, item,
                                 tag=item.category if search_mode else "")
            idx += 1
        self._on_grid_configure()
        # 网格已经出来了，再慢慢补图标（用户先看到内容，不会干等）
        if self._icon_queue and self._icon_job is None:
            self._icon_job = self.after(30, self._pump_icons)
        if search_mode:
            # 分开数：以前 total 含分类卡，「15 个结果」看不出是 14 个文件
            # 还是 1 张卡，也没说这些项平时藏在分类里
            parts = [f"匹配 {len(items)} 项"]
            if categories:
                parts.append(f"{len(categories)} 个分类")
            self.app.update_topbar(f"搜索「{self.app.query}」· "
                                   + " · ".join(parts), source=self)
        else:
            unresolved = getattr(self.cfg, "unresolved_count", 0)
            suffix = (f" · ⚠ {unresolved} 项待重新关联" if unresolved else "")
            self.app.update_topbar(f"共 {len(self.items)} 项" + suffix,
                                   source=self)

    def open_first(self):
        """回车：打开搜索结果里的第一个（分类窗口 / 直接启动）。"""
        query = (getattr(self.app, "query", "") or "").strip().lower()
        if not query:
            return False
        for cat in self.cfg.categories:
            if query in cat.lower():
                self._open_category(cat)
                return True
        for item in self.items:
            if (query in (item.name or "").lower()
                    or query in (item.display_name or "").lower()
                    or query in (item.category or "").lower()):
                if item.category:
                    self._open_category(item.category)
                else:
                    open_target(item.path)
                return True
        return False

    def _slot(self, row, col):
        """固定尺寸的槽位：磁贴在里面居中，hover 放大时不会推动邻居。"""
        slot = tk.Frame(self.grid_frame,
                        width=self.tile_w + TILE_PADX * 2,
                        height=self.tile_h + TILE_PADY * 2, bg=self.C["app_bg"])
        slot.grid_propagate(False)
        slot.grid(row=row, column=col + 1)      # +1：第 0 列是弹性占位
        return slot

    def _shadow(self, slot):
        """磁贴背后那层软阴影：hover 时才显形（9-slice 渲染，见 gui/elevation）。

        圆角半径必须和磁贴表面（elevation.Surface）取同一个值：阴影按这个半径
        算、表面也是这个半径，两条弧才同心；给 0 的话表面是圆的、投影是方的，
        四个角会露出一圈直角的影子——v1.14.2 卡片上修掉的就是这个问题。

        余量必须收成 TILE_PADX：槽位只给磁贴留了这么宽的边，阴影图比槽大就会
        被父窗口裁掉一圈，边上出现一条硬的切口。
        """
        sh = elevation.Shadow(slot, self.C, self.tile_w, self.tile_h,
                              level="none", radius=RADIUS["md"],
                              margin=TILE_PADX)
        sh.mount(relx=0.5, rely=0.5, anchor="center")
        return sh

    def _mini_icon(self, path: str):
        """文件夹预览用的小图标：系统可能返回比请求大的图，缩到预览尺寸。"""
        return shrink(make_photo(icon_png(path, self.preview_icon), self._photos,
                                 master=self),
                      self.preview_icon, self._photos)

    def _make_folder_tile(self, row, col, category, count):
        c = self.C
        inner = [i for i in self.items if i.category == category]
        previews = inner[:MAX_PREVIEW]

        slot = self._slot(row, col)
        shadow = self._shadow(slot)

        # 磁贴本体是圆角表面（Canvas + 圆角 PNG），不是 tk.Frame / tk.Button：
        # 那两个只能画直角，阴影按圆角算、本体是方的，四个角就会露出一圈
        # 半透明的弧。内容直接画在 Canvas 上，省掉「Frame 内缩一圈」的麻烦——
        # 96×108 的磁贴内缩 12 之后就没地方放图标了。
        tile = elevation.Surface(slot, c, self.tile_w, self.tile_h,
                                 radius=RADIUS["md"], fill=c["folder_bg"],
                                 border=c["border"], bg=c["app_bg"],
                                 pad=TILE_PADX)
        tile.place(x=0, y=0)

        p = TILE_PADX
        px0 = p + (self.tile_w - self.preview) // 2
        py0 = p + SP["sm"]
        # 预览底板也用生成的圆角图，不用 create_polygon：Canvas 的多边形
        # 没有抗锯齿，放大后圆角是一节一节的阶梯，和外框那张 PNG 摆在一起
        # 一眼就能看出「一个精修、一个毛坯」
        pv_m = px(4)
        pv = elevation.plate_photo(tile, self.preview, self.preview,
                                   self.preview_r, 1, "#000000", 0,
                                   c["folder_panel"], c["folder_panel_outline"],
                                   1, 0, pv_m)
        if pv is not None:
            tile.create_image(px0 - pv_m, py0 - pv_m, image=pv, anchor="nw")
        else:
            rounded_rect(tile, px0, py0, px0 + self.preview, py0 + self.preview,
                         r=self.preview_r, fill=c["folder_panel"],
                         outline=c["folder_panel_outline"])

        if previews:
            step = self.preview_icon + self.preview_gap
            for i, item in enumerate(previews):
                r, cc = divmod(i, PREVIEW_COLS)
                x = px0 + self.preview_pad + cc * step + self.preview_icon // 2
                y = py0 + self.preview_pad + r * step + self.preview_icon // 2
                mini = self._mini_icon(item.path)
                if mini:
                    tile.create_image(x, y, image=mini)
                else:
                    tile.create_rectangle(
                        x - self.preview_icon // 2 + 2,
                        y - self.preview_icon // 2 + 2,
                        x + self.preview_icon // 2 - 2,
                        y + self.preview_icon // 2 - 2,
                        fill=c["placeholder"],
                        outline=c["placeholder_outline"])
        else:
            tile.create_text(px0 + self.preview // 2,
                             py0 + self.preview // 2,
                             text="空", fill=c["empty_text"],
                             # 跟着磁贴缩放（以前写死 12，小窗口下比图标还大）
                             font=font(max(FS["xs"],
                                           int(round(self.tile_font * 1.4))),
                                       "bold"))

        tile.create_text(p + self.tile_w // 2, py0 + self.preview + SP["xs"],
                         text=f"{self._fit_tile_name(category)} ({count})",
                         fill=c["text"], font=font(self.tile_font),
                         width=self.tile_w - px(10), justify="center",
                         anchor="n")

        menu = tk.Menu(tile, tearoff=0)
        menu.add_command(label="打开分类",
                         command=lambda: self._open_category(category))
        menu.add_command(label="重命名分类",
                         command=lambda: self._rename_category(category))
        menu.add_separator()
        menu.add_command(label="删除此分类",
                         command=lambda: self._delete_category(category))
        style_menu(menu, c)

        open_cmd = lambda e=None: self._open_category(category)
        popup = lambda e: menu.tk_popup(e.x_root, e.y_root)
        enter, leave = hover_card(tile, (), c,
                                  c["folder_bg"], c["folder_bg_hover"],
                                  lift=self.tile_lift, shadow=shadow)
        tile.bind("<Button-1>", open_cmd)
        tile.bind("<Button-3>", popup)
        tile.bind("<Enter>", enter)
        tile.bind("<Leave>", leave)

    def _fit_tile_name(self, name, fnt=None):
        """磁贴名字按磁贴实际像素宽度截断（超长加省略号）。

        按字数截（12 个字）时：英文 12 个字符还很窄，可窗口宽、磁贴
        被压小时 6 个汉字都放不下——名字比磁贴宽就被按钮硬裁掉两头。
        这里跟着 self.tile_w 走，磁贴多宽名字就截到多宽。
        """
        if fnt is None:
            fnt = tkfont.Font(font=font(self.tile_font))
        return fit_text(name, fnt, max(px(20), self.tile_w - px(16)))

    def _draw_icon_slot(self, tile, x, y, size, c):
        """磁贴图标后面那块圆角底板（缘由见 tokens.ICON_SLOT）。

        用 plate_photo 而不是 create_polygon：Canvas 多边形没有抗锯齿，放大
        后圆角是一节一节的阶梯，和外框那张精修圆角摆在一起一眼能看出差别。
        同尺寸同色共用一张缓存图，一屏几十个磁贴也只渲染一次。
        """
        m = px(2)
        img = elevation.plate_photo(
            tile, size, size, ICON_SLOT_R, 1, "#000000", 0,
            c["subtle"], c["subtle"], 0, 0, m)
        if img is not None:
            tile.create_image(x - m, y - m, image=img, anchor="nw")
        else:
            rounded_rect(tile, x, y, x + size, y + size,
                         r=ICON_SLOT_R, fill=c["subtle"],
                         outline=c["subtle"])

    def _make_item_tile(self, row, col, item, tag=""):
        """tag：搜索态在名字下方标出所属分类。

        平时不传——首页的未分类项本来就没有归属可标，多一行只会把磁贴
        撑满；搜索时它才是关键信息（「这个文件为什么平时看不见」）。
        """
        c = self.C
        slot = self._slot(row, col)
        shadow = self._shadow(slot)
        name = self._fit_tile_name(item.display_name)
        emoji = {"dir": "🗂", "shortcut": "🧩", "file": "📄"}.get(item.kind, "📄")
        # 先占位（透明图保证尺寸稳定），真实图标由 _pump_icons 异步补上。
        # master 必须显式给 slot：PhotoImage 不带 master 时挂默认根，
        # 单测/多窗口场景默认根可能不是本页所在的解释器，报
        # TclError: image "pyimageN" doesn't exist
        blank = tk.PhotoImage(master=slot, width=self.icon_size,
                              height=self.icon_size)
        self._photos.append(blank)

        # 圆角表面 + 内容直接画在 Canvas 上（见 elevation.Surface）。
        # 以前用 tk.Button：它的底色是矩形，四个角盖在圆角阴影上就露白。
        tile = elevation.Surface(slot, c, self.tile_w, self.tile_h,
                                 radius=RADIUS["md"], fill=c["panel_bg"],
                                 border=c["border"], bg=c["app_bg"],
                                 pad=TILE_PADX)
        tile.place(x=0, y=0)
        tile._item_path = item.path        # 选中态用路径找回磁贴

        p = TILE_PADX
        cx = p + self.tile_w // 2
        gap = SP["xs"]
        # 垂直居中按「图标槽 + 名字行（+ 分类标签行）」算，不是按图标本体：
        # 槽比图标高，沿用 icon_size 会让整块内容悄悄偏下、底部挤。
        # 注意名字的 y 用的是 icon_size（不是 slot_px），所以判断标签放不放得
        # 下必须按「icon_size + gap + 名字行 + 标签行」算，用 slot_px 会
        # 高估占位，把本来放得下的标签误判掉（实测 room 18 vs 实际富余 44）。
        slot_px = self.icon_slot
        name_block = self.icon_size + gap + self.tile_line
        tag_line = self.tile_tag_line if tag else 0
        if tag and max(slot_px, name_block + tag_line) > self.tile_h - 2 * p:
            tag = ""      # 磁贴太矮，塞不下第二行就只显示名字（宁可少信息不可溢出）
            tag_line = 0
        if tag:
            # 有标签：按「槽高 / 文字块高」取大者居中，否则文字会压到槽沿
            content = max(slot_px, name_block + tag_line)
            top = p + max(0, (self.tile_h - 2 * p - content) // 2)
        else:
            # 无标签沿用原算法，像素不动（首页每个磁贴都走这条路）
            top = p + max(0, (self.tile_h - slot_px - gap
                              - self.tile_line) // 2)
        icon_cy = top + slot_px // 2
        self._draw_icon_slot(tile, cx - slot_px // 2, top, slot_px, c)
        tile._icon_id = tile.create_image(cx, icon_cy, image=blank)
        # emoji 只是图标没到位时的占位，画在**图标的位置**上：真实图标补上来
        # 时只切一个 item 的可见性，文字不会跟着跳一行
        tile._ph_id = tile.create_text(cx, icon_cy, text=emoji,
                                       fill=c["sidebar_muted"],
                                       font=font(FS["lg"]))
        name_y = top + self.icon_size + gap
        tile._text_id = tile.create_text(cx, name_y,
                                         text=name, fill=c["text"],
                                         font=font(self.tile_font),
                                         width=self.tile_w - px(8),
                                         justify="center", anchor="n")
        if tag:
            fnt = self._tag_font_obj or tkfont.Font(
                font=font(self.tile_tag_font))
            tile.create_text(
                cx, name_y + self.tile_line,
                text=fit_text(tag, fnt, max(px(20), self.tile_w - px(16))),
                fill=c["text_3"], font=font(self.tile_tag_font),
                width=self.tile_w - px(8), justify="center", anchor="n")

        if item.path in self.selected:
            tile.set_selected(True)
        menu = tk.Menu(tile, tearoff=0)
        if len(self.selected) > 1 and item.path in self.selected:
            for cat in self.cfg.categories:
                menu.add_command(label=f"把选中的 {len(self.selected)} 项移入「{cat}」",
                                 command=lambda cc=cat: self._assign_selected(cc))
            menu.add_separator()
        for cat in self.cfg.categories:
            menu.add_command(label=f"移入「{cat}」",
                             command=lambda p=item.path, cc=cat: self._assign(p, cc))
        menu.add_separator()
        menu.add_command(label="移出当前分类",
                         command=lambda p=item.path: self._unassign(p))
        menu.add_separator()
        menu.add_command(label="打开", command=lambda p=item.path: open_target(p))
        style_menu(menu, c)
        tile.bind("<Button-3>", lambda e, m=menu: m.tk_popup(e.x_root, e.y_root))
        tile.bind("<Button-1>", lambda e, p=item.path: self._on_tile_click(e, p))
        enter, leave = hover_card(tile, (), c, c["panel_bg"], c["panel_active"],
                                  lift=self.tile_lift, shadow=shadow)
        tile.bind("<Enter>", enter)
        tile.bind("<Leave>", leave)
        # 排进图标加载队列（取不到系统图标时就一直用 emoji 占位）
        self._queue_icon(item.path, self.icon_size,
                         self._tile_icon_setter(tile))

    # ---- 图标懒加载 ----
    def _queue_icon(self, path, size, setter):
        self._icon_queue.append((path, size, setter))

    @staticmethod
    def _tile_icon_setter(tile):
        def set_icon(photo):
            try:
                tile.itemconfigure(tile._icon_id, image=photo)
                # 真图标到位，emoji 占位就该退场；不退的话每个磁贴都多一个
                # 🧩 / 📄 的小图标，和名字挤在一起，看着像没加载完
                tile.itemconfigure(tile._ph_id, state="hidden")
            except (tk.TclError, AttributeError):
                pass          # 磁贴已经在这次渲染里被销毁了
        return set_icon

    def _pump_icons(self):
        """每帧只提取几个图标：桌面项很多时不会一上来卡住整个界面。"""
        todo = self._icon_queue
        if not todo:
            self._icon_job = None
            return
        for _ in range(ICONS_PER_TICK):
            if not todo:
                break
            path, size, setter = todo.pop(0)
            photo = make_photo(icon_png(path, size), self._photos, master=self)
            if photo is not None:
                setter(photo)
        self._icon_job = self.after(1, self._pump_icons)

    def _on_tile_click(self, event, path):
        """左键：Ctrl / Shift 是框选，平时直接打开（有选中时改为增减选择）。"""
        state = getattr(event, "state", 0)
        if state & 0x0004:                       # Control
            self._toggle_select(path)
        elif state & 0x0001:                     # Shift
            self._range_select(path)
        elif self.selected:
            self._toggle_select(path)
        else:
            open_target(path)

    # ---- 动作 ----
    def _open_category(self, category):
        items = [i for i in self.items if i.category == category]
        CategoryWindow(self.app, category, items, self.cfg,
                       on_change=lambda: self.refresh(rescan=False), theme=self.C)

    def _assign(self, path, category):
        self._snapshot([path])
        self.cfg.assign(path, category)
        self._drop_from_selection(path)
        self.refresh(rescan=False)
        self._update_selbar()

    def _unassign(self, path):
        self._snapshot([path])
        self.cfg.unassign(path)
        self._drop_from_selection(path)
        self.refresh(rescan=False)
        self._update_selbar()

    # ---- 分类增删改：统一走 gui/category_ops 的公共层 ----
    def _add_category(self):
        if category_ops.create_category(self.cfg, self.app) is not None:
            self.refresh(rescan=False)

    def _rename_category(self, category):
        if category_ops.rename_category(self.cfg, category, self.app) is not None:
            self.refresh(rescan=False)

    def _delete_category(self, category):
        if category_ops.delete_category(self.cfg, category, self.app):
            self.refresh(rescan=False)

    def _manage_categories(self):
        """分类管理器（弹窗）：新建 / 重命名 / 删除。"""
        c = self.C
        win = tk.Toplevel(self.app)
        win.title("管理分类")
        win.transient(self.app)
        win.withdraw()          # 先藏，行数 / 按钮都摆好再露面（不闪、不跳位）
        center_window(win, px(330), px(380), self.app)
        win.configure(bg=c["dialog_bg"])
        win.resizable(False, False)

        dialog_header(win, c, "管理分类")
        top = tk.Frame(win, bg=c["dialog_bg"])
        top.pack(fill="both", expand=True, padx=SP["xl"],
                 pady=(SP["xs"], SP["none"]))

        body = tk.Frame(top, bg=c["dialog_bg"])
        body.pack(fill="both", expand=True, pady=SP["sm"])
        scroll = tk.Scrollbar(body)
        scroll.pack(side="right", fill="y")
        lst = tk.Listbox(body, font=font(FS["sm"]), relief="solid",
                         bd=1, activestyle="none", height=10,
                         bg=c["panel_bg"], fg=c["text"],
                         selectbackground=c["list_sel"],
                         selectforeground=c["text"],
                         highlightthickness=0, yscrollcommand=scroll.set)
        lst.pack(side="left", fill="both", expand=True)
        scroll.config(command=lst.yview)

        def count_of(cat):
            # 与首页磁贴、分类页共用 category_counts，避免「分类弹窗数原值、
            # 首页按扫描解析」两边打架
            return self.cfg.category_counts(self.items).get(cat, 0)

        def reload(keep=None):
            lst.delete(0, "end")
            for cat in self.cfg.categories:
                lst.insert("end", f"{cat}  ({count_of(cat)})")
            if keep is not None and keep < lst.size():
                lst.selection_set(keep)
                lst.see(keep)

        def selected():
            sel = lst.curselection()
            return self.cfg.categories[sel[0]] if sel else None

        def do_add():
            name = category_ops.create_category(self.cfg, win)
            if name is None:
                return
            reload(self.cfg.categories.index(name))
            self.refresh(rescan=False)

        def do_rename():
            old = selected()
            if old is None:
                messagebox.showinfo("提示", "请先选择一个分类", parent=win)
                return
            new = category_ops.rename_category(self.cfg, old, win)
            if new is None:
                return
            reload(self.cfg.categories.index(new))
            self.refresh(rescan=False)

        def do_delete():
            cat = selected()
            if cat is None:
                messagebox.showinfo("提示", "请先选择一个分类", parent=win)
                return
            if category_ops.delete_category(self.cfg, cat, win):
                reload()
                self.refresh(rescan=False)

        bar = tk.Frame(win, bg=c["dialog_bg"])
        bar.pack(fill="x", padx=SP["md"], pady=SP["sm"])
        for icon, text, cmd, style in (
                ("folder", "新建", do_add, "primary"),
                ("gear", "重命名", do_rename, None),
                ("close", "删除", do_delete, "danger")):
            ModernButton(bar, text=text, command=cmd, c=c, icon=icon,
                         primary=style == "primary",
                         danger=style == "danger").pack(side="left",
                                                        padx=SP["xs"])
        ModernButton(bar, text="关闭", command=win.destroy, c=c,
                     ).pack(side="right")

        lst.bind("<Double-Button-1>", lambda e: do_rename())
        reload()
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.deiconify()
        win.grab_set()          # 必须在映射之后，否则 not viewable

    def _open_desktop(self):
        open_target(get_desktop_paths()[0])


# ======================================================================
# 2. 分类页：分类卡片管理
# ======================================================================
# 分类卡左侧缩略图：48 的槽放一个 28 的代表图标，四周各留 10 的呼吸位
#（原来 4 个 20px 图标以 2px 间距塞满整个槽）。都过 px()，高 DPI 下跟着字号一起长。
THUMB = px(48)
THUMB_ICON = px(28)
THUMB_TRIES = 4             # 最多试几个候选图标，找第一个在槽底色上看得清的
THUMB_MIN_CONTRAST = 1.35   # 再低就等于没画：纯白线稿图标在白底上只有 1.15


def thumb_candidate(items, plate: str, size: int):
    """挑一个在缩略图底色上看得清的代表图标；一个都不行返回 None。

    白底应用（纯白线条 + 透明背景，ChatGPT 是典型）画进浅色卡片，位置和
    尺寸都对，但整块看不见，只剩一个空槽。以前四个图标挤在一起时它只是
    糊在色斑里看不出来；现在缩略图只放一个，选中谁就得保证谁看得见，
    所以按「图标平均亮度 vs 槽底色」的对比度筛一遍，跳过看不见的。
    """
    pl = elevation.luminance(plate)
    for item in items[:THUMB_TRIES]:
        lum = icon_luminance(item.path, size)
        if lum is None:                     # 取不到图标：换下一个候选
            continue
        hi, lo = max(lum, pl), min(lum, pl)
        if (hi + 0.05) / (lo + 0.05) >= THUMB_MIN_CONTRAST:
            return item
    return None


class CategoriesPage(BasePage):
    key = "categories"
    title = "分类管理"

    def _build(self):
        c = self.C
        self._toolbar([("folder", "新建分类", self._add),
                       ("refresh", "刷新", self.refresh)], primary="新建分类")
        self.body = self._scroll_body().body
        self.refresh()

    def refresh(self):
        c = self.C
        for w in self.body.winfo_children():
            w.destroy()
        self._photos = []
        self.items = scan_desktop()
        for item in self.items:
            item.category = self.cfg.get_category(item.path, item.name)

        if not self.cfg.categories:
            tk.Label(self.body, text="暂无分类",
                     bg=c["app_bg"], fg=c["text_muted"],
                     font=font(FS["sm"])).pack(pady=SP["xxl"])
            self.app.update_topbar("暂无分类", source=self)
            return

        for cat in self.cfg.categories:
            self._card(cat)
        self.app.update_topbar(f"{len(self.cfg.categories)} 个分类 · "
                               f"{len(self.items)} 个桌面项目", source=self)

    def _card(self, category):
        c = self.C
        inner = [i for i in self.items if i.category == category]
        # 卡片描边用 border（管边界）而不是 divider（管分隔）：后者 1.18:1
        # 只够画一条线，撑不起一张卡片的外轮廓
        holder, card = elevation.card(
            self.body, c, level="sm", fill=c["card_bg"], border=c["border"],
            padx=SP["md"], pady=SP["md"])
        holder.pack(fill="x")

        # 左侧缩略图：一个代表图标，不再是 2×2 塞四个。
        # 旧写法把 4 个 20px 图标以 2px 间距码进 48px 的槽里：四张彩色图标
        # 连成一整块色斑，缩到正常看屏幕的距离，既认不出是哪几个应用，
        # 也没有一点留白；十几张分类卡排下来，左边缘像一条花的噪点带。
        # 缩略图只需要回答「这是哪一类」，数量由标题旁的「N 项」说，
        # 一件活儿交给一个元素，两边都不挤。
        pv = tk.Canvas(card, width=THUMB, height=THUMB, bg=c["card_bg"],
                       highlightthickness=0)
        pv.pack(side="left", padx=(SP["none"], SP["md"]))
        # 底色用 subtle：浅色下比卡片低一档、深色下比卡片深一档，和首页
        # 磁贴的图标槽同一个令牌；用 folder_panel 的话在浅色主题里等于
        # 白底画白框，只剩一圈描边浮在那儿
        plate = c["subtle"]
        # 圆角底板走 plate_photo（有抗锯齿）而不是 create_polygon：多边形
        # 的圆角是一节一节的台阶，紧挨着卡片那张精修圆角一眼看出差别。
        # 同尺寸同色共用一张缓存图，一页几个卡片只渲染一次。
        img = elevation.plate_photo(pv, THUMB, THUMB, RADIUS["md"], 1,
                                    "#000000", 0, plate, plate, 0, 0, 0)
        if img is not None:
            pv.create_image(0, 0, image=img, anchor="nw")
        else:
            rounded_rect(pv, 0, 0, THUMB - 1, THUMB - 1, r=RADIUS["md"],
                         fill=plate, outline=c["divider"])
        pick = thumb_candidate(inner, plate, THUMB_ICON)
        hero = (make_photo(icon_png(pick.path, THUMB_ICON), self._photos,
                           master=pv)
                if pick is not None else None)
        if hero:
            pv.create_image(THUMB / 2.0, THUMB / 2.0, image=hero)
        else:
            # 空分类 / 没有看得清的图标：线性文件夹，和工具栏、侧栏同一套图标语言
            draw_icon(pv, "folder", THUMB_ICON, c["text_muted"],
                      ox=(THUMB - THUMB_ICON) / 2.0,
                      oy=(THUMB - THUMB_ICON) / 2.0, clear=False)

        mid = tk.Frame(card, bg=c["card_bg"])
        mid.pack(side="left", fill="both", expand=True)
        head = tk.Frame(mid, bg=c["card_bg"])
        head.pack(fill="x")
        f_title = font(FS["md"], "bold")
        f_count = font(FS["xs"])
        tk.Label(head, text=f"📁 {category}", bg=c["card_bg"], fg=c["text"],
                 font=f_title, anchor="w").pack(side="left")
        # 项目数接手被删掉的那三个小图标的信息：数字比图标更适合逐行扫读，
        # 也不会因为分类里有几个白底图标就在深色主题里炸出一片亮点。
        # 顶部对齐再补「两个字号 ascent 之差」= 落在同一条基线上；直接
        # 底部对齐的话小字会浮高 3px（12pt 与 10pt 的下沉量不一样）
        top = max(0, tkfont.Font(font=f_title).metrics("ascent")
                  - tkfont.Font(font=f_count).metrics("ascent"))
        tk.Label(head, text=f"{len(inner)} 项", bg=c["card_bg"],
                 fg=c["text_muted"], font=f_count, anchor="w").pack(
                     side="left", anchor="n", padx=(SP["sm"], 0),
                     pady=(top, 0))
        # 项目名摘要：整名优先，放不下的折成「等 N 项」，全行最多一处省略号。
        # 旧写法是短名字（按字数砍 10 个字）→ 拼起来 → wraplength 折行，
        # 折出来的第二行再被卡片高度裁掉，一行里三层截断。
        # 也不再用 wraplength：折行会让「一句话」变成「半句话 + 半句话」。
        names = [i.display_name for i in inner]
        names_lab = tk.Label(mid, text="、".join(names) if names else "（空分类）",
                             bg=c["card_bg"], fg=c["sidebar_muted"],
                             font=font(FS["xs"]), anchor="w", justify="left")
        names_lab.pack(fill="x")
        # 右边有按钮，文字不能撑开卡片：按标签真实宽度重排，超出用「等 N 项」
        fit_name_line(names_lab, names, pad=SP["sm"])

        self._card_buttons(card, (
            ("打开", lambda: self._open(category), True),
            ("重命名", lambda: self._rename(category)),
            ("删除", lambda: self._delete(category), "danger"),
        ))

    def _open(self, category):
        items = [i for i in self.items if i.category == category]
        CategoryWindow(self.app, category, items, self.cfg,
                       on_change=self.refresh, theme=self.C)

    def _add(self):
        if category_ops.create_category(self.cfg, self.app) is not None:
            self.refresh()

    def _rename(self, old):
        if category_ops.rename_category(self.cfg, old, self.app) is not None:
            self.refresh()

    def _delete(self, category):
        if category_ops.delete_category(self.cfg, category, self.app):
            self.refresh()


# ======================================================================
# 3. 统计页
# ======================================================================
def _shares(values, total):
    """把各项数量换算成整数百分比，且合计正好 100（最大余数法）。

    逐个 round 的话 1/3 三个项会显示 33+33+33=99，读者对着合计核对时会以为
    数据丢了；最大余数法把余下的 1 个点补给小数部分最大的那项。
    """
    if total <= 0 or not values:
        return [0] * len(values)
    raw = [v * 100.0 / total for v in values]
    out = [int(x) for x in raw]
    left = 100 - sum(out)
    if left > 0:
        order = sorted(range(len(raw)), key=lambda i: raw[i] - out[i],
                       reverse=True)
        for i in order[:left]:
            out[i] += 1
    return out


def _alive(*widgets):
    """动画回调里判活：这一页可能已经被重建或销毁，标签会先一步消失。

    destroy 之后 `winfo_exists()` 抛 TclError（invalid command name），
    所以判断本身也要包起来——否则「保护」自己就成了新的崩溃点。
    """
    try:
        return all(w.winfo_exists() for w in widgets)
    except tk.TclError:
        return False


class StatsPage(BasePage):
    key = "stats"
    title = "数据统计"
    # 名称列上限（约 8 个汉字）：分类名是用户自己起的，长的能写一整句。
    # 不封顶的话一个长名会把轨道推到屏幕中间，十几行的条全都不一样长。
    NAME_CAP = px(120)

    def _build(self):
        # 手动刷新（工具栏那颗）算显式动作：数据没变也让人看见它重算了一遍
        self._toolbar([("refresh", "刷新", lambda: self.refresh(animate=True))])
        self.body = self._scroll_body().body
        self._bars = []
        self._sig = None        # 上一次「真正显示出来」的数据签名
        self._anim = False
        self.refresh()

    def on_hide(self):
        # 页面切走时 after 还在队列里：画布一会儿就被 destroy，回调再去画
        # 会抛 TclError；先取消，比在每个回调里 try 更干净
        cancel_bar_animations(self._bars)

    def _animated(self):
        """只有当前页才播入场动画：_build 阶段页面还没上屏，宽度是 1。"""
        return getattr(self.app, "current_page", None) is self

    def refresh(self, animate=None):
        """重建整页。animate=None 自动判断，True 强制播，False 强制不播。

        自动判断看的是「数据签名」：本页每次切回来都会重建，数据一个字没变
        还照播一遍 1s，就等于每次点导航都交一次动画税。签名只取会动的那几
        项（总数 / 已归类 / 各分类计数 / 三种类型计数），专注与计划那几块
        不在其中——它们变了也不影响这一页的主叙事，没必要为它们重播。
        """
        c = self.C
        cancel_bar_animations(self._bars)
        self._bars = []
        for w in self.body.winfo_children():
            w.destroy()
        items = scan_desktop()
        self.cfg.migrate_assignments(items)
        self.cfg.reconcile_assignments(items)
        for i in items:
            i.category = self.cfg.get_category(i.path, i.name)
        # 分类计数的唯一事实来源
        counts = self.cfg.category_counts(items)
        done = sum(counts.values())
        total = len(items)
        kind_counts = [(k, sum(1 for i in items if i.kind == k))
                       for k in ("shortcut", "dir", "file")]

        sig = (total, done, tuple(sorted(counts.items())), tuple(kind_counts))
        showing = self._animated()
        changed = sig != self._sig
        if showing:
            self._sig = sig      # 只记真的显示过的数据，构造期那次不算
        self._anim = bool(total) and showing and (changed or animate is True)
        animated = self._anim

        # 概览：一张卡把「整理进度」讲完
        #
        # 原先是 4 张等分整宽的 KPI 卡（桌面项目 / 已归类 / 未归类 / 分类数）。
        # 两个问题叠在一起：① grid weight=1 让每张卡各吃 1/4 屏宽，一个两三位
        # 数飘在 250px 的空卡正中，四周全是死白；② 那 4 个数字下面「分类分布」
        # 逐行又各说一遍，同一批数据在首屏出现两次，而且 4 个数字权重相等，
        # 读者不知道先看哪个。
        #
        # 改成一张「进度」主卡：完成率是唯一的主角（28pt 强调色 + 进度条），
        # 分母以小字贴在旁边；分类 / 类型的分项数字只留在下面的条形图里。
        rate = (done / float(total)) if total else 0.0
        holder, card = elevation.card(
            self.body, c, level="sm", fill=c["card"], border=c["border"],
            padx=SP["lg"], pady=SP["md"])
        holder.pack(fill="x")
        tk.Label(card, text="整理进度", bg=c["card"], fg=c["text_3"],
                 font=font(FS["xs"]), anchor="w").pack(fill="x")
        num_row = tk.Frame(card, bg=c["card"])
        num_row.pack(fill="x", pady=(SP["none"], SP["sm"]))
        f_hero = tkfont.Font(font=font(FS["hero"], "bold"))
        f_sm = tkfont.Font(font=font(FS["sm"]))
        # 28pt 与 11pt 的 descent 不一样，直接 side="left" 是「垂直居中」：
        # 小字会浮在大字基线上方 9px。按 ascent 之差补 padding 才落在同一条线
        lift = max(0, f_hero.metrics("ascent") - f_sm.metrics("ascent"))

        # 大卡上的数字跟着条一起「数」上去：只让条慢慢长、数字一上来就是
        # 终值，等于先给结论再补过程，看不出在算。不播动画时（构造、换主题
        # 重排、数据没变的二次进入）k0 直接取 1，就是终值，不会停在半路。
        k0 = 0.0 if animated else 1.0

        # 百分比留一个固定宽度的槽：28pt 的 "0%" 和 "100%" 差 30 多像素，
        # 不留槽的话右边「已归类 N / M 项」会在数这一秒里被一路推着走，
        # 看着就像页面在抖。左对齐 + 定宽 = 左边缘钉死，数字往右长。
        pct_w = f_hero.measure("100%") + px(2)
        pct_slot = tk.Frame(num_row, bg=c["card"], width=pct_w,
                            height=f_hero.metrics("linespace"))
        pct_slot.pack(side="left", anchor="n")
        pct_slot.pack_propagate(False)
        rate_lab = tk.Label(pct_slot,
                            text=(f"{rate * 100 * k0:.0f}%" if total else "—"),
                            bg=c["card"],
                            fg=c["accent"] if total else c["text_3"],
                            font=font(FS["hero"], "bold"), anchor="w",
                            bd=0, padx=SP["none"])
        rate_lab.pack(fill="both", expand=True)
        done_lab = tk.Label(num_row,
                            text=(f"已归类 {int(done * k0 + 0.5)} / {total} 项"
                                  if total else "桌面暂无项目"),
                            bg=c["card"], fg=c["text_3"], font=font(FS["sm"]),
                            anchor="w")
        done_lab.pack(side="left", anchor="n",
                      padx=(SP["sm"], SP["none"]), pady=(lift, 0))
        # 「全部归类完毕」是数完才该出现的评语：先建好、留空，等 k 到 1 再写。
        # 一开始就写上去，会和「0%」并排自相矛盾。
        all_lab = None
        if total and done >= total:
            all_lab = tk.Label(num_row,
                               text=("· 全部归类完毕" if k0 >= 1.0 else ""),
                               bg=c["card"], fg=c["ok"], font=font(FS["sm"]),
                               anchor="w")
            all_lab.pack(side="left", anchor="n",
                         padx=(SP["xs"], SP["none"]), pady=(lift, 0))

        def tick(k):
            """条走到哪儿，数字数到哪儿（同一个时钟，保证不会错位）。"""
            if not _alive(rate_lab, done_lab):
                return
            rate_lab.config(text=f"{rate * 100 * k:.0f}%")
            done_lab.config(text=f"已归类 {int(done * k + 0.5)} / {total} 项")
            if all_lab is not None and k >= 1.0:
                all_lab.config(text="· 全部归类完毕")

        if total:
            bar_row = tk.Frame(card, bg=c["card"])
            bar_row.pack(fill="x", pady=(SP["none"], SP["xs"]))
            # 大卡这条跑 1000ms，比下面各行的轨道（620ms）慢一档：它带着
            # 28pt 的大数字一起数，收尾要落在最后一行长完之后一点，整页
            # 有个「先算完总数、再铺明细」的顺序，而不是同时停住。
            stat_bar(bar_row, rate, c, width=px(240), stretch=True,
                     padx=SP["none"], animate=animated,
                     anim_sink=self._bars, anim_ms=1000, on_progress=tick)
        # 0 项时不再补一句「放点东西到桌面…」：紧接着的分布区本来就会为空，
        # 概览卡已经把「桌面暂无项目」说清楚了，再写一行反而像引导文案。

        # 先把数据算清楚，再定列宽：0 项的分类不会出现在行里（折成脚注），
        # 若还按它的名字去撑名称列，一条从没显示过的长名字就能推歪整页
        cats, shown, empty, un, shares = [], [], [], 0, []
        kinds, shown_k, empty_k = [], [], []
        if total:
            cats = [(cat, counts.get(cat, 0)) for cat in self.cfg.categories]
            cats.sort(key=lambda kv: (-kv[1], kv[0]))     # 占比降序，同数按名字
            shown = [(n, v) for n, v in cats if v]
            empty = [n for n, v in cats if not v]
            un = total - done
            shares = _shares([v for _, v in shown] + ([un] if un else []), total)
            kinds = [(KIND_LABEL.get(k, k), v) for k, v in kind_counts]
            shown_k = [(n, v) for n, v in kinds if v]
            empty_k = [n for n, v in kinds if not v]

        # 一张全局网格装下所有分布行：每个 section 各自 grid 的话，各表的
        # 名称列宽不一样，条就从不同的 x 起跑，「对齐」只剩口头上的。
        # 左右各缩进「阴影余量 + 卡片内边距」：开头和结尾都落在概览卡的
        # 文字边缘上，而不是贴着滚动区的边跑
        gutter = elevation.MARGIN + SP["lg"]
        self._table = tk.Frame(self.body, bg=c["app_bg"])
        self._table.pack(fill="x", padx=(gutter, gutter))
        table = self._table
        names = ([n for n, _ in shown] + [n for n, _ in shown_k]
                 + (["未归类"] if un else []))
        widest = max([f_sm.measure(n) for n in names] + [px(48)])
        self._name_w = max(px(48), min(widest + px(4), self.NAME_CAP))
        self._count_w = f_sm.measure("999 项") + px(6)
        self._pct_w = f_sm.measure("100%") + px(2)
        table.grid_columnconfigure(0, minsize=self._name_w)
        table.grid_columnconfigure(1, weight=1)     # 轨道吃掉剩余宽度
        table.grid_columnconfigure(2, minsize=self._count_w)
        table.grid_columnconfigure(3, minsize=self._pct_w)
        self._row_i = 0

        # 分类 / 类型分布：空桌面时整块跳过——概览卡已经说过「桌面是空的」
        if total:
            self._section("分类分布")
            for (cat, n), pct in zip(shown, shares):
                self._row(cat, n, total, pct)
            if un:
                # 未归类排在最后一名，但它不是一个「分类」而是待办：给警示色，
                # 并且永远不和别的分类抢排序位置
                self._row("未归类", un, total, shares[-1], tone="warn")
            if empty:
                self._footnote(self._empty_note(empty, "空分类"))

            self._section("类型分布")
            for (name, n), pct in zip(shown_k,
                                      _shares([v for _, v in shown_k], total)):
                self._row(name, n, total, pct)
            if empty_k:
                self._footnote("、".join(f"{n} 0 项" for n in empty_k))

        # 专注与计划：换掉条形语言
        #
        # 原来「计划完成 2 项 · 50%」和桌面占比共用一根刻度：分母是 4 个计划，
        # 不是 26 个桌面项，两个 50% 在同一条轨道上根本不是一回事。这里改成
        # 三个并排的数字块——只陈述数值，不暗示它们和上面的占比同类。
        self._section("专注与计划")
        st = self.cfg.get_setting("pomo_stats") or {}
        if not isinstance(st, dict):
            st = {}
        try:
            sessions = int(st.get("sessions") or 0)
            focus_min = int(st.get("focus_minutes") or 0)
        except (TypeError, ValueError):
            sessions, focus_min = 0, 0
        metrics = []
        if sessions or focus_min:
            hh, mm = divmod(max(0, focus_min), 60)
            metrics.append((f"{sessions} 轮", "番茄轮数"))
            metrics.append((f"{hh} 小时 {mm} 分", "累计专注"))
        plans = self.cfg.plans
        if plans:
            done_plans = sum(1 for p in plans if p.get("done"))
            metrics.append((f"{done_plans} / {len(plans)}", "计划完成"))
        if metrics:
            self._metrics(metrics)
        else:
            self._hint("clock", "暂无专注记录")

        # 滚动到底别再贴着窗口下沿收尾（原来只剩 8px）
        tk.Frame(self.body, height=SP["lg"], bg=c["app_bg"]).pack(fill="x")

        self._play_bars()
        self.app.update_topbar(f"已归类 {done}/{total} 项" if total
                               else "暂无桌面项目", source=self)

    def _play_bars(self):
        if not self._bars:
            return
        if self._anim:
            play_bar_animations(self._bars)
        else:
            for cv in self._bars:          # 兜底：登记了却不该动，直接画满
                try:
                    cv._bar_paint_full()
                    cv._bar_done = True
                except tk.TclError:
                    pass

    def _section(self, text):
        c = self.C
        tk.Label(self._table, text=text, bg=c["app_bg"], fg=c["text_3"],
                 font=font(FS["md"], "bold"), anchor="w").grid(
            row=self._row_i, column=0, columnspan=4, sticky="w",
            pady=(SP["lg"] if self._row_i == 0 else SP["xl"], SP["md"]))
        self._row_i += 1

    def _row(self, name, n, total, pct=None, tone=None):
        """一行分布：名称 / 轨道 / 数量 / 占比，四列共用页级网格。

        旧写法是「定宽 width=12 的名称 + pack expand 的条 + 紧跟其后的
        文字」：轨道有多长取决于右边那段文字多宽，于是 42% 的条比 35% 的短
        16px，条右端落在三个位置，数值列跟着左右跳。分列之后轨道的左右端
        都是同一条竖线，条长才真的可比。
        """
        c = self.C
        f = tkfont.Font(font=font(FS["sm"]))
        gap = (SP["none"], SP["xs"])      # 行距挂在每个格子上：Tk 的 grid 没有
        # 行间 pady（-pad 只收单个距离，会上下都撑开），四格统一挂同样的
        # padding 才能保证行高一致、文字与轨道在同一条水平线上
        label = tk.Label(self._table, text=fit_text(name, f, self._name_w - px(2)),
                         bg=c["app_bg"],
                         fg=c["warn"] if tone == "warn" else c["text"],
                         font=font(FS["sm"]), anchor="w")
        label.grid(row=self._row_i, column=0, sticky="w", pady=gap)
        p = pct if pct is not None else (int(round(n * 100.0 / total))
                                         if total else 0)
        # 数字和轨道走同一个时钟：条长到一半，右边的「项 / 百分比」也该是
        # 一半。两列都是右对齐 + 定宽（grid minsize 撑住），位数从 1 位变 2
        # 位时右端不动，所以数数不会把这四列挤歪。
        k0 = 0.0 if self._anim else 1.0
        count_lab = tk.Label(self._table, text=f"{int(n * k0 + 0.5)} 项",
                             bg=c["app_bg"], fg=c["text_3"],
                             font=font(FS["sm"]), anchor="e")
        count_lab.grid(row=self._row_i, column=2, sticky="e", pady=gap)
        pct_lab = tk.Label(self._table, text=f"{int(p * k0 + 0.5)}%",
                           bg=c["app_bg"],
                           fg=c["text"] if n else c["text_muted"],
                           font=font(FS["sm"]), anchor="e")
        pct_lab.grid(row=self._row_i, column=3, sticky="e",
                     padx=(SP["sm"], SP["none"]), pady=gap)

        def tick(k, n=n, p=p, count_lab=count_lab, pct_lab=pct_lab):
            if not _alive(count_lab, pct_lab):
                return
            count_lab.config(text=f"{int(n * k + 0.5)} 项")
            pct_lab.config(text=f"{int(p * k + 0.5)}%")

        stat_bar(self._table, (n / total) if total else 0, c, width=px(120),
                 stretch=True,
                 grid_opts=dict(row=self._row_i, column=1, sticky="ew",
                                padx=(SP["md"], SP["lg"]), pady=gap),
                 tone=tone, animate=self._anim, anim_sink=self._bars,
                 on_progress=tick)
        self._row_i += 1

    def _footnote(self, text):
        c = self.C
        tk.Label(self._table, text=text, bg=c["app_bg"], fg=c["text_muted"],
                 font=font(FS["xs"]), anchor="w").grid(
            row=self._row_i, column=0, columnspan=4, sticky="w",
            pady=(SP["xs"], SP["none"]))
        self._row_i += 1

    @staticmethod
    def _empty_note(names, label):
        """0 值的行不占表格行，折成一句脚注：全列出来就太长，取前三个。"""
        head = "、".join(names[:3])
        if len(names) > 3:
            head += f" 等 {len(names)} 个"
        return f"{label} {len(names)} 个：{head}"

    def _metrics(self, items):
        """并排数字块：值在上、说明在下，等分列宽。"""
        c = self.C
        box = tk.Frame(self._table, bg=c["app_bg"])
        box.grid(row=self._row_i, column=0, columnspan=4, sticky="ew",
                 pady=(SP["xs"], SP["none"]))
        self._row_i += 1
        for i, (val, label) in enumerate(items):
            box.grid_columnconfigure(i, weight=1)
            cell = tk.Frame(box, bg=c["app_bg"])
            cell.grid(row=0, column=i, sticky="w")
            tk.Label(cell, text=val, bg=c["app_bg"], fg=c["text"],
                     font=font(FS["lg"], "bold"), anchor="w").pack(fill="x")
            tk.Label(cell, text=label, bg=c["app_bg"], fg=c["text_muted"],
                     font=font(FS["xs"]), anchor="w").pack(fill="x")

    def _hint(self, icon, text):
        c = self.C
        row = tk.Frame(self._table, bg=c["app_bg"])
        row.grid(row=self._row_i, column=0, columnspan=4, sticky="w",
                 pady=(SP["xs"], SP["none"]))
        self._row_i += 1
        size = px(16)
        cv = tk.Canvas(row, width=size, height=size, bg=c["app_bg"],
                       highlightthickness=0)
        cv.pack(side="left", padx=(SP["none"], SP["sm"]))
        draw_icon(cv, icon, size, c["text_muted"], ox=0, oy=0, clear=False)
        tk.Label(row, text=text, bg=c["app_bg"], fg=c["text_muted"],
                 font=font(FS["sm"])).pack(side="left")


# ======================================================================
# 4. 时间管理：日程计划 + 倒数日
# ======================================================================
class CountdownDialog(tk.Toplevel):
    """新建 / 编辑一条倒计时的弹窗。"""

    WIDTH, HEIGHT = px(430), px(330)

    def __init__(self, master, theme, item=None, on_save=None):
        super().__init__(master)
        c = theme
        self.C = c
        self.item = item or {}
        self.on_save = on_save
        self.title("编辑倒计时" if item else "新建倒计时")
        self.withdraw()         # 先藏：表单摆好再露面，避免默认小窗闪一下再跳位
        center_window(self, self.WIDTH, self.HEIGHT, master)
        self.configure(bg=c["dialog_bg"])
        self.transient(master)

        dialog_header(self, c, self.title())

        form = tk.Frame(self, bg=c["dialog_bg"])
        form.pack(fill="x", padx=SP["xl"])

        self.var_title = tk.StringVar(value=self.item.get("title", ""))
        self.var_date = tk.StringVar(
            value=self.item.get("date") or cd.fmt_date(cd.today()))
        self.var_note = tk.StringVar(value=self.item.get("note", ""))
        self.var_repeat = tk.BooleanVar(value=bool(self.item.get("repeat")))

        self._row(form, "标题", self.var_title, 0)
        self._date_row(form, 1)
        self._row(form, "备注", self.var_note, 3)

        RoundedCheck(self, c, text="每年循环（生日 / 纪念日）",
                     variable=self.var_repeat,
                     bg=c["dialog_bg"]).pack(anchor="w", padx=SP["xl"],
                                             pady=(SP["sm"], SP["none"]))

        btns = tk.Frame(self, bg=c["dialog_bg"])
        btns.pack(pady=SP["lg"])
        ModernButton(btns, text="保存", command=self._save, c=c, primary=True,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])
        ModernButton(btns, text="取消", command=self.destroy, c=c,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])

        self.bind("<Return>", lambda e: self._save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.deiconify()
        self.grab_set()         # 必须在映射之后，否则 not viewable

    def _row(self, parent, label, var, row):
        c = self.C
        tk.Label(parent, text=label, width=5, anchor="w",
                 bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=row, column=0, pady=SP["sm"])
        tk.Entry(parent, textvariable=var, width=28,
                 font=font(FS["md"]), relief="flat",
                 bg=c["panel_bg"], fg=c["text"],
                 insertbackground=c["text"],
                 highlightthickness=1,
                 highlightbackground=c["divider"]).grid(
            row=row, column=1, sticky="ew", pady=SP["sm"], padx=(SP["sm"], SP["none"]))
        parent.grid_columnconfigure(1, weight=1)

    def _date_row(self, parent, row):
        """日期改为年 / 月 / 日三个滚轮（Spinbox），天数上限随年月自动调整。"""
        c = self.C
        tk.Label(parent, text="日期", width=5, anchor="w",
                 bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=row, column=0, pady=SP["sm"])
        cell = tk.Frame(parent, bg=c["dialog_bg"])
        cell.grid(row=row, column=1, sticky="ew", pady=SP["sm"], padx=(SP["sm"], SP["none"]))

        today = cd.today()
        cur = cd.parse_date(self.item.get("date")) or today
        lo_year = min(1970, cur.year)

        kw = dict(font=font(FS["md"]), width=5, justify="center",
                  relief="flat", bd=0, bg=c["panel_bg"], fg=c["text"],
                  buttonbackground=c["panel_bg"],
                  insertbackground=c["text"],
                  highlightthickness=1,
                  highlightbackground=c["divider"],
                  highlightcolor=c["accent"])

        self.var_y = tk.StringVar(value=str(cur.year))
        self.var_m = tk.StringVar(value=str(cur.month))
        self.var_d = tk.StringVar(value=str(cur.day))
        self.spin_y = tk.Spinbox(cell, from_=lo_year, to=today.year + 60,
                                 textvariable=self.var_y, **kw)
        self.spin_m = tk.Spinbox(cell, from_=1, to=12, wrap=True,
                                 textvariable=self.var_m, **kw)
        self.spin_d = tk.Spinbox(cell, from_=1, to=31, wrap=True,
                                 textvariable=self.var_d, **kw)
        # 三个滚轮都建好后才挂监听，否则构造 spinbox 时会提前触发回调
        for v in (self.var_y, self.var_m, self.var_d):
            v.trace_add("write", self._sync_date)

        self.spin_y.pack(side="left")
        tk.Label(cell, text="年", bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left", padx=(SP["xs"], SP["sm"]))
        self.spin_m.pack(side="left")
        tk.Label(cell, text="月", bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left", padx=(SP["xs"], SP["sm"]))
        self.spin_d.pack(side="left")
        tk.Label(cell, text="日", bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left", padx=(SP["xs"], SP["sm"]))

        tk.Button(cell, text="今天", font=font(FS["xs"]),
                  relief="flat", bg=c["panel_bg"], fg=c["sidebar_muted"],
                  activebackground=c["panel_active"], bd=0, padx=SP["sm"], pady=SP["xs"],
                  command=self._set_today).pack(side="left")

        self._week_label = tk.Label(parent, text="", bg=c["dialog_bg"],
                                    fg=c["sidebar_muted"],
                                    font=font(FS["xs"]))
        self._week_label.grid(row=row + 1, column=1, sticky="w", padx=(SP["sm"], SP["none"]))
        self._sync_date()

    def _set_today(self):
        t = cd.today()
        self.var_y.set(str(t.year))
        self.var_m.set(str(t.month))
        self.var_d.set(str(t.day))

    def _sync_date(self, *_):
        """滚轮变化时重算：天数上限、纠正越界、同步完整日期与星期。"""
        if not hasattr(self, "spin_d"):
            return
        try:
            y = int(float(self.var_y.get()))
            m = int(float(self.var_m.get()))
            d = int(float(self.var_d.get()))
        except (ValueError, tk.TclError):
            return
        try:
            y_max = int(float(self.spin_y.cget("to")))
        except (TypeError, ValueError):
            y_max = 9999
        y = max(1970, min(y_max, y))
        m = max(1, min(12, m))
        last = calendar.monthrange(y, m)[1]
        self.spin_d.config(to=last)
        if d > last:
            d = last
            self.var_d.set(str(d))
        elif d < 1:
            d = 1
            self.var_d.set(str(d))
        try:
            date = dt.date(y, m, d)
        except ValueError:
            return
        self.var_date.set(cd.fmt_date(date))
        self._week_label.config(text=f"{cd.weekday_cn(date)} · 还有 "
                                     f"{cd.days_until(date, cd.today())} 天"
                                     if date > cd.today()
                                     else (cd.weekday_cn(date) + " · 就是今天"
                                           if date == cd.today()
                                           else cd.weekday_cn(date)))

    def _save(self):
        title = self.var_title.get().strip()
        if not title:
            messagebox.showwarning("提示", "请填写倒计时标题", parent=self)
            return
        d = cd.parse_date(self.var_date.get())
        if d is None:
            messagebox.showwarning("提示",
                                   "日期看不懂，请按 2026-12-20 这样的格式填写",
                                   parent=self)
            return
        if self.on_save:
            self.on_save({"title": title, "date": cd.fmt_date(d),
                          "note": self.var_note.get(),
                          "repeat": self.var_repeat.get()})
        self.destroy()


# ---- 日程计划 ----
class PlanDialog(tk.Toplevel):
    """新建 / 编辑一条日程计划的弹窗。

    和倒计时弹窗同构，差别只在两点：
      · 日期可空——勾选「不限定日期」后这条就是随时可做的待办；
      · 不编辑完成状态（完成 / 重做在卡片勾选框上直接点）。
    """

    WIDTH, HEIGHT = px(430), px(380)

    def __init__(self, master, theme, item=None, on_save=None):
        super().__init__(master)
        c = theme
        self.C = c
        self.item = item or {}
        self.on_save = on_save
        self.title("编辑计划" if item else "新建计划")
        self.withdraw()         # 先藏：表单摆好再露面，避免默认小窗闪一下再跳位
        center_window(self, self.WIDTH, self.HEIGHT, master)
        self.configure(bg=c["dialog_bg"])
        self.transient(master)

        dialog_header(self, c, self.title())

        form = tk.Frame(self, bg=c["dialog_bg"])
        form.pack(fill="x", padx=SP["xl"])

        self.var_title = tk.StringVar(value=self.item.get("title", ""))
        self.var_note = tk.StringVar(value=self.item.get("note", ""))
        # 新建默认定在今天（滚轮已就位）；编辑时按原数据（无日期的待办保持勾选）
        self.var_nodate = tk.BooleanVar(
            value=bool(self.item.get("id")) and not bool(self.item.get("date")))

        self._row(form, "内容", self.var_title, 0)
        self._date_row(form, 1)
        self._row(form, "备注", self.var_note, 3)

        RoundedCheck(self, c, text="不限定日期（随时可做的待办）",
                     variable=self.var_nodate, command=self._sync_nodate,
                     bg=c["dialog_bg"]).pack(anchor="w", padx=SP["xl"],
                                             pady=(SP["sm"], SP["none"]))

        btns = tk.Frame(self, bg=c["dialog_bg"])
        btns.pack(pady=SP["lg"])
        ModernButton(btns, text="保存", command=self._save, c=c, primary=True,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])
        ModernButton(btns, text="取消", command=self.destroy, c=c,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])

        self.bind("<Return>", lambda e: self._save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.deiconify()
        self.grab_set()         # 必须在映射之后，否则 not viewable

    # 表单行与倒计时弹窗同款
    def _row(self, parent, label, var, row):
        c = self.C
        tk.Label(parent, text=label, width=5, anchor="w",
                 bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=row, column=0, pady=SP["sm"])
        tk.Entry(parent, textvariable=var,
                 font=font(FS["md"]), relief="flat",
                 bg=c["panel_bg"], fg=c["text"],
                 insertbackground=c["text"],
                 highlightthickness=1,
                 highlightbackground=c["divider"]).grid(
            row=row, column=1, sticky="ew", pady=SP["sm"],
            padx=(SP["sm"], SP["none"]))
        parent.grid_columnconfigure(1, weight=1)

    def _date_row(self, parent, row):
        """年 / 月 / 日滚轮（默认今天或已有日期），实时显示星期与倒计时。"""
        c = self.C
        tk.Label(parent, text="日期", width=5, anchor="w",
                 bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=row, column=0, pady=SP["sm"])
        self._date_cell = tk.Frame(parent, bg=c["dialog_bg"])
        self._date_cell.grid(row=row, column=1, sticky="ew", pady=SP["sm"],
                             padx=(SP["sm"], SP["none"]))

        today = cd.today()
        cur = cd.parse_date(self.item.get("date")) or today

        kw = dict(font=font(FS["md"]), width=5, justify="center",
                  relief="flat", bd=0, bg=c["panel_bg"], fg=c["text"],
                  buttonbackground=c["panel_bg"],
                  insertbackground=c["text"],
                  highlightthickness=1,
                  highlightbackground=c["divider"],
                  highlightcolor=c["accent"])

        self.var_y = tk.StringVar(value=str(cur.year))
        self.var_m = tk.StringVar(value=str(cur.month))
        self.var_d = tk.StringVar(value=str(cur.day))
        self.spin_y = tk.Spinbox(self._date_cell, from_=1970,
                                 to=today.year + 60,
                                 textvariable=self.var_y, **kw)
        self.spin_m = tk.Spinbox(self._date_cell, from_=1, to=12, wrap=True,
                                 textvariable=self.var_m, **kw)
        self.spin_d = tk.Spinbox(self._date_cell, from_=1, to=31, wrap=True,
                                 textvariable=self.var_d, **kw)
        # 三个滚轮都建好后才挂监听，否则构造 spinbox 时会提前触发回调
        for v in (self.var_y, self.var_m, self.var_d):
            v.trace_add("write", self._sync_date)

        self.spin_y.pack(side="left")
        tk.Label(self._date_cell, text="年", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left",
                                          padx=(SP["xs"], SP["sm"]))
        self.spin_m.pack(side="left")
        tk.Label(self._date_cell, text="月", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left",
                                          padx=(SP["xs"], SP["sm"]))
        self.spin_d.pack(side="left")
        tk.Label(self._date_cell, text="日", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left",
                                          padx=(SP["xs"], SP["sm"]))

        self._week_label = tk.Label(parent, text="", bg=c["dialog_bg"],
                                    fg=c["sidebar_muted"],
                                    font=font(FS["xs"]))
        self._week_label.grid(row=row + 1, column=1, sticky="w",
                              padx=(SP["sm"], SP["none"]))
        self._sync_date()
        self._sync_nodate()

    def _sync_nodate(self):
        """「不限定日期」勾选后禁用滚轮并收起星期提示。"""
        state = "disabled" if self.var_nodate.get() else "normal"
        for sp in (self.spin_y, self.spin_m, self.spin_d):
            sp.config(state=state)
        if self.var_nodate.get():
            self._week_label.config(text="不限日期 · 随时可做")
        else:
            self._sync_date()

    def _sync_date(self, *_):
        """滚轮变化时重算：天数上限、纠正越界、同步星期与倒计时文案。"""
        if not hasattr(self, "spin_d"):
            return
        try:
            y = int(float(self.var_y.get()))
            m = int(float(self.var_m.get()))
            d = int(float(self.var_d.get()))
        except (ValueError, tk.TclError):
            return
        try:
            y_max = int(float(self.spin_y.cget("to")))
        except (TypeError, ValueError):
            y_max = 9999
        y = max(1970, min(y_max, y))
        m = max(1, min(12, m))
        last = calendar.monthrange(y, m)[1]
        self.spin_d.config(to=last)
        if d > last:
            d = last
            self.var_d.set(str(d))
        elif d < 1:
            d = 1
            self.var_d.set(str(d))
        try:
            date = dt.date(y, m, d)
        except ValueError:
            return
        self._week_label.config(
            text=f"{cd.weekday_cn(date)} · 还有 "
                 f"{cd.days_until(date, cd.today())} 天"
                 if date > cd.today()
                 else (cd.weekday_cn(date) + " · 就是今天"
                       if date == cd.today()
                       else cd.weekday_cn(date)))

    def _save(self):
        title = self.var_title.get().strip()
        if not title:
            messagebox.showwarning("提示", "请填写计划内容", parent=self)
            return
        if self.var_nodate.get():
            date = ""
        else:
            d = cd.parse_date("-".join((self.var_y.get(),
                                        self.var_m.get(),
                                        self.var_d.get())))
            if d is None:
                messagebox.showwarning("提示", "日期无效，请重新选择",
                                       parent=self)
                return
            date = cd.fmt_date(d)
        if self.on_save:
            self.on_save({"title": title, "date": date,
                          "note": self.var_note.get()})
        self.destroy()


# ---- 番茄钟 ----
POMO_PRESETS = (15, 25, 45, 60, 90)   # 常用专注时长（分钟）


class PomodoroDialog(tk.Toplevel):
    """🍅 番茄钟：自定义专注时长 / 休息时长（滚轮选择）。"""

    W, H = px(400), px(300)

    def __init__(self, master, app, on_start=None):
        super().__init__(master)
        self.app = app
        self.on_start = on_start
        c = self.C = get_theme(getattr(app, "theme_name", DEFAULT_THEME))
        self.title("🍅 番茄钟")
        self.withdraw()         # 先藏：滚轮和按钮摆好再露面（不闪、不跳位）
        center_window(self, self.W, self.H, master)
        self.configure(bg=c["dialog_bg"])
        self.resizable(False, False)

        dialog_header(self, c, "🍅 自定义番茄钟")

        grid = tk.Frame(self, bg=c["dialog_bg"])
        grid.pack(fill="x", padx=SP["xl"], pady=(SP["lg"], SP["sm"]))
        grid.grid_columnconfigure(1, weight=1)

        kw = dict(font=font(FS["md"]), width=5, justify="center",
                  relief="flat", bd=0, bg=c["panel_bg"], fg=c["text"],
                  buttonbackground=c["panel_bg"],
                  insertbackground=c["text"],
                  highlightthickness=1,
                  highlightbackground=c["divider"],
                  highlightcolor=c["accent"])

        tk.Label(grid, text="专注", anchor="w", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=0, column=0, pady=SP["sm"])
        self.spin_focus = tk.Spinbox(grid, from_=app.POMO_MIN, to=app.POMO_MAX,
                                     **kw)
        self.spin_focus.delete(0, "end")
        self.spin_focus.insert(0, str(app.pomo_minutes))
        self.spin_focus.grid(row=0, column=1, sticky="w", padx=(SP["sm"], SP["none"]))
        tk.Label(grid, text="分钟", bg=c["dialog_bg"], fg=c["text"],
                 font=font(FS["sm"])).grid(row=0, column=2,
                                                    sticky="w", padx=SP["sm"])

        tk.Label(grid, text="休息", anchor="w", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["sm"])).grid(row=1, column=0, pady=SP["sm"])
        self.spin_break = tk.Spinbox(grid, from_=app.POMO_MIN, to=app.POMO_MAX,
                                     **kw)
        self.spin_break.delete(0, "end")
        self.spin_break.insert(0, str(app.pomo_break))
        self.spin_break.grid(row=1, column=1, sticky="w", padx=(SP["sm"], SP["none"]))
        tk.Label(grid, text="分钟", bg=c["dialog_bg"], fg=c["text"],
                 font=font(FS["sm"])).grid(row=1, column=2,
                                                    sticky="w", padx=SP["sm"])

        preset = tk.Frame(self, bg=c["dialog_bg"])
        preset.pack(fill="x", padx=SP["xl"], pady=(SP["xs"], SP["sm"]))
        tk.Label(preset, text="常用：", bg=c["dialog_bg"],
                 fg=c["sidebar_muted"],
                 font=font(FS["xs"])).pack(side="left")
        for m in POMO_PRESETS:
            tk.Button(preset, text=f"{m} 分钟", font=font(FS["xs"]),
                      relief="flat", bg=c["panel_bg"], fg=c["text"],
                      activebackground=c["panel_active"], bd=0,
                      padx=SP["sm"], pady=SP["xs"],
                      command=lambda mm=m: self._set_focus(mm)).pack(
                side="left", padx=SP["xs"])

        self.var_remember = tk.BooleanVar(value=True)
        RoundedCheck(self, c, text="记住为默认时长（下次直接开始）",
                     variable=self.var_remember,
                     bg=c["dialog_bg"]).pack(anchor="w", padx=SP["xl"],
                                             pady=(SP["xs"], SP["xs"]))

        btns = tk.Frame(self, bg=c["dialog_bg"])
        btns.pack(pady=(SP["md"], SP["lg"]))
        ModernButton(btns, text="开始专注", command=self._ok, c=c, primary=True,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])
        ModernButton(btns, text="取消", command=self.destroy, c=c,
                     bg=c["dialog_bg"]).pack(side="left", padx=SP["sm"])

        self.deiconify()        # 先露面再抢焦点：未映射的窗口 focus_set 不生效
        self.spin_focus.focus_set()
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        try:
            self.transient(master)
        except tk.TclError:
            pass
        self.grab_set()         # 必须在映射之后，否则 not viewable

    def _set_focus(self, minutes):
        self.spin_focus.delete(0, "end")
        self.spin_focus.insert(0, str(minutes))

    def _read(self, spin, fallback):
        try:
            return max(self.app.POMO_MIN,
                       min(self.app.POMO_MAX, int(float(spin.get()))))
        except (ValueError, tk.TclError):
            return fallback

    def _ok(self):
        minutes = self._read(self.spin_focus, self.app.pomo_minutes)
        rest = self._read(self.spin_break, self.app.pomo_break)
        if self.var_remember.get():
            self.app.set_pomo_minutes(minutes, rest)
        self.destroy()
        if self.on_start is not None:
            self.on_start(minutes, rest)
        else:
            self.app.start_pomodoro(minutes, rest)


class HotkeyDialog(tk.Toplevel):
    """按下组合键即可设定全局热键（Ctrl / Alt / Shift + 任意键）。"""

    W, H = px(380), px(230)

    def __init__(self, master, app, on_save=None):
        super().__init__(master)
        self.app = app
        self.on_save = on_save
        c = self.C = get_theme(getattr(app, "theme_name", DEFAULT_THEME))
        self.mod = int(app.cfg.get_setting(
            "hotkey_mod", hotkey.MOD_CONTROL | hotkey.MOD_ALT) or 0)
        self.vk = int(app.cfg.get_setting("hotkey_vk", ord("M")) or 0)
        self.title("⌨ 设置全局热键")
        self.withdraw()         # 先藏：按键提示和按钮摆好再露面（不闪、不跳位）
        center_window(self, self.W, self.H, master)
        self.configure(bg=c["dialog_bg"])
        self.resizable(False, False)

        dialog_header(self, c, "⌨ 自定义全局热键")

        self.var = tk.StringVar(value=hotkey.combo_text(self.mod, self.vk))
        tk.Label(self, textvariable=self.var,
                 font=("Consolas", 18, "bold"),
                 bg=c["panel_bg"], fg=c["accent"], width=18,
                 pady=SP["sm"]).pack(pady=SP["lg"])
        self.hint = tk.Label(self, text="等待按键…", bg=c["dialog_bg"],
                             fg=c["sidebar_muted"],
                             font=font(FS["xs"]))
        self.hint.pack()

        btns = tk.Frame(self, bg=c["dialog_bg"])
        btns.pack(pady=(SP["md"], SP["md"]))
        ModernButton(btns, text="保存", command=self._save, c=c,
                     primary=True).pack(side="left", padx=SP["sm"])
        ModernButton(btns, text="清除", command=self._clear,
                     c=c).pack(side="left", padx=SP["sm"])
        ModernButton(btns, text="取消", command=self.destroy,
                     c=c).pack(side="left", padx=SP["sm"])

        self.bind("<KeyPress>", self._on_key)
        self.deiconify()        # 先露面再抢焦点：未映射的窗口 focus_set 不生效
        self.focus_set()
        try:
            self.transient(master)
        except tk.TclError:
            pass
        self.grab_set()         # 必须在映射之后，否则 not viewable

    def _on_key(self, e):
        if e.keysym == "Escape":
            self.destroy()
            return
        mod = 0
        state = int(getattr(e, "state", 0) or 0)
        if state & 0x0004:
            mod |= hotkey.MOD_CONTROL
        if state & 0x0008 or state & 0x0080:      # Mod1(Alt) / Mod5
            mod |= hotkey.MOD_ALT
        if state & 0x0001:
            mod |= hotkey.MOD_SHIFT
        vk = int(getattr(e, "keycode", 0) or 0)
        if not mod or vk in (16, 17, 18, 91, 92, 93):
            self.hint.config(text="请按住 Ctrl / Alt / Shift 再按一个键")
            return
        self.mod, self.vk = mod, vk
        self.var.set(hotkey.combo_text(mod, vk))
        self.hint.config(text="已捕获，点「保存」生效")

    def _save(self):
        self.destroy()
        if self.on_save is not None:
            self.on_save(self.mod, self.vk)

    def _clear(self):
        self.destroy()
        if self.on_save is not None:
            self.on_save(0, 0)


class AIChatDialog(tk.Toplevel):
    """AI 助手对话窗口：聊天气泡 + 底部输入框 + 发送按钮。

    与主界面同一套配色 / 字体 / 圆角控件，风格完全统一。
    发送走 App.ask_momo（子线程发请求 + 主线程回调），界面不卡死；
    支持回车发送、发送按钮点击发送；断网 / 无 Key 时墨墨友好兜底。

    聊天记录存在 `_log` 里（不只存在于控件上）：主界面切主题时整窗要按新
    配色重建，靠这份记录重放，用户不会丢上下文。它也是后续做多轮对话的
    数据源。
    """

    W, H = px(520), px(600)
    CHAT_MAX_W = px(400)   # 气泡最大宽度（再宽就换行）
    GREETING = ("🤖 嗨！我是墨墨～能帮你查桌面、整理归类、切深浅色、开番茄钟、"
                "叫出桌宠，也能直接跳到某个页面。")
    # 等待气泡的文案。抽成常量有两个用处：一是"翻桌面…"和回答之间要能原地替换，
    # 二是构建对话历史时要按它排除——否则模型会以为上一轮自己就是这么答的。
    WAIT_TEXT = "墨墨正在翻一遍桌面…"

    def __init__(self, master, app):
        super().__init__(master)
        # 先藏起来再搭内容：Toplevel 一 update_idletasks 就会以默认尺寸出现在
        # 屏幕某处，再被 center_window 挪两次，看起来就是「弹出来跳一下」。
        # 隐藏时把尺寸 / 位置一次算完，最后 deiconify 直接出现在终点。
        self.withdraw()
        self.app = app
        self._log = [("momo", self.GREETING)]   # [(who, text)]
        self._busy = False
        self.title("🤖 墨墨 AI 助手")
        center_window(self, self.W, self.H, master)
        self.minsize(px(360), px(420))
        self._build_ui()
        try:
            self.transient(master)
        except tk.TclError:
            pass
        self.after(50, self._entry.focus_set)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.deiconify()        # 内容就位才露面（见开头 withdraw）
        # 上次关窗前没处理的提案还挂在 App 上，重开时要能看见
        self.after(0, self._flush_cards)

    def _build_ui(self):
        """按主窗口当前主题搭一遍控件，并重放聊天记录。"""
        c = self.C = get_theme(getattr(self.app, "theme_name", DEFAULT_THEME))
        self.configure(bg=c["dialog_bg"])

        dialog_header(self, c, "🤖 墨墨 AI 助手")

        # ---- 聊天区（可滚动气泡画布）----
        self._chat_scroll = ScrolledFrame(self, c, padx=SP["lg"],
                                          pady=(SP["none"], SP["sm"]))
        self._chat_scroll.pack(fill="both", expand=True, padx=SP["none"])
        self._chat = self._chat_scroll.body
        self._y = 0
        for entry in self._log:
            if entry[0] == "card":
                self._render_card(entry[1])       # 归类卡片：按状态原样重放
            else:
                self._render(entry[1], entry[0])

        # ---- 底部输入区：输入框 + 发送按钮 ----
        bar = tk.Frame(self, bg=c["dialog_bg"])
        bar.pack(fill="x", padx=SP["lg"], pady=(SP["sm"], SP["lg"]))
        self._entry = RoundedEntry(
            bar, c, icon="pet",
            on_return=self._on_send, on_escape=self._on_close)
        self._entry.pack(side="left", fill="x", expand=True,
                         padx=(SP["none"], SP["sm"]))
        self._send_btn = ModernButton(bar, text="发送", command=self._on_send,
                                      c=c, primary=True, icon="pet",
                                      bg=c["dialog_bg"])
        self._send_btn.pack(side="right")
        self._set_send_enabled(not self._busy)

    def retint(self):
        """主窗口换了主题：整套控件按新配色重建，聊天记录原样重放。

        气泡、输入框的底色都是建控件时写死的颜色，换主题后不重建就会
        「新主题的窗口套着旧主题的控件」——深色界面里浮一块浅色面板。
        """
        if not self.winfo_exists():
            return
        for w in self.winfo_children():
            w.destroy()
        self._build_ui()
        try:
            self._entry.focus_set()
        except tk.TclError:
            pass

    # ---- 气泡渲染 ----
    def _bubble(self, text, who="momo"):
        """追加一条气泡，同时记进 `_log`（重建时靠它重放）。"""
        self._log.append((who, text))
        self._render(text, who)

    def _render(self, text, who="momo"):
        """只画不记：`_build_ui` 重放历史走这里，避免把记录又加一遍。"""
        c = self.C
        is_me = who == "me"
        # 用 Label 的 wraplength 自动换行；气泡底色直接铺在 Label 上，
        # 左右靠 padx 撑到一边，实现「左灰右蓝」的对齐效果。
        holder = tk.Frame(self._chat, bg=c["dialog_bg"])
        holder.pack(fill="x", pady=SP["xs"])
        lbl = tk.Label(holder, text=text, justify="left",
                       font=font(FS["sm"]),
                       bg=c["accent"] if is_me else c["panel_bg"],
                       fg=c["accent_fg"] if is_me else c["text"],
                       wraplength=self.CHAT_MAX_W - px(28),
                       padx=px(14), pady=px(10))
        lbl.pack(side="right" if is_me else "left",
                 padx=(px(60), SP["none"]) if is_me
                 else (SP["none"], px(60)))

        # 滚到底
        self._chat.update_idletasks()
        self._chat_scroll.canvas.yview_moveto(1.0)

    def _on_send(self, _=None):
        question = (self._entry.var.get() or "").strip()
        if not question or self._busy:
            return
        # 历史必须在「把当前这句塞进 _log」之前算好：`ask_ai` 会把 question
        # 单独追加在 messages 末尾，若历史里也有它，模型会看到同一句话出现
        # 两遍，理解成「用户在追问同一件事」，回答口径就歪了。
        # WAIT_TEXT 一并排除：等待气泡不是模型真正说过的话。
        from core.ai_history import build_history
        history = build_history(self._log, skip_texts=(self.WAIT_TEXT,))
        self._entry.var.set("")
        self._bubble(question, "me")
        self._busy = True
        self._set_send_enabled(False)
        # 现在会先调只读函数查真实数据（可能要两轮请求），文案说清在干什么，
        # 别让用户对着「思考中」干等
        self._bubble(self.WAIT_TEXT, "momo")
        # 关键：走主窗口的 ask_momo，子线程发请求、主线程回调刷新
        self.app.ask_momo(
            question,
            on_done=self._on_reply,
            history=history,
        )

    def _on_reply(self, answer):
        """子线程拿到结果后切回主线程：替换「思考中」为最终回复。"""
        self._busy = False
        self._set_send_enabled(True)
        self._replace_last(answer)
        self._flush_cards()      # 回答之后再摆提案卡片，顺序读起来才顺

    def _replace_last(self, text):
        """把最后一条（思考中）气泡替换成最终回答。"""
        # 销毁最后一条气泡 Label（holder 是最后 pack 的 Frame 子项）。
        # 归类卡片也是 Frame，必须跳过它——否则回答回来会把提案卡片拆掉。
        children = self._chat.winfo_children()
        for w in reversed(children):
            if isinstance(w, tk.Frame) and not getattr(w, "_ai_card", False):
                for sub in w.winfo_children():
                    sub.destroy()
                w.destroy()
                break
        # 记录里那条也要跟着改：换主题重建时不能再把「翻桌面…」摆出来
        who = "momo"
        for i in range(len(self._log) - 1, -1, -1):
            if self._log[i][0] != "card":
                who = self._log[i][0]
                self._log[i] = (who, text)
                break
        self._render(text, who)

    # ---- 归类提案卡片 ----
    # 卡片里最多列几个名字：再多会把对话窗撑得很长，用户只需要看个大概。
    CARD_NAMES = 6

    def _flush_cards(self):
        """把 App 上积压的归类提案画成卡片。

        模型调 `propose_assign` 时只挂了数据到 `app._ai_pending`（那一步在
        主线程，但不能直接画——回答还没回来，卡片会跑到回答前面）。所以统一
        在 `_on_reply` 里消费，顺序就是「回答气泡 → 提案卡片」，读起来顺。
        """
        pending = getattr(self.app, "_ai_pending", None)
        if not pending:
            return
        while pending:
            self._card(pending.pop(0))

    def _card(self, payload):
        """记进 `_log` 并画出来。换主题重建时按记录重放，卡片状态不会丢。"""
        self._log.append(("card", payload))
        return self._render_card(payload)

    def _render_card(self, payload):
        c = self.C
        frame = tk.Frame(self._chat, bg=c["panel_bg"],
                         highlightthickness=1,
                         highlightbackground=c["border"],
                         highlightcolor=c["border"])
        frame._ai_card = True      # 给 _replace_last 认：这是卡片不是气泡
        frame.pack(fill="x", pady=SP["xs"], padx=(SP["none"], px(40)))
        self._fill_card(frame, payload)
        self._scroll_bottom()
        return frame

    def _fill_card(self, frame, payload):
        """按 `payload["state"]` 画卡片内容。状态一变成原地重画，不新增气泡。"""
        c = self.C
        for w in frame.winfo_children():
            w.destroy()

        # kind 缺省 = 归类提案（历史 payload 没有这个字段，得兼容）
        if (payload.get("kind") or "assign") != "assign":
            return self._fill_delete_card(frame, payload)

        state = payload.get("state") or "pending"
        cat = payload.get("category") or ""
        head = {
            "pending": "📋 归类提案 · %s",
            "applied": "✅ 已应用 · %s",
            "undone": "↩ 已撤销 · %s",
            "cancelled": "✕ 已取消 · %s",
        }.get(state, "归类 · %s") % cat

        tk.Label(frame, text=head, bg=c["panel_bg"], fg=c["text"],
                 font=font(FS["sm"], "bold"), anchor="w").pack(
            fill="x", padx=px(14), pady=(px(12), px(4)))
        tk.Label(frame, text=self._card_desc(payload), justify="left",
                 bg=c["panel_bg"], fg=c["text_muted"],
                 font=font(FS["xs"]), anchor="w",
                 wraplength=self.CHAT_MAX_W - px(60)).pack(
            fill="x", padx=px(14), pady=(0, px(10)))

        if state not in ("pending", "applied"):
            return                 # 取消 / 已撤销：只留标题和说明，没有按钮

        row = tk.Frame(frame, bg=c["panel_bg"])
        row.pack(fill="x", padx=px(12), pady=(0, px(12)))
        if state == "pending":
            acts = (("应用", self._on_card_apply, True),
                    ("取消", self._on_card_cancel, "danger"))
        else:
            acts = (("撤销", self._on_card_undo, None),)
        for text, handler, style in acts:
            ModernButton(row, text=text,
                         command=lambda h=handler: h(frame, payload),
                         c=c, primary=style is True, danger=style == "danger",
                         height=BTN_H_SM, padx=SP["md"],
                         font=font(FS["sm"]), icon_size=16,
                         bg=c["panel_bg"]).pack(side="left", padx=SP["xs"])

    def _fill_delete_card(self, frame, payload):
        """删除确认卡片：倒计时 / 日程计划 / 分类共用。

        和归类卡片的关键差别是**没有「撤销」**——这些东西 del 完就没了，
        config.json 里没有回收站。所以 pending 状态下必须把「不可撤销」写在
        明面上，按钮也用 danger 色。
        """
        c = self.C
        state = payload.get("state") or "pending"
        label = payload.get("label") or "项目"
        title = payload.get("title") or ""

        if state == "cancelled":
            head = "✕ 已取消 · %s" % title
        else:
            prefix = {"pending": "🗑 删除%s",
                      "applied": "✅ 已删除%s",
                      "failed": "⚠️ 没删掉%s"}.get(state, "删除%s")
            head = (prefix % label) + " · " + title

        tk.Label(frame, text=head, bg=c["panel_bg"], fg=c["text"],
                 font=font(FS["sm"], "bold"), anchor="w").pack(
            fill="x", padx=px(14), pady=(px(12), px(4)))

        desc = payload.get("desc") or ""
        if state == "pending":
            desc += "\n这一步不可撤销，点「确认删除」才会真的删掉"
        elif state == "applied":
            desc += "\n已经删掉了"
        elif state == "failed":
            desc += "\n可能它已经被别处删掉了"
        tk.Label(frame, text=desc, justify="left",
                 bg=c["panel_bg"], fg=c["text_muted"],
                 font=font(FS["xs"]), anchor="w",
                 wraplength=self.CHAT_MAX_W - px(60)).pack(
            fill="x", padx=px(14), pady=(0, px(10)))

        if state != "pending":
            return

        row = tk.Frame(frame, bg=c["panel_bg"])
        row.pack(fill="x", padx=px(12), pady=(0, px(12)))
        for text, handler, style in (("确认删除", self._on_card_confirm, "danger"),
                                     ("取消", self._on_card_cancel, None)):
            ModernButton(row, text=text,
                         command=lambda h=handler: h(frame, payload),
                         c=c, primary=False, danger=style == "danger",
                         height=BTN_H_SM, padx=SP["md"],
                         font=font(FS["sm"]), icon_size=16,
                         bg=c["panel_bg"]).pack(side="left", padx=SP["xs"])

    def _card_desc(self, payload):
        changes = payload.get("changes") or []
        names = [c.get("name") or "" for c in changes]
        state = payload.get("state") or "pending"
        lines = []
        if names:
            shown = "、".join(names[:self.CARD_NAMES])
            if len(names) > self.CARD_NAMES:
                shown += " 等共 %d 个" % len(names)
            lines.append(("已归档：" if state in ("applied", "undone")
                          else "要归档：") + shown)
        else:
            lines.append("没有需要改动的项目")
        skipped = payload.get("skipped") or []
        if skipped:
            lines.append("跳过 %d 个（%s）"
                         % (len(skipped), skipped[0].get("reason") or "无需改动"))
        unknown = payload.get("unknown") or []
        if unknown:
            lines.append("没找到：" + "、".join(unknown[:4]))
        if state == "undone":
            lines.append("它们已经回到原来的分类")
        return "\n".join(lines)

    def _on_card_apply(self, frame, payload):
        if (payload.get("state") or "pending") != "pending":
            return
        n = self.app._ai_apply_assign(payload)
        self._fill_card(frame, payload)
        self._scroll_bottom()
        self._bubble("✅ 已把 %d 个项目归到「%s」。要反悔就跟我说「撤销」。"
                     % (n, payload.get("category") or ""), "momo")

    def _on_card_confirm(self, frame, payload):
        """删除卡片的「确认删除」：这里才真正落盘。"""
        if (payload.get("state") or "pending") != "pending":
            return
        ok = self.app._ai_confirm_delete(payload)
        self._fill_card(frame, payload)
        self._scroll_bottom()
        label = payload.get("label") or "项目"
        title = payload.get("title") or ""
        if ok:
            self._bubble("🗑 已经把%s「%s」删掉了。" % (label, title), "momo")
        else:
            self._bubble("没删掉「%s」，它可能已经不在了。" % title, "momo")

    def _on_card_cancel(self, frame, payload):
        if (payload.get("state") or "pending") != "pending":
            return
        payload["state"] = "cancelled"
        self._fill_card(frame, payload)
        if (payload.get("kind") or "assign") == "assign":
            self._bubble("好，这次不动它们。", "momo")
        else:
            self._bubble("好，那就不删「%s」。" % (payload.get("title") or ""),
                         "momo")

    def _on_card_undo(self, frame, payload):
        if (payload.get("state") or "") != "applied":
            return
        n = self.app._ai_undo_assign(payload)
        self._fill_card(frame, payload)
        self._scroll_bottom()
        self._bubble("↩ 已撤销 %d 个项目的归类，回到原来的样子了。" % n, "momo")

    def _scroll_bottom(self):
        try:
            self._chat.update_idletasks()
            self._chat_scroll.canvas.yview_moveto(1.0)
        except tk.TclError:
            pass

    def _set_send_enabled(self, on):
        try:
            self._send_btn.set_enabled(on)
        except (tk.TclError, AttributeError):
            pass

    def _on_close(self, _=None):
        self.destroy()


class CountdownPage(BasePage):
    key = "countdowns"            # 历史遗留 key，改名后不动（config 兼容）
    title = "时间管理"
    REFRESH_MS = 60000        # 每分钟刷新一次，过零点后自动更新

    def __init__(self, master, app):
        self._job = None
        super().__init__(master, app)

    def _build(self):
        # 番茄钟三颗按钮的状态要随后台启停实时翻转，所以留住引用。
        # 下标对应 _toolbar 里 buttons 的顺序（0 新建计划 / 1 新建倒计时 /
        # 2 开始 / 3 暂停 / 4 结束 / 5 刷新）。
        self._toolbar_btns = {}
        self._toolbar([("calendar", "新建计划", self._add_plan),
                       ("clock", "新建倒计时", self._add),
                       ("play", "开始番茄钟", self._start_pomo),
                       ("pause", "暂停番茄钟", self._pause_pomo),
                       ("close", "结束番茄钟", self._stop_pomo),
                       ("refresh", "刷新", self.refresh)],
                      holder=self._toolbar_btns,
                      on_built=self._sync_pomo_buttons)
        self.body = self._scroll_body().body
        self.refresh()
        self._job = self.after(self.REFRESH_MS, self._auto)

    _IDX_START, _IDX_PAUSE, _IDX_STOP = 2, 3, 4

    def _sync_pomo_buttons(self):
        """把番茄钟三颗按钮改成「当前能做什么」的样子。

        之前三颗按钮一律同权重、一律可点：没有番茄钟在跑时点「暂停」只会
        弹一句「当前没有正在进行的番茄钟」。状态是已知的，就不该让用户
        先点错一次才知道。规则：

            没在跑    开始=强调可点；暂停 / 结束 置灰禁用
            跑着      开始置灰；暂停、结束可点，都不强调
            已暂停    继续=强调可点；开始置灰；结束可点

        强调色只给「开始 / 继续」：那是唯一推进状态的动作。跑着的时候
        暂停和结束都是干预，没有哪一个是必须先做的，两个都不抢色。

        「开始」在跑着的时候置灰，是因为它点开的是时长设置框，确认后会
        直接重启一轮——把已经专注的时间丢掉，不该是一个随手可点的动作。
        """
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        btns = getattr(self, "_toolbar_btns", None) or {}
        idxs = (self._IDX_START, self._IDX_PAUSE, self._IDX_STOP)
        if any(i not in btns for i in idxs):
            # 按钮要等 grid 量到宽度才建出来（见 _button_row），此时还没有
            # 可改的东西；建好那一刻 _button_row 会回调回来再走一遍。
            return
        pomo = self.app.pomodoro
        running = bool(pomo)
        paused = running and bool(pomo.get("paused"))
        try:
            start, pause, stop = (btns[i] for i in idxs)
            for b in (start, pause, stop):
                if not b.winfo_exists():
                    return
            start.set_enabled(not running)
            start.set_primary(not running)
            pause.set_text("继续番茄钟" if paused else "暂停番茄钟",
                           icon="play" if paused else "pause")
            pause.set_enabled(running)
            pause.set_primary(paused)
            stop.set_enabled(running)
        except tk.TclError:
            # 换主题 / 重排时空隙里按钮已被销毁，丢掉这一轮即可
            return

    def _start_pomo(self):
        """弹出时长设置（滚轴选分钟），确认后开启番茄钟。"""
        PomodoroDialog(self.app, self.app, on_start=self._on_pomo_start)

    def _on_pomo_start(self, minutes, rest):
        self.app.start_pomodoro(minutes, rest)
        messagebox.showinfo(
            "🍅 番茄钟已开始",
            f"专注 {minutes} 分钟，结束后休息 {rest} 分钟！\n"
            "召唤桌宠（⚙ 设置 → 桌面宠物）\n"
            "墨墨会捧着书陪你，头顶显示剩余时间。",
            parent=self.app)

    def _pause_pomo(self):
        """暂停 / 继续番茄钟（顶栏和桌宠气泡同步显示状态）。"""
        if not self.app.pomodoro:
            messagebox.showinfo("🍅 番茄钟",
                                "当前没有正在进行的番茄钟～",
                                parent=self.app)
            return
        self.app.pause_or_resume_pomodoro()

    def _stop_pomo(self):
        """手动结束番茄钟：桌宠头上的倒计时会立刻消失。"""
        if not self.app.pomodoro:
            messagebox.showinfo("🍅 番茄钟",
                                "当前没有正在进行的番茄钟～",
                                parent=self.app)
            return
        self.app.stop_pomodoro()
        messagebox.showinfo("🍅 番茄钟已结束",
                            "已提前结束本轮专注，墨墨收起了倒计时。",
                            parent=self.app)

    def _auto(self):
        self.refresh()
        self._job = self.after(self.REFRESH_MS, self._auto)

    def destroy(self):
        job = getattr(self, "_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._job = None
        super().destroy()

    def refresh(self):
        c = self.C
        for w in self.body.winfo_children():
            w.destroy()
        # 用户拖过一次排序后按手动顺序展示；否则用「逾期 → 今天 → 未来」智能排序
        if self.cfg.data.get("plans_manual_order"):
            plans = list(self.cfg.plans)
        else:
            plans = sorted(self.cfg.plans, key=cd.plan_sort_key)
        items = sorted(self.cfg.countdowns, key=cd.sort_key)

        self._plan_section(plans)
        hline(self.body, c["divider"], pady=(SP["lg"], SP["xs"]))
        self._countdown_section(items)

        todo = sum(1 for p in plans if not p.get("done"))
        parts = []
        if plans:
            parts.append(f"{todo} 个待办 / 共 {len(plans)} 个计划")
        if items:
            parts.append(f"{len(items)} 个倒数日")
        # 空数据时别再退回标题本身：顶栏会变成「时间管理 / 时间管理」，
        # 同一个词并排出现两次，看着像标题没加载出来
        self.app.update_topbar(" · ".join(parts) if parts else "还没有计划或倒数日",
                               source=self)
        # 刷新顺带校准按钮：番茄钟可能在别处（顶栏 / 设置页 / 桌宠）被启停，
        # 本页的 60s 自动刷新和 on_show 都会走到这里
        self._sync_pomo_buttons()

    # ---- 日程计划 ----
    def _section_title(self, text):
        """区块小标题（日程计划 / 倒数日两段的共同样式）。"""
        tk.Label(self.body, text=text, bg=self.C["app_bg"],
                 fg=self.C["sidebar_muted"], font=font(FS["sm"], "bold"),
                 anchor="w").pack(fill="x", pady=(SP["sm"], SP["xs"]))

    def _plan_section(self, plans):
        c = self.C
        head = tk.Frame(self.body, bg=c["app_bg"])
        head.pack(fill="x", pady=(SP["sm"], SP["xs"]))
        tk.Label(head, text="📋 日程计划", bg=c["app_bg"],
                 fg=c["sidebar_muted"], font=font(FS["sm"], "bold"),
                 anchor="w").pack(side="left")
        if plans:
            tk.Label(head, text="可拖动排序", bg=c["app_bg"],
                     fg=c["text_3"], font=font(FS["xs"])).pack(
                side="right")
        if not plans:
            tk.Label(self.body, text="暂无计划",
                     bg=c["app_bg"], fg=c["text_muted"],
                     font=font(FS["sm"])).pack(anchor="w",
                                               pady=(SP["none"], SP["sm"]))
            return
        for item in plans:
            self._plan_card(item)

    def _plan_card(self, item):
        c = self.C
        done = bool(item.get("done"))
        # 拖拽排序时整个 holder 一起挪（见 _drag_start），所以 _plan_id 挂在
        # holder 上：卡片被包了一层之后，body 的直接子控件已经是 holder 了。
        holder, card = elevation.card(
            self.body, c, level="sm", fill=c["card_bg"], border=c["border"],
            padx=SP["lg"], pady=SP["md"])
        holder.pack(fill="x")

        self._check_box(card, item).pack(side="left", anchor="n",
                                         padx=(SP["none"], SP["md"]))

        mid = tk.Frame(card, bg=c["card_bg"])
        mid.pack(side="left", fill="both", expand=True)
        fg = c["sidebar_muted"] if done else c["text"]
        styles = ("bold", "overstrike") if done else ("bold",)
        title_lab = tk.Label(mid, text=item.get("title", ""), bg=c["card_bg"],
                             fg=fg, font=font(FS["md"], *styles), anchor="w")
        title_lab.pack(fill="x")
        tk.Label(mid, text=self._plan_date_text(item), bg=c["card_bg"],
                 fg=c["sidebar_muted"], font=font(FS["xs"]),
                 anchor="w").pack(fill="x")
        if item.get("note"):
            note_lab = tk.Label(mid, text=item["note"], bg=c["card_bg"],
                                fg=c["sidebar_muted"], font=font(FS["xs"]),
                                anchor="w", justify="left")
            note_lab.pack(fill="x")
            note_lab.bind("<Configure>", lambda e, l=note_lab:
                          l.configure(wraplength=max(px(80), e.width - SP["sm"])))
        title_lab.bind("<Configure>", lambda e, l=title_lab:
                       l.configure(wraplength=max(px(80), e.width - SP["sm"])))

        # 拖拽排序：按住卡片空白处（不是勾选框 / 按钮）上下拖动换位
        pid = item.get("id")
        holder._plan_id = pid
        for w in (holder, card, mid) + tuple(mid.winfo_children()):
            w.bind("<Button-1>", lambda e, p=pid: self._drag_start(e, p))
            w.bind("<B1-Motion>", lambda e, p=pid: self._drag_move(e, p))
            w.bind("<ButtonRelease-1>", lambda e, p=pid: self._drag_drop(e, p))
        # 抓手光标：拖拽提示写在鼠标指针上，不占版面
        for w in (holder, card, mid) + tuple(mid.winfo_children()):
            try:
                w.configure(cursor="fleur")
            except tk.TclError:
                pass

        acts = (("编辑", lambda pid=pid: self._edit_plan(pid)),
                ("删除", lambda pid=pid: self._delete_plan(pid), "danger"))
        self._card_buttons(card, acts)

    def _check_box(self, parent, item):
        """完成 / 重做勾选框：点一下翻面（公共组件 RoundedCheck）。"""
        var = tk.BooleanVar(value=bool(item.get("done")))

        def toggle():
            self.cfg.update_plan(item.get("id"), done=var.get())
            self.refresh()

        return RoundedCheck(parent, self.C, variable=var, command=toggle,
                            bg=self.C["card_bg"])

    # ---- 拖拽排序 ----
    def _drag_start(self, event, pid):
        card = self._find_plan_card(pid)
        if card is None:
            return
        self._drag = {"id": pid, "card": card,
                      "y0": event.y_root, "start_y": card.winfo_y(),
                      "h": card.winfo_height(), "active": False}

    def _drag_move(self, event, pid):
        drag = getattr(self, "_drag", None)
        if not drag or drag["id"] != pid:
            return
        if not drag["active"]:
            # 超过阈值才算开始拖，避免和「点按选中」打架
            if abs(event.y_root - drag["y0"]) <= px(6):
                return
            drag["active"] = True
            drag["card"].place(relwidth=1, y=drag["start_y"])
            drag["card"].lift()
            drag["card"].configure(cursor="fleur",
                                   highlightbackground=self.C["accent"])
        cards = self._plan_card_widgets()
        if not cards:
            return
        top = cards[0].winfo_y()
        bottom = cards[-1].winfo_y() + cards[-1].winfo_height()
        new_y = drag["start_y"] + (event.y_root - drag["y0"])
        new_y = max(top, min(new_y, bottom - drag["h"]))
        drag["card"].place(y=new_y)

    def _drag_drop(self, event, pid):
        drag = getattr(self, "_drag", None)
        self._drag = None
        if not drag or drag["id"] != pid or not drag.get("active"):
            return
        # 松手位置插到哪张卡片前面（按各卡片纵向中心比较）
        before_id = None
        for w in self._plan_card_widgets():
            if w is drag["card"]:
                continue
            if event.y_root < w.winfo_rooty() + w.winfo_height() / 2:
                before_id = w._plan_id
                break
        self.cfg.move_plan(pid, before_id)
        self.refresh()

    def _find_plan_card(self, pid):
        for w in self._plan_card_widgets():
            if getattr(w, "_plan_id", None) == pid:
                return w
        return None

    def _plan_card_widgets(self):
        """body 里所有计划卡片（按 pack 顺序），区块标题 / 分隔线不算。"""
        return [w for w in self.body.winfo_children()
                if getattr(w, "_plan_id", None) is not None]

    @staticmethod
    def _plan_date_text(item) -> str:
        info = cd.plan_describe(item)
        if info["state"] == "nodate":
            return info["text"]
        when = cd.weekday_cn(info["target"])
        return f"{cd.fmt_date(info['target'])} {when} · {info['text']}"

    # ---- 计划的增删改 ----
    def _add_plan(self):
        PlanDialog(self.app, self.C,
                   on_save=lambda data: self._save_plan(None, data))

    def _edit_plan(self, pid):
        item = self.cfg.get_plan(pid)
        if item is None:
            return
        PlanDialog(self.app, self.C, item=item,
                   on_save=lambda data: self._save_plan(pid, data))

    def _save_plan(self, pid, data):
        if pid:
            self.cfg.update_plan(pid, **data)
        else:
            self.cfg.add_plan(**data)
        self.refresh()

    def _delete_plan(self, pid):
        item = self.cfg.get_plan(pid)
        if item is None:
            return
        if messagebox.askyesno("删除计划",
                               f"删除计划「{item.get('title', '')}」？",
                               parent=self.app):
            self.cfg.remove_plan(pid)
            self.refresh()

    # ---- 倒数日 ----
    def _countdown_section(self, items):
        c = self.C
        self._section_title("⏳ 倒数日")
        if not items:
            tk.Label(self.body, text="暂无倒数日",
                     bg=c["app_bg"], fg=c["text_muted"],
                     font=font(FS["sm"])).pack(anchor="w",
                                               pady=(SP["none"], SP["sm"]))
            return

        # 置顶焦点：最近的一个日子
        head = items[0]
        if cd.describe(head)["state"] != "invalid":
            self._focus_card(head)
            rest = items[1:]
        else:
            rest = items
        for item in rest:
            self._card(item)

    # ---- 卡片 ----
    def _focus_card(self, item):
        """置顶大卡：把最近的日子放大显示，起到提醒作用。"""
        c = self.C
        info = cd.describe(item)
        # 置顶大卡：描边本身就是强调色，再叠一层抬升，它是这一页的「主物件」
        holder, card = elevation.card(
            self.body, c, level="md", fill=c["card_bg"],
            border=c["accent"], border_w=2,
            padx=SP["lg"], pady=SP["lg"])
        holder.pack(fill="x", pady=(SP["none"], SP["xs"]))

        left = tk.Frame(card, bg=c["card_bg"])
        left.pack(side="left", fill="both", expand=True)

        num_color = c["accent"] if info["state"] != "past" else c["sidebar_muted"]
        tk.Label(left, text=self._big_number(info), bg=c["card_bg"],
                 fg=num_color, font=font(FS["hero"], "bold"),
                 anchor="w").pack(anchor="w")
        tk.Label(left, text=item.get("title", ""), bg=c["card_bg"], fg=c["text"],
                 font=font(FS["lg"], "bold"), anchor="w").pack(anchor="w")
        tk.Label(left, text=self._date_text(item, info), bg=c["card_bg"],
                 fg=c["sidebar_muted"], font=font(FS["sm"]),
                 anchor="w").pack(anchor="w", pady=(SP["xs"], SP["none"]))
        if item.get("note"):
            tk.Label(left, text=item["note"], bg=c["card_bg"],
                     fg=c["sidebar_muted"], font=font(FS["xs"]),
                     anchor="w").pack(anchor="w")
        self._progress_row(left, item)
        self._actions(card, item, card)

    def _card(self, item):
        c = self.C
        info = cd.describe(item)
        holder, card = elevation.card(
            self.body, c, level="sm", fill=c["card_bg"], border=c["border"],
            padx=SP["lg"], pady=SP["md"])
        holder.pack(fill="x")

        num_color = c["accent"] if info["state"] != "past" else c["sidebar_muted"]
        left = tk.Frame(card, bg=c["card_bg"], width=118)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text=self._big_number(info), bg=c["card_bg"],
                 fg=num_color, font=font(FS["xl"], "bold"),
                 anchor="center").pack(fill="x")

        mid = tk.Frame(card, bg=c["card_bg"])
        mid.pack(side="left", fill="both", expand=True)
        title_lab = tk.Label(mid, text=item.get("title", ""), bg=c["card_bg"],
                             fg=c["text"], font=font(FS["md"], "bold"),
                             anchor="w")
        title_lab.pack(fill="x")
        tk.Label(mid, text=self._date_text(item, info), bg=c["card_bg"],
                 fg=c["sidebar_muted"], font=font(FS["xs"]),
                 anchor="w").pack(fill="x")
        if item.get("note"):
            note_lab = tk.Label(mid, text=item["note"], bg=c["card_bg"],
                                fg=c["sidebar_muted"], font=font(FS["xs"]),
                                anchor="w", wraplength=200, justify="left")
            note_lab.pack(fill="x")
            # 备注写长了会把右侧按钮挤出卡片：随卡片宽度折行
            note_lab.bind("<Configure>", lambda e, l=note_lab:
                          l.configure(wraplength=max(80, e.width - SP["sm"])))
        title_lab.bind("<Configure>", lambda e, l=title_lab:
                       l.configure(wraplength=max(80, e.width - SP["sm"])))
        self._progress_row(mid, item)
        self._actions(card, item, card)

    def _actions(self, parent, item, card=None):
        """卡片右侧的编辑 / 删除按钮（置顶大卡和普通卡片共用）。

        card 非空时，整张卡片及其子控件再挂一个右键菜单，方便直接操作。
        """
        c = self.C
        cid = item.get("id")
        # 注意：必须用默认参数锁住 cid，否则 lambda 捕获循环变量会删错条目
        acts = (("编辑", lambda cid=cid: self._edit(cid)),
                ("删除", lambda cid=cid: self._delete(cid), "danger"))
        self._card_buttons(parent, acts)

        if card is None:
            return
        menu = tk.Menu(card, tearoff=0)
        style_menu(menu, c)
        # acts 里可能有第三元素（是否主操作，_card_buttons 用），这里只取前两个
        for text, cmd, *_ in acts:
            menu.add_command(label=text, command=cmd)
        self._bind_menu(card, menu)

    def _bind_menu(self, widget, menu):
        """右键菜单绑定到整张卡片（含所有子控件）。"""
        widget.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))
        for w in widget.winfo_children():
            self._bind_menu(w, menu)

    @staticmethod
    def _big_number(info) -> str:
        """卡片左侧的大数字（今天 / 无效日期做特殊显示）。"""
        if info["state"] == "invalid":
            return "?"
        if info["state"] == "today":
            return "今天"
        return f"{abs(info['days'])} 天"

    def _date_text(self, item, info) -> str:
        """目标日期 + 星期 + 循环标记 + 还有/已过说明。"""
        if info["state"] == "invalid":
            return f"日期「{item.get('date', '')}」无法识别，点编辑修正"
        target = info["target"]
        when = cd.weekday_cn(target) if target else ""
        repeat = " · 每年循环" if item.get("repeat") else ""
        return f"{cd.fmt_date(target)} {when}{repeat} · {info['text']}"

    def _progress_row(self, parent, item):
        """完成度进度条（区间算不出来就不画）。"""
        ratio = cd.progress(item)
        if ratio is None:
            return
        c = self.C
        row = tk.Frame(parent, bg=c["card_bg"])
        row.pack(fill="x", pady=(SP["sm"], SP["none"]))
        stat_bar(row, ratio, c, width=260, stretch=True)
        tk.Label(row, text=f"{ratio * 100:.0f}%", bg=c["card_bg"],
                 fg=c["sidebar_muted"], font=font(FS["xs"])).pack(
            side="left", padx=SP["sm"])

    # ---- 增删改 ----
    def _add(self):
        CountdownDialog(self.app, self.C,
                        on_save=lambda data: self._save(None, data))

    def _edit(self, cid):
        item = self.cfg.get_countdown(cid)
        if item is None:
            return
        CountdownDialog(self.app, self.C, item=item,
                        on_save=lambda data: self._save(cid, data))

    def _save(self, cid, data):
        if cid:
            self.cfg.update_countdown(cid, **data)
        else:
            self.cfg.add_countdown(**data)
        self.refresh()

    def _delete(self, cid):
        item = self.cfg.get_countdown(cid)
        if item is None:
            return
        if messagebox.askyesno("删除倒计时",
                               f"删除「{item.get('title', '')}」？",
                               parent=self.app):
            self.cfg.remove_countdown(cid)
            self.refresh()


# ======================================================================
# 5. 设置页
# ======================================================================
class SettingsPage(BasePage):
    key = "settings"
    title = "设置"

    def _build(self):
        c = self.C
        self.body = self._scroll_body(pady=SP["md"]).body

        self._section("外观")
        self.var = tk.StringVar(value=self.app.theme_name)
        cell = self._setting("主题")
        for key in ("light", "dark"):
            RoundedRadio(cell, c, text=THEME_NAMES[key], value=key,
                         variable=self.var, command=self._pick_theme,
                         bg=c["app_bg"]).pack(side="left",
                                              padx=(SP["none"], SP["lg"]))

        self._tile_var = tk.StringVar(
            value=str(self.cfg.get_setting("tile_size", "auto") or "auto"))
        cell = self._setting("磁贴")
        for val, text in (("auto", "自适应"), ("small", "小"),
                          ("normal", "标准"), ("large", "大")):
            RoundedRadio(cell, c, text=text, value=val,
                         variable=self._tile_var,
                         command=self._pick_tile_size,
                         bg=c["app_bg"]).pack(side="left",
                                              padx=(SP["none"], SP["lg"]))

        cell = self._setting("侧边栏")
        ModernButton(cell, text="折叠 / 展开", command=self.app.toggle_sidebar,
                     c=c, icon="collapse").pack(side="left")

        self._section("桌面宠物")
        cell = self._setting("宠物")
        pet_text = "收起宠物" if self.app.pet_active() else "召唤宠物"
        self._pet_btn = ModernButton(
            cell, text=pet_text, command=self._pet,
            c=c, icon="pet", primary=not self.app.pet_active())
        self._pet_btn.pack(side="left")

        cell = self._setting("番茄钟")
        running = bool(self.app.pomodoro)
        spin_kw = dict(font=font(FS["sm"]), width=4, justify="center",
                       relief="flat", bd=0, bg=c["panel_bg"], fg=c["text"],
                       buttonbackground=c["panel_bg"],
                       insertbackground=c["text"],
                       highlightthickness=1,
                       highlightbackground=c["divider"],
                       highlightcolor=c["accent"],
                       # 跑着时置灰只读。不指定的话 Windows 会把禁用态
                       # 换成系统白底，深色主题里像贴了块白纸
                       disabledbackground=c["panel_bg"],
                       disabledforeground=c["text_3"])
        self.var_pomo = tk.IntVar(value=self.app.pomo_minutes)
        self.var_pomo_break = tk.IntVar(value=self.app.pomo_break)
        unit_kw = dict(bg=c["app_bg"], fg=c["text_3"], font=font(FS["sm"]))
        # 两个时长框连同「专注 / 分钟 / 休息 / 分钟」这些标签装在一个容器
        # 里，跑着的时候整块置灰（不是收起来）：本轮用的是开始那一刻的值，
        # 现在改它没用，但把数字留在原地既能看见这轮多长，也免得按钮被人
        # 点完就往左滑走一大截、要重新瞄一次才点得到。
        self._pomo_spins = tk.Frame(cell, bg=c["app_bg"])
        tk.Label(self._pomo_spins, text="专注", **unit_kw).pack(
            side="left", padx=(SP["none"], SP["xs"]))
        self.spin_pomo = tk.Spinbox(self._pomo_spins,
                                    from_=self.app.POMO_MIN,
                                    to=self.app.POMO_MAX,
                                    textvariable=self.var_pomo, **spin_kw)
        self.spin_pomo.pack(side="left")
        tk.Label(self._pomo_spins, text="分钟", **unit_kw).pack(
            side="left", padx=(SP["xs"], SP["lg"]))
        tk.Label(self._pomo_spins, text="休息", **unit_kw).pack(
            side="left", padx=(SP["none"], SP["xs"]))
        self.spin_pomo_break = tk.Spinbox(
            self._pomo_spins, from_=self.app.POMO_MIN,
            to=self.app.POMO_MAX,
            textvariable=self.var_pomo_break, **spin_kw)
        self.spin_pomo_break.pack(side="left")
        tk.Label(self._pomo_spins, text="分钟", **unit_kw).pack(
            side="left", padx=(SP["xs"], SP["lg"]))
        self._pomo_spins.pack(side="left")
        self._pomo_btn = ModernButton(
            cell, text="结束番茄钟" if running else "开始番茄钟",
            command=self._toggle_pomodoro, c=c, icon="clock",
            primary=not running)
        self._pomo_btn.pack(side="left")
        self._pomo_was_running = running
        if running:                       # 打开页面时番茄钟已经在跑：状态对齐一次
            self.sync_pomo()

        cell = self._setting("联动")
        self._monitor_var = tk.BooleanVar(
            value=bool(self.app.cfg.get_setting("pet_monitor", True)))
        RoundedCheck(cell, c, text="CPU / 内存 / 网速",
                     variable=self._monitor_var, command=self._toggle_monitor,
                     bg=c["app_bg"]).pack(side="left")

        self._section("快捷键")
        cell = self._setting("全局热键")
        self._hk_var = tk.BooleanVar(
            value=bool(self.app.cfg.get_setting("hotkey_enabled", True)))
        enabled = self._hk_var.get()
        RoundedCheck(cell, c, text="启用",
                     variable=self._hk_var, command=self._toggle_hotkey,
                     bg=c["app_bg"]).pack(side="left",
                                          padx=(SP["none"], SP["md"]))
        tk.Label(cell, text=self.app.hotkey_text(), bg=c["app_bg"],
                 fg=c["accent"] if enabled else c["text_3"],
                 font=font(FS["sm"], "bold")).pack(
            side="left", padx=(SP["none"], SP["md"]))
        ModernButton(cell, text="修改", command=self._pick_hotkey,
                     c=c, icon="gear", primary=True).pack(
            side="left", padx=(SP["none"], SP["sm"]))
        ModernButton(cell, text="恢复默认", command=self._reset_hotkey,
                     c=c, icon="refresh").pack(side="left")

        # 只有真出问题时才多一行：被占用 / 注册失败。正常状态不再写
        # 「按一下就唤出主界面」这种用小字解释功能的话。
        state = ""
        if getattr(self.app, "hk_auto", ""):
            state = "⚠ " + self.app.hk_auto
        elif self._hk_var.get() and getattr(self.app.hk, "error", None):
            state = f"⚠ 注册失败：{self.app.hk.error}"
        if state:
            self._note(state, warn=True)

        self._section("AI 助手")
        # 对话入口已经挪到顶栏（每页都够得着），这里只交代「跑的是哪个模型、
        # 现在能不能用」。同一件事不放两个「打开对话」按钮——并排两处入口，
        # 用户会以为是两个不同功能。
        from core.ai_client import DEFAULT_MODEL   # 只设置页需要，延迟导入
        cell = self._setting("模型")
        tk.Label(cell, text=f"智谱 · {DEFAULT_MODEL}", bg=c["app_bg"],
                 fg=c["text"], font=font(FS["sm"], "bold")).pack(side="left")
        cell = self._setting("对话入口")
        tk.Label(cell, text="顶栏右上角 · 星芒按钮", bg=c["app_bg"],
                 fg=c["text_3"], font=font(FS["sm"])).pack(side="left")
        cell = self._setting("API Key")
        key_ok = bool(os.environ.get("ZHIPU_API_KEY", "").strip())
        tk.Label(cell, text="已配置" if key_ok else "未配置", bg=c["app_bg"],
                 fg=c["accent"] if key_ok else c["warn"],
                 font=font(FS["sm"], "bold")).pack(side="left")
        if not key_ok:
            self._note("设置环境变量 ZHIPU_API_KEY 后重启应用，墨墨才能回答。",
                       warn=True)

        self._section("数据管理")
        cell = self._setting("配置文件")
        ModernButton(cell, text="导出", command=self._export_config,
                     c=c, icon="folder").pack(side="left",
                                              padx=(SP["none"], SP["sm"]))
        ModernButton(cell, text="导入", command=self._import_config,
                     c=c, icon="refresh").pack(side="left",
                                               padx=(SP["none"], SP["sm"]))
        ModernButton(cell, text="清理", command=self._clean_config,
                     c=c, icon="close", danger=True).pack(side="left")
        # 上次启动的配置读取结果（顶栏那条提示的详情版，默认不显示）
        cfg_status = (getattr(self.cfg, "status_note", "")
                      if getattr(self.cfg, "load_status", "")
                      else getattr(self.cfg, "load_note", ""))
        if cfg_status:
            self._note("⚠ " + cfg_status, warn=True)

        self._section("关于")
        tk.Label(self.body, text=f"墨墨桌面管理助手 {APP_VERSION}",
                 bg=c["app_bg"], fg=c["text_3"],
                 font=font(FS["sm"]), anchor="w").pack(anchor="w")

    def on_show(self):
        """切回本页时刷新标题条的状态：构造期的写入会被「换页清空」吃掉。"""
        self.app.update_topbar(f"主题 · {THEME_NAMES[self.app.theme_name]}",
                               source=self)
        # 番茄钟可能在本页不可见的时候被启停（时间管理页、桌宠气泡），
        # 页面是缓存的，回来时按当前状态对一次
        self.sync_pomo()

    # ---- 设置行 ----
    # 以前每一项都是「小标题 / 一排控件 / 一段小字说明」三件套，说明越写
    # 越长（磁贴尺寸那段 47 个字），整页读起来像产品文档。现在改成左名字
    # 右控件：这一行改的是什么、能改成什么样，控件本身就说完了。
    ROW_LABEL_W = px(72)

    def _setting(self, label):
        """一行设置：左列固定宽度的名字 + 右列控件容器（返回容器）。"""
        c = self.C
        row = tk.Frame(self.body, bg=c["app_bg"])
        row.pack(fill="x", pady=SP["sm"])
        row.grid_columnconfigure(0, minsize=self.ROW_LABEL_W)
        row.grid_columnconfigure(1, weight=1)
        tk.Label(row, text=label, bg=c["app_bg"], fg=c["text_3"],
                 font=font(FS["sm"]), anchor="w").grid(
            row=0, column=0, sticky="w")
        cell = tk.Frame(row, bg=c["app_bg"])
        cell.grid(row=0, column=1, sticky="w")
        return cell

    def _note(self, text, warn=False):
        """异常提示：只在真出问题时出现，不留常驻说明位。

        与控件列左对齐（缩进一整列名字），读起来是「这一项的补充」，
        而不是又一段独立文案。宽度跟着页面走，窄窗下自动折行。
        """
        c = self.C
        lab = tk.Label(self.body, text=text, bg=c["app_bg"],
                       fg=c["warn"] if warn else c["text_3"],
                       font=font(FS["sm"]), justify="left", anchor="w")
        lab.pack(fill="x", padx=(self.ROW_LABEL_W, SP["none"]),
                 pady=(SP["none"], SP["xs"]))

        def rewrap(event):
            try:
                lab.configure(wraplength=max(px(160), event.width - px(8)))
            except tk.TclError:
                pass

        lab.bind("<Configure>", rewrap)
        return lab

    # ---- 数据管理：导出 / 导入 / 清理 ----
    def _export_config(self):
        from tkinter import filedialog
        if not os.path.isfile(self.cfg.path):
            messagebox.showinfo("导出配置", "还没有 config.json，无需导出～",
                                parent=self.app)
            return
        path = filedialog.asksaveasfilename(
            parent=self.app, defaultextension=".json",
            initialfile="momo-config-backup.json",
            filetypes=[("JSON 配置", "*.json")],
            title="导出配置到…")
        if not path:
            return
        try:
            import shutil
            shutil.copyfile(self.cfg.path, path)
        except OSError as e:
            messagebox.showerror("导出失败", str(e), parent=self.app)
            return
        messagebox.showinfo("导出完成", f"配置已导出到：\n{path}", parent=self.app)

    def _import_config(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            parent=self.app, filetypes=[("JSON 配置", "*.json")],
            title="选择要导入的配置文件")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            messagebox.showerror("导入失败", "文件读不了或不是合法 JSON：\n%s" % e,
                                 parent=self.app)
            return
        if not isinstance(data, dict):
            messagebox.showerror("导入失败", "文件内容不是配置对象（顶层必须是 {}）",
                                 parent=self.app)
            return
        if not messagebox.askyesno(
                "导入配置", "将用该文件替换当前全部分类 / 计划 / 倒计时 / 设置，\n"
                           "当前配置会先备份为 config.json.bak。继续？",
                parent=self.app):
            return
        if not self.cfg.replace_all(data):
            messagebox.showerror("导入失败", "配置格式非法，未做修改。",
                                 parent=self.app)
            return
        self.app._apply_theme(self.cfg.get_setting("theme", "light"))
        messagebox.showinfo("导入完成", "配置已导入并生效。", parent=self.app)

    def _clean_config(self):
        if not messagebox.askyesno(
                "清理配置", "将清空全部分类 / 计划 / 倒计时 / 设置并恢复默认\n"
                           "（会先备份为 config.json.bak）。确定？",
                parent=self.app):
            return
        if not self.cfg.replace_all({}):
            return
        self.app._apply_theme("light")
        messagebox.showinfo("清理完成", "已恢复默认配置。", parent=self.app)

    def _section(self, text):
        c = self.C
        tk.Label(self.body, text=text, bg=c["app_bg"], fg=c["text"],
                 font=font(FS["md"], "bold"), anchor="w").pack(
            fill="x", pady=(SP["xl"], SP["xs"]))
        hline(self.body, c["divider"], pady=(SP["none"], SP["sm"]))

    def _pomo_lock(self, locked):
        """跑着的时候把两个时长框置灰只读：本轮用的是开始那一刻的值。"""
        state = "disabled" if locked else "normal"
        for sp in (self.spin_pomo, self.spin_pomo_break):
            sp.config(state=state, takefocus=0 if locked else 1)

    def sync_pomo(self):
        """番茄钟状态就地同步：按钮文案 / 强调色 / 时长框是否可改。

        设置页高 1600 多像素、靠 Canvas 滚动，以前启停番茄钟走
        `_show_page(force=True)` 整页重建，滚动位置和焦点一起丢，观感是
        页面先塌一下再撑回来。这里只动「番茄钟」那一行，且只改控件状态、
        不改尺寸——按钮和数字框都留在原地。
        """
        try:
            if not self._pomo_btn.winfo_exists():
                return
        except (AttributeError, tk.TclError):
            return
        pomo = self.app.pomodoro
        running = bool(pomo)
        self._pomo_btn.set_text("结束番茄钟" if running else "开始番茄钟")
        self._pomo_btn.set_primary(not running)
        try:
            if running:
                # 这一轮可能是从别处（时间管理页的时长对话框）开的，
                # 数字要显示这一轮真正在跑的值
                self.var_pomo.set(int(pomo.get("minutes", self.app.pomo_minutes)))
                self.var_pomo_break.set(int(pomo.get("break", self.app.pomo_break)))
            elif getattr(self, "_pomo_was_running", False):
                # 刚结束：回到「下次开始用什么时长」的默认值，不动用户
                # 正在输入、还没开始的编辑
                self.var_pomo.set(self.app.pomo_minutes)
                self.var_pomo_break.set(self.app.pomo_break)
            self._pomo_lock(running)
            self._pomo_was_running = running
        except tk.TclError:
            return

    def _toggle_pomodoro(self):
        if self.app.pomodoro:
            self.app.stop_pomodoro()
        else:
            # 以页面上的自定义时长开始，并记住为下次默认
            try:
                mins = int(self.var_pomo.get())
                rest = int(self.var_pomo_break.get())
            except (ValueError, tk.TclError):
                mins, rest = self.app.pomo_minutes, self.app.pomo_break
            self.app.set_pomo_minutes(mins, rest)
            self.app.start_pomodoro(mins, rest)
        self.sync_pomo()

    def _pick_hotkey(self):
        """弹出捕获框：按下组合键即可自定义全局热键。"""
        HotkeyDialog(self.app, self.app, on_save=self._save_hotkey)

    def _save_hotkey(self, mod, vk):
        self.app.cfg.set_setting("hotkey_mod", int(mod or 0))
        self.app.cfg.set_setting("hotkey_vk", int(vk or 0))
        self.app.reload_hotkey()
        self.app._show_page("settings", force=True)

    def _reset_hotkey(self):
        # 清掉自定义值，让它回到默认（如果被占用会自动换备用组合）
        self.app.cfg.settings.pop("hotkey_mod", None)
        self.app.cfg.settings.pop("hotkey_vk", None)
        self.app.cfg.save()
        self.app.reload_hotkey()
        self.app._show_page("settings", force=True)

    def _toggle_hotkey(self):
        self.app.cfg.set_setting("hotkey_enabled", self._hk_var.get())
        self.app.reload_hotkey()
        self.app._show_page("settings", force=True)

    def _toggle_monitor(self):
        self.app.cfg.set_setting("pet_monitor", self._monitor_var.get())
        pet = getattr(self.app, "_pet", None)
        if pet is not None:
            pet._monitor_on = self._monitor_var.get()
            if not self._monitor_var.get():
                pet._bubble.hide()
                pet._sys_state = "idle"
                pet._set_face("idle")

    def _pick_theme(self):
        # 走 switch_theme 而不是 _apply_theme：设置页里选主题也要有扩散动画，
        # 圆心仍是顶栏那颗主题按钮（主题切换在界面上的位置就那一个）
        self.app.switch_theme(self.var.get())

    def _pick_tile_size(self):
        """改磁贴尺寸档位：写进配置，并让已缓存的首页立刻重排一次。"""
        self.cfg.set_setting("tile_size", self._tile_var.get())
        page = getattr(self.app, "_pages", {}).get("home")
        if page is not None:
            page.refresh(rescan=False)

    def sync_pet(self):
        """桌宠开关变了就地同步这颗按钮。

        以前走 _show_page(force=True) 整页重建，页面会先塌一下再撑回来、
        滚动位置和焦点也一并丢掉——看起来就是「抽一下」。这里只改文案和
        强调色，其余控件原地不动。
        """
        btn = getattr(self, "_pet_btn", None)
        if btn is None:
            return
        active = self.app.pet_active()
        btn.set_text("收起宠物" if active else "召唤宠物")
        btn.set_primary(not active)

    def _pet(self):
        """召唤 / 收起桌宠，并把按钮文字同步过来。"""
        self.app._toggle_pet()
        self.sync_pet()


PAGES = (DesktopPage, CategoriesPage, StatsPage,
         CountdownPage, SettingsPage)
PAGE_BY_KEY = {p.key: p for p in PAGES}
