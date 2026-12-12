# -*- coding: utf-8 -*-
"""主框架（Shell）：左侧边栏导航 + 右侧主内容区。

布局约定：
    左侧边栏  ── 顶部：用户头像 / 当前用户
              ── 中部：导航菜单（首页 / 分类 / 统计 / 时间管理 / 设置）
              ── 底部：折叠侧边栏、退出
    右侧主区  ── 顶部标题条 + 下方内容区（点击左侧菜单切换页面）

具体页面在 gui/pages.py 里实现，这里只负责路由与全局能力
（主题、桌宠、窗口居中）。
"""
import ctypes
import os
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox

from core.config import ConfigManager
from core.icons import icon_png  # noqa: F401（保持与旧引用兼容）
from core import hotkey
from gui.theme import DEFAULT_THEME, THEMES, THEME_NAMES, get_theme
from gui.fonts import font
from gui.tokens import (AVATAR, BTN_H, FS, NAV_H, NAV_H_MIN, NAV_H_SM,
                        NAV_ICON, NAV_ICON_SM, NAV_PAD, SIDEBAR_W,
                        SIDEBAR_W_MINI, SP, TEXT_PAD, TOPBAR_H, px)
from gui.pages import PAGE_BY_KEY, DesktopPage, APP_VERSION
from gui.navicons import IconLabel
from gui import reveal
from gui.widgets import (center_window, fit_label, load_image_file, hline,
                         IconButton, ModernButton, RoundedEntry, ScrolledFrame,
                         Tooltip, install_input_mode)

APP_TITLE = "墨墨桌面管理助手"
# 窗口尺寸也随 DPI 缩放：字体在高分屏上被 Tk 放大，窗口、下限不同步的话
# 内容根本装不下（v1.9 里侧栏文字被截，就是容器没跟着字走）
WIN_W, WIN_H = px(1120), px(700)
MIN_W, MIN_H = px(560), px(420)   # 能缩到的最小尺寸（和普通软件一样可以缩得很小）
# 窄到这个宽度就自动收起侧边栏，把宽度让给内容区：阈值取「内容区至少还剩
# MIN_W」——栏加宽后 780 会留下过窄的内容区，反而不如收起侧栏。
AUTO_COLLAPSE_W = MIN_W + SIDEBAR_W
# 再窄就藏起标题条里的状态文字。这里不能用 px()：它比较的是
# winfo_width()（物理像素），而 px(700) 在 200% 缩放下是 1400，
# 1280 的窗口会永远显示不出副标题（实测就是这样丢的）。
NARROW_W = 700

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "assets")

# 导航菜单：(页面 key, 线性图标名, 名称) —— 图标统一由 gui/navicons.py 绘制
NAV_ITEMS = (
    ("home", "home", "首页"),
    ("categories", "grid", "分类管理"),
    ("stats", "chart", "数据统计"),
    ("countdowns", "calendar", "时间管理"),
    ("settings", "gear", "设置"),
)

# 页面 key -> 中文名：AI 上下文里要告诉模型「用户现在在哪一页」，
# 「这里还有几个没整理」这类问句才有指代对象。
PAGE_LABELS = {key: label for key, _icon, label in NAV_ITEMS}

MOD_LABEL = ((hotkey.MOD_WIN, "Win"), (hotkey.MOD_CONTROL, "Ctrl"),
             (hotkey.MOD_ALT, "Alt"), (hotkey.MOD_SHIFT, "Shift"))


class App(tk.Tk):
    """主窗口：侧边栏 + 内容区。"""

    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.config_mgr = ConfigManager()
        self.config_mgr.error_reporter = self._on_save_error
        self.cfg = self.config_mgr      # 简写别名（桌宠等模块用）
        self.theme_name = self.config_mgr.get_setting("theme", DEFAULT_THEME)
        self.C = get_theme(self.theme_name)
        self.collapsed = bool(self.config_mgr.get_setting("sidebar_collapsed", False))
        self._pet = None            # 桌面悬浮宠物（None = 未召唤）
        self.pomodoro = None        # 番茄钟 {"phase","end","minutes","break","paused",...}
        self._pomo_tick_job = None
        self._quitting = False      # 退出中：桌宠收起的回调不再改写持久化状态
        self.current_key = "home"
        self.current_page = None
        self._photos = []           # 头像等图片引用，防止被回收
        self.query = ""             # 全局搜索关键字（空 = 不过滤）
        self.search_entry = None
        self._search_job = None     # 搜索输入的防抖定时器（见 _on_search_changed）
        self._hidden = False        # 被全局热键隐藏
        self._notice_text = ""      # 顶栏一次性告知（配置找回 / 重置），空 = 不显示
        self._notice_detail = ""    # 悬停提示里的完整说明
        self.hk = hotkey.GlobalHotkey()

        try:
            from core import sysinfo as _sysinfo
            _sysinfo.prime()        # 预热 CPU / 网速采样基准
        except Exception:
            pass

        self.configure(bg=self.C["app_bg"])
        self._set_icon()
        self.minsize(MIN_W, MIN_H)
        if not self._restore_geometry():
            self._fit_to_screen()
        self.bind("<Configure>", self._on_window_resize)

        self._build_shell()
        self._show_page("home")
        self._notify_load_status()

        self.bind("<F5>", self._on_f5)
        # 深浅色快捷键：Windows 上按住 Shift 时的 keysym 是大写 D，两个都绑上
        for seq in ("<Control-Shift-KeyPress-D>", "<Control-Shift-KeyPress-d>"):
            self.bind(seq, self._on_theme_hotkey)
        self.bind_all("<MouseWheel>", self._on_wheel)
        # 记「最近一次是鼠标还是键盘」：焦点环只跟键盘走，跳出去再回来不诈尸
        install_input_mode(self)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self._init_hotkey()
        self._restore_pomodoro()          # 重启后恢复计时（退出不再丢一轮专注）
        if self.config_mgr.get_setting("pet_visible", False):
            self.after(500, self._toggle_pet)   # 召唤状态持久化：重启自动召回墨墨

    def _fit_to_screen(self):
        """初始大小不超过屏幕的 90% —— 小屏笔记本上别一启动就顶满屏。"""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        center_window(self,
                      max(MIN_W, min(WIN_W, int(sw * 0.9))),
                      max(MIN_H, min(WIN_H, int(sh * 0.88))))

    def _on_window_resize(self, event=None):
        """窗口被拉窄到一定程度时自动收起侧边栏，把宽度让给内容区。

        只在「这次折叠是自动的」时才自动展开，不覆盖用户手动折叠的意图；
        自动折叠也不写进配置，下次启动仍是用户自己选的状态。
        """
        if event is not None and event.widget is not self:
            return
        w = self.winfo_width()
        if w <= 1:
            return
        if w >= AUTO_COLLAPSE_W:
            self._search_expanded = False
        if (w < AUTO_COLLAPSE_W and not self.collapsed
                and not getattr(self, "_search_expanded", False)):
            self._auto_collapsed = True
            self.toggle_sidebar(persist=False)
        elif w >= AUTO_COLLAPSE_W and getattr(self, "_auto_collapsed", False):
            self._auto_collapsed = False
            self.toggle_sidebar(persist=False)
        self._update_topbar_density()
        # Configure 触发时子控件还没重新布局，量到的高度是旧的，
        # 所以这里补一次空闲后的重排（只在档位真变了才重建，不会抖）
        self._relayout_nav_if_needed()
        self.after_idle(self._relayout_nav_if_needed)

    def _update_topbar_density(self):
        """副标题只在有内容时显示，很窄的窗口里也藏起来。

        副标题现在只承担「这一页的实时数据」（共 24 项 / 3 个待办），
        不再写「像手机桌面一样管理你的图标」这类功能说明——页面自己是
        能看懂的，不需要额外一行小字解释。没有数据可写就整条不占位。
        """
        sub = getattr(self, "page_sub", None)
        if sub is None:
            return
        try:
            text = sub.cget("text")
        except tk.TclError:            # 换主题时这套外壳正在销毁
            return
        if not text or self.winfo_width() < NARROW_W:
            sub.pack_forget()
        else:
            try:
                sub.pack(side="left", padx=SP["xs"])
            except tk.TclError:
                pass

    def _restore_geometry(self):
        """恢复上次退出时的窗口大小和位置。

        用户把窗口拉大是想一直用这个尺寸——每次启动都回到初始大小等于白调。
        换过显示器 / 拔掉外接屏时旧坐标可能整个跑到屏幕外，这里做夹限兜底。
        """
        geom = str(self.config_mgr.get_setting("window_geometry", "") or "")
        m = re.match(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$", geom)
        if not m:
            return False
        w, h, x, y = (int(v) for v in m.groups())

        # 夹限的边界必须是「窗口所在的那块显示器」，不能是主屏。
        # winfo_screenwidth() 只描述主屏：副屏摆在主屏左侧时 x 为负，
        # 旧的 max(0, x) 会把窗口强行拽回主屏；摆在右侧则被
        # min(x, sw-120) 拽回。多屏用户每次启动窗口都自己跑回去。
        areas = self._monitor_workareas()
        if areas:
            l, t, r, b = self._pick_workarea(areas, x, y, w, h)
        else:
            l = t = 0
            r, b = self.winfo_screenwidth(), self.winfo_screenheight()
        avail_w, avail_h = r - l, b - t

        # 下限必须引用 MIN_W/MIN_H：早先这里写死 900×560，于是
        # 「能把窗口缩多小」和「记住你上次缩到多大」两个特性互相打架——
        # 缩到 600×450 退出，下次启动又被弹回 900×560。
        w, h = max(MIN_W, min(w, avail_w)), max(MIN_H, min(h, avail_h))
        # 至少留 120px 在屏内，保证标题栏抓得住、能拖回来
        x = max(l, min(x, l + avail_w - 120))
        y = max(t, min(y, t + avail_h - 120))
        self.geometry(f"{w}x{h}+{x}+{y}")
        return True

    def _monitor_workareas(self):
        """所有显示器的可用工作区 [(left, top, right, bottom), ...]。

        取 rcWork 而不是 rcMonitor：任务栏占掉的那条不该算进可用区域。
        拿不到（非 Windows / API 异常）时返回 []，调用方退回主屏尺寸。
        """
        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

        areas = []

        def _cb(hmon, hdc, lprc, data):
            try:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    areas.append((r.left, r.top, r.right, r.bottom))
            except Exception:
                pass            # 单块屏取不到就跳过，别拖垮整个恢复流程
            return 1

        try:
            proto = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p,
                                       ctypes.c_void_p,
                                       ctypes.POINTER(_RECT), ctypes.c_void_p)
            ctypes.windll.user32.EnumDisplayMonitors(None, None, proto(_cb), 0)
        except (AttributeError, OSError):
            return []

        # 单位自检：进程若没声明 DPI 感知，Win32 返回的是被系统虚拟化过的
        # 逻辑像素，而 Tk 的 geometry 用物理像素——两者混用会把窗口夹小一半
        # （200% 缩放最明显）。用主屏宽度做参照，比例对不上就整体换算。
        try:
            sys_w = ctypes.windll.user32.GetSystemMetrics(0)
            tk_w = self.winfo_screenwidth()
            if sys_w > 0 and tk_w > 0 and abs(sys_w - tk_w) > 2:
                k = tk_w / float(sys_w)
                if 1.1 < k < 4.0:
                    areas = [tuple(int(round(v * k)) for v in a) for a in areas]
        except Exception:
            pass
        return areas

    @staticmethod
    def _pick_workarea(areas, x, y, w, h):
        """挑窗口该留在哪块屏：交集面积最大的；完全在屏外就取中心最近的。"""
        def overlap(a):
            l, t, r, b = a
            iw = min(x + w, r) - max(x, l)
            ih = min(y + h, b) - max(y, t)
            return iw * ih if iw > 0 and ih > 0 else 0

        best = max(areas, key=overlap)
        if overlap(best) > 0:
            return best
        # 上次那块屏拔掉了：放到中心点最近的那块，而不是硬拽回主屏左上角
        cx, cy = x + w // 2, y + h // 2
        return min(areas, key=lambda a: (cx - (a[0] + a[2]) // 2) ** 2 +
                                        (cy - (a[1] + a[3]) // 2) ** 2)

    def _save_geometry(self):
        """退出前记下窗口大小位置（最小化时不存，否则下次启动位置是垃圾值）。

        旧代码用 geom.startswith("-") 判断最小化——但 Tk 最小化时返回的是
        "314x50+-32000+-32000" 这种，以数字开头，判断永远不成立；反过来坐标
        真为负时（副屏在主屏左侧）又会被误跳过。用 wm state 才是准的。
        """
        try:
            if self.state() == "iconic":      # 最小化：坐标是 -32000 占位值
                return
            geom = self.geometry()
        except tk.TclError:
            return
        if geom and not geom.startswith("-"):
            self.config_mgr.set_setting("window_geometry", geom)

    # ---------------- 全局热键 ----------------
    def _init_hotkey(self):
        """按配置注册全局热键，并开始轮询（每 200ms 看一次）。"""
        enabled = bool(self.config_mgr.get_setting("hotkey_enabled", True))
        if not enabled:
            self.hk.unregister()
            return
        mod = int(self.config_mgr.get_setting("hotkey_mod", hotkey.DEFAULT_HOTKEY[0]) or 0)
        vk = int(self.config_mgr.get_setting("hotkey_vk", hotkey.DEFAULT_HOTKEY[1]) or 0)
        self.hk_auto = ""
        try:
            hwnd = int(self.winfo_id())
        except Exception:
            hwnd = None
        if not self.hk.register(mod, vk, hwnd):
            # 组合被别的程序占了：自动换一个能用的（并写回配置，界面显示一致）
            for m, v in hotkey.HOTKEY_FALLBACKS:
                if (m, v) == (mod, vk):
                    continue
                if self.hk.register(m, v, hwnd):
                    self.config_mgr.set_setting("hotkey_mod", m)
                    self.config_mgr.set_setting("hotkey_vk", v)
                    self.hk_auto = ("「%s」被其它程序占用，已自动改用「%s」"
                                    % (hotkey.combo_text(mod, vk),
                                       hotkey.combo_text(m, v)))
                    break
            else:
                # 候选组合全部注册失败：不能静默——用户会以为热键没生效是
                # 自己的操作问题。设置页会显示这条提示，引导手动改组合。
                self.hk_auto = ("全局热键注册失败（候选组合可能都被占用），"
                                "请在下方手动更换组合")
        if not getattr(self, "_hotkey_polling", False):
            self._hotkey_polling = True     # 轮询链只启动一次
            self.after(200, self._hotkey_poll)

    def _hotkey_poll(self):
        try:
            if self.hk.poll():
                self.toggle_window()
        except Exception:
            pass
        self.after(200, self._hotkey_poll)

    def hotkey_text(self) -> str:
        """当前热键的可读文本（供设置页显示）。"""
        if not self.config_mgr.get_setting("hotkey_enabled", True):
            return "（已关闭）"
        mod = int(self.config_mgr.get_setting("hotkey_mod", hotkey.DEFAULT_HOTKEY[0]) or 0)
        vk = int(self.config_mgr.get_setting("hotkey_vk", hotkey.DEFAULT_HOTKEY[1]) or 0)
        return hotkey.combo_text(mod, vk) or "（未设置）"

    def reload_hotkey(self):
        """设置页改完热键后重新注册。"""
        self.hk.unregister()
        self._init_hotkey()

    def toggle_window(self):
        """热键：一键呼出 / 隐藏主窗口。"""
        if self._hidden or str(self.state()) == "withdrawn":
            self.deiconify()
            self.lift()
            try:
                self.attributes("-topmost", True)
                self.after(200, lambda: self.attributes("-topmost", False))
            except tk.TclError:
                pass
            self.focus_force()
            self._hidden = False
        else:
            self._hidden = True
            self.withdraw()
            pet = getattr(self, "_pet", None)
            if pet is not None:
                try:
                    pet._bubble.say(f"按 {self.hotkey_text()} 可以随时叫我回来～", 4000)
                except Exception:
                    pass

    def _on_save_error(self, err: str):
        """config.json 写盘失败的提示（exe 装进只读目录 / 盘满时会走到）。"""
        try:
            messagebox.showwarning(
                "⚠ 配置保存失败",
                "config.json 写入失败：%s\n\n本次修改只保留在内存中，重启后会"
                "丢失。建议把程序放到有写入权限的目录。" % err,
                parent=self)
        except Exception:
            pass

    def _notify_load_status(self):
        """配置层记录了"这次读取不顺利"时，告知用户一次。

        以前用 messagebox 模态弹窗，启动就被一个"确定"挡住；而 config.json
        缺失 + .bak 还在时每次启动都会走到这条路，于是每次开都弹一遍。现在
        改走顶栏小字：不打断操作、点一下跳设置页看详情，主题重建后仍在。
        """
        status = getattr(self.config_mgr, "load_status", "")
        note = getattr(self.config_mgr, "status_note", "")
        if not status:
            # 无事故但值得说一声的情况（主文件缺失、已从备份找回）
            quiet = getattr(self.config_mgr, "load_note", "")
            if quiet:
                self._show_notice("已从备份找回配置", quiet)
            return
        title = "配置已自动恢复" if status == "recovered" else "配置已重置为默认"
        tip = ("备份文件可以在程序目录下找到（config.json.bak）；"
               "损坏的原件没有删除，已改名保留。"
               if status == "recovered" else
               "建议先检查程序目录下的 config.json.corrupt-* 文件。")
        self._show_notice(title, "%s\n\n%s" % (note, tip))

    def _show_notice(self, text: str, detail: str = ""):
        """在顶栏挂一条可持续显示的提示（不弹窗、不抢焦点）。"""
        self._notice_text, self._notice_detail = text, detail or text
        label = getattr(self, "notice_label", None)
        if label is None:
            return
        try:
            label.config(text=text)
            if not label.winfo_ismapped():
                label.pack(side="left", padx=SP["md"])
                label.bind("<Button-1>", lambda e: self._show_page("settings"))
                Tooltip(label, self._notice_detail, c=self.C)
        except tk.TclError:
            pass

    def _set_icon(self):
        ico = os.path.join(ASSETS, "momo.ico")
        if os.path.isfile(ico):
            try:
                self.iconbitmap(ico)
            except tk.TclError:
                pass

    # ---------------- 整体骨架 ----------------
    def _build_shell(self):
        """左侧边栏 + 右侧（标题条 + 内容区）。"""
        self._build_sidebar()

        self.main = tk.Frame(self, bg=self.C["app_bg"])
        self.main.pack(side="left", fill="both", expand=True)

        topbar = tk.Frame(self.main, bg=self.C["topbar_bg"], height=TOPBAR_H)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)
        self.page_title = tk.Label(topbar, text="", bg=self.C["topbar_bg"],
                                   fg=self.C["text"],
                                   font=font(FS["title"], "bold"))
        # 和页面内容的左边距取同一档（SP["lg"] = _toolbar / 滚动区用的值）。
        # 标题原先用 xl，比下面的按钮多缩进一格，五个页面都歪在一条线上。
        self.page_title.pack(side="left", padx=SP["lg"])
        self.page_sub = tk.Label(topbar, text="", bg=self.C["topbar_bg"],
                                 fg=self.C["sidebar_muted"],
                                 font=font(FS["xs"]))
        self.page_sub.pack(side="left", padx=SP["xs"])
        # 一次性告知（配置找回 / 重置）用顶栏小字，不弹模态框打断启动；
        # 主题重建时会照 self._notice_text 自动还原。点一下去设置页看详情。
        self.notice_label = tk.Label(topbar, text=self._notice_text,
                                     bg=self.C["topbar_bg"],
                                     fg=self.C["warn"],
                                     font=font(FS["xs"]),
                                     cursor="hand2")
        if self._notice_text:
            self.notice_label.pack(side="left", padx=SP["md"])
            self.notice_label.bind("<Button-1>",
                                   lambda e: self._show_page("settings"))
            if self._notice_detail:
                Tooltip(self.notice_label, self._notice_detail, c=self.C)
        # 右上角两颗图标按钮。创建顺序 = Tab 顺序（Tk 按控件创建先后遍历），
        # 所以先建 AI、后建主题，键盘 Tab 才是从左往右走；pack 反过来，
        # 先 pack 主题才贴最右。
        #
        # AI 助手是「随时问一句」的能力，每页都该够得着——放在设置页
        # 要滚一屏多才找到。
        self.ai_btn = IconButton(
            topbar, c=self.C, name="spark",
            command=self.open_ai_chat, bg=self.C["topbar_bg"],
            tooltip="问墨墨 · AI 助手")
        # 深浅色一键切换（先 pack 到 right 才贴最右，番茄钟排在它左边）
        self.theme_btn = IconButton(
            topbar, c=self.C, name=self._theme_icon(),
            command=self.toggle_theme, bg=self.C["topbar_bg"],
            tooltip=self._theme_tip())
        self.theme_btn.pack(side="right", padx=(SP["none"], SP["xl"]))
        self.ai_btn.pack(side="right", padx=(SP["none"], SP["md"]))
        # 番茄钟常驻状态（右侧）：不召唤桌宠也能在任何页面看到剩余时间，
        # 点击直达时间管理页
        self._pomo_label = tk.Label(topbar, text="", bg=self.C["topbar_bg"],
                                    fg=self.C["accent"],
                                    font=font(FS["sm"], "bold"),
                                    cursor="hand2")
        self._pomo_label.pack(side="right", padx=SP["xl"])
        self._pomo_label.bind("<Button-1>",
                              lambda e: self._show_page("countdowns"))
        hline(self.main, self.C["divider"], pady=SP["none"])

        self.content = tk.Frame(self.main, bg=self.C["app_bg"])
        self.content.pack(fill="both", expand=True)

    # ---------------- 左侧边栏 ----------------
    def _build_sidebar(self):
        c = self.C
        w = SIDEBAR_W_MINI if self.collapsed else SIDEBAR_W
        self.sidebar = tk.Frame(self, bg=c["sidebar_bg"], width=w)
        # 主区已存在时（切页/折叠重建侧栏），必须插到它前面，否则会跑到右边
        if getattr(self, "main", None) is not None:
            self.sidebar.pack(side="left", fill="y", before=self.main)
        else:
            self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        self._build_user_block()
        self._build_search()
        hline(self.sidebar, c["divider"], padx=SP["md"], pady=(SP["sm"], SP["sm"]))
        # 先建底部键再建导航：pack 按「打包顺序」分配空间，窗口很矮时
        # 后打包的会被挤没——以前最后才打包底部键，560×420 下「折叠/退出」
        # 被压成 2px 直接看不见。导航区是可压缩的那一个（见 _nav_metrics）。
        self._build_footer()
        self._nav_buttons()

    def _build_user_block(self):
        """顶部品牌区：墨墨头像 + 软件全名 + 版本 / 当前用户。

        软件名是第一眼的品牌信息，以前侧栏只有头像和用户名，名字压根没
        露出来。现在头像在左、文字列在右：名字一行（完整显示），版本和
        用户信息一行小字。文字走 fit_label，栏宽不够时按像素截断加省略号，
        不会出现半个字。

        这里只放「这是什么软件、当前是谁」——归类数以前也挂在这一列，
        但它既不是身份信息、又不随页面变化，和统计页的顶栏副标题同屏重复，
        还只在侧栏展开时才存在。数字现在只在有归属的页面里出现。
        """
        c = self.C
        box = tk.Frame(self.sidebar, bg=c["sidebar_bg"])
        box.pack(fill="x", padx=SP["md"], pady=(SP["lg"], SP["sm"]))
        avatar = load_image_file(os.path.join(ASSETS, "momo-open.png"),
                                 AVATAR, self._photos)
        if self.collapsed:
            # 折叠态只留头像（居中），名字和版本放不下就不硬塞
            if avatar is not None:
                tk.Label(box, image=avatar, bg=c["sidebar_bg"]).pack(expand=True)
            else:
                tk.Label(box, text="🐙", bg=c["sidebar_bg"],
                         font=font(FS["xl"])).pack(expand=True)
            return
        if avatar is not None:
            tk.Label(box, image=avatar, bg=c["sidebar_bg"]).pack(
                side="left", anchor="n", padx=(SP["none"], SP["sm"]))
        else:
            tk.Label(box, text="🐙", bg=c["sidebar_bg"],
                     font=font(FS["xl"])).pack(side="left", anchor="n")

        texts = tk.Frame(box, bg=c["sidebar_bg"])
        texts.pack(side="left", fill="x", expand=True)
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "本机用户"
        for text, color_key, size, weight in (
                (APP_TITLE, "text", FS["sm"], "bold"),
                (f"{APP_VERSION} · {user}", "sidebar_muted", FS["xs"], "normal")):
            lab = tk.Label(texts, text=text, bg=c["sidebar_bg"], fg=c[color_key],
                           font=font(size, weight), anchor="w")
            lab.pack(fill="x", expand=True)
            fit_label(lab, text, pad=TEXT_PAD)


    # ---------------- 全局搜索 ----------------
    def _build_search(self):
        """导航上方的全局搜索框：输入即过滤首页桌面项 / 分类。"""
        c = self.C
        box = tk.Frame(self.sidebar, bg=c["sidebar_bg"])
        box.pack(fill="x", padx=SP["md"], pady=(SP["sm"], SP["none"]))

        if self.collapsed:
            # 折叠态只放一个放大镜，点它会自动展开侧边栏并聚焦
            btn = tk.Frame(box, bg=c["search_bg"], height=BTN_H, cursor="hand2")
            btn.pack(fill="x")
            btn.pack_propagate(False)
            IconLabel(btn, "search", NAV_ICON, c["nav_icon"],
                          bg=c["search_bg"]).pack(
                expand=True)
            for w in (btn,):
                w.bind("<Button-1>", lambda e: self._expand_search())
            box.bind("<Button-1>", lambda e: self._expand_search())
            return

        self.search_var = tk.StringVar(value=self.query)
        entry = RoundedEntry(
            box, c, textvariable=self.search_var, height=BTN_H,
            on_clear=lambda: self._set_query(""),
            on_return=lambda e: self._open_first_result(),
            on_escape=lambda e: self._set_query(""))
        entry.pack(fill="x")
        self.search_entry = entry
        self.search_var.trace_add("write", self._on_search_changed)

    def _expand_search(self):
        if self.collapsed:
            # 用户主动展开：标记一下，免得「窗口还窄」的自动折叠立刻把它收回去
            self._search_expanded = True
            self.toggle_sidebar()
        entry = getattr(self, "search_entry", None)
        if entry is not None:
            entry.focus_set()

    def _on_search_changed(self, *_):
        """输入时实时过滤，但先等 120ms 再动手。

        搜索态会把命中项全部平铺（含已归类的），一次 refresh 要重建几十个
        磁贴、重新解码图标；逐字符重建在连续输入时会反复闪。120ms 比正常
        打字的间隔略长，能把手速快的几笔并成一次，慢速输入仍是一字一跳。
        """
        job = getattr(self, "_search_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
        self._search_job = self.after(120, self._apply_search)

    def _apply_search(self):
        self._search_job = None
        self._set_query(self.search_var.get())

    def _set_query(self, text: str):
        # 立即路径（回车、清除 ×、Esc）要顶掉排队中的防抖任务，否则它 120ms
        # 后会把刚才已经应用过的关键字再跑一遍
        job = getattr(self, "_search_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass
            self._search_job = None
        q = (text or "").strip()
        if q == self.query:
            return
        self.query = q
        page = getattr(self, "current_page", None)
        if self.current_key == "home" and page is not None:
            page.refresh(rescan=False)
        else:
            self._show_page("home")

    def _clear_search(self):
        if getattr(self, "search_var", None) is not None:
            self.search_var.set("")
        self._set_query("")

    def _open_first_result(self):
        """回车：直接打开搜索结果里的第一项。"""
        page = getattr(self, "current_page", None)
        if self.current_key != "home" or page is None:
            return
        if not getattr(page, "open_first", None):
            return
        if not page.open_first():
            messagebox.showinfo("搜索", "没有找到匹配的项目～", parent=self)

    def _nav_buttons(self):
        """中部导航菜单（单独一个容器，切页时只重建这里）。

        expand=True 不是为了占满，而是让这个框「吃掉剩余高度」——
        于是 winfo_height() 就是实际能分给导航的空间，窗口变矮时
        _nav_metrics() 靠它把行高压紧，而不是让底部的键被挤没。
        """
        c = self.C
        self._nav_frame = tk.Frame(self.sidebar, bg=c["sidebar_bg"])
        self._nav_frame.pack(fill="both", expand=True, pady=SP["xs"])
        # 绑在自己的 Configure 上：这个框的高度就是「实际分到多少」，
        # 比在窗口 Configure 里量可靠（那时子控件还没重新布局，量到的是旧值）
        self._nav_frame.bind("<Configure>", lambda e: self._relayout_nav_if_needed())
        self._nav_density = None
        self._render_nav_items()

    # ---- 矮窗口下的导航密度 ----
    def _nav_metrics(self):
        """(行高, 上下间距)：够高就用 NAV_H，不够就按比例压紧。

        压到 NAV_H_MIN 还不够时不再裁掉后面的项——那比行矮更糟——而是
        继续把行高压到「均分能拿到的值」，6 个导航项永远都看得见。
        """
        avail = self._nav_frame.winfo_height()
        if avail <= 1:
            return NAV_H, SP["xs"]          # 还没布局出来，先用标准值
        per = avail / float(len(NAV_ITEMS))
        pad = int(min(SP["xs"], max(0, (per - NAV_H) / 2.0)))
        cap = per - 2 * pad
        h = int(max(min(NAV_H_MIN, cap), min(NAV_H, cap)))
        return h, pad

    def _relayout_nav_if_needed(self):
        """窗口高度变了就重排导航（只在档位真变了时才重建，避免抖动）。"""
        if getattr(self, "_nav_frame", None) is None:
            return
        m = self._nav_metrics()
        if m == self._nav_density:
            return
        self._nav_density = m
        self._render_nav_items()

    def _render_nav_items(self):
        """画出导航条目（切页时只重画这几条，搜索框和用户区不受影响）。"""
        for w in self._nav_frame.winfo_children():
            w.destroy()
        for key, icon, label in NAV_ITEMS:
            self._nav_item(self._nav_frame, key, icon, label)

    def _nav_item(self, parent, key, icon, label):
        """一条导航：线性图标 + 文字，选中项左侧有强调色竖条。"""
        c = self.C
        active = (key == self.current_key)
        bg = c["sidebar_active"] if active else c["sidebar_bg"]
        fg = c["accent"] if active else c["text"]
        icon_fg = c["accent"] if active else c["nav_icon"]
        h, pad = self._nav_metrics()

        item = tk.Frame(parent, bg=bg, cursor="hand2")
        item.pack(fill="x", padx=SP["sm"], pady=pad)
        inner = tk.Frame(item, bg=bg, height=h)
        inner.pack(fill="x")
        inner.pack_propagate(False)

        if active and not self.collapsed:
            tk.Frame(inner, bg=c["accent"], width=3).pack(
                side="left", fill="y", padx=(SP["none"], SP["sm"]))
        ic = IconLabel(inner, icon, min(NAV_ICON, max(px(14), h - px(8))), icon_fg,
                       bg=bg)
        if self.collapsed:
            ic.place(relx=0.5, rely=0.5, anchor="center")
            targets = [item, inner, ic]
        else:
            ic.pack(side="left", padx=NAV_PAD)
            lab = tk.Label(inner, text=label, bg=bg, fg=fg, anchor="w",
                           font=font(FS["sm"], "bold" if active else "normal"))
            # expand=True 让文字吃掉整条剩余宽度：这样它的可用宽度是固定的
            # （不随文字长短变化），fit_label 才有稳定的基准去判断放不放得下
            lab.pack(side="left", fill="x", expand=True,
                     padx=(SP["none"], TEXT_PAD))
            fit_label(lab, label, pad=TEXT_PAD)
            targets = [item, inner, ic, lab]

        hover_bg = c["sidebar_active"] if active else c["sidebar_hover"]
        enter, leave = self._hover_group(targets, bg, hover_bg)
        for w in targets:
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", lambda e, k=key: self._show_page(k))
        return item

    @staticmethod
    def _hover_group(widgets, normal_bg, hover_bg):
        """侧边栏菜单项的 hover：整条（含图标 / 文字）一起换底色。"""
        def paint(color):
            for w in widgets:
                try:
                    w.configure(bg=color)
                except tk.TclError:
                    pass

        def enter(e=None):
            paint(hover_bg)

        def leave(e=None):
            paint(normal_bg)
        return enter, leave

    def _build_footer(self):
        """左下角功能键：折叠侧边栏 / 退出（同样是统一线性图标）。"""
        c = self.C
        foot = tk.Frame(self.sidebar, bg=c["sidebar_bg"])
        foot.pack(side="bottom", fill="x", pady=SP["sm"])
        hline(foot, c["divider"], padx=SP["md"], pady=(SP["none"], SP["sm"]))
        for icon, label, cmd in (
                ("collapse", "折叠侧边栏" if not self.collapsed else "展开侧边栏",
                 self.toggle_sidebar),
                ("power", "退出", self._quit)):
            item = tk.Frame(foot, bg=c["sidebar_bg"], cursor="hand2")
            item.pack(fill="x", padx=SP["sm"], pady=SP["xs"])
            inner = tk.Frame(item, bg=c["sidebar_bg"], height=NAV_H_SM)
            inner.pack(fill="x")
            inner.pack_propagate(False)
            ic = IconLabel(inner, icon, NAV_ICON_SM, c["nav_icon"],
                            bg=c["sidebar_bg"])
            if self.collapsed:
                ic.place(relx=0.5, rely=0.5, anchor="center")
                targets = [item, inner, ic]
            else:
                ic.pack(side="left", padx=NAV_PAD)
                lab = tk.Label(inner, text=label, bg=c["sidebar_bg"],
                               fg=c["sidebar_muted"], anchor="w",
                               font=font(FS["sm"]))
                lab.pack(side="left", fill="x", expand=True,
                         padx=(SP["none"], TEXT_PAD))
                fit_label(lab, label, pad=TEXT_PAD)
                targets = [item, inner, ic, lab]
            enter, leave = self._hover_group(targets, c["sidebar_bg"],
                                             c["sidebar_hover"])
            normal_fg = c["nav_icon"]
            for w in targets:
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)
                w.bind("<Button-1>", lambda e, f=cmd: f())
            ic.bind("<Enter>", lambda e, i=ic: i.set_color(c["text"]))
            ic.bind("<Leave>", lambda e, i=ic: i.set_color(normal_fg))

    # ---------------- 页面路由 ----------------
    def _error_page(self, key, page_cls, exc):
        """页面构造失败时的兜底：错误信息 + 重试按钮，导航保持可用。

        没有这个兜底时，任一页构造抛异常会被 Tk 回调吞掉——表现为
        「点导航什么都没发生」，用户连原因都看不到（v1.12 倒数日
        解包 bug 就是这么拖垮整个页面的）。
        """
        import traceback
        traceback.print_exc()          # 细节进控制台 / 日志，界面只给结论
        c = self.C
        frame = tk.Frame(self.content, bg=c["app_bg"])
        box = tk.Frame(frame, bg=c["app_bg"])
        box.pack(expand=True)
        tk.Label(box, text="⚠️", bg=c["app_bg"], fg=c["text"],
                 font=font(FS["hero"])).pack()
        tk.Label(box, text="「%s」页面加载失败" % page_cls.title,
                 bg=c["app_bg"], fg=c["text"],
                 font=font(FS["md"], "bold")).pack(pady=(SP["sm"], SP["xs"]))
        tk.Label(box, text=str(exc) or exc.__class__.__name__, bg=c["app_bg"],
                 fg=c["sidebar_muted"], font=font(FS["xs"]),
                 wraplength=px(360), justify="center").pack()

        def retry():
            self._pages.pop(key, None)
            self._show_page(key)

        ModernButton(box, text="重试", command=retry, c=c, primary=True,
                     bg=c["app_bg"]).pack(pady=SP["md"])
        return frame

    def _show_page(self, key: str, force: bool = False):
        """切换右侧主内容区显示的页面。

        页面实例会被缓存：切走时只是 pack_forget（不再销毁重建），
        切回来时再 pack 出来。好处是
          · 不会每次点导航都重扫一遍桌面、重建搜索框（丢了输入焦点）；
          · 视觉上也不闪。
        force=True 时强制重建（比如刚改完分类、需要彻底刷新的场合）。
        """
        if key not in PAGE_BY_KEY:
            key = "home"
        self.current_key = key
        page_cls = PAGE_BY_KEY[key]

        # 先清掉上一页的状态文字：副标题位只放当前页的实时数据，
        # 页面在构造 / refresh 里会自己写回来（update_topbar）。
        # 不清的话，没有状态可写的页面会留着上一页的「共 24 项」。
        sub = getattr(self, "page_sub", None)
        if sub is not None:
            try:
                sub.config(text="")
                sub.pack_forget()
            except tk.TclError:
                pass

        pages = getattr(self, "_pages", None)
        if pages is None:
            pages = self._pages = {}
        page = pages.get(key)
        if page is not None and force:
            hide = getattr(page, "on_hide", None)      # 先停掉它的定时器等副作用
            if hide is not None:
                try:
                    hide()
                except Exception:
                    pass
            try:
                page.destroy()
            except tk.TclError:
                pass
            pages.pop(key, None)
            page = None
        if page is None:
            try:
                page = page_cls(self.content, self)
            except Exception as exc:                    # 页面构造崩了不能拖垮导航
                page = self._error_page(key, page_cls, exc)
            pages[key] = page

        for k, p in pages.items():
            if p is page:
                continue
            try:
                p.pack_forget()
            except tk.TclError:
                continue
            hide = getattr(p, "on_hide", None)
            if hide is not None:
                try:
                    hide()          # 页面有后台任务时可在这里停掉（通用钩子）
                except tk.TclError:
                    pass
        page.pack(fill="both", expand=True)
        self.current_page = page
        self.page_title.config(text=page_cls.title)
        # 页面没有 subtitle 时保留它自己在构造期写进去的实时数据
        if page_cls.subtitle:
            self.page_sub.config(text=page_cls.subtitle)
            self._update_topbar_density()

        # 侧边栏只更新高亮（不再整体销毁重建，搜索框焦点得以保留）
        if getattr(self, "_nav_frame", None) is not None:
            try:
                self._render_nav_items()
            except tk.TclError:
                pass

        show = getattr(page, "on_show", None)
        if show is not None:
            show()
        elif hasattr(page, "refresh"):
            page.refresh()

    def update_topbar(self, text: str, source=None):
        """页面把自己的状态写回顶部标题条（如项目数量）。

        页面实例是缓存的：切走只是 pack_forget，它的延迟任务（首页那 150ms
        重排、补图标的 after）照样到点执行。那时它已经不是当前页，写进来就
        会把新页面的副标题盖成旧文案——切到「时间管理」显示「共 24 项」。

        所以带上 source（发起写入的页面），只接受当前页的写入；source=None
        留给 App 自己用。返回是否真的写进去，方便调用方判断。
        """
        sub = getattr(self, "page_sub", None)
        if sub is None:
            return False
        if source is not None and source is not getattr(self, "current_page", None):
            return False
        try:
            sub.config(text=text)
        except tk.TclError:        # 换主题时整套外壳在重建，控件已经没了
            return False
        self._update_topbar_density()
        return True

    def refresh_current_page(self):
        page = getattr(self, "current_page", None)
        if page is not None and hasattr(page, "refresh"):
            page.refresh()

    def toggle_sidebar(self, persist=True):
        """折叠 / 展开侧边栏。

        persist=False 用于「窗口太窄自动收起」这种临时动作——不写进配置，
        免得用户只是缩了一下窗口，下次启动侧边栏就一直是折叠的。
        """
        self.collapsed = not self.collapsed
        if persist:
            self.config_mgr.set_setting("sidebar_collapsed", self.collapsed)
            self._auto_collapsed = False
        self.sidebar.destroy()
        self._build_sidebar()

    # ---------------- 主题 ----------------
    # 按钮图标表达「点一下会切到哪儿」：浅色下显示月亮，深色下显示太阳
    THEME_ICONS = {"light": "moon", "dark": "sun"}
    THEME_HOTKEY_TIP = "Ctrl+Shift+D"

    def _theme_icon(self) -> str:
        return self.THEME_ICONS.get(self.theme_name, "moon")

    def _theme_tip(self) -> str:
        """顶栏按钮的悬停提示：说清楚切到哪一侧、快捷键是什么。"""
        target = "浅色模式" if self.theme_name == "dark" else "深色模式"
        return "切换到%s（%s）" % (target, self.THEME_HOTKEY_TIP)

    def toggle_theme(self):
        """一键切换深浅色：顶栏按钮与 Ctrl+Shift+D 共用这一个入口。"""
        self.switch_theme("light" if self.theme_name == "dark" else "dark")

    def switch_theme(self, name: str):
        """带圆形扩散的主题切换：从主题按钮处铺满整页。

        扩散圆心取主题按钮的中心（快捷键触发时也是同一个点——它就是「主题
        切换」这个动作在界面上的位置）。抓图/建窗失败时 ``reveal.play`` 会
        安静地退化成直接切换，这里不用分支。
        """
        if name == self.theme_name:
            return
        if getattr(self, "_iris_overlay", None) is not None:
            # 上一次扩散还没播完：不叠第二层覆盖层。此时屏幕上是「新界面 +
            # 一圈旧图」，再截一次图会把这张混合画面当成旧界面存下来，
            # 越点越乱——直接瞬切到底，状态永远是干净的。
            reveal.abort(self)
            self._apply_theme(name)
            return
        origin = reveal.origin_of(self, getattr(self, "theme_btn", None))
        reveal.play(self, origin, lambda: self._apply_theme(name))

    def _on_theme_hotkey(self, event=None):
        self.toggle_theme()
        return "break"

    def _apply_theme(self, name: str):
        """切换主题：更新配色、保存配置、重建整个界面。"""
        if name not in THEMES:
            name = DEFAULT_THEME
        self.theme_name = name
        self.C = get_theme(name)
        self.config_mgr.set_setting("theme", name)
        self.configure(bg=self.C["app_bg"])
        for w in self.winfo_children():
            if isinstance(w, tk.Frame):
                w.destroy()
        self.sidebar = None
        self.main = None
        self.content = None
        self._pages = {}        # 换主题等于整套重建，缓存的页面一并作废
        self._photos = []
        self._build_shell()
        self._show_page(self.current_key)

    # ---------------- 桌面宠物 ----------------
    def pet_active(self) -> bool:
        return getattr(self, "_pet", None) is not None

    def show_pet(self) -> bool:
        """召唤桌面上的墨墨；已经在了就返回 False（幂等）。

        幂等是刻意的：AI 工具只提供「打开 / 收起」两个独立动作，没有 toggle。
        若把它做成开关，「打开桌宠」这句话在桌宠已开时会**把它关掉** ——
        同一句话两种结果，用户会直接认为它听错了。
        """
        if self.pet_active():
            return False
        from gui.pet import DesktopPet
        self._pet = DesktopPet(self)
        self.config_mgr.set_setting("pet_visible", True)
        self._sync_pet_button()      # 设置页正开着时，按钮要变「收起宠物」
        return True

    def hide_pet(self) -> bool:
        """收起桌宠；本来就没召唤返回 False（幂等）。"""
        if not self.pet_active():
            return False
        try:
            self._pet.on_close()     # 内部回调 _on_pet_closed 会把 _pet 置 None
        except Exception:
            pass
        return True

    def _toggle_pet(self):
        """召唤 / 收起切换（设置页与托盘开关用它，保持原有开关语义）。"""
        if self.pet_active():
            self.hide_pet()
        else:
            self.show_pet()

    def _sync_pet_button(self):
        """就地刷新设置页那颗桌宠按钮（不重建整页，避免页面抽动）。

        召唤和收起都要刷：AI 也能开关桌宠，如果只在收起时同步，用户停在设置页
        让墨墨「叫出桌宠」，按钮还写着「召唤宠物」，状态就是错的。
        """
        if self.current_key != "settings":
            return
        page = getattr(self, "_pages", {}).get("settings")
        sync = getattr(page, "sync_pet", None)
        if sync is not None:
            try:
                sync()
            except tk.TclError:
                pass

    def _sync_pomo_spins(self):
        """AI 改了默认时长后，把设置页那两个输入框就地刷成新值。

        不刷的话用户会看到「输入框写着 45，但番茄钟实际开出来 30」——
        和桌宠按钮那处是同一类问题：数据改了，界面还停在旧值上。
        """
        page = getattr(self, "_pages", {}).get("settings")
        if page is None:
            return
        for attr, value in (("var_pomo", self.pomo_minutes),
                            ("var_pomo_break", self.pomo_break)):
            var = getattr(page, attr, None)
            if var is not None:
                try:
                    var.set(int(value))
                except (tk.TclError, ValueError):
                    pass

    def _on_pet_closed(self):
        """桌宠被收起时的回调：同步设置页按钮状态。"""
        self._pet = None
        # 退出程序时收起桌宠不算「用户主动收起」——保留召唤状态，
        # 下次启动墨墨还在（_quit 会先置 _quitting）
        if not getattr(self, "_quitting", False):
            self.config_mgr.set_setting("pet_visible", False)
        self._sync_pet_button()

    # ---------------- 番茄钟 ----------------
    POMO_MIN, POMO_MAX = 1, 600        # 允许自定义的范围（分钟）
    POMO_TICK_MS = 1000                # 计时心跳：驱动顶栏倒计时 + 阶段切换

    @property
    def pomo_minutes(self) -> int:
        """用户设置的专注时长（分钟）。"""
        try:
            v = int(self.cfg.get_setting("pomodoro_minutes", 45))
        except (TypeError, ValueError):
            v = 45
        return max(self.POMO_MIN, min(self.POMO_MAX, v))

    @property
    def pomo_break(self) -> int:
        """用户设置的休息时长（分钟）。"""
        try:
            v = int(self.cfg.get_setting("pomodoro_break", 5))
        except (TypeError, ValueError):
            v = 5
        return max(self.POMO_MIN, min(self.POMO_MAX, v))

    def set_pomo_minutes(self, minutes, break_minutes=None):
        """把用户自定义的番茄钟时长写入配置。"""
        self.cfg.set_setting("pomodoro_minutes", self.pomo_minutes
                             if minutes is None else
                             max(self.POMO_MIN, min(self.POMO_MAX, int(minutes))))
        if break_minutes is not None:
            self.cfg.set_setting("pomodoro_break", self.pomo_break
                                 if break_minutes is None else
                                 max(self.POMO_MIN,
                                     min(self.POMO_MAX, int(break_minutes))))
        return self.pomo_minutes

    def start_pomodoro(self, minutes=None, break_minutes=None):
        """开启番茄钟：进入专注阶段，落盘 + 启动计时心跳。

        minutes 为 None 时使用用户设置好的默认时长。
        """
        mins = self.pomo_minutes if minutes is None else int(minutes)
        mins = max(self.POMO_MIN, min(self.POMO_MAX, mins))
        rest = self.pomo_break if break_minutes is None else int(break_minutes)
        rest = max(self.POMO_MIN, min(self.POMO_MAX, rest))
        self.pomodoro = {"phase": "focus", "end": time.time() + mins * 60,
                         "minutes": mins, "break": rest,
                         "paused": False, "pause_left": 0.0}
        self.cfg.save_pomodoro(dict(self.pomodoro))
        self._pomo_start_tick()
        self._update_pomo_label()
        self.refresh_pomodoro_ui()

    def pause_pomodoro(self):
        """暂停：记下剩余秒数，心跳不停（顶栏仍显示「已暂停」）。"""
        p = self.pomodoro
        if not p or p.get("paused"):
            return
        p["pause_left"] = max(0.0, p["end"] - time.time())
        p["paused"] = True
        self.cfg.save_pomodoro(dict(p))
        self._update_pomo_label()
        self.refresh_pomodoro_ui()

    def resume_pomodoro(self):
        """继续：按剩余秒数重新推算结束时刻。"""
        p = self.pomodoro
        if not p or not p.get("paused"):
            return
        p["end"] = time.time() + p.get("pause_left", 0)
        p["paused"] = False
        self.cfg.save_pomodoro(dict(p))
        self._pomo_start_tick()
        self._update_pomo_label()
        self.refresh_pomodoro_ui()

    def pause_or_resume_pomodoro(self):
        if self.pomodoro and self.pomodoro.get("paused"):
            self.resume_pomodoro()
        else:
            self.pause_pomodoro()

    def stop_pomodoro(self):
        """手动结束：清状态（落盘）+ 收起桌宠头上的倒计时。"""
        self.pomodoro = None
        self.cfg.save_pomodoro(None)
        self._pomo_stop_tick()
        self._update_pomo_label()
        self._pet_pomodoro_end("stop")
        # 结束可能来自桌宠气泡 / 设置页 / 时间管理页，三处的按钮都该跟着
        # 回到「没在跑」；这里统一广播一次，页面各自就地改，不再重建。
        self.refresh_pomodoro_ui()

    # ---- 计时心跳与阶段切换 ----
    def _pomo_start_tick(self):
        self._pomo_stop_tick()
        self._pomo_tick_job = self.after(self.POMO_TICK_MS, self._pomo_tick)

    def _pomo_stop_tick(self):
        job = getattr(self, "_pomo_tick_job", None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._pomo_tick_job = None

    def _pomo_tick(self):
        self._pomo_tick_job = None
        p = self.pomodoro
        if not p:
            self._update_pomo_label()
            return
        if not p.get("paused") and time.time() >= p.get("end", 0):
            self._pomo_phase_done()
            return
        self._update_pomo_label()
        self._pomo_tick_job = self.after(self.POMO_TICK_MS, self._pomo_tick)

    def _pomo_phase_done(self):
        """一个阶段（专注 / 休息）到点：提醒 + 询问进入下一阶段。"""
        p = self.pomodoro or {}
        phase = p.get("phase", "focus")
        mins = int(p.get("minutes", self.pomo_minutes))
        rest = int(p.get("break", self.pomo_break))
        if phase == "focus":
            try:
                self.cfg.record_pomo(mins)      # 记一轮专注（统计页用）
            except Exception:
                pass
            self._pet_pomodoro_end("done", mins, rest)
            self._alert("🍅 专注完成",
                        f"{mins} 分钟专注完成！\n\n站起来活动一下，"
                        f"休息 {rest} 分钟吧～")
            if messagebox.askyesno(
                    "☕ 开始休息",
                    f"现在开始休息 {rest} 分钟吗？\n（休息结束会提醒你）",
                    parent=self):
                self.pomodoro = {"phase": "rest",
                                 "end": time.time() + rest * 60,
                                 "minutes": mins, "break": rest,
                                 "paused": False, "pause_left": 0.0}
                self.cfg.save_pomodoro(dict(self.pomodoro))
                self._pomo_start_tick()
            else:
                self.pomodoro = None
                self.cfg.save_pomodoro(None)
        else:
            self._alert("☕ 休息结束", f"{rest} 分钟休息结束，精神焕发！")
            if messagebox.askyesno("🍅 下一轮",
                                   f"开始下一轮专注（{mins} 分钟）吗？",
                                   parent=self):
                self.start_pomodoro(mins, rest)
                return
            self.pomodoro = None
            self.cfg.save_pomodoro(None)
        self._update_pomo_label()
        self.refresh_pomodoro_ui()

    def _restore_pomodoro(self):
        """重启后恢复计时：退出不再丢一轮专注。

        * 暂停中  → 原样恢复成暂停，等手动继续
        * 未到期  → 继续走表
        * 已到期  → 退出期间完成的补记统计，并明确告知（不静默）
        """
        raw = self.cfg.get_setting("pomodoro")
        if not isinstance(raw, dict) or not raw.get("end"):
            return
        try:
            state = {"phase": "rest" if raw.get("phase") == "rest" else "focus",
                     "end": float(raw.get("end")),
                     "minutes": int(raw.get("minutes") or self.pomo_minutes),
                     "break": int(raw.get("break") or self.pomo_break),
                     "paused": bool(raw.get("paused")),
                     "pause_left": float(raw.get("pause_left") or 0)}
        except (TypeError, ValueError):
            self.cfg.save_pomodoro(None)
            return
        if state["paused"] or state["end"] > time.time():
            self.pomodoro = state
            self._pomo_start_tick()
            self._update_pomo_label()
            self.refresh_pomodoro_ui()
            return
        # 退出期间已到点
        self.cfg.save_pomodoro(None)
        if state["phase"] == "focus":
            try:
                self.cfg.record_pomo(state["minutes"])
            except Exception:
                pass
            self._alert("🍅 番茄钟补签",
                        f"你有一个 {state['minutes']} 分钟的番茄钟\n"
                        "在程序关闭期间完成了，已补记到统计里！")

    def _alert(self, title, msg):
        """番茄钟到点提醒：声音 + 任务栏闪烁 + 窗口藏着时自动唤起。

        不再只靠一个模态弹窗——窗口被热键藏到后台时弹窗根本看不见。
        """
        try:
            ctypes.windll.user32.MessageBeep(0x00000040)   # MB_ICONASTERISK
        except Exception:
            pass
        try:
            if self._hidden or str(self.state()) == "withdrawn":
                self.deiconify()
                self.lift()
                self._hidden = False
        except tk.TclError:
            pass
        try:   # 任务栏图标闪烁：窗口在别的窗口后面也能引起注意
            ctypes.windll.user32.FlashWindow(int(self.winfo_id()), True)
        except Exception:
            pass
        try:
            messagebox.showinfo(title, msg, parent=self)
        except Exception:
            pass

    # ---------------- AI 对话 ----------------
    def open_ai_chat(self):
        """打开 AI 对话窗（顶栏星芒按钮）。

        常驻按钮容易被连点，所以做成单例：已经开着就提到最前面，不叠窗口。
        关掉之后再点能开新的——用 winfo_exists() 判，而不是靠一个永久的
        「已打开」标记。
        """
        from gui.pages import AIChatDialog   # 延迟导入：启动时不加载对话框
        win = getattr(self, "_ai_dialog", None)
        try:
            if win is not None and win.winfo_exists():
                win.deiconify()
                win.lift()
                win.focus_force()
                return
        except tk.TclError:
            pass
        self._ai_dialog = AIChatDialog(self, self)

    def _ai_items(self):
        """取一份桌面项列表给 AI 用（快照与工具共用同一份，避免扫两遍）。

        优先复用首页已经扫好并回填过分类的结果；首页还没建时才自己扫。
        跑在子线程里，因此只碰纯数据。
        """
        page = (getattr(self, "_pages", None) or {}).get("home")
        items = list(getattr(page, "items", None) or ())
        if items:
            return items
        try:
            from core.scanner import scan_desktop
            return scan_desktop()
        except Exception:
            return []

    def ai_context_snapshot(self, items=None):
        """把当前桌面状态压成一段事实文本，供 AI 对话做上下文注入。

        没有这段，「帮我看看还有几个软件没归类」这类问题模型根本无从回答：
        它手上只有用户那一句话，只能反过来问「你把清单告诉我」。

        跑在 ask_momo 的子线程里，因此只碰 cfg 和页面里的纯数据，
        绝不调用任何 Tk 方法（控件访问必须回主线程）。
        """
        from core.ai_context import build_context

        if items is None:
            items = self._ai_items()
        try:
            return build_context(self.cfg, items,
                                 page_label=PAGE_LABELS.get(self.current_key, ""))
        except Exception:
            return ""      # 上下文拼不出来就退化成纯问答，别挡住回答

    def run_on_main(self, fn, timeout=10.0):
        """从子线程同步执行一件必须跑在主线程的活，并把返回值带回去。

        Tk 控件只能在主线程碰，而 AI 的工具是在工作线程里被调用的。
        做法：`after(0, job)` 把活排进主线程队列 + Event 等结果。
        主线程此时在 mainloop 里，等这一小会儿不会死锁（活儿本身是毫秒级的
        界面操作，不含网络和扫描）。
        """
        if threading.current_thread() is threading.main_thread():
            return fn()

        box = {}
        done = threading.Event()

        def job():
            try:
                box["value"] = fn()
            except Exception as exc:      # 原样带回子线程再抛，别在主线程里吞
                box["error"] = exc
            finally:
                done.set()

        try:
            self.after(0, job)
        except tk.TclError:
            raise RuntimeError("窗口已关闭，动作没有执行")
        if not done.wait(timeout):
            raise RuntimeError("界面没有响应，动作超时未执行")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _ai_dispatch(self, name, args):
        """AI 动作的统一出口（在工作线程被调用）：切到主线程执行。"""
        return self.run_on_main(lambda: self._ai_do(name, args))

    def _ai_do(self, name, args):
        """执行 AI 要求的界面动作（必须在主线程）。返回值直接喂回模型。

        只做「可逆、不弹窗、不动用户数据」的动作；每个分支都要回一句
        message，模型照着说才不会自己编结果。
        """
        if name == "set_theme":
            theme = args["theme"]
            label = "深色" if theme == "dark" else "浅色"
            if theme == self.theme_name:
                return {"ok": True, "changed": False, "theme": theme,
                        "message": "现在已经是%s模式了" % label}
            # 不走圆形扩散：这是对话里的瞬时操作，430ms 动画只会让人干等
            self._apply_theme(theme)
            self.after(0, self._retint_ai_dialog)
            return {"ok": True, "changed": True, "theme": theme,
                    "message": "已切换到%s模式" % label}

        if name == "start_pomodoro":
            minutes = args.get("minutes")
            if self.pomodoro:
                return {"ok": False,
                        "error": "已经有一个番茄钟在跑了，先结束它再开新的"}
            self.start_pomodoro(minutes)
            done = self.pomo_minutes if minutes is None else int(minutes)
            return {"ok": True, "minutes": done,
                    "message": "已开始 %d 分钟专注" % done}

        if name == "stop_pomodoro":
            if not self.pomodoro:
                return {"ok": True, "changed": False, "message": "现在没有在跑番茄钟"}
            self.stop_pomodoro()
            return {"ok": True, "changed": True, "message": "番茄钟已结束"}

        if name == "open_page":
            key = args["page"]
            self._show_page(key)
            return {"ok": True, "page": key,
                    "message": "已打开「%s」" % PAGE_LABELS.get(key, key)}

        if name == "show_pet":
            if not self.show_pet():
                return {"ok": True, "changed": False, "visible": True,
                        "message": "墨墨已经在桌面上啦，不用再召唤一次"}
            return {"ok": True, "changed": True, "visible": True,
                    "message": "墨墨已经跳到桌面上了"}

        if name == "hide_pet":
            if not self.hide_pet():
                return {"ok": True, "changed": False, "visible": False,
                        "message": "现在桌面上本来就没有桌宠"}
            return {"ok": True, "changed": True, "visible": False,
                    "message": "桌宠已经收起来了"}

        if name == "set_pomodoro_defaults":
            if self.pomodoro:
                return {"ok": False,
                        "error": "番茄钟正在跑，先结束它再改默认时长"}
            self.set_pomo_minutes(args.get("focus_minutes"),
                                  args.get("break_minutes"))
            self._sync_pomo_spins()
            return {"ok": True, "focus_minutes": self.pomo_minutes,
                    "break_minutes": self.pomo_break,
                    "message": "默认时长已改成专注 %d 分钟、休息 %d 分钟"
                               % (self.pomo_minutes, self.pomo_break)}

        if name == "add_countdown":
            from core import countdown as cd
            cid = self.cfg.add_countdown(args["title"], args["date"],
                                         args.get("note", ""),
                                         args.get("repeat", False))
            self._ai_refresh_pages()
            item = self.cfg.get_countdown(cid) or {}
            info = cd.describe(item)
            return {"ok": True, "id": cid, "title": item.get("title", ""),
                    "date": item.get("date", ""), "days": info["days"],
                    "message": "已新建倒计时「%s」：%s（%s）"
                               % (item.get("title", ""), item.get("date", ""),
                                  info["text"])}

        if name == "add_plan":
            pid = self.cfg.add_plan(args["title"], args.get("date", ""),
                                    args.get("note", ""))
            self._ai_refresh_pages()
            item = self.cfg.get_plan(pid) or {}
            date = item.get("date") or ""
            return {"ok": True, "id": pid, "title": item.get("title", ""),
                    "date": date,
                    "message": "已新建计划「%s」%s"
                               % (item.get("title", ""),
                                  "，日期 %s" % date if date else "（不限日期）")}

        if name == "set_plan_done":
            from core.ai_data import match_title
            # plans 是 @property，不能加括号（加了会 TypeError）
            item, err = match_title(list(self.cfg.plans or []), args["title"],
                                    "日程计划")
            if err:
                return {"ok": False, "error": err["error"],
                        "candidates": err.get("candidates") or []}
            done = bool(args.get("done", True))
            title = item.get("title", "")
            if bool(item.get("done")) == done:
                return {"ok": True, "changed": False, "title": title,
                        "done": done,
                        "message": "「%s」本来就是%s的"
                                   % (title, "已完成" if done else "未完成")}
            self.cfg.update_plan(item.get("id"), done=done)
            self._ai_refresh_pages()
            return {"ok": True, "changed": True, "title": title, "done": done,
                    "message": "已把「%s」标记为%s" % (title, "完成" if done else "未完成")}

        if name == "remove_item":
            return self._ai_propose_delete(args["kind"], args["title"])

        if name == "add_category":
            new_name = args["name"]
            if not self.cfg.add_category(new_name):
                return {"ok": False,
                        "error": "「%s」这个分类已经存在（或名字不合法），换一个吧"
                                 % new_name,
                        "categories": list(self.cfg.categories)}
            self._ai_refresh_pages()
            return {"ok": True, "name": new_name,
                    "categories": list(self.cfg.categories),
                    "message": "已新建分类「%s」" % new_name}

        if name == "rename_category":
            old, new = args["old"], args["new"]
            cats = list(self.cfg.categories)
            if old not in cats:
                return {"ok": False,
                        "error": "没有叫「%s」的分类。现有分类：%s"
                                 % (old, "、".join(cats) or "（还没有）")}
            if old == new:
                return {"ok": True, "changed": False, "message": "名字没变，还是「%s」" % old}
            if new in cats:
                return {"ok": False, "error": "已经有叫「%s」的分类了" % new}
            self.cfg.rename_category(old, new)
            self._ai_refresh_pages()
            return {"ok": True, "changed": True, "old": old, "new": new,
                    "message": "已把「%s」改名为「%s」，原来归在这个分类下的项目"
                               "也跟着换了" % (old, new)}

        if name == "propose_assign":
            return self._ai_propose_assign(args)

        return {"ok": False, "error": "不支持的动作：%s" % name}

    # ---------------- AI 归类提案（写盘前必须用户确认） ----------------
    def _ai_propose_delete(self, kind, title):
        """挂一张「确认删除」的卡片，**不写盘**。

        倒计时 / 计划 / 分类删了就没有回收站，所以和归类走同一条路子：
        模型只负责说清要删哪一条，真正 remove 由用户点「确认删除」触发。
        """
        from core import ai_data

        items = getattr(self, "_ai_items_cache", None) or self._ai_items()
        try:
            prop = ai_data.build_delete_proposal(kind, self.cfg, title, items)
        except ValueError as e:
            return {"ok": False, "error": str(e)}

        pending = getattr(self, "_ai_pending", None)
        if pending is None:
            pending = self._ai_pending = []
        pending.append(prop)
        return {"ok": True, "status": "awaiting_confirmation",
                "label": prop["label"], "title": prop["title"],
                "message": "已生成删除「%s」的确认卡片，等用户点「确认删除」才会"
                           "真的删掉——用户点之前不要说他删好了。"
                           % prop["title"]}

    def _ai_confirm_delete(self, prop):
        """用户点了「确认删除」：真正落盘（卡片按钮直接调，已在主线程）。"""
        from core.ai_data import KIND_CATEGORY, KIND_COUNTDOWN, KIND_PLAN

        kind, target = prop.get("kind"), prop.get("target")
        ok = False
        if kind == KIND_COUNTDOWN:
            ok = self.cfg.remove_countdown(target)
        elif kind == KIND_PLAN:
            ok = self.cfg.remove_plan(target)
        elif kind == KIND_CATEGORY:
            if target in self.cfg.categories:
                self.cfg.remove_category(target)
                ok = True
        prop["state"] = "applied" if ok else "failed"
        if ok:
            self._ai_refresh_pages()
        return ok

    def _ai_propose_assign(self, args):
        """算出「哪些项要归到哪个分类」，**不写盘**，挂到待确认列表等界面画卡片。

        模型拿到的是 status=awaiting_confirmation，措辞里明确要求它不要说
        「已经归好了」——真写盘发生在用户点「应用」之后（`_ai_apply_assign`）。
        """
        from core.ai_assign import build_proposal

        items = getattr(self, "_ai_items_cache", None) or self._ai_items()
        try:
            prop = build_proposal(self.cfg, items, args.get("category"),
                                  args.get("items"))
        except ValueError as e:
            return {"ok": False, "error": str(e)}

        pending = getattr(self, "_ai_pending", None)
        if pending is None:
            pending = self._ai_pending = []
        prop["id"] = "assign-%d" % (len(pending) + 1)
        prop["state"] = "pending"
        pending.append(prop)

        cat = prop["category"]
        if prop["total"] <= 0:
            return {"ok": True, "status": "nothing_to_do", "total": 0,
                    "category": cat,
                    "message": "没有需要改的项目，可能它们已经在「%s」里了" % cat}
        return {"ok": True, "status": "awaiting_confirmation",
                "total": prop["total"], "category": cat,
                "message": "已生成提案：把 %d 个项目归到「%s」。界面已经弹出确认"
                           "卡片，等用户点「应用」才会真正生效——用户点之前不要"
                           "说已经归好了。" % (prop["total"], cat)}

    def _ai_apply_assign(self, prop):
        """用户点了「应用」：真正写 config.json（卡片按钮直接调，已在主线程）。"""
        paths = [c["path"] for c in (prop.get("changes") or [])]
        n = self.cfg.assign_batch(paths, prop["category"]) if paths else 0
        prop["state"] = "applied"
        prop["applied"] = n
        self._ai_refresh_pages()
        return n

    def _ai_undo_assign(self, prop):
        """撤销刚才那次归类：逐项还原（原本未分类的摘掉，不是写成空分类名）。"""
        pairs = [(c["path"], c["old"]) for c in (prop.get("changes") or [])]
        n = self.cfg.restore_batch(pairs)
        prop["state"] = "undone"
        self._ai_refresh_pages()
        return n

    def _ai_refresh_pages(self):
        """归类后让各页面按最新配置重新解析分类。

        `DesktopPage.refresh(rescan=False)` 会重新 `cfg.get_category()` 回填
        `item.category`，所以不必重扫桌面（扫描要几百毫秒）。分类页 / 统计页
        的 refresh 不接受 rescan 参数，退化成无参调用。

        刷新失败不能影响归类结果本身——数据已经落盘了，界面最多慢一拍。
        """
        for page in (getattr(self, "_pages", None) or {}).values():
            refresh = getattr(page, "refresh", None)
            if not callable(refresh):
                continue
            try:
                refresh(rescan=False)
            except TypeError:          # 该页 refresh 不收 rescan
                try:
                    refresh()
                except Exception:
                    pass
            except Exception:
                pass

    def _retint_ai_dialog(self):
        """主界面换主题后，让对话窗按新配色重建（聊天记录保留）。"""
        win = getattr(self, "_ai_dialog", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            win.retint()
        except tk.TclError:
            pass
        except Exception:
            pass        # 重绘失败不能影响已经完成的主题切换

    def ask_momo(self, question, on_done=None, on_start=None,
                 context=None, system_prompt=None, tools=True, history=None):
        """主窗口级 AI 入口：子线程发请求，回调刷新 UI，不卡界面。

        on_start(text)：请求发出前在主线程回调（用于显示「思考中…」）。
        on_done(text)：拿到结果后在主线程回调（用于显示回复）。
        context：环境事实快照。默认（None）自动取当前桌面状态；显式传空串
                 才是纯问答。业务侧要喂自定义数据（比如某个弹窗的选中集）
                 就直接传，不必再改本函数。
        system_prompt：换人设 / 换任务口径；None 用 ai_client 的默认提示词。
        tools：是否开放工具。开=查询（桌面数据）+ 动作（切主题 / 番茄钟 / 翻页）；
               关掉就是纯问答，模型只能靠 context 里那点信息作答。
        history：之前的对话 [{"role","content"}]，由调用方用
                 `core.ai_history.build_history()` 生成（已裁剪、已排除当前问题）。
                 默认 None = 单轮问答（旧行为）。

        线程安全：子线程里拿到结果后用 self.after(0, ...) 切回主线程，
        绝不从子线程直接碰任何 Tk 控件；动作类工具经 run_on_main 回主线程执行。
        """
        def _worker():
            from core.ai_client import DEFAULT_SYSTEM_PROMPT, ask_ai
            items = self._ai_items()      # 一次扫描，快照与查询工具共用
            # 归类提案要在主线程算（_ai_do），主线程重扫桌面会卡界面，
            # 所以把这一份扫描结果留给他复用。
            self._ai_items_cache = items
            ctx = self.ai_context_snapshot(items) if context is None else context
            tool_schema = tool_runner = None
            if tools:
                from core import ai_actions, ai_tools
                query_run = ai_tools.make_runner(self.cfg, items)
                action_run = ai_actions.make_runner(self._ai_dispatch)

                def tool_runner(name, arguments=""):
                    # 动作工具改界面、查询工具读数据，按名字分流
                    if ai_actions.is_action(name):
                        return action_run(name, arguments)
                    return query_run(name, arguments)

                # 把用户现有分类名注入 schema，模型才不会现编分类名
                tool_schema = ai_actions.tool_schemas(self.pomo_minutes,
                                                      self.cfg.categories,
                                                      self.pomo_break)
            answer = ask_ai(question, system_prompt or DEFAULT_SYSTEM_PROMPT,
                            ctx, tools=tool_schema, tool_runner=tool_runner,
                            history=history)
            # 切回主线程刷新 UI
            try:
                self.after(0, lambda: on_done(answer) if on_done else None)
            except tk.TclError:
                pass   # 窗口已关闭，忽略

        if on_start:
            on_start()
        threading.Thread(target=_worker, daemon=True).start()

    def _update_pomo_label(self):
        """顶栏右侧的番茄钟状态：任何页面都看得见剩余时间。"""
        lab = getattr(self, "_pomo_label", None)
        if lab is None:
            return
        text = ""
        p = self.pomodoro
        try:
            if p:
                if p.get("paused"):
                    text = "⏸ 番茄钟已暂停"
                else:
                    left = max(0, int(p.get("end", 0) - time.time()))
                    m, s = divmod(left, 60)
                    icon = "☕ 休息 " if p.get("phase") == "rest" else "🍅 "
                    text = f"{icon}{m:02d}:{s:02d}"
        except Exception:
            text = ""
        try:
            lab.config(text=text)
        except tk.TclError:
            pass

    def _pet_pomodoro_end(self, kind, minutes=0, break_minutes=0):
        kind = "done" if kind == "done" else "stop"
        if kind == "done":
            self.pomodoro = None
        pet = getattr(self, "_pet", None)
        if pet is None:
            return
        try:
            pet.on_pomodoro_end(kind, minutes, break_minutes)
        except Exception:
            pass

    def refresh_pomodoro_ui(self):
        """番茄钟状态变化后，刷新可能正在显示的页面（时间管理 / 设置）。

        两个页面都只就地改控件：整页 destroy 再建会把滚动位置和焦点一起
        丢掉（v1.18.11 修过同一类问题）。设置页那行也只是多了一处「时长框
        置灰只读」，同样不需要重建。
        """
        key = self.current_key
        if key not in ("countdowns", "settings"):
            return
        page = (getattr(self, "_pages", None) or {}).get(key)
        if page is None:
            return
        sync = getattr(page, "_sync_pomo_buttons" if key == "countdowns"
                       else "sync_pomo", None)
        if sync is not None:
            sync()

    # ---------------- 事件 ----------------
    def _on_f5(self, event=None):
        self.refresh_current_page()

    def _on_wheel(self, event):
        """全局唯一的滚轮入口（"all" 级只绑这一处）。

        指针悬在哪个 ScrolledFrame 上就滚哪个；不在任何 ScrolledFrame 上时，
        才考虑转发给当前页面的画布（首页网格）。bind_all 会收到应用内「所有」
        控件的滚轮事件——设置页、弹窗、对话框里滚动鼠标时不许连带滚动背后的
        首页网格，所以两条路都先做命中判断。

        以前 ScrolledFrame 自己在 Enter/Leave 里 bind_all / unbind_all 抢滚轮，
        而 unbind_all 会把「all」标签上的绑定整条删掉，连这里的全局处理器一起
        带走 —— 逛过一次设置页，首页网格就永久滚不动了。
        """
        # 1) 落在可滚动容器上：交给它自己滚（指针可能停在内层控件上，向上找）
        w = self.winfo_containing(event.x_root, event.y_root)
        while w is not None:
            if isinstance(w, ScrolledFrame):
                if w.on_wheel(event):
                    return "break"
                break       # 是滚动容器但内容没超出：别穿透到背后的首页网格
            w = getattr(w, "master", None)

        # 2) 否则只认落在当前页面画布（或其后代）上的事件
        canvas = getattr(getattr(self, "current_page", None), "canvas", None)
        if canvas is None:
            return
        w = event.widget
        while w is not None and w is not canvas:
            w = getattr(w, "master", None)
        if w is not canvas:
            return
        try:
            canvas.yview_scroll(-1 * (event.delta // 120), "units")
        except tk.TclError:
            pass

    def _quit(self):
        """退出程序。

        不再弹「确定要退出吗」确认框：这是个常驻工具，退出成本很低
        （配置与窗口位置都已持久化），每次都拦一道反而碍事。
        收尾动作一个都不能少——番茄钟停表、热键注销、桌宠状态落盘、
        窗口大小位置保存，缺一项都会让下次启动表现异常。
        """
        self._quitting = True
        self._pomo_stop_tick()
        try:
            self.hk.unregister()
        except Exception:
            pass
        if self.pet_active():
            try:
                self._pet.on_close()
            except Exception:
                pass
        self._save_geometry()
        self.destroy()
