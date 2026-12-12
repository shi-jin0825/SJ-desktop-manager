# -*- coding: utf-8 -*-
"""通用小工具：窗口居中、图片/PhotoImage 处理、圆角矩形、打开目标等。

放在独立模块里，是为了让 gui.app（主框架）和 gui.pages（各页面）
都能引用，不会互相循环导入。
"""
import base64
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox

from gui.navicons import ICONS, IconLabel, draw_icon
from gui import elevation
from gui import fonts
from gui.tokens import BAR_H, BTN_H_LG, BTN_H_SM, BTN_PAD, CHECKBOX, FS, RADIO, SP, px


# ---- 输入方式：鼠标还是键盘 ----
# 焦点环只该给键盘用户看。上一版用「按下鼠标后 0.4 秒内不画」来区分，
# 但有些按钮点完焦点会离开主窗再回来：点「打开桌面」跳去资源管理器，
# 点「管理分类」弹出对话框——回到应用时早就过了 0.4 秒，焦点落回按钮，
# 环就亮起来，看着像按钮被选中了（accent 是蓝色，像系统焦点框）。
#
# 所以不猜时间，记来源：鼠标按过就是 pointer，按下 Tab 才转回 keyboard。
# 环只在 keyboard 模式下画，跳出去再回来也不会诈尸。
INPUT_POINTER = "pointer"
INPUT_KEYBOARD = "keyboard"
_input_mode = INPUT_KEYBOARD


def note_input(mode):
    global _input_mode
    if mode != _input_mode:
        _input_mode = mode


def install_input_mode(widget):
    """在整棵控件树上记录最近一次输入方式。

    绑在 all 标签上而不是逐个控件：Toplevel 弹窗、下拉、输入框里的点击
    和 Tab 都算数，否则「在对话框里点一下再回来」这种路径会漏。
    """
    widget.bind_all("<ButtonPress>", lambda e: note_input(INPUT_POINTER),
                    add="+")
    for seq in ("<KeyPress-Tab>", "<KeyPress-ISO_Left_Tab>"):
        widget.bind_all(seq, lambda e: note_input(INPUT_KEYBOARD), add="+")


# ---- 颜色小工具（渐变按钮用）----
def hex_rgb(color: str):
    color = (color or "#000000").lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    try:
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


def rgb_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb)


def mix(c1: str, c2: str, t: float) -> str:
    """两个颜色按 t（0~1）插值。"""
    a, b = hex_rgb(c1), hex_rgb(c2)
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return rgb_hex([a[i] + (b[i] - a[i]) * t for i in range(3)])


def open_target(path: str):
    """用系统默认方式打开文件 / 文件夹 / 快捷方式。"""
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError as e:
        messagebox.showerror("打开失败", str(e))


def make_photo(png, sink: list, master=None):
    """把 PNG 字节转成 tkinter PhotoImage；sink 用于持有引用防止被回收。

    master 要显式给：不带 master 的 PhotoImage 挂在「默认根」上，默认根
    可能是另一个（已销毁的）解释器，图片名就变成 image "pyimageN" doesn't
    exist——单测里每个用例都新开一个 Tk，一撞一个准。
    """
    if not png:
        return None
    try:
        photo = tk.PhotoImage(master=master,
                              data=base64.b64encode(png).decode("ascii"))
    except tk.TclError:
        return None
    sink.append(photo)
    return photo


def load_image_file(path: str, size: int = 44, sink: list = None):
    """从本地图片文件读取并缩放到 size（返回 PhotoImage，失败返回 None）。

    tkinter 只能整数倍缩放，这里用最接近的整倍数再微调（zoom/subsample）。
    """
    try:
        img = tk.PhotoImage(file=path)
    except Exception:
        return None
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return None
    factor = max(1, int(round(w / float(size))))
    if factor > 1:
        img = img.subsample(factor, factor)
    elif w < size:      # 图太小就放大回去
        img = img.zoom(max(1, size // max(1, w)), max(1, size // max(1, h)))
    if sink is not None:
        sink.append(img)
    return img


def shrink(photo, size: int, sink: list = None):
    """把 PhotoImage 整数倍缩小到不超过 size（系统图标常比请求的大）。"""
    if photo is not None and photo.width() > size:
        f = max(1, math.ceil(photo.width() / float(size)))
        photo = photo.subsample(f, f)
        if sink is not None:
            sink.append(photo)
    return photo


def rounded_rect(canvas, x1, y1, x2, y2, r=12, **kw):
    """在 Canvas 上画圆角矩形（tkinter 没有原生圆角矩形）。"""
    pts = []
    for cx, cy, start in ((x1 + r, y1 + r, 180), (x2 - r, y1 + r, 270),
                          (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90)):
        for i in range(11):
            a = math.radians(start + i * 9)
            pts += (cx + r * math.cos(a), cy + r * math.sin(a))
    return canvas.create_polygon(pts, smooth=True, **kw)


def _sdf_round_rect(x, y, w, h, r):
    """点到圆角矩形边界的符号距离：内部为负，外部为正。"""
    qx = abs(x - w / 2.0) - (w / 2.0 - r)
    qy = abs(y - h / 2.0) - (h / 2.0 - r)
    ax, ay = max(qx, 0.0), max(qy, 0.0)
    return math.sqrt(ax * ax + ay * ay) + min(max(qx, qy), 0.0) - r


def round_button_face(master, size, radius, fill, border, bg,
                      ring=None, gap=0, ring_w=0, border_w=1.0):
    """圆角图标按钮的底：纯色填充 + 1px 边框 + 可选内侧焦点环，一次渲染。

    为什么整张都位图：顶栏按钮只有 34px，Tk 的 polygon 描边在这个尺寸下
    全是台阶，环会被画得粗细不匀、圆角处断开。更麻烦的是「矢量画底 +
    位图叠环」也不行——环图整张覆盖，圆角外四角填的是按钮底色，会在
    顶栏上露出一个方块。所以底、边框、环一起按圆角矩形的符号距离场
    逐像素算，圆角外自然混回顶栏底色。

    环画在轮廓内侧（gap 起、厚 ring_w）：往外扩会被顶栏或相邻控件裁掉，
    画在边框上则和 divider 糊成一条。
    """
    w = h = int(size)
    ss = 4
    step = 1.0 / ss
    total = float(ss * ss)
    bg_rgb, f_rgb = hex_rgb(bg), hex_rgb(fill)
    b_rgb = hex_rgb(border or fill)
    r_rgb = hex_rgb(ring) if ring else None
    outer, inner = -float(gap), -float(gap + ring_w)

    def mix_into(base, other, k):
        return tuple(base[i] + (other[i] - base[i]) * k for i in range(3))

    img = tk.PhotoImage(master=master, width=w, height=h)
    rows = []
    for y in range(h):
        cells = []
        for x in range(w):
            cov = edge = ringc = 0
            for j in range(ss):
                py = y + (j + 0.5) * step
                for i in range(ss):
                    d = _sdf_round_rect(x + (i + 0.5) * step, py,
                                        w, h, float(radius))
                    if d > 0.0:
                        continue
                    cov += 1
                    if d > -border_w:
                        edge += 1
                    elif r_rgb is not None and inner <= d <= outer:
                        ringc += 1
            if not cov:
                cells.append(bg)
                continue
            if ringc:
                rgb = mix_into(f_rgb, r_rgb, ringc / float(cov))
            elif edge:
                rgb = mix_into(f_rgb, b_rgb, edge / float(cov))
            else:
                rgb = f_rgb
            a = cov / total
            cells.append("#%02x%02x%02x" % tuple(
                int(rgb[i] * a + bg_rgb[i] * (1.0 - a) + 0.5)
                for i in range(3)))
        rows.append("{" + " ".join(cells) + "}")
    img.put(" ".join(rows), (0, 0))
    return img


def short_name(name: str, limit: int = 12) -> str:
    """超过长度用省略号截断，避免磁贴文字被硬切。"""
    name = name.strip()
    return name if len(name) <= limit else name[:limit - 1] + "…"


def fit_text(text: str, fnt, max_w: int) -> str:
    """按**像素宽度**截断文字（放不下就加省略号）。

    short_name() 按字数截，中文和英文宽度差一倍多，12 个汉字和 12 个 W
    根本不是一回事，所以按字数截经常还是被裁。这里用字体实际度量，
    保证截断后一定能放进 max_w。
    """
    if max_w <= 0 or not text:
        return text
    if fnt.measure(text) <= max_w:
        return text
    for n in range(len(text) - 1, 0, -1):
        cut = text[:n] + "…"
        if fnt.measure(cut) <= max_w:
            return cut
    return "…" if fnt.measure("…") <= max_w else ""


def fit_label(label, text: str, pad: int = 0):
    """让标签的文字跟着自己的实际宽度走：放不下就截，永远不出现半个字。

    tkinter 的 Label 在 pack(fill="x") 且空间不足时是硬裁——最后一个字
    会被削掉一半，看着像渲染坏了。这里在布局完成后按真实宽度重排一次，
    宽度再变（侧边栏折叠 / 窗口缩放）也会跟着更新。
    """
    try:
        fnt = tkfont.Font(font=label.cget("font"))
    except Exception:
        label.configure(text=text)
        return label
    shown = [text]
    peak = [0]

    def apply():
        try:
            w = label.winfo_width() - pad
        except tk.TclError:
            return
        if w <= 4:                      # 还没布局出来，等下一次 Configure
            return
        # 文字一变短，Label 自己也会跟着变窄，再拿变窄后的宽度去截就会
        # 越截越短（实测能把「首页」截成空字符串）。用「见过的最大宽度」
        # 当基准，把这个反馈环掐断；真正变窄时（折叠侧边栏）控件是重建的。
        peak[0] = max(peak[0], w)
        s = fit_text(text, fnt, peak[0])
        if s != shown[0]:
            shown[0] = s
            label.configure(text=s)

    label.bind("<Configure>", lambda e: apply())
    label.after_idle(apply)
    return label


def name_line(names, fnt, max_w: int, more="等 %d 项", empty="（空分类）") -> str:
    """把一串项目名压成一行摘要：整名优先，放不下的折成「等 N 项」。

    以前是三层截断叠在一起：每个名字先被 short_name 按字数砍到 10 个字符，
    拼起来再交给 wraplength 折行，折行后的第二行又被卡片高度裁掉。于是
    一行里出现两三个省略号，读的人既不知道是哪几个项目，也不知道总共几个。

    这里只做一次决策：能整名放几个就放几个，剩下的用一句「等 N 项」收尾。
    全行最多一处省略号——而且只在连一个名字都放不下时才会出现。
    """
    names = [n for n in names if n]
    if not names:
        return empty
    total = len(names)
    # 贪心装填：按顺序往里塞整名，塞不下就跳过这个名字继续试后面的短名。
    # 严格取前缀的话，第 2 个名字恰好是「legacy-v1.12.3-local-fixes.patch」
    # 这种超长串时，就只能显示 1 个名字、白扔半行宽度；跳过去能把后面几个
    # 短名补上。无论显示几个，「等 N 项」始终等于没显示出来的数量。
    shown, line = [], ""
    for name in names:
        cand = shown + [name]
        rest = total - len(cand)
        text = "、".join(cand) + ((" " + more % rest) if rest else "")
        if fnt.measure(text) <= max_w:
            shown, line = cand, text
    if line:
        return line
    # 一个整名都放不下：先给「等 N 项」留出位置，剩下的宽度才拿来截第一个名字
    # （直接截整串会把结尾的计数砍掉，变成「Ad…」——那正是这次要消灭的观感）
    tail = (" " + more % total) if total > 1 else ""
    room = max_w - fnt.measure(tail)
    if room <= 0:
        return fit_text(tail.strip() or "…", fnt, max_w)
    head = fit_text("、".join(names), fnt, room)
    return head + tail if head else fit_text(tail.strip(), fnt, max_w)


def fit_name_line(label, names, pad: int = 0):
    """让「项目名摘要」那行跟着标签实际宽度重排（整名优先，只截一次）。

    摘要文字定下来之前不能折行：wraplength 会先折、折完再被容器裁，
    那正是三层截断的来源。这里保持单行，宽度不够就用「等 N 项」收口。
    """
    def apply(width=None):
        try:
            w = (width if width is not None else label.winfo_width()) - pad
        except tk.TclError:
            return
        if w <= 4:                         # 还没布局出来，等下一次 Configure
            return
        if getattr(label, "_names_w", None) == w:
            return
        label._names_w = w
        try:
            fnt = tkfont.Font(font=label.cget("font"))
        except Exception:
            return
        s = name_line(names, fnt, w)
        if s != label.cget("text"):
            label.configure(text=s)

    label.bind("<Configure>", lambda e: apply(e.width))
    label.after_idle(apply)
    return label


def center_window(win, w: int, h: int, parent=None) -> None:
    """把窗口放到父窗口（没有父窗口则屏幕）正中央，并保证不超出屏幕。

    不指定位置的 Toplevel 默认由窗口管理器随便安排，通常就出现在左上角。
    """
    win.update_idletasks()
    if parent is not None and parent.winfo_ismapped():
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
    else:
        px, py = 0, 0
        pw, ph = win.winfo_screenwidth(), win.winfo_screenheight()
    x = px + (pw - w) // 2
    y = py + (ph - h) // 2
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    x = max(0, min(x, sw - w))
    y = max(0, min(y, sh - h))
    win.geometry(f"{w}x{h}+{x}+{y}")
    # Tk 的 geometry 定位的是客户区，外框（边框+标题栏）会再偏出去一点；
    # 读回真实位置做一次补偿，保证整个窗口（含边框）视觉上居中。
    win.update_idletasks()
    dx, dy = win.winfo_rootx() - x, win.winfo_rooty() - y
    if dx or dy:
        win.geometry(f"{w}x{h}+{max(0, x - dx)}+{max(0, y - dy)}")


class ModernButton(tk.Canvas):
    """胶囊渐变按钮：圆角 + 垂直线性渐变 + hover 高亮 + 内置线性图标。

    tkinter 原生按钮是纯色直角块，这里用 Canvas 逐行着色做出渐变胶囊，
    看起来更接近现代 App；行为（hover / 点击）与 tk.Button 一致。
    """

    FONT_SIZE = 11      # 字体族由 gui/fonts 在运行时解析（不在 import 时定死）
    ICON_GAP = px(7)

    def __init__(self, master, text="", command=None, c=None, primary=False,
                 icon=None, height=BTN_H_LG, padx=BTN_PAD, font=None,
                 icon_size=px(18), bg=None, ghost=False, danger=False):
        c = dict(c or {})
        self.c = c
        # 胶囊边缘抗锯齿要往「所在底色」上混：放在卡片里就得用 card_bg，
        # 一律按 app_bg 混的话，卡片上会看到一圈淡淡的错色描边。
        self.bg = bg or c.get("app_bg", "#eeeeee")
        self.primary = primary
        self.ghost = ghost
        self.danger = danger
        self.text = text
        self.command = command
        self.icon = icon if icon in ICONS else None
        self.icon_size = icon_size
        self.padx = padx
        self.font = tuple(font or fonts.font(self.FONT_SIZE))
        self._hover = False
        self._pressed = False
        self._enabled = True
        self._img = None        # 胶囊位图（持有引用，防止被回收）
        self._focus_ring = False   # 是否画焦点环（只给键盘进来的焦点画）

        f = tkfont.Font(font=self.font)
        tw = f.measure(text) if text else 0
        icon_w = (icon_size + self.ICON_GAP) if self.icon else 0
        self.W = int(padx * 2 + icon_w + tw)
        self.H = int(height)
        super().__init__(master, width=self.W, height=self.H,
                         bg=self.bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self._paint()
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: (self._set_hover(False),
                                        self._set_pressed(False)))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", lambda e: self._set_focus_ring(True))
        self.bind("<FocusOut>", lambda e: self._set_focus_ring(False))
        for seq in ("<space>", "<Return>"):
            self.bind(seq, self._on_key_activate)

    # ---- 状态 ----
    def _set_hover(self, on):
        if on != self._hover:
            self._hover = on
            self._paint()

    def _set_pressed(self, on):
        if on != self._pressed:
            self._pressed = on
            self._paint()

    def _set_focus_ring(self, on):
        """焦点环只在「键盘走进来」时出现。

        鼠标点按钮也会让 Canvas 拿到焦点（这样按 Tab 能从这里接着走），
        但那时画一圈框会像是按钮被选中了。判定依据是最近一次输入是
        鼠标还是 Tab，不是「刚点过多久」——点了「打开桌面」跳到资源
        管理器、点了「管理分类」弹出对话框，回来时焦点又落在这个按钮
        上，用时间窗判会误亮。
        """
        ring = bool(on) and self._enabled and _input_mode == INPUT_KEYBOARD
        if ring != self._focus_ring:
            self._focus_ring = ring
            self._paint()

    def _on_press(self, e=None):
        # 先记「这一下是鼠标」，再 focus_set：焦点事件可能在 idle 里派发，
        # 那时模式已经切好，FocusIn 不会画环。
        note_input(INPUT_POINTER)
        self._set_pressed(True)
        try:
            self.focus_set()        # 点了谁，Tab 就从谁往后走
        except tk.TclError:
            pass

    def _on_release(self, e=None):
        self._pressed = False
        self._paint()
        if self._enabled and self.command is not None:
            self.command()

    def _on_key_activate(self, e=None):
        """空格 / 回车：键盘触发一次「按下」。

        命令立即执行（键盘用户不该等 90ms 才看见反应），按下态延后复位，
        让那一下按压色留得够长、看得见。command 可能把整个页面销毁
        （删除 / 清理），所以复位前先确认控件还活着。
        """
        if not self._enabled:
            return "break"
        self._pressed = True
        self._paint()
        # 先排队再执行：command 可能把整个页面销毁（删除 / 清理），
        # 那样 self 已经没了，之后再 self.after() 会抛 TclError。
        self.after(90, self._release_later)
        if self.command is not None:
            self.command()
        return "break"

    def _release_later(self):
        self._pressed = False
        try:
            if self.winfo_exists():
                self._paint()
        except tk.TclError:
            pass

    def set_text(self, text: str, icon=None):
        """就地改文案（可选同时换图标），宽度跟着文字重算。

        番茄钟那颗按钮要在「暂停 / 继续」之间翻转：只改文字不改图标的话，
        写着「继续」却画着暂停符号，状态还是对不上。
        """
        self.text = text
        if icon is not None:
            self.icon = icon if icon in ICONS else None
        f = tkfont.Font(font=self.font)
        icon_w = (self.icon_size + self.ICON_GAP) if self.icon else 0
        self.W = int(self.padx * 2 + icon_w + (f.measure(text) if text else 0))
        self.config(width=self.W)
        self._paint()

    def set_command(self, command):
        self.command = command

    def set_primary(self, on: bool):
        """切换强调色胶囊。只重涂不改尺寸，用于状态就地翻转（避免整页重建）。"""
        on = bool(on)
        if on == self.primary:
            return
        self.primary = on
        self._paint()

    def set_enabled(self, on: bool):
        self._enabled = bool(on)
        # 禁用的按钮不该被 Tab 停在上面：停得住却按不动是最迷惑的状态
        self.config(cursor="hand2" if on else "arrow",
                    takefocus=1 if on else 0)
        if not on:
            self._focus_ring = False
        self._paint()

    # ---- 绘制 ----
    def _colors(self):
        c = self.c
        if self.primary:
            top = c.get("accent_hover") if self._hover else c.get("accent")
            bot = c.get("accent_2_hover") if self._hover else c.get("accent_2")
            fg = c.get("accent_fg", "#ffffff")
        elif self.danger:
            # 破坏性操作（删除）：保留表面色胶囊的形状，但整套色彩换到 danger。
            # 不做整块实心红——分类 / 计划 / 倒计时每张卡右边都有一个「删除」，
            # 实心红会在列表里连成一片，反而把真正要看的「打开」压下去。
            # 这里靠文字色 + 描边 + hover 时渗出的淡红来表态：静止时红字、
            # 悬停时底色往 danger 渗 22%，深浅两套主题都不需要额外新色。
            dg = c.get("danger", "#99202e")
            base = c.get("panel_hover", "#ecf0f7") if self._hover \
                else c.get("panel_bg", "#ffffff")
            top = base
            bot = mix(base, dg, 0.22 if self._hover else 0.10)
            fg = dg if self._hover else mix(c.get("text", "#333333"), dg, 0.82)
        elif self.ghost:
            # 弱操作：静止态连填充和描边都不画，看起来就是一段纯文字；
            # hover 才浮出一块淡底，告诉用户「这里能点」。若静止态也铺一层
            # 与背景同色的胶囊，圆角边缘的抗锯齿混色会在画布上留下一圈
            # 肉眼可见的方形色差——那比直接画个方块还显脏。
            if self._hover:
                top = bot = c.get("panel_hover", "#f1f4fb")
                fg = c.get("text_1", "#1e2430")
            else:
                top = bot = self.bg
                fg = c.get("text_3", "#5f697d")
        else:
            base = c.get("panel_active", "#e5e5ea") if self._hover \
                else c.get("panel_bg", "#ffffff")
            top = base
            bot = mix(base, c.get("accent", "#4b6bfb"),
                      0.30 if self._hover else 0.16)
            fg = c.get("accent", "#4b6bfb") if self._hover \
                else c.get("text", "#333333")
        if self._pressed:
            top, bot = mix(top, "#000000", 0.12), mix(bot, "#000000", 0.12)
        if self.primary:
            border = mix(bot, "#000000", 0.10)
        elif self.danger:
            border = mix(base, c.get("danger", "#99202e"),
                         0.60 if self._hover else 0.45)
        elif self.ghost:
            border = c.get("border", "#d5dbe9") if self._hover else bot
        else:
            border = mix(base, c.get("accent", "#4b6bfb"),
                         0.55 if self._hover else 0.42)
        if self._pressed:
            border = mix(border, "#000000", 0.12)
        return top or "#cccccc", bot or "#999999", fg, border or "#999999"

    def _ring_color(self):
        """焦点环的颜色。焦点不是语义状态，统一用强调色表态。

        主操作按钮的底本身就是强调色渐变，同一支 accent 画上去等于没画，
        所以那里取反色（accent_fg），深浅两套主题下都压得住。
        """
        c = self.c
        if self.primary:
            return c.get("accent_fg", "#ffffff")
        return c.get("accent", "#4b6bfb")

    def _paint(self):
        self.delete("all")
        w, h = int(self.W), int(self.H)
        top, bot, fg, border = self._colors()
        if not self._enabled:
            fade = self.bg
            top = bot = mix(top, fade, 0.55)
            border = mix(border, fade, 0.55)
            fg = mix(fg, fade, 0.55)
        ring = self._ring_color() if (self._focus_ring and self._enabled) else None
        self._img = self._capsule(w, h, top, bot, border, self._img, ring=ring)
        self.create_image(0, 0, image=self._img, anchor="nw")

        x = self.padx
        if self.icon:
            draw_icon(self, self.icon, self.icon_size, fg, x,
                      (h - self.icon_size) / 2.0, clear=False)
            x += self.icon_size + self.ICON_GAP
        if self.text:
            self.create_text(x, h / 2.0, text=self.text, anchor="w",
                             fill=fg, font=self.font)

    # ---- 胶囊渲染（逐像素抗锯齿，两端不留圆形轮廓）----
    BORDER = 1.15    # 描边宽度（px），沿轮廓一圈，不是两个圆
    _SS = 4          # 抗锯齿超采样：每像素 4×4

    @staticmethod
    def _dist(px, py, w, r, cy):
        """点到胶囊轴线段 [(r, cy), (w-r, cy)] 的距离。"""
        if px < r:
            dx = px - r
        elif px > w - r:
            dx = px - (w - r)
        else:
            dx = 0.0
        return math.sqrt(dx * dx + (py - cy) * (py - cy))

    def _capsule(self, w, h, top, bot, border, img=None, ring=None):
        """把「圆角胶囊 + 垂直渐变」渲染成一张 PhotoImage。

        早先的写法是逐行 create_line 再用 create_oval 描边，结果两端各露出
        一个完整的圆形轮廓（内侧那半圈也画了出来），看起来就像两个圆框。
        这里改成自己算每个像素被胶囊覆盖的比例：内部直接填渐变色，边缘用
        4×4 超采样跟背景混合，最外 1px 再淡淡压一点描边色 —— 胶囊天然是
        两端半圆，不需要（也不会）出现任何圆形边框。

        ring 给了颜色就在胶囊内侧再画一圈焦点环。环画在轮廓里面而不是外面：
        画布尺寸正好等于胶囊，往外扩会被裁掉；内缩一圈还能保证按钮尺寸
        不变，聚焦时不会因为多一圈框把周围控件挤动。
        """
        r = min(h, w) / 2.0
        cy = h / 2.0
        bg = hex_rgb(self.bg)
        t0, t1 = hex_rgb(top), hex_rgb(bot)
        bd = hex_rgb(border)
        bw = self.BORDER
        ss = self._SS
        step = 1.0 / ss
        total = ss * ss
        half = 0.5 * math.sqrt(2.0)      # 像素中心到角点的距离，用于快速判定
        ring_rgb = hex_rgb(ring) if ring else None
        ring_w, ring_gap = px(1.6), px(3.0)
        r_out = r - ring_gap              # 环外沿
        r_in = r_out - ring_w             # 环内沿
        if ring_rgb is not None and r_in <= 1.0:
            ring_rgb = None               # 按钮太矮，环放不下就别画了
        if img is None or img.width() != w or img.height() != h:
            # master 显式给 self：不带 master 时挂默认根，多 Tk 实例
            # （单测/子窗口）下默认根可能不是本控件所在解释器，
            # create_image 时报 TclError: image "pyimageN" doesn't exist
            img = tk.PhotoImage(master=self, width=w, height=h)

        bg_hex = "#%02x%02x%02x" % bg
        rows = []
        for y in range(h):
            f = y / max(1.0, h - 1.0)
            fr = t0[0] + (t1[0] - t0[0]) * f
            fgc = t0[1] + (t1[1] - t0[1]) * f
            fb = t0[2] + (t1[2] - t0[2]) * f
            solid = "#%02x%02x%02x" % (int(fr + 0.5), int(fgc + 0.5),
                                       int(fb + 0.5))
            cells = []
            dy = abs(y + 0.5 - cy)
            for x in range(w):
                # 中部矩形区：离上下轮廓还有描边宽以上的距离时才整块实心。
                # 以前这里无条件填实心，等于把中段上下边缘的描边和焦点环
                # 一并跳过了——环会断成左右两段弧。
                if r <= x and x + 1 <= w - r:
                    if dy <= r - bw and not (ring_rgb is not None
                                             and r_in <= dy <= r_out):
                        cells.append(solid)
                        continue
                # 明显在胶囊外：保持画布底色
                if self._dist(x + 0.5, y + 0.5, w, r, cy) - half > r:
                    cells.append(bg_hex)
                    continue
                # 边缘：超采样算覆盖率，最外一圈掺入描边色
                cov = edge = ringc = 0
                for j in range(ss):
                    py = y + (j + 0.5) * step
                    for i in range(ss):
                        d = self._dist(x + (i + 0.5) * step, py, w, r, cy)
                        if d > r:
                            continue
                        cov += 1
                        if d > r - bw:
                            edge += 1
                        elif ring_rgb is not None and r_in <= d <= r_out:
                            ringc += 1
                if not cov:
                    cells.append(bg_hex)
                    continue
                a = cov / float(total)
                if edge:
                    k = edge / float(cov)
                    cr = fr + (bd[0] - fr) * k
                    cg = fgc + (bd[1] - fgc) * k
                    cb = fb + (bd[2] - fb) * k
                elif ringc:
                    k = ringc / float(cov)
                    cr = fr + (ring_rgb[0] - fr) * k
                    cg = fgc + (ring_rgb[1] - fgc) * k
                    cb = fb + (ring_rgb[2] - fb) * k
                else:
                    cr, cg, cb = fr, fgc, fb
                cells.append("#%02x%02x%02x"
                             % (int(cr * a + bg[0] * (1 - a) + 0.5),
                                int(cg * a + bg[1] * (1 - a) + 0.5),
                                int(cb * a + bg[2] * (1 - a) + 0.5)))
            rows.append("{" + " ".join(cells) + "}")
        img.put(" ".join(rows), (0, 0))
        return img


class Tooltip:
    """极简 tooltip：指针停留一会儿后，在控件下方弹一条深色提示。

    项目坚守零第三方依赖，没有现成的浮层组件；这里用 overrideredirect 的
    Toplevel 画一个小圆角条——不抢焦点、不进任务栏、鼠标一移开就销毁。
    """

    DELAY = 420          # 悬停多久才弹（毫秒）：太灵敏反而像界面在闪

    def __init__(self, widget, text, c=None, delay=None):
        self.widget = widget
        self.text = text
        self.C = dict(c or {})
        self.delay = self.DELAY if delay is None else delay
        self._job = None
        self._win = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def _schedule(self, _=None):
        self._cancel()
        try:
            self._job = self.widget.after(self.delay, self.show)
        except tk.TclError:
            self._job = None

    def _cancel(self):
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def show(self, _=None):
        self._job = None
        if self._win is not None or not self.text:
            return
        c = self.C
        try:
            win = tk.Toplevel(self.widget)
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except tk.TclError:
                pass
            win.configure(bg=c.get("text", "#333333"))
            tk.Label(win, text=self.text, bg=c.get("text", "#333333"),
                     fg=c.get("panel_bg", "#ffffff"), bd=0,
                     font=fonts.font(FS["xs"]), padx=SP["sm"],
                     pady=SP["xs"]).pack()
            win.update_idletasks()
            w = win.winfo_reqwidth()
            # 贴在控件正下方并居中；贴到屏幕外面就往回收一点
            x = self.widget.winfo_rootx() + \
                (self.widget.winfo_width() - w) // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + \
                SP["xs"]
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, min(x, sw - w - SP["sm"]))
            y = max(0, min(y, sh - SP["xl"]))
            win.geometry("+%d+%d" % (x, y))
            self._win = win
        except tk.TclError:
            self._win = None

    def hide(self, _=None):
        self._cancel()
        win, self._win = self._win, None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass


class IconButton(tk.Canvas):
    """方 / 圆角图标按钮：自绘底色 + 线性图标 + hover 高亮 + 可选 tooltip。

    给「顶栏右上角的深浅色切换 / AI 助手」这类不在导航里的高频动作用：
    原生 tk.Button 是直角块 + 系统边框，和这套配色 / 圆角不搭；这里跟
    ModernButton 一样用 Canvas 自绘，尺寸走 tokens。

    键盘可达（v1.18.18）：takefocus=1 进 Tab 链，焦点环画在圆角内侧，
    空格 / 回车激活。判定方式和 ModernButton 一致——只认 input_mode，
    鼠标点出来的焦点不画环（点完 AI 按钮弹出对话框、切主题重建界面，
    焦点都会回到这里，用时间窗判会诈尸）。
    """

    def __init__(self, master, c, name, command=None, size=BTN_H_SM,
                 icon_size=None, bg=None, tooltip=None, radius=None):
        c = dict(c or {})
        self.c = c
        self.bg = bg or c.get("topbar_bg", "#ffffff")
        self.name = name if name in ICONS else "gear"
        self.size = int(size)
        self.icon_size = int(icon_size or round(self.size * 0.56))
        self.radius = int(self.size * 0.30 if radius is None else radius)
        self.command = command
        self._hover = False
        self._pressed = False
        self._focus_ring = False
        super().__init__(master, width=self.size, height=self.size,
                         bg=self.bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self._tip = Tooltip(self, tooltip, c) if tooltip else None
        self._paint()
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: (self._set_hover(False),
                                        self._set_pressed(False)))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", lambda e: self._set_focus_ring(True))
        self.bind("<FocusOut>", lambda e: self._set_focus_ring(False))
        for seq in ("<space>", "<Return>"):
            self.bind(seq, self._on_key_activate)

    # ---- 状态 ----
    def _set_hover(self, on: bool):
        if on != self._hover:
            self._hover = on
            self._paint()

    def _set_pressed(self, on: bool):
        if on != self._pressed:
            self._pressed = on
            self._paint()

    def _set_focus_ring(self, on):
        ring = bool(on) and _input_mode == INPUT_KEYBOARD
        if ring != self._focus_ring:
            self._focus_ring = ring
            self._paint()

    def _on_press(self, _=None):
        # 先记「这一下是鼠标」再 focus_set：FocusIn 可能在 idle 才派发
        note_input(INPUT_POINTER)
        self._set_pressed(True)
        try:
            self.focus_set()        # 点了谁，Tab 就从谁往后走
        except tk.TclError:
            pass

    def _on_release(self, _=None):
        if not self._pressed:
            return
        self._pressed = False
        self._paint()
        # 松手时指针已移开就不触发（和原生按钮一致，避免误触）
        if self._hover and self.command is not None:
            self.command()

    def _on_key_activate(self, _=None):
        """空格 / 回车：命令立即跑，按下色延后复位。

        command 可能把整个 shell 拆了重建（主题切换），所以先排队再执行，
        复位前用 winfo_exists 确认控件还活着。
        """
        self._pressed = True
        self._paint()
        self.after(90, self._release_later)
        if self.command is not None:
            self.command()
        return "break"

    def _release_later(self):
        self._pressed = False
        try:
            if self.winfo_exists():
                self._paint()
        except tk.TclError:
            pass

    def set_icon(self, name: str):
        if name in ICONS and name != self.name:
            self.name = name
            self._paint()

    def set_tooltip(self, text: str):
        if self._tip is not None:
            self._tip.text = text

    # ---- 绘制 ----
    def _paint(self):
        c = self.c
        self.delete("all")
        s = self.size
        if self._hover:
            fill = c.get("panel_active", "#e5e5ea")
            if self._pressed:
                fill = mix(fill, "#000000", 0.10)
        else:
            fill = c.get("panel_bg", "#ffffff")
        # 底 + 边框 + 焦点环一张位图画完（矢量底 + 位图环会在圆角外露方块）
        key = (s, fill, self._focus_ring)
        if getattr(self, "_face_key", None) != key:
            self._face = round_button_face(
                self, s, self.radius, fill, c.get("divider", "#e6e9f0"),
                self.bg,
                ring=c.get("accent", "#4b6bfb") if self._focus_ring else None,
                gap=px(3.0), ring_w=px(1.6))
            self._face_key = key
        self.create_image(0, 0, image=self._face, anchor="nw")
        color = c.get("accent", "#4b6bfb") if self._hover \
            else c.get("nav_icon", "#5a6478")
        off = (s - self.icon_size) / 2.0
        draw_icon(self, self.name, self.icon_size, color, off, off, clear=False)


class RoundedEntry(tk.Canvas):
    """圆角搜索框：胶囊底 + 线性放大镜图标 + 输入框 + 清除按钮。"""

    def __init__(self, master, c, textvariable=None, height=px(34), icon="search",
                 on_clear=None, on_return=None, on_escape=None):
        c = dict(c or {})
        self.c = c
        self.H = int(height)
        self.on_clear = on_clear
        super().__init__(master, height=self.H,
                         bg=c.get("sidebar_bg", "#ffffff"),
                         highlightthickness=0, bd=0)
        bg = c.get("search_bg", "#f2f5fb")
        self.var = textvariable if textvariable is not None else tk.StringVar()
        self.entry = tk.Entry(self, textvariable=self.var, relief="flat", bd=0,
                              bg=bg, fg=c.get("text", "#333333"),
                              insertbackground=c.get("text", "#333333"),
                              highlightthickness=0,
                              font=fonts.font(FS["sm"]),
                              selectbackground=c.get("accent", "#4b6bfb"),
                              selectforeground=c.get("accent_fg", "#ffffff"))
        self.ic = IconLabel(self, icon, px(16), c.get("nav_icon", "#5a6478"), bg=bg)
        self.clr = IconLabel(self, "close", px(13), c.get("nav_icon", "#5a6478"), bg=bg)
        self.clr.bind("<Button-1>", lambda e: self._clear())
        if on_return is not None:
            self.entry.bind("<Return>", on_return)
        if on_escape is not None:
            self.entry.bind("<Escape>", on_escape)
        self.bind("<Configure>", self._layout)
        self._layout()

    def _layout(self, event=None):
        w = self.winfo_width()
        if w < 60:
            return
        h = self.H
        self.delete("bg")
        rounded_rect(self, 0, 0, w, h, r=h / 2.0,
                     fill=self.c.get("search_bg", "#f2f5fb"),
                     outline=self.c.get("divider", "#e6e9f0"), tags="bg")
        self.ic.place(x=px(11), y=(h - px(16)) // 2)
        self.clr.place(x=w - px(24), y=(h - px(13)) // 2)
        self.entry.place(x=px(34), y=px(5),
                         width=max(px(10), w - px(34) - px(26)), height=h - px(10))

    def _clear(self):
        self.var.set("")
        if self.on_clear is not None:
            self.on_clear()

    def focus_set(self):
        """供外部调用：把光标放到输入框里。"""
        self.entry.focus_set()
        return self


class RoundedCheck(tk.Frame):
    """自绘圆角勾选框：替代原生 Checkbutton（高分屏上只有 ~13px，看不清）。

    勾选蓝底白勾、未勾选灰底描边，尺寸统一走 tokens.CHECKBOX——此前
    项目里 20 / 24 / 原生 13px 三套混用，现在只有一处定值。
    框和文字（整行）都可点；Tk 事件不冒泡到父控件，所以逐个绑定。
    """

    def __init__(self, master, c, text="", variable=None, command=None,
                 bg=None, font_size=None):
        c = dict(c or {})
        self.c = c
        self.bg = bg or c.get("app_bg", "#eeeeee")
        self.var = variable if variable is not None \
            else tk.BooleanVar(master=master)
        self.command = command
        super().__init__(master, bg=self.bg, cursor="hand2")

        s = CHECKBOX
        # 焦点环用 Canvas 自带的 highlight：获得焦点时 Tk 自己把它画成
        # highlightcolor、失焦时画成 highlightbackground（= 底色，看不见）。
        # 以前是自己画一圈 1px 虚线，方框套在圆上会散成一圈点；而且那圈虚线
        # 只能画在控件的画布里面，压着图形本体。
        hl = px(2)
        self._hl = hl
        self._cv = tk.Canvas(self, width=s, height=s, bg=self.bg,
                             highlightthickness=hl,
                             highlightbackground=self.bg,
                             highlightcolor=c.get("accent", "#1f47c9"),
                             cursor="hand2", takefocus=1)
        # 画布总宽多了 2*hl，把这段从右侧留白里扣掉，文字位置不动
        self._cv.pack(side="left",
                      padx=(SP["none"], max(SP["xs"], SP["sm"] - 2 * hl)))
        if text:
            tk.Label(self, text=text, bg=self.bg, fg=c.get("text", "#222222"),
                     font=fonts.font(font_size or FS["sm"]),
                     cursor="hand2").pack(side="left")
        self._draw()
        # 整行可点：Frame 自己 + Canvas + Label 都要绑（Tk 事件不冒泡）
        for w in (self, self._cv, *self.winfo_children()):
            w.bind("<Button-1>", self._toggle)
        # 键盘可达：Tab 能停在这里，空格切换
        self._cv.bind("<space>", self._toggle)
        self._cv.bind("<Return>", self._toggle)

    def _draw(self):
        c, s = self.c, CHECKBOX
        self._cv.delete("all")
        on = bool(self.var.get())
        # 内容要内缩一个 highlight 厚度：Tk 的焦点环是压在画布原点那圈上的，
        # 从 (0,0) 画图会被它盖掉左上角（圆看着像被切了一刀）
        o = self._hl
        # 走抗锯齿 PNG：create_polygon / create_line 在 Tk 里没有抗锯齿，
        # 20pt 的框在 200% 下就是一排台阶（细节见 elevation.control_photo）
        img = elevation.control_photo(self._cv, s, "check", on, c)
        if img is not None:
            self._img = img
            self._cv.create_image(o, o, image=img, anchor="nw")
        else:
            r = max(px(4), s // 5)
            if on:
                rounded_rect(self._cv, o + 1, o + 1, o + s - 1, o + s - 1, r,
                             fill=c["accent"], outline="")
                self._cv.create_line(o + s * 0.26, o + s * 0.52,
                                     o + s * 0.44, o + s * 0.70,
                                     o + s * 0.74, o + s * 0.30,
                                     fill=c.get("accent_fg", "white"),
                                     width=max(2, px(2)), capstyle="round",
                                     joinstyle="round", smooth=True)
            else:
                rounded_rect(self._cv, o + 1, o + 1, o + s - 1, o + s - 1, r,
                             fill=c["panel_bg"],
                             outline=c.get("control_border") or c["divider"],
                             width=1)

    def _toggle(self, _=None):
        self.var.set(not self.var.get())
        self._draw()
        if self.command is not None:
            self.command()


class RoundedRadio(tk.Frame):
    """自绘单选：和 RoundedCheck 同一套度量与交互，只是形状换成圆环 + 内点。

    原生 tk.Radiobutton 的指示器不跟 DPI 放大：200% 缩放下实测直径约 14px，
    而同一页的勾选框是 40px——同样是「选一个」，一个像正文标点、一个像块色卡。
    """

    def __init__(self, master, c, text="", value=None, variable=None,
                 command=None, bg=None, font_size=None):
        c = dict(c or {})
        self.c = c
        self.bg = bg or c.get("app_bg", "#eeeeee")
        self._value = value
        self.var = variable if variable is not None else tk.StringVar(master)
        self.command = command
        super().__init__(master, bg=self.bg, cursor="hand2")

        s = RADIO
        # 焦点环交给 Canvas 自带的 highlight（见 RoundedCheck 的说明）
        hl = px(2)
        self._hl = hl
        self._cv = tk.Canvas(self, width=s, height=s, bg=self.bg,
                             highlightthickness=hl,
                             highlightbackground=self.bg,
                             highlightcolor=c.get("accent", "#1f47c9"),
                             cursor="hand2", takefocus=1)
        self._cv.pack(side="left",
                      padx=(SP["none"], max(SP["xs"], SP["sm"] - 2 * hl)))
        if text:
            self._label = tk.Label(self, text=text, bg=self.bg,
                                   fg=c.get("text", "#222222"),
                                   font=fonts.font(font_size or FS["sm"]),
                                   cursor="hand2")
            self._label.pack(side="left")
        self._draw()
        for w in (self, self._cv, *self.winfo_children()):
            w.bind("<Button-1>", self._select)
        self._cv.bind("<space>", self._select)
        self._cv.bind("<Return>", self._select)
        # 外部代码也可能直接改变量（比如恢复默认值），跟着重画
        try:
            self.var.trace_add("write", lambda *a: self._draw())
        except (AttributeError, tk.TclError):
            pass

    def _draw(self):
        c, s = self.c, RADIO
        self._cv.delete("all")
        on = self._value is None or self.var.get() == self._value
        o = self._hl          # 同上：内容要避开画布的焦点环
        img = elevation.control_photo(self._cv, s, "radio", on, c)
        if img is not None:
            self._img = img
            self._cv.create_image(o, o, image=img, anchor="nw")
        else:
            pad = o + 1
            ring = c.get("control_border") or c["divider"]
            if on:
                self._cv.create_oval(pad, pad, pad + s - 2, pad + s - 2,
                                     outline=c["accent"], width=max(2, px(2)),
                                     fill=c["panel_bg"])
                r = s * 0.22
                cx = o + s / 2
                self._cv.create_oval(cx - r, cx - r, cx + r, cx + r,
                                     fill=c["accent"], outline="")
            else:
                self._cv.create_oval(pad, pad, pad + s - 2, pad + s - 2,
                                     outline=ring, width=1,
                                     fill=c["panel_bg"])

    def _select(self, _=None):
        if self._value is not None and self.var.get() != self._value:
            self.var.set(self._value)
            self._draw()
        if self.command is not None:
            self.command()


def hover_card(tile, children, c, base_bg, hover_bg, lift=None, shadow=None):
    """给首页磁贴挂上 hover 效果：底色高亮 + 抬升 + 阴影变重。

    tile 必须放在固定尺寸的槽位里并 place 居中（这样抬升时不会推动邻居）。
    返回 (enter, leave) 两个回调，直接 bind 到 <Enter> / <Leave>。

    以前这里是「放大 6px」：place_configure 改尺寸会让 Tk 重新布局磁贴里
    的子控件（图标、文字全重画），整块闪一下，九宫格里相邻磁贴还会跟着抖。
    抬升只改一个 y 坐标，不动任何布局，代价接近零，而且「离地多高」本来就是
    靠阴影和下移量表达的，不是靠变大。
    """
    lift = px(2) if lift is None else int(lift)

    def _paint(on):
        bg = hover_bg if on else base_bg
        # 圆角底座（elevation.Surface）换的是那张圆角图，不是矩形底色：
        # configure(bg=...) 只会把 Canvas 的直角底涂亮，圆角外面那圈会跟着变色。
        setter = getattr(tile, "set_fill", None)
        if callable(setter):
            try:
                setter(bg)
            except tk.TclError:
                pass
        else:
            try:
                tile.configure(bg=bg)
            except tk.TclError:
                pass
        for w in children:
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass

    def _lift(on):
        try:
            info = tile.place_info() or {}
        except tk.TclError:
            return
        if not info:
            return          # pack / grid 布局的控件不动，交给调用方自己处理
        try:
            tile.place_configure(y=(-lift if on else 0))
        except tk.TclError:
            pass

    def _elev(level):
        if shadow is not None:
            try:
                shadow.set(level)
            except tk.TclError:
                pass

    def enter(e=None):
        _paint(True)
        _lift(True)
        _elev("md")

    def leave(e=None):
        _paint(False)
        _lift(False)
        _elev("none")
    return enter, leave


def dialog_header(parent, c: dict, title: str, subtitle=None):
    """弹窗标题区：主标题 + 可选副标题，四个弹窗共用一套规格。

    早先 CountdownDialog 是 13 号无副标题、番茄钟/热键是 14 号带副标题、
    管理分类只有 10 号一行——四个弹窗三套标题，看着像三个 App。
    """
    box = tk.Frame(parent, bg=c["dialog_bg"])
    box.pack(fill="x", padx=SP["xl"], pady=(SP["lg"], SP["xs"]))
    tk.Label(box, text=title, font=fonts.font(FS["lg"], "bold"),
             bg=c["dialog_bg"], fg=c["text"], anchor="w").pack(fill="x")
    if subtitle:
        tk.Label(box, text=subtitle, font=fonts.font(FS["xs"]),
                 bg=c["dialog_bg"], fg=c["sidebar_muted"],
                 anchor="w").pack(fill="x")
    return box


class SlimScrollbar(tk.Canvas):
    """自绘细滚动条：主题色、悬停变亮、不可滚动时整条不画。

    不用 tk.Scrollbar 的两个原因：Windows 上它按系统主题绘制，-bg /
    -troughcolor 会被忽略，深色界面里就是一条 #f0f0f0 的白带（实测每页右侧
    一条 13px 竖线，内容不需要滚动时也在）；另外它的 width 吃的是物理像素，
    没走 px()，高 DPI 下比同屏其它控件细一半，鼠标很难拖住。

    这里只画一根圆角拇指：不可滚动时什么都不画（但保留占位宽度，避免滚动条
    出现/消失时内容宽度跳一下，那会触发一整轮重排）。
    """

    def __init__(self, master, c: dict, command):
        self.C = dict(c or {})
        self.command = command
        self._first, self._last = 0.0, 1.0
        self._enabled = False
        self._hover = False
        self._drag = None            # 拖动时记下「按在拇指的哪个相对位置」
        super().__init__(master, width=px(12), highlightthickness=0, bd=0,
                         bg=self.C.get("app_bg", "#ffffff"))
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))

    # ---- 对外接口（与 tk.Scrollbar 同名的 set，直接喂给 yscrollcommand）----
    def set(self, first, last):
        self._first, self._last = float(first), float(last)
        self._redraw()

    def set_enabled(self, on: bool):
        """内容是否需要滚动。不需要时整条不画（宽度仍占着）。"""
        on = bool(on)
        if on != self._enabled:
            self._enabled = on
            self._redraw()

    def set_theme(self, c: dict):
        self.C = dict(c or {})
        self.configure(bg=self.C.get("app_bg", "#ffffff"))
        self._redraw()

    def _set_hover(self, on):
        if on != self._hover:
            self._hover = on
            self._redraw()

    def set_hover(self, on: bool):
        """外部（页面层）也可以主动点亮/熄灭拇指。"""
        self._set_hover(bool(on))

    # ---- 绘制 ----
    def _thumb(self):
        h = self.winfo_height()
        if h <= 1:
            return None
        span = max(0.0, min(1.0, self._last - self._first))
        top = self._first * h
        bh = max(px(24), span * h)
        if top + bh > h:
            top = max(0, h - bh)
        return top, bh

    def _redraw(self):
        self.delete("all")
        if not self._enabled:
            return
        h = self.winfo_height()
        box = self._thumb()
        if box is None:
            return
        top, bh = box
        tw = px(6)
        x0 = (self.winfo_width() - tw) // 2
        color = self.C.get("scroll_thumb_active" if self._hover else "scroll_thumb",
                           "#888888")
        rounded_rect(self, x0, top + px(2), x0 + tw, top + bh - px(2),
                     tw // 2, fill=color, outline="")

    # ---- 交互 ----
    def _press(self, event):
        box = self._thumb()
        if not self._enabled or box is None:
            return
        top, bh = box
        h = max(1, self.winfo_height())
        if top <= event.y <= top + bh:          # 按在拇指上：开始拖
            self._drag = (event.y - top) / float(bh)
            return
        # 按在拇指外：翻页（和原生滚动条一致）
        pages = -1 if event.y < top else 1
        self.command("scroll", pages, "pages")

    def _motion(self, event):
        if self._drag is None:
            return
        h = max(1, self.winfo_height())
        first = event.y / float(h) - self._drag
        first = max(0.0, min(1.0 - max(0.0, self._last - self._first), first))
        self.command("moveto", first)


class ScrolledFrame(tk.Frame):
    """可纵向滚动的内容区：Canvas + 主题滚动条 + 鼠标滚轮。

    以前只有首页自己做了一套 Canvas 滚动，设置 / 倒计时 / 分类 / 统计这几个
    长页面在小窗口下内容直接溢出被切掉、还没法滚动。这里抽成公共容器：
    往 `.body` 里塞内容即可，窗口变小自动出滚动条。

    top_gap 指定从顶部固定留一段空白（网格型页面用，见首页磁贴）——
    比「内容少就垂直居中」稳：居中的话 3 个磁贴会被顶到画面正中，
    上下各空四五百像素，第一眼像还没加载完。
    """

    SB_W = px(12)

    def __init__(self, master, c: dict, top_gap=0,
                 padx=SP["none"], pady=SP["none"]):
        super().__init__(master, bg=c.get("app_bg", "#ffffff"))
        self.C = dict(c or {})
        self.top_gap = top_gap
        self._scrollable = False

        self.canvas = tk.Canvas(self, bg=c.get("app_bg", "#ffffff"),
                                highlightthickness=0)
        self.scrollbar = SlimScrollbar(self, self.C, self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=c.get("app_bg", "#ffffff"))
        self._win = self.canvas.create_window((0, 0), window=self.body,
                                              anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True,
                         padx=(padx, 0), pady=pady)
        self.scrollbar.pack(side="right", fill="y", padx=(SP["xs"], padx),
                            pady=pady)

        self.body.bind("<Configure>", self._on_body)
        self.canvas.bind("<Configure>", self._on_canvas)

    # ---- 布局同步 ----
    def _on_body(self, event=None):
        self._place()

    def _on_canvas(self, event=None):
        w = event.width if event is not None and event.width > 1 \
            else self.canvas.winfo_width()
        if w > 1:
            self.canvas.itemconfigure(self._win, width=w)
        self._place()

    def _place(self):
        """定位内容：从顶部留出 top_gap 后开始排，再同步滚动区。"""
        ch = self.canvas.winfo_height()
        fh = self.body.winfo_reqheight()
        top = self.top_gap
        self.canvas.coords(self._win, 0, top)
        # 滚动区必须从 0 起算：从 top 起算的话，滚到顶时那段留白会被吃掉，
        # 内容看起来像「往上跳了一截」
        height = top + fh
        if ch > 1 and height < ch:
            height = ch          # 内容不满一屏时也撑满，滚轮才不会在半空里滚
        try:
            self.canvas.configure(
                scrollregion=(0, 0, max(1, self.body.winfo_width()), height))
        except tk.TclError:
            pass
        self._update()

    def _update(self):
        ch = self.canvas.winfo_height()
        fh = self.body.winfo_reqheight()
        self._scrollable = ch > 1 and fh > ch
        self.scrollbar.set_enabled(self._scrollable)

    def _hover(self, on: bool):
        """兼容旧调用：悬停高亮现在由 SlimScrollbar 自己管。"""
        self.scrollbar.set_hover(on)

    # ---- 滚轮 ----
    # 这里不自己 bind_all：全局只留 App 一个入口（App._on_wheel），命中谁就
    # 由谁处理。以前的写法是 Enter 时 canvas.bind_all 抢过滚轮、Leave 时
    # unbind_all 放开，但 unbind_all 删的是「all」标签上的那条绑定本身 ——
    # 连 App 挂在同一标签上的全局处理器一起删掉。表现：逛过一次设置页（或
    # 任何一个可滚页面）回首页，磁贴网格就再也滚不动了。
    def on_wheel(self, event) -> bool:
        """吃掉落在本区域上的滚轮；滚不动（内容没超出）返回 False 让上层另找。"""
        if not self._scrollable:
            return False
        self.canvas.yview_scroll(int(-1 * (event.delta / 120.0)) or -1, "units")
        return True

    def destroy(self):
        super().destroy()


def hline(parent, color, padx=SP["none"], pady=SP["sm"]):
    """一条水平分隔线。"""
    f = tk.Frame(parent, bg=color, height=1)
    f.pack(fill="x", padx=padx, pady=pady)
    return f


def stat_bar(parent, ratio, c: dict, width=220, height=BAR_H, side="left",
             stretch=False, padx=None, grid_opts=None, tone=None,
             animate=False, anim_sink=None, anim_ms=None, on_progress=None):
    """统计占比条：底槽 + 按 ratio 填充的彩色条。

    布局两选一：默认 pack（side / padx / stretch 那套，老用法）；
    传 grid_opts=dict(...) 时改成 grid，参数原样转给 wrap.grid()——统计页
    要把「名称 / 轨道 / 数量 / 占比」排成四列，靠 pack 各排各的永远对不齐。
    注意 grid 下 stretch 由 sticky="ew" 负责，调用方自己给。

    stretch=True 时横向占满剩余空间：窗口拉大，占比条也跟着变长
    （固定宽度的话，大窗口上会缩在左边一小段，显得内容没跟着放大）。
    padx=None 时取 SP["xs"]（跟在文字后面那段呼吸位）；整条贴着容器左边缘
    独当一面时传 0，否则会和上方左对齐的标题错开几个像素。

    tone="warn" 用警示色填充（未归类那行），其余走强调色。

    animate=True 只是「把这条登记进 anim_sink、先不画满」，真正的动画由
    play_bar_animations() 统一起跑：要等布局把宽度算出来才敢动，逐条自己
    起跳会在 stretch 场景里从 0 宽度开始画。

    anim_ms 单独指定这条的时长（不传就用批次统一的 duration）；on_progress
    每帧收到一个 0→1 的进度（已含缓动），用来让旁边的数字跟着一起数——
    统计页那张大卡的数字和条就必须走同一个时钟，各自动各的会看出错位。
    """
    if padx is None:
        padx = SP["xs"]
    fill = c["stat_bar"] if tone is None else c[tone]
    wrap = tk.Frame(parent, bg=c["stat_bar_bg"], width=width, height=height)
    if grid_opts is not None:
        wrap.grid(**grid_opts)
    else:
        opts = {"side": side, "padx": padx}
        if stretch:
            opts.update(fill="x", expand=True)
        wrap.pack(**opts)
    wrap.pack_propagate(False)
    cv = tk.Canvas(wrap, width=width, height=height, bg=c["stat_bar_bg"],
                   highlightthickness=0, bd=0)
    if stretch:
        cv.pack(fill="both", expand=True)
    else:
        cv.pack()
    r = 0.0 if ratio <= 0 else (1.0 if ratio >= 1 else ratio)

    def paint(fraction, w):
        cv.delete("fill")
        if fraction <= 0:
            return
        cv.create_rectangle(0, 0, max(1, int(w * fraction)), height,
                            fill=fill, outline="", tags="fill")

    cv._bar_ratio = r
    cv._bar_job = None
    cv._bar_done = not animate
    cv._bar_draw = paint
    cv._bar_tick = on_progress
    cv._bar_ms = anim_ms

    def drop_job(event=None):
        """画布销毁时把自己的定时器收掉。

        Tk 的 after 是解释器级的，控件销毁不会自动取消排队的回调；命令随
        控件一起被删，那一帧执行时就是一行 "invalid command name"。页面
        切走会走 cancel_bar_animations，但「动画中途整页 destroy」这条路径
        没人取消，测试里就会刷出几行这类噪音。
        """
        job = getattr(cv, "_bar_job", None)
        if job is not None:
            try:
                cv.after_cancel(job)
            except tk.TclError:
                pass
            cv._bar_job = None

    cv.bind("<Destroy>", drop_job, add="+")

    def paint_full(w=None):
        paint(r, int(w or cv.winfo_width() or width))

    cv._bar_paint_full = paint_full

    def on_resize(e):
        # 动画没跑完之前别抢着画满：Configure 会跟着布局来，抢画就是「先满后退」
        if not cv._bar_done:
            return
        paint(r, e.width)

    if stretch:
        cv.bind("<Configure>", on_resize)
    if animate:
        if anim_sink is not None:
            anim_sink.append(cv)
    else:
        paint_full(width)
    return wrap


# ---------------------------------------------------------------- 条形入场动画
# 只播一次：统计页每次 refresh 重建全部行，此时播一遍；滚动、改窗口大小、
# 切主题都不重播——那些是「同一批数据的重新排版」，动起来反而像在刷新数据。
FRAME_MS = 16
_ANIM_MOTION = None


def _motion_enabled() -> bool:
    """系统是否允许界面动画（设置里的「显示动画」关掉时这里返回 False）。"""
    global _ANIM_MOTION
    if _ANIM_MOTION is None:
        try:
            import ctypes
            flag = ctypes.c_int(1)
            ok = ctypes.windll.user32.SystemParametersInfoW(
                0x1042, 0, ctypes.byref(flag), 0)      # SPI_GETCLIENTAREAANIMATION
            _ANIM_MOTION = bool(flag.value) if ok else True
        except Exception:
            _ANIM_MOTION = True
    return _ANIM_MOTION


def _bar_alive(cv) -> bool:
    try:
        return bool(cv.winfo_exists())
    except tk.TclError:
        return False


def _bar_ease(t: float) -> float:
    """统计条 / 计数器的推进曲线。

    原来用 ease-out cubic（1-(1-t)^3）：前 1/4 时间就跑完 62%，观感是「瞬间
    到位、然后干等」，这正是「进度条跑太快」的由来。计数要的是匀速推进、
    末段软着陆，所以降成二次方——同样的时长，前 1/4 只到 44%，数字一位一位
    往上走的时间占比更长。
    """
    return 1.0 - (1.0 - t) ** 2


def _bar_tick(cv, k: float) -> None:
    """把当前进度喂给调用方挂的回调（数字计数），回调自己负责判活。"""
    fn = getattr(cv, "_bar_tick", None)
    if fn is None:
        return
    try:
        fn(k)
    except tk.TclError:
        pass


def _bar_snap(cv) -> None:
    """直接画到目标值（动画关闭 / 等不到宽度时的兜底）。"""
    try:
        cv._bar_paint_full()
        cv._bar_job = None
        cv._bar_done = True
        _bar_tick(cv, 1.0)      # 旁边的数字也要落到终值，否则停在半路
    except tk.TclError:
        pass


def _bar_start(cv, duration: int, tries: int = 0) -> None:
    if not _bar_alive(cv):
        return
    if cv.winfo_width() <= 2 and tries < 12:   # 还没上屏，等布局给出宽度
        cv._bar_job = cv.after(24, lambda: _bar_start(cv, duration, tries + 1))
        return
    if cv.winfo_width() <= 2:
        _bar_snap(cv)
        return
    duration = int(getattr(cv, "_bar_ms", None) or duration)
    t0 = time.perf_counter()
    ratio = cv._bar_ratio

    def step():
        if not _bar_alive(cv):
            return
        # 宽度每帧现取：grid / pack 把画布撑开和动画起跑是两个独立事件，
        # 起跑时抓到的可能还是「请求宽度」（240），画完就永远停在半截
        w = cv.winfo_width()
        if w <= 2:
            return
        try:
            t = min(1.0, (time.perf_counter() - t0) / (duration / 1000.0))
            k = _bar_ease(t)
            cv._bar_draw(ratio * k, w)
            _bar_tick(cv, k)
            if t < 1.0:
                cv._bar_job = cv.after(FRAME_MS, step)
            else:
                cv._bar_draw(ratio, w)
                _bar_tick(cv, 1.0)
                cv._bar_job = None
                cv._bar_done = True
        except tk.TclError:
            pass

    step()


def play_bar_animations(bars, duration: int = 620, stagger: int = 45) -> None:
    """让一批 stat_bar(animate=True) 的画布依次长出来。

    stagger 让每一行晚 45ms 起步：全屏十几条同时从 0 弹到目标值像故障，
    错开一点才有「数据在落位」的顺序感。单条 620ms 而不是原先的 380ms：
    这一页的条现在带着右边的「N 项 / N%」一起数，太快的话数字只是闪三下
    就到位了。整批 12 行 × 45ms + 620ms ≈ 1.1s，和大卡那条（1000ms）收在
    同一个时间点上。
    """
    bars = [cv for cv in (bars or []) if _bar_alive(cv)]
    if not bars:
        return
    if not _motion_enabled():
        for cv in bars:
            _bar_snap(cv)
        return
    for i, cv in enumerate(bars):
        cv._bar_done = False
        cv._bar_job = cv.after(stagger * i, lambda cv=cv: _bar_start(cv, duration))


def cancel_bar_animations(bars) -> None:
    """掐掉还没跑完的动画（页面切走 / 重建前调用）。

    不把条补画成满格：这条动画只在对的场景播放，取消之后画面就该停在调用方
    决定的状态——通常是整页马上被销毁重建。
    """
    for cv in list(bars or []):
        job = getattr(cv, "_bar_job", None)
        if job is not None:
            try:
                cv.after_cancel(job)
            except tk.TclError:
                pass
            cv._bar_job = None
