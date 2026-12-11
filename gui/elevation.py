# -*- coding: utf-8 -*-
"""9-slice 软阴影与圆角底板：「离地高度」和「圆角」都从同一张图里出来。

问题
----
旧实现（DesktopPage._shadow + hover_card._shadow）是往控件背后 place 一块
**同尺寸的实心 Frame**，hover 时把它的 bg 涂成阴影色。它没有模糊、没有
衰减、没有圆角，本质上只是「一张往右下挪了 3px 的卡片」：浅色下是一道硬边，
深色下是一张黑纸，看着像控件重影，而不是离背景有高度。而结构件的 1px 描边
只能说明「这里有边界」，说明不了「浮在上面」。

做法
----
tkinter 没有阴影、没有高斯模糊、也不能拉伸图片，唯一可行的路是自己算一张
带 alpha 的 PNG（项目本来就有 core/icons.png_from_rgba() 这个纯标准库编码器）：

    圆角矩形的有符号距离场（SDF）→ 边界外的 alpha 平滑衰减 → RGBA 像素流
    → PNG → tk.PhotoImage（Tk 8.6 支持 alpha）→ 画在 Canvas 上做真透明叠加

圆角用的是 **squircle**（连续曲率超椭圆角），不是正圆弧。正圆弧的曲率恒为
1/r，走到与直边的接缝处从 0 一步跳到 1/r —— 曲率不连续，屏幕上看得出一个
折点，圆角像「贴」在方框上；超椭圆的曲率从 0 连续长上去，接缝消失。半径只
决定「拐多急」，指数决定「怎么拐过去」，两者都在 tokens 里（RADIUS / SQUIRCLE）。

**阴影、表面、描边画在同一张图里**，三者共用同一个圆角半径和同一个原点。
这是「同心圆角」唯一可靠的做法：分两三次画，任何一次取整误差都会让阴影的
弧和卡片的弧错开半个像素，拐角处就露出一道不齐的边。同理，投影的下移量
也是在距离场里给的（只挪阴影、不挪表面），表面永远压在原位，内容不会跟着
阴影跑。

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
from gui.tokens import BORDER_W, ELEV, RADIUS, SHADOW_MARGIN, SQUIRCLE, SP

MARGIN = SHADOW_MARGIN          # 图像往四周扩出的余量（≥ 模糊扩散宽度 + 下移量）

# 峰值不透明度：浅色底子本来就亮，阴影要淡（重了像脏）；深色底子近黑，
# 淡阴影等于没有，必须压到 0.5 以上才看得出「离地」。
_PEAK = {"light": 0.30, "dark": 0.62}

_cache_rows = {}    # (圆角, 模糊, 余量, 填色, 描边, 阴影色, 峰值, 下移, 描边宽) -> 角块
_pngs = {}          # 同上去掉余量、加上尺寸 -> PNG 字节
_photos = {}        # 同上再加解释器地址 -> PhotoImage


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


def _rgb(color):
    if isinstance(color, tuple):
        return color
    h = (color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, TypeError):
        return (0, 0, 0)


# ---------------------------------------------------------------- 距离场 → 像素
def _sdf(gx: float, gy: float, radius: int) -> float:
    """圆角矩形的有符号距离场，圆角用 squircle（连续曲率）而不是正圆弧。

    入参是「到圆角圆心的位移」，所以左上角块里 gx/gy 都取正方向；
    矩形内侧为负、外侧为正，radius=0 时自动退化成直角矩形。

    为什么不是 `hypot(gx, gy) - r`
    ------------------------------
    那是正圆弧：曲率恒等于 1/r，走到和直边的接缝处，曲率从 0 **跳**到 1/r。
    曲率不连续 = 二阶导不连续，屏幕上就是一道能看出来的折点，圆角像贴上去的。
    把「长度」从欧氏范数换成 p 次范数 (|x|^p+|y|^p)^(1/p) 就得到超椭圆角：

        p = 2  正圆弧（曲率在接缝处突跳）
        p = 4  连续曲率（在接缝点处二阶导全为 0，和直边平滑接上）

    同一个公式 `min(max,0) + len(max(...,0)) - r` 不用改，只是 len 换了范数，
    所以直边区域、内部区域的行为完全不变，p=2 逐位退化成旧结果。

    为什么要除掉梯度模长
    --------------------
    p 次范数给出的数不是欧氏距离：它的梯度模长在角部只有 0.84（45° 方向），
    拿它直接当距离用，模糊带的物理宽度会在拐角处比直边窄 16%，看着像角上
    被捏了一把。除以 |∇| 之后 d 回到「离边界多少像素」，带宽全周一致。
    （p=2 时 |∇| ≡ 1，这一步是恒等变换。）
    """
    inner = min(max(gx, gy), 0.0)          # 内部：到最近边界的距离（切比雪夫）
    ax, ay = max(gx, 0.0), max(gy, 0.0)
    if radius <= 0:
        return inner + math.hypot(ax, ay)
    if ax <= 0.0 or ay <= 0.0:             # 直边带：只有一轴在外，距离就是它
        return inner + ax + ay - radius
    p = SQUIRCLE
    u = (ax ** p + ay ** p) ** (1.0 / p)
    grad = math.hypot(ax ** (p - 1.0), ay ** (p - 1.0)) / u ** (p - 1.0)
    return (inner + u - radius) / grad


def _alpha(d: float, blur: float) -> int:
    """有符号距离 → 覆盖度：边界上取半透明，往里 blur/2 就全实、往外 blur/2 归零。"""
    t = (d + blur / 2.0) / blur
    if t <= 0.0:
        return 255
    if t >= 1.0:
        return 0
    u = 1.0 - t
    return int(255 * u * u * (3.0 - 2.0 * u))      # smoothstep，边缘没有硬折线


def _blend(d, d_sh, blur, fill, border, shadow, peak, bw):
    """一个像素的最终 RGBA：阴影打底，表面（含 1px 描边）压在上面。

    fill 为 None 时只出阴影（磁贴外侧那层透明投影用这条路径）。
    """
    a_bg = peak * _alpha(d_sh, blur) / 65025.0        # peak 与 alpha 都是 0..255
    if fill is None:
        return (shadow[0], shadow[1], shadow[2], int(round(a_bg * 255)))
    cov = 0.5 - d                                     # 表面覆盖率：内侧大于 0
    if cov <= 0.0:
        return (shadow[0], shadow[1], shadow[2], int(round(a_bg * 255)))
    fg = border if (border is not None and d > -bw) else fill
    if cov >= 1.0:
        return (fg[0], fg[1], fg[2], 255)
    # 边缘 1px 的抗锯齿带：把表面按覆盖率压到阴影上
    a = cov + a_bg * (1.0 - cov)
    if a <= 0.0:
        return (0, 0, 0, 0)
    w_sh = a_bg * (1.0 - cov) / a
    w_fg = cov / a
    return (int(round(fg[0] * w_fg + shadow[0] * w_sh)),
            int(round(fg[1] * w_fg + shadow[1] * w_sh)),
            int(round(fg[2] * w_fg + shadow[2] * w_sh)),
            int(round(a * 255)))


# ---------------------------------------------------------------- 角块与拼装
def _rows(radius, blur, margin, fill, border, shadow, peak, dy, bw):
    """左上角 p×p 的 RGBA 角块。

    坐标系里表面的左上角落在 (margin, margin)、圆角圆心在
    (margin + radius, margin + radius)，所以这一小块同时覆盖了「圆角」和
    它外面的模糊过渡带 —— 四条边和中心都能从中取。

    p 要一路伸到「已经完全不透明」为止（圆角与模糊深度取大者 +2）：不够深
    的话角块最后一格还没饱和，拼出来的中心就是半透明的，整张底板会发灰。
    """
    key = (int(radius), int(blur), int(margin), fill, border, shadow,
           int(peak), int(dy), int(bw))
    hit = _cache_rows.get(key)
    if hit is not None:
        return hit
    radius, blur, margin, peak, dy, bw = (int(radius), max(1, int(blur)),
                                          int(margin), int(peak), int(dy), int(bw))
    fill, border, shadow = _rgb(fill) if fill else None, \
        _rgb(border) if border else None, _rgb(shadow)
    deep = max(radius, blur // 2 + 1) + 2         # 圆角半径 与 模糊深度 取大者
    p = margin + deep
    cx = margin + radius
    rows = []
    for y in range(p):
        gy = cx - (y + 0.5)                       # 到圆角圆心的纵向距离
        gy_sh = gy + dy                           # 阴影整体下移 dy
        row = bytearray()
        for x in range(p):
            gx = cx - (x + 0.5)
            row += bytes(_blend(_sdf(gx, gy, radius), _sdf(gx, gy_sh, radius),
                                blur, fill, border, shadow, peak, bw))
        rows.append(bytes(row))
    _cache_rows[key] = rows
    return rows


def _reverse_px(row: bytes) -> bytes:
    """按 4 字节一个像素整体倒序（直接 row[::-1] 会把 RGBA 拆散）。"""
    return b"".join(row[i - 4:i] for i in range(len(row), 0, -4))


def _rgba_direct(w, h, radius, blur, margin, color, peak,
                 fill=None, border=None, bw=BORDER_W, dy=0):
    """小尺寸兜底：整体不够放两个角块时，老老实实逐像素算圆角矩形 SDF。"""
    shadow = _rgb(color)
    fill = _rgb(fill) if fill else None
    border = _rgb(border) if border else None
    blur = max(1, blur)
    W, H = w + 2 * margin, h + 2 * margin
    hw, hh = w / 2.0, h / 2.0
    out = bytearray()
    for y in range(H):
        py = y + 0.5 - margin
        gy = abs(py - hh) - (hh - radius)      # 到圆角圆心的纵向位移
        gy_sh = abs(py - dy - hh) - (hh - radius)
        for x in range(W):
            gx = abs(x + 0.5 - margin - hw) - (hw - radius)
            out += bytes(_blend(_sdf(gx, gy, radius),
                                _sdf(gx, gy_sh, radius),
                                blur, fill, border, shadow, peak, bw))
    return bytes(out)


def _rgba(w, h, radius, blur, margin, color, peak,
          fill=None, border=None, bw=BORDER_W, dy=0):
    """9-slice 拼装：四角用角块、四条边复制角块中线、中心实心。"""
    rows = _rows(radius, blur, margin, fill, border, color, peak, dy, bw)
    # 底座（下移 dy）不是上下对称的，所以底边不能直接镜像顶边：镜像会把
    # 「阴影往下挪」翻成「往上挪」，卡片下面那条影就跑到上面去了。
    # 底边等于把整张图上下翻过来之后看到的顶边，也就是 dy 取反的那套角块。
    rows_bottom = rows if not dy else _rows(radius, blur, margin, fill, border,
                                            color, peak, -dy, bw)
    p = len(rows)
    W, H = w + 2 * margin, h + 2 * margin
    if W < 2 * p or H < 2 * p:
        return _rgba_direct(w, h, radius, blur, margin, color, peak, fill, border, bw, dy)
    out = []
    for y in range(H):
        if y < p:
            row = rows[y]                 # 顶边：取角块对应的那一行
        elif y >= H - p:
            row = rows_bottom[H - 1 - y]  # 底边：镜像（用 dy 取反的一套）
        else:
            row = rows[p - 1]             # 中段：完全在表面内部，横向拉通
        # 横向三段：左角块 / 本行最右一列拉通 / 镜像的右角块。
        # 中段那截必须取**本行**的值：取中心行的话，顶部和底部的行会被
        # 填成表面的实心色，顶上那条阴影就整条没了。
        out.append(row + row[-4:] * (W - 2 * p) + _reverse_px(row))
    return b"".join(out)


# ---------------------------------------------------------------- 缓存入口
def _cached_png(w, h, radius, blur, color, peak, fill, border, bw, dy,
                margin=MARGIN):
    key = (w, h, int(radius), int(blur), color, int(peak),
           fill, border, int(bw), int(dy), int(margin))
    hit = _pngs.get(key)
    if hit is None:
        hit = png_from_rgba(
            _rgba(w, h, int(radius), int(blur), int(margin), color, int(peak),
                  fill, border, int(bw), int(dy)),
            w + 2 * margin, h + 2 * margin)
        _pngs[key] = hit
    return hit


def _cached_photo(master, w, h, radius, blur, color, peak, fill, border, bw, dy,
                  margin=MARGIN):
    key = (master.tk.interpaddr(), w, h, int(radius), int(blur), color, int(peak),
           fill, border, int(bw), int(dy), int(margin))
    hit = _photos.get(key)
    if hit is None:
        png = _cached_png(w, h, radius, blur, color, peak, fill, border, bw, dy,
                          margin)
        try:
            hit = tk.PhotoImage(master=master,
                                data=base64.b64encode(png).decode("ascii"))
        except tk.TclError:
            return None
        _photos[key] = hit
    return hit


def shadow_png(w: int, h: int, radius: int = 0, blur: int = None,
               color: str = "#000000", peak: int = None, margin: int = None):
    """只要阴影、不要表面的 PNG（磁贴外侧那层投影）。

    尺寸是**控件**尺寸，图会多出 margin（默认 MARGIN）的余量。
    margin 可以小于默认值：磁贴的槽位只留了 TILE_PADX 的边，阴影图比槽大
    就会被父窗口裁掉一圈，边缘出现一条硬切口。
    """
    margin = MARGIN if margin is None else int(margin)
    blur = margin * 2 if blur is None else blur
    peak = 56 if peak is None else peak
    w, h = max(1, int(w)), max(1, int(h))
    return _cached_png(w, h, radius, blur, color, peak, None, None, BORDER_W, 0,
                       margin)


def shadow_photo(master, w, h, radius=0, blur=None, color="#000000", peak=None,
                 margin=None):
    """阴影 PNG → PhotoImage（同一进程内同尺寸只解码一次，30 个磁贴共用一张）。"""
    margin = MARGIN if margin is None else int(margin)
    blur = margin * 2 if blur is None else blur
    peak = 56 if peak is None else peak
    w, h = max(1, int(w)), max(1, int(h))
    return _cached_photo(master, w, h, radius, blur, color, peak,
                         None, None, BORDER_W, 0, margin)


def plate_photo(master, w, h, radius, blur, color, peak, fill, border,
                border_w=BORDER_W, dy=0, margin=None):
    """阴影 + 圆角表面 + 描边 合成到一张 PNG（卡片底板）。

    w/h 是**表面**尺寸，返回的图像四周各多出 margin（默认 MARGIN）。
    peak=0 就是「只要表面、不要阴影」——磁贴静止态走这条，投影交给背后
    那层 Shadow，不必为每个尺寸再渲染一次模糊。
    """
    w, h = max(1, int(w)), max(1, int(h))
    return _cached_photo(master, w, h, radius, blur, color, peak,
                         fill, border, border_w, dy,
                         MARGIN if margin is None else int(margin))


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


# ---------------------------------------------------------------- 勾选 / 单选图形
# 勾选框和单选圈原来是 Canvas 上的 create_polygon / create_oval：Tk 画圆和
# 圆角矩形都**不做抗锯齿**，20pt 的框放大到 200% 就是一圈台阶；未选态那条
# 1px 描边（border 只有 1.3:1）更是只剩一团糊影。这里和卡片底板走同一条路：
# 用距离场算覆盖率 → 抗锯齿 RGBA → PNG，一帧只画一张图。
_controls = {}          # (解释器, 尺寸, 形状, 选中, 各色) -> PhotoImage


def _cover(d: float) -> float:
    """有符号距离 → 覆盖率：边界上取半，±0.5px 分别到 1 / 0。

    0.5px 的抗锯齿带在 200% 缩放下正好是一个物理像素：既不会糊成光晕，
    也不会留下锯齿台阶。
    """
    if d <= -0.5:
        return 1.0
    if d >= 0.5:
        return 0.0
    return 0.5 - d


def _band(d: float, width: float) -> float:
    """贴着边界**向内**一条宽 width 的带（描边）的覆盖率。"""
    return min(_cover(d), _cover(-(d + width)))


def _seg_dist(x, y, ax, ay, bx, by) -> float:
    """点到线段的距离（端点自带圆头，勾的转角不用另画）。"""
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L <= 1e-9 else max(0.0, min(1.0,
                                         ((x - ax) * dx + (y - ay) * dy) / L))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def _over(dst, cov: float, rgb):
    """把一层颜色按覆盖率压到已有像素上（source-over）。"""
    if cov <= 0.0:
        return dst
    a1 = min(1.0, cov)
    a0 = dst[3] / 255.0
    a = a1 + a0 * (1.0 - a1)
    if a <= 0.0:
        return (0, 0, 0, 0)
    out = []
    for i in range(3):
        v = (rgb[i] * a1 + dst[i] * a0 * (1.0 - a1)) / a
        out.append(min(255, int(round(v))))
    out.append(min(255, int(round(a * 255))))
    return tuple(out)


def _control_rgba(size, kind, checked, fill, ring_off, accent, mark):
    """逐像素合成勾选框 / 单选圈：表面 + 描边 +（勾 / 内点）。"""
    s = float(size)
    mid = s / 2.0
    corner = s * 0.22                       # 勾选框圆角
    ring_w = max(1.5, s * 0.075)            # 描边宽：20pt 上约 1.5px
    mark_w = max(2.0, s * 0.105)            # 勾的笔宽
    dot_r = s * 0.215                       # 单选内点
    ring_r = mid - ring_w / 2.0             # 圆圈描边的中心线
    ax, ay = s * 0.27, s * 0.53             # 勾：起笔 → 拐点 → 收笔
    bx, by = s * 0.44, s * 0.70
    cx, cy = s * 0.74, s * 0.30
    ring = accent if checked else ring_off
    out = bytearray()
    for y in range(int(s)):
        py = y + 0.5
        for x in range(int(s)):
            px_ = x + 0.5
            if kind == "check":
                gx = abs(px_ - mid) - (mid - corner)
                gy = abs(py - mid) - (mid - corner)
                d = _sdf(gx, gy, corner)
            else:
                d = math.hypot(px_ - mid, py - mid) - ring_r
            shape = _cover(d)
            # 勾选框选中时整块是强调色底，勾是 accent_fg（深色主题里 accent
            # 本来就浅，白勾只有 2.6:1，等于看不见）
            base = accent if (checked and kind == "check") else fill
            col = _over((0, 0, 0, 0), shape, base)
            # 勾选框选中时描边与表面同色（等于没画），只有未选态需要描边
            if not (checked and kind == "check"):
                col = _over(col, min(shape, _band(d, ring_w)), ring)
            if checked and kind == "check":
                # 两段笔画取**并集**（max）：取 min 只留下拐点那个点，
                # 勾会缩成一个小墨点
                stroke = max(_cover(_seg_dist(px_, py, ax, ay, bx, by)
                                    - mark_w / 2),
                             _cover(_seg_dist(px_, py, bx, by, cx, cy)
                                    - mark_w / 2))
                col = _over(col, min(shape, stroke), mark)
            if checked and kind == "radio":
                col = _over(col, _cover(math.hypot(px_ - mid, py - mid)
                                        - dot_r), accent)
            out += bytes(col)
    return bytes(out)


def control_photo(master, size, kind, checked, c: dict):
    """勾选框 / 单选圈的抗锯齿图（kind: "check" / "radio"）。

    同尺寸同色的图全项目共用一张：设置页六个单选、两个复选框只渲染 4 张。
    返回 None 表示当前解释器建不出 PhotoImage（调用方退回矢量画法）。
    """
    size = max(8, int(size))
    fill = c.get("panel_bg") or c.get("card") or "#ffffff"
    ring_off = c.get("control_border") or c.get("border") or "#888888"
    accent = c.get("accent") or "#1f47c9"
    mark = c.get("accent_fg") or "#ffffff"
    key = (master.tk.interpaddr(), size, kind, bool(checked),
           fill, ring_off, accent, mark)
    hit = _controls.get(key)
    if hit is not None:
        return hit
    rgba = _control_rgba(size, kind, bool(checked), _rgb(fill),
                         _rgb(ring_off), _rgb(accent), _rgb(mark))
    try:
        hit = tk.PhotoImage(master=master,
                            data=base64.b64encode(
                                png_from_rgba(rgba, size, size)).decode("ascii"))
    except tk.TclError:
        return None
    _controls[key] = hit
    return hit


# ---------------------------------------------------------------- 阴影层（磁贴用）
class Shadow(tk.Label):
    """挂在控件背后的一层纯阴影。

    尺寸 = 控件尺寸 + 两侧 MARGIN，所以换档只换图、不改大小，place 一次就够。
    卡片请用 Plate：卡片需要圆角表面，那是同一张图里的三层，不能用两片拼。
    """

    def __init__(self, master, c: dict, w: int, h: int, level: str = "sm",
                 radius: int = 0, bg: str = None, color: str = None,
                 margin: int = None):
        self._c = c
        self._margin = MARGIN if margin is None else int(margin)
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
                photo = shadow_photo(self, self._img_w, self._img_h, self._radius,
                                     blur, self._color,
                                     int(self._peak * strength), self._margin)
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


# ---------------------------------------------------------------- 圆角底板
class Plate(tk.Canvas):
    """一块圆角卡片：阴影 + 表面 + 描边一次画完，内容内缩后叠在上面。

    为什么要 Canvas：tk.Frame 只能画直角，`.configure(bg=...)` 涂出来的是一个
    带直角的白框。阴影要是做成圆的、卡片是方的，四个角就会露出白色直角，
    比没有圆角更难看。所以表面必须自己画。

    内容为什么要内缩：内嵌的 Frame 天生是方的，铺满会把卡片的四个圆角盖掉。
    留出 padx/pady（≥ 圆角半径）之后，圆弧落在内容区之外，才看得见。
    """

    def __init__(self, master, c: dict, level: str = "sm", radius: int = None,
                 padx: int = None, pady: int = None, fill: str = None,
                 border: str = None, border_w: int = BORDER_W, **content_kw):
        self._c = c
        self._radius = RADIUS["md"] if radius is None else int(radius)
        self._level = level if level in ELEV else "sm"
        self._fill = fill or c.get("card") or "#ffffff"
        self._border = border if border is not None else c.get("border")
        self._bw = int(border_w)
        self._padx = int(SP["md"] if padx is None else padx)
        self._pady = int(SP["md"] if pady is None else pady)
        self._size = (0, 0)
        self._img_id = None
        self._photo = None
        self._job = None
        self._sync_job = None
        tk.Canvas.__init__(self, master, bd=0, highlightthickness=0,
                           bg=_bg_of(master), width=1, height=1)
        self.content = tk.Frame(self, bd=0, highlightthickness=0,
                                bg=self._fill, **content_kw)
        self._win = self.create_window(MARGIN + self._padx, MARGIN + self._pady,
                                       window=self.content, anchor="nw")
        self.bind("<Configure>", self._on_resize, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.content.bind("<Configure>", self._on_configure, add="+")
        self._sync_job = self.after_idle(self._sync)

    def _on_destroy(self, event=None) -> None:
        """销毁时把排队中的重绘撤掉，否则 Tk 会打印
        invalid command name "..._redraw"（页面重建时每次换主题都会刷一串）。"""
        if event is not None and event.widget is not self:
            return
        for attr in ("_job", "_sync_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, attr, None)

    # -- 布局：宽度跟画布走，高度跟内容走 --
    def _on_resize(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        self._size = (self.winfo_width(), self.winfo_height())
        self._sync()

    def _on_configure(self, event=None) -> None:
        if event is not None and event.widget is not self.content:
            return
        self._sync()

    def _sync(self) -> None:
        """内容多宽 → 画布多高。

        这里必须用 winfo_reqheight 主动算一次，不能只等内容的 <Configure>：
        Canvas 出生时只有 1px 高，内嵌窗口落在可视区外就**不会被映射**，
        也就永远等不到那个 <Configure>，卡片会一直缩成一条线。
        """
        self._sync_job = None
        w, _ = self._size
        if w <= 1:
            w = self.winfo_width()
            self._size = (w, self.winfo_height())
        try:
            self.itemconfigure(self._win, width=max(1, w - 2 * (MARGIN + self._padx)))
            need = max(2, self.content.winfo_reqheight() + 2 * (MARGIN + self._pady))
            cur = int(self.cget("height"))
        except (tk.TclError, ValueError):
            return
        if need != cur:
            self.configure(height=need)
            return           # 尺寸变了会再触发一轮 <Configure>，那一轮再画
        self._schedule()

    def _schedule(self, delay: int = 12) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except (tk.TclError, ValueError):
                pass
        self._job = self.after(delay, self._redraw)

    def _redraw(self) -> None:
        self._job = None
        w, h = self._size
        pw, ph = w - 2 * MARGIN, h - 2 * MARGIN
        if pw < 2 or ph < 2:
            return
        blur, dy, strength = ELEV.get(self._level, ELEV["sm"])
        peak = int(peak_alpha(self._c) * 255 * strength)
        photo = plate_photo(self, pw, ph, self._radius, blur,
                            self._c.get("shadow", "#000000"), peak,
                            self._fill, self._border, self._bw, dy)
        if photo is None:
            return
        self._photo = photo
        try:
            if self._img_id is None:
                self._img_id = self.create_image(0, 0, image=photo, anchor="nw")
            else:
                self.itemconfigure(self._img_id, image=photo)
            self.tag_lower(self._img_id)     # 永远垫在内容窗口下面
        except tk.TclError:
            pass


def card(parent, c: dict, level: str = "sm", radius: int = None,
         padx: int = None, pady: int = None, fill: str = None,
         border: str = None, border_w: int = BORDER_W, shadow_bg: str = None,
         **content_kw):
    """带抬升感的圆角卡片：返回 (holder, content)。

    holder 是给阴影留出边距的外框——pack / grid 它，参数和以前一样；
    content 是装内容的 Frame，已经内缩好 padx/pady。

    阴影比卡片四周各大出 MARGIN，所以必须由 holder 提供这片空间：Tk 会把
    子窗口裁到父窗口里，直接给卡片挂阴影的话四周会被切掉一圈。
    """
    holder = tk.Frame(parent, bd=0, highlightthickness=0,
                      bg=shadow_bg or _bg_of(parent))
    plate = Plate(holder, c, level=level, radius=radius, padx=padx, pady=pady,
                  fill=fill, border=border, border_w=border_w, **content_kw)
    plate.pack(fill="both", expand=True)
    holder.plate = plate          # 换主题 / 调档 / 取尺寸的时候用得上
    return holder, plate.content


# ---------------------------------------------------------------- 固定尺寸表面
class Surface(tk.Canvas):
    """固定尺寸的圆角表面（磁贴底座）：只画「填色 + 描边」，投影交给背后的 Shadow。

    为什么磁贴不能用 Plate：Plate 的高度跟着内容走，内容装在内嵌 Frame 里，
    而 Frame 是方的——要内缩一个圆角半径才不盖住角。磁贴只有 96×108，内缩
    12 之后图标和名字就没地方放了。所以磁贴的内容（图标、文字、预览小图）
    直接画在 Canvas 上，背景是一张带 alpha 的圆角 PNG，圆角自然露出来。

    坐标约定：Canvas 比磁贴本身大一圈 pad（槽位给磁贴留的余量），表面落在
    (pad, pad)，所有 create_* 都用这个图坐标系——pad 以内那圈就是圆角外的
    透明区，露出的是槽位底色。

    换底色只是换一张已经缓存的图（同尺寸同色全项目共用一张），不重排任何
    内容，所以 hover 不会闪。
    """

    def __init__(self, master, c: dict, w: int, h: int, radius: int = None,
                 fill: str = None, border: str = None,
                 border_w: int = BORDER_W, pad: int = None, bg: str = None):
        self._c = c
        # 注意别叫 _w / _h：tkinter 的 BaseWidget 用 self._w 存控件路径名
        self._sw, self._sh = max(1, int(w)), max(1, int(h))
        self._radius = RADIUS["md"] if radius is None else int(radius)
        self._fill = fill or c.get("card") or "#ffffff"
        self._border = border
        self._bw = int(border_w)
        self._selected = False
        self._img = None
        self._photo = None
        self.pad = MARGIN if pad is None else int(pad)
        tk.Canvas.__init__(self, master, bd=0, highlightthickness=0,
                           width=self._sw + 2 * self.pad,
                           height=self._sh + 2 * self.pad,
                           bg=bg or _bg_of(master))
        self._repaint()

    def _repaint(self) -> None:
        border = self._c.get("accent") if self._selected else self._border
        bw = max(2, self._bw) if self._selected else self._bw
        photo = plate_photo(self, self._sw, self._sh, self._radius, 1,
                            "#000000", 0, self._fill, border, bw, 0, self.pad)
        if photo is None:
            return
        self._photo = photo
        try:
            if self._img is None:
                self._img = self.create_image(0, 0, image=photo, anchor="nw")
                self.tag_lower(self._img)
            else:
                self.itemconfigure(self._img, image=photo)
        except tk.TclError:
            pass

    def set_fill(self, color: str) -> None:
        """hover / 按下时换底色：只换图，不动任何内容。"""
        if color == self._fill:
            return
        self._fill = color
        self._repaint()

    def set_selected(self, on: bool) -> None:
        """选中态：描边换成强调色并加粗。

        以前是 configure(highlightthickness=2)——Tk 的高亮框只能画矩形，
        套在圆角磁贴上就是四个角露出来的方框。
        """
        on = bool(on)
        if on == self._selected:
            return
        self._selected = on
        self._repaint()
