# -*- coding: utf-8 -*-
"""9-slice 软阴影：给卡片和磁贴补上真正的「离地高度」。

问题
----
旧实现（DesktopPage._shadow + hover_card._shadow）是往控件背后 place 一块
**同尺寸的实心 Frame**，hover 时把它的 bg 涂成阴影色。它没有模糊、没有
衰减、没有圆角，本质上只是「一张往右下挪了 3px 的卡片」：浅色下是一道硬边，
深色下是一张黑纸，看着像控件重影，而不是离背景有高度。而结构件的 1px 描边
只能说明「这里有边界」，说明不了「浮在上面」——这就是「卡片没有抬升感」
的直接原因。

做法
----
tkinter 没有阴影、没有高斯模糊、也不能拉伸图片，唯一可行的路是自己算一张
带 alpha 的 PNG（项目本来就有 core/icons.png_from_rgba() 这个纯标准库编码器）：

    圆角矩形的有符号距离场（SDF）→ 边界外的 alpha 平滑衰减 → RGBA 像素流
    → PNG → tk.PhotoImage（Tk 8.6 支持 alpha）→ 贴到 Label 上做真透明叠加

9-slice 在这里是**算法**而不是控件：阴影的 alpha 只取决于「离边界多远」，
所以四角算一次 p×p 的角块，四条边直接复制角块的中线、中心填实心，拼出任
意尺寸——不必为每个尺寸重跑距离场。成品按（尺寸, 圆角, 颜色, 浓度）缓存，
磁贴这种「同尺寸重复 30 个」的场景只渲染一次、共用一个 PhotoImage。

为什么不是九个 Label 拼：tkinter 的 Label 只会居中绘制图片，不会拉伸；九宫格
那种「中段自适应」的拼法在 Tk 里做不到，只能在生成阶段把 9 片摊平。
"""
import base64
import math
import tkinter as tk

from core.icons import png_from_rgba
from gui.tokens import ELEV, SHADOW_MARGIN

MARGIN = SHADOW_MARGIN          # 阴影图往四周扩出的余量（= 模糊半径）

# 峰值不透明度：浅色底子本来就亮，阴影要淡（重了像脏）；深色底子近黑，
# 淡阴影等于没有，必须压到 0.5 以上才看得出「离地」。
_PEAK = {"light": 0.30, "dark": 0.62}

_patches = {}    # (radius, blur, margin) -> 角块 alpha 行（bytes 列表）
_pngs = {}       # (w, h, radius, blur, color, peak) -> PNG 字节
_photos = {}     # (interp, 同上) -> PhotoImage


# ---------------------------------------------------------------- 基础色计算
def luminance(color: str) -> float:
    """WCAG 相对亮度，用来判断「这套主题的底子是亮的还是黑的」。"""
    h = (color or "#ffffff").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except (ValueError, TypeError):
        return 1.0
    f = lambda u: u / 12.92 if u <= 0.03928 else ((u + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def peak_alpha(c: dict) -> float:
    """该给多重的阴影：直接看画布亮度，不依赖 theme_name（换主题自动跟上）。"""
    return _PEAK["dark"] if luminance(c.get("canvas", "#ffffff")) < 0.35 else _PEAK["light"]


def _rgb(color: str):
    h = (color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, TypeError):
        return (0, 0, 0)


def _alpha(d: float, blur: float) -> int:
    """有符号距离 → alpha：边界上取半透明，往里模糊半径的一半就全实。"""
    t = (d + blur / 2.0) / blur
    if t <= 0.0:
        return 255
    if t >= 1.0:
        return 0
    u = 1.0 - t
    return int(255 * u * u * (3.0 - 2.0 * u))      # smoothstep，边缘没有硬折线


# ---------------------------------------------------------------- 角块与拼装
def _patch(radius: int, blur: int, margin: int):
    """左上角 p×p 的 alpha 块。

    坐标系里矩形的左上角落在 (margin, margin)、圆角圆心在
    (margin + radius, margin + radius)，所以这一小块同时覆盖了「圆角」和
    它外面的模糊过渡带 ——— 四条边和中心都能从中取。

    p 要一路伸到「已经完全不透明」为止（模糊半径的一半 + 1）：不够深的话
    角块最后一格还没饱和，拼出来的中心就是半透明的，整张阴影会发灰。
    """
    key = (int(radius), int(blur), int(margin))
    hit = _patches.get(key)
    if hit is not None:
        return hit
    radius, blur, margin = key
    blur = max(1, blur)
    deep = max(radius, blur // 2 + 1)          # 圆角半径 与 模糊深度 取大者
    p = margin + deep + 2
    cx = margin + radius
    rows = []
    for y in range(p):
        row = bytearray(p)
        gy = cx - (y + 0.5)                    # 到圆角圆心的纵向距离
        for x in range(p):
            gx = cx - (x + 0.5)
            # 圆角矩形的标准距离场（radius=0 时自动退化成直角矩形）
            d = (min(max(gx, gy), 0.0)
                 + math.hypot(max(gx, 0.0), max(gy, 0.0)) - radius)
            row[x] = _alpha(d, blur)
        rows.append(bytes(row))
    _patches[key] = rows
    return rows


def _rgba_direct(w, h, radius, blur, margin, color, peak):
    """小尺寸兜底：整体不够放两个角块时，老老实实逐像素算圆角矩形 SDF。"""
    r, g, b = _rgb(color)
    blur = max(1, blur)
    W, H = w + 2 * margin, h + 2 * margin
    hw, hh = w / 2.0, h / 2.0
    out = bytearray()
    for y in range(H):
        py = y + 0.5 - margin
        qy = abs(py - hh) - (hh - radius)
        for x in range(W):
            px_ = x + 0.5 - margin
            qx = abs(px_ - hw) - (hw - radius)
            d = (min(max(qx, qy), 0.0)
                 + math.hypot(max(qx, 0.0), max(qy, 0.0)) - radius)
            out += bytes((r, g, b, _alpha(d, blur) * peak // 255))
    return bytes(out)


def _rgba(w, h, radius, blur, margin, color, peak):
    """9-slice 拼装：四角用角块、四条边复制角块中线、中心实心。"""
    rows = _patch(radius, blur, margin)
    p = len(rows)
    W, H = w + 2 * margin, h + 2 * margin
    if W < 2 * p or H < 2 * p:
        return _rgba_direct(w, h, radius, blur, margin, color, peak)

    r, g, b = _rgb(color)
    lut = [bytes((r, g, b, a * peak // 255)) for a in range(256)]
    mid = rows[p - 1]

    out = []
    for y in range(H):
        if y < p:
            row = rows[y]
        elif y >= H - p:
            row = rows[H - 1 - y]
        else:
            row = mid
        # 横向同样三段：左角块 / 拉伸的中段（本行最右一列的值）/ 镜像的右角块
        seg = bytes((row[p - 1],)) * (W - 2 * p)
        line = row + seg + row[::-1]
        out.append(b"".join([lut[a] for a in line]))
    return b"".join(out)


# ---------------------------------------------------------------- 缓存入口
def shadow_png(w: int, h: int, radius: int = 0, blur: int = None,
               color: str = "#000000", peak: int = None):
    """生成（或从缓存取）阴影 PNG。尺寸是**控件**尺寸，图会多出 MARGIN 的余量。"""
    blur = MARGIN if blur is None else blur
    peak = 56 if peak is None else peak
    w, h = max(1, int(w)), max(1, int(h))
    key = (w, h, int(radius), int(blur), color, int(peak))
    hit = _pngs.get(key)
    if hit is None:
        hit = png_from_rgba(_rgba(w, h, int(radius), int(blur), MARGIN, color, int(peak)),
                            w + 2 * MARGIN, h + 2 * MARGIN)
        _pngs[key] = hit
    return hit


def shadow_photo(master, w, h, radius=0, blur=None, color="#000000", peak=None):
    """阴影 PNG → PhotoImage（同一进程内同尺寸只解码一次，30 个磁贴共用一张）。"""
    blur = MARGIN if blur is None else blur
    peak = 56 if peak is None else peak
    w, h = max(1, int(w)), max(1, int(h))
    key = (master.tk.interpaddr(), w, h, int(radius), int(blur), color, int(peak))
    hit = _photos.get(key)
    if hit is None:
        png = shadow_png(w, h, radius, blur, color, peak)
        try:
            hit = tk.PhotoImage(master=master,
                                data=base64.b64encode(png).decode("ascii"))
        except tk.TclError:
            return None
        _photos[key] = hit
    return hit


def _bg_of(widget) -> str:
    """取控件的背景色：阴影的 alpha 是靠 Label 自己的底色做混合的，
    底色和背后的表面不一致就会看到一个矩形色块。"""
    try:
        return widget.cget("bg")
    except tk.TclError:
        try:
            return widget.cget("background")
        except tk.TclError:
            return "#ffffff"


# ---------------------------------------------------------------- 阴影层
class Shadow(tk.Label):
    """挂在控件背后的一层阴影。

    尺寸 = 控件尺寸 + 两侧 MARGIN，所以换档只换图、不改大小，place 一次就够。
    """

    def __init__(self, master, c: dict, w: int, h: int, level: str = "sm",
                 radius: int = 0, bg: str = None, color: str = None):
        self._c = c
        # 注意别叫 _w / _h：tkinter 的 BaseWidget 用 self._w 存控件路径名
        self._img_w, self._img_h = max(1, int(w)), max(1, int(h))
        self._radius = int(radius)
        self._color = color or c.get("shadow", "#000000")
        self._peak = int(peak_alpha(c) * 255)
        self._imgs = {}
        self._level = "none"
        self._place = None
        self._dy = 0
        tk.Label.__init__(self, master, bd=0, padx=0, pady=0,
                          highlightthickness=0, bg=bg or _bg_of(master))
        self.set(level)

    # -- 档位：none 静止无抬升 / sm 卡片 / md hover --
    def set(self, level: str) -> None:
        if level not in ELEV:
            level = "sm"
        self._level = level
        blur, dy, strength = ELEV[level]
        if strength <= 0:
            self.configure(image="")
        else:
            photo = self._imgs.get(level)
            if photo is None:
                photo = shadow_photo(self, self._img_w, self._img_h, self._radius, blur,
                                     self._color, int(self._peak * strength))
                self._imgs[level] = photo
            try:
                self.configure(image=photo or "")
            except tk.TclError:
                return          # 控件已经在这次重建里被销毁了
        if self._place is not None:
            self.place_configure(y=self._dy + dy)

    def mount(self, dy: int = 0, **place_kw) -> None:
        """放进父容器（通常 relx/rely 居中），并按档位自动带上下移量。"""
        self._place = dict(place_kw)
        self._dy = dy
        blur, offset, _ = ELEV.get(self._level, ELEV["sm"])
        self.place(y=self._dy + offset, **self._place)

    def fit(self, w: int, h: int) -> None:
        """控件尺寸变了：换一张同比例的新图（尺寸没变就直接返回）。"""
        w, h = max(1, int(w)), max(1, int(h))
        if (w, h) == (self._img_w, self._img_h):
            return
        self._img_w, self._img_h = w, h
        self._imgs.clear()
        self.set(self._level)


def attach(shadow: Shadow, widget, delay: int = 140) -> None:
    """让阴影跟着控件尺寸走。

    卡片高度取决于内容（一行备注和五行备注差很多），只能在 <Configure> 里
    量。但拖动窗口时每帧都会触发，逐帧重渲染会明显卡顿，所以这里防抖：
    停下 delay 毫秒后才真正画一次。
    """
    state = {"job": None, "first": True}

    def _apply():
        state["job"] = None
        try:
            shadow.fit(widget.winfo_width(), widget.winfo_height())
        except tk.TclError:
            pass

    def _cancel(job):
        if job is not None:
            try:
                widget.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def on_destroy(event=None):
        """控件先被销毁时把待办的渲染任务撤掉，否则 Tk 会打印
        invalid command name "..._apply"（销毁后的 after 回调）。"""
        if event is not None and event.widget is not widget:
            return
        _cancel(state["job"])
        state["job"] = None

    def on_configure(event=None):
        if event is not None and event.widget is not widget:
            return
        _cancel(state["job"])
        if state["first"]:
            state["first"] = False
            _apply()          # 首次布局直接画，不然卡片要空 140ms 才长出阴影
        else:
            state["job"] = widget.after(delay, _apply)

    widget.bind("<Configure>", on_configure, add="+")
    widget.bind("<Destroy>", on_destroy, add="+")


def card(parent, c: dict, level: str = "sm", radius: int = 0,
         shadow_bg: str = None, **frame_kw):
    """带抬升感的卡片：返回 (holder, card)。

    holder 是给阴影留出边距的外框——pack / grid 它，参数和以前一样；
    card 是真正的卡片，padx / pady / highlightthickness 这些照旧往 card 上塞。

    阴影比卡片四周各大出 MARGIN，所以必须由 holder 提供这片空间：Tk 会把
    子窗口裁到父窗口里，直接给卡片挂阴影的话四周会被切掉一圈。
    """
    holder = tk.Frame(parent, bd=0, highlightthickness=0,
                      bg=shadow_bg or _bg_of(parent))
    shadow = Shadow(holder, c, 1, 1, level=level, radius=radius,
                    bg=shadow_bg or _bg_of(parent))
    shadow.mount(relwidth=1, relheight=1)
    card_w = tk.Frame(holder, **frame_kw)
    card_w.pack(fill="both", expand=True, padx=MARGIN, pady=MARGIN)
    attach(shadow, card_w)
    holder.shadow = shadow        # 主题切换 / 手动调档的时候用得上
    return holder, card_w
