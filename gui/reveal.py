# -*- coding: utf-8 -*-
"""主题切换的圆形扩散揭示（iris reveal）：从主题按钮处铺满整页。

为什么是这个方案
----------------
主题切换要重建整个外壳（侧栏 + 顶栏 + 当前页），重建期间画面必然经历一次
「旧界面消失 → 新界面出现」的硬跳。软硬两难：

    直接切      闪一下，眼睛会看到中间的空帧
    淡入淡出    要求两套界面同时存在于屏幕上并叠加，tkinter 做不到
                （没有 alpha 通道叠加、没有 box-shadow，也没有任意渐变）

圆形扩散正好绕开这两点：重建发生时，用户看到的是一张**旧界面的照片**；
等重建完成，照片再从一个点「融化」开，露出下面已经真正渲染好的新界面。
全程只有一张静态图 + 一个窗口区域在变，没有一帧需要混合两张图。

三层结构
--------
    主窗口    真实的新主题（已重建完，等着被揭示）
    ──────
    覆盖层    旧界面的截图，形状 = 窗口矩形 − 圆
    ──────
    圆心      主题按钮的中心：region 每帧扩大，圆内的覆盖层被挖掉

覆盖层的形状用 Win32 ``SetWindowRgn`` 直接改窗口区域，不碰像素——每帧只有
一次系统调用，1100×700 也能跑满 60fps。tkinter 自身没有区域裁剪能力，
在零第三方依赖的前提下，这是 Windows 上唯一能做到「像素级精确 + 实时」的路。

为什么不用 Pillow 合成
----------------------
``Image.composite(img_old, img_new, mask)`` 是最直觉的写法，但项目在
requirements.txt 里承诺「仅使用 Python 标准库」。为了一个 400ms 的动画引入
十几 MB 的 Pillow 不划算，而 ``SetWindowRgn`` 连像素都不用碰。

截图
----
优先 ``PrintWindow(PW_RENDERFULLCONTENT)``——它让窗口自己重绘到内存 DC，
即使窗口被别的窗口压住也能拿到正确内容。失败（部分驱动/远程桌面返回全黑）
再退 ``BitBlt`` 客户区 DC。两条都拿不到就不播动画。

降级
----
截图、建窗、改区域任何一步出错，都只是「不播动画」，主题切换本身照常完成。
动画绝不允许成为主题切换的失败点。
"""
import ctypes
import math
import struct
import sys
import time
import tkinter as tk
import zlib

DURATION_MS = 430        # 总时长：短于 300ms 看不清扩散方向，长于 500ms 显得拖
FRAME_MS = 16            # ≈60fps；SetWindowRgn 很轻，卡的是 Tk 的重绘
MIN_RADIUS = 2.0         # 起始半径别取 0：CreateEllipticRgn 的空区域没意义
# 抓图上限：8K 纵向 4320 × 7680 ≈ 3300 万像素，超过这个数不是正常窗口
# （多半是 API 返回了垃圾矩形），直接放弃而不是去申请 130MB 的缓冲区
MAX_SAFE_PIXELS = 40_000_000

# ---- Win32 常量 ----
_PW_RENDERFULLCONTENT = 0x02
_SRCCOPY = 0x00CC0020
_GA_ROOT = 2
_RGN_DIFF = 4
# RDW_INVALIDATE | RDW_UPDATENOW | RDW_ALLCHILDREN
_RDW_FLAGS = 0x0001 | 0x0100 | 0x0080

_WIN = None


# ---------------------------------------------------------------- 缓动 / 几何
def ease_out(t: float) -> float:
    """先快后慢。

    扩散类动画必须「起手就有反馈」：线性会在开头显得犹豫，用户会以为没点上。
    三次方在 t 很小的时候斜率最大（t=0.2 已走完 49%），到 t=1 时斜率归零，
    收尾自然停住而不是「啪」地一下消失。
    """
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return 1.0 - (1.0 - t) ** 3


def max_radius(w: float, h: float, cx: float, cy: float) -> float:
    """圆心到四个角的最远距离——半径走到这个值，圆才真正盖满整个窗口。"""
    return max(math.hypot(cx, cy), math.hypot(w - cx, cy),
               math.hypot(cx, h - cy), math.hypot(w - cx, h - cy))


# ---------------------------------------------------------------- PNG 编码
def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def png_bytes(width: int, height: int, rows) -> bytes:
    """把 RGB 行（每行 3*width 字节）编码成 PNG。

    只做 8 位真彩 + filter 全 0（None）——截图是照片类内容，zlib 自己就能压
    到 1/5 左右，再上 Paeth 之类每行四种 filter 试一遍，省下的体积抵不过
    Python 侧的试算开销。Tk 8.6 自带 PNG 解码，能直接吃这份字节。
    """
    stride = width * 3 + 1
    raw = bytearray(stride * height)
    pos = 0
    for row in rows:
        raw[pos + 1:pos + stride] = row
        pos += stride
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 3))
            + _chunk(b"IEND", b""))


def cut_rows(buf: bytes, win_w: int, ox: int, oy: int,
             cw: int, ch: int):
    """从 32bpp top-down BGRA 缓冲里裁出客户区，转成 RGB 行。

    逐行三次步长切片（``b[2::4]`` 之类）比 Python 循环快两个数量级：
    700 行 × 1120 像素大约 15ms，循环写法要 2s 以上。
    """
    stride = win_w * 4
    out = []
    for y in range(oy, oy + ch):
        base = y * stride + ox * 4
        line = buf[base:base + cw * 4]
        if len(line) < cw * 4:
            return None
        rgb = bytearray(cw * 3)
        rgb[0::3] = line[2::4]
        rgb[1::3] = line[1::4]
        rgb[2::3] = line[0::4]
        out.append(bytes(rgb))
    return out


def is_blank(rows, samples: int = 8) -> bool:
    """整片全黑 = 抓取失败（某些驱动下 PrintWindow 返回空位图）。

    深色主题的画布是 #0b0e14，不是纯黑，所以不会误判成失败。
    """
    if not rows:
        return True
    step = max(1, len(rows) // samples)
    return not any(b"".join(rows[::step]))


# ---------------------------------------------------------------- Win32 绑定
class _Bmi(ctypes.Structure):
    """BITMAPINFOHEADER：GetDIBits 要的像素格式描述。"""
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32),
    ]


def _init_win32():
    """懒加载 Win32 句柄，并把 64 位指针签名显式声明好。

    不声明 ``restype`` 的话 ctypes 按 c_int 收 HDC / HBITMAP，句柄被截断成
    32 位——在句柄值偏大时直接崩在 GDI 调用里，而且报错信息毫无指向性。
    """
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes
    except ImportError:
        return False
    try:
        u, g = ctypes.windll.user32, ctypes.windll.gdi32

        u.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        u.GetAncestor.restype = wintypes.HWND
        u.GetClientRect.argtypes = [wintypes.HWND,
                                    ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND,
                                    ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.ClientToScreen.argtypes = [wintypes.HWND,
                                     ctypes.POINTER(wintypes.POINT)]
        u.ClientToScreen.restype = wintypes.BOOL
        u.GetWindowDC.argtypes = [wintypes.HWND]
        u.GetWindowDC.restype = wintypes.HDC
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.ReleaseDC.restype = ctypes.c_int
        u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_uint]
        u.PrintWindow.restype = wintypes.BOOL
        u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        u.SetWindowRgn.restype = ctypes.c_int
        u.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p,
                                   wintypes.HRGN, ctypes.c_uint]
        u.RedrawWindow.restype = wintypes.BOOL

        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int,
                                             ctypes.c_int]
        g.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, ctypes.c_int, wintypes.HDC,
                             ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        g.BitBlt.restype = wintypes.BOOL
        g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint,
                                ctypes.c_uint, ctypes.c_void_p,
                                ctypes.c_void_p, ctypes.c_uint]
        g.GetDIBits.restype = ctypes.c_int
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g.DeleteObject.restype = wintypes.BOOL
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.DeleteDC.restype = wintypes.BOOL
        g.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int]
        g.CreateRectRgn.restype = wintypes.HRGN
        g.CreateEllipticRgn.argtypes = [ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int]
        g.CreateEllipticRgn.restype = wintypes.HRGN
        g.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN,
                                 ctypes.c_int]
        g.CombineRgn.restype = ctypes.c_int
        return (u, g, ctypes, wintypes)
    except Exception:
        return False


def _win32():
    global _WIN
    if _WIN is None:
        _WIN = _init_win32()
    return _WIN


def _root_hwnd(widget) -> int:
    """Tk 的 winfo_id() 给的是内部子窗口，取真正的顶层 HWND。"""
    w32 = _win32()
    if not w32:
        return 0
    u = w32[0]
    try:
        hwnd = int(widget.winfo_id())
    except Exception:
        return 0
    root = u.GetAncestor(hwnd, _GA_ROOT)
    return int(root or hwnd)


def client_box(widget):
    """客户区在屏幕上的 (x, y, w, h)，物理像素；不可用时 None。

    不用 Tk 的 winfo_rootx/winfo_y：对顶层窗口它们指向外框而不是客户区，
    差一个边框厚度会让覆盖层整体偏移 8px 左右，圆看起来就不在按钮上了。
    """
    w32 = _win32()
    if not w32:
        return None
    u, _, ctypes, wintypes = w32
    hwnd = _root_hwnd(widget)
    if not hwnd:
        return None
    pt = wintypes.POINT(0, 0)
    if not u.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    rc = wintypes.RECT()
    if not u.GetClientRect(hwnd, ctypes.byref(rc)):
        return None
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w <= 0 or h <= 0:
        return None
    return (pt.x, pt.y, w, h)


# ---------------------------------------------------------------- 抓图
def _grab_printwindow(w32, hwnd, cw, ch):
    u, g, ctypes, wintypes = w32
    wr = wintypes.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(wr)):
        return None
    ww, wh = wr.right - wr.left, wr.bottom - wr.top
    if ww <= 0 or wh <= 0 or ww * wh > MAX_SAFE_PIXELS:
        return None
    pt = wintypes.POINT(0, 0)
    if not u.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    ox, oy = pt.x - wr.left, pt.y - wr.top
    if ox < 0 or oy < 0 or ox + cw > ww or oy + ch > wh:
        return None

    hdc = u.GetWindowDC(hwnd)
    if not hdc:
        return None
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, ww, wh)
    rows = None
    if mem and bmp:
        g.SelectObject(mem, bmp)
        if u.PrintWindow(hwnd, mem, _PW_RENDERFULLCONTENT):
            bmi = _Bmi()
            bmi.biSize = ctypes.sizeof(_Bmi)
            bmi.biWidth, bmi.biHeight = ww, -wh      # 负高度 = top-down
            bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
            buf = ctypes.create_string_buffer(ww * wh * 4)
            if g.GetDIBits(mem, bmp, 0, wh, buf, ctypes.byref(bmi), 0):
                rows = cut_rows(buf.raw, ww, ox, oy, cw, ch)
    if bmp:
        g.DeleteObject(bmp)
    if mem:
        g.DeleteDC(mem)
    u.ReleaseDC(hwnd, hdc)
    return rows


def _grab_client_bitblt(w32, hwnd, cw, ch):
    u, g, ctypes, _ = w32
    hdc = u.GetDC(hwnd)          # 客户区 DC
    if not hdc:
        return None
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, cw, ch)
    rows = None
    if mem and bmp:
        g.SelectObject(mem, bmp)
        if g.BitBlt(mem, 0, 0, cw, ch, hdc, 0, 0, _SRCCOPY):
            bmi = _Bmi()
            bmi.biSize = ctypes.sizeof(_Bmi)
            bmi.biWidth, bmi.biHeight = cw, -ch
            bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
            buf = ctypes.create_string_buffer(cw * ch * 4)
            if g.GetDIBits(mem, bmp, 0, ch, buf, ctypes.byref(bmi), 0):
                rows = cut_rows(buf.raw, cw, 0, 0, cw, ch)
    if bmp:
        g.DeleteObject(bmp)
    if mem:
        g.DeleteDC(mem)
    u.ReleaseDC(hwnd, hdc)
    return rows


def capture_png(widget, cw: int, ch: int):
    """抓客户区并编码成 PNG；任何一步失败返回 None。"""
    w32 = _win32()
    if not w32:
        return None
    hwnd = _root_hwnd(widget)
    if not hwnd:
        return None
    rows = _grab_printwindow(w32, hwnd, cw, ch)
    if rows is None or is_blank(rows):
        rows = _grab_client_bitblt(w32, hwnd, cw, ch)
    if rows is None or is_blank(rows):
        return None
    return png_bytes(cw, ch, rows)


# ---------------------------------------------------------------- 覆盖层
class IrisReveal:
    """一层「旧界面的照片」，形状被挖掉一个不断变大的圆。"""

    def __init__(self, master, png: bytes, box, origin):
        x, y, w, h = box
        self.master = master
        self.w, self.h = w, h
        self.cx, self.cy = origin
        self.max_r = max_radius(w, h, self.cx, self.cy)
        self.closed = False

        self.top = tk.Toplevel(master)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.geometry("%dx%d%+d%+d" % (w, h, x, y))
        canvas = tk.Canvas(self.top, width=w, height=h, bd=0,
                           highlightthickness=0, bg="#000000")
        canvas.pack()
        # PhotoImage 必须留引用，否则被 gc 掉后画布上只剩空白
        self._photo = tk.PhotoImage(data=png, master=self.top)
        canvas.create_image(0, 0, image=self._photo, anchor="nw")
        # 必须先真正上屏，再让调用方去重建主窗口；否则重建的那一两帧会露出来
        self.top.update_idletasks()
        self.top.update()

        self.hwnd = _root_hwnd(self.top)
        self._set_region(0.0)

    # ---- 窗口区域 ----
    def _set_region(self, r: float):
        w32 = _win32()
        if not w32 or not self.hwnd:
            return
        u, g, ctypes, _ = w32
        r = max(MIN_RADIUS, r)
        whole = g.CreateRectRgn(0, 0, self.w + 1, self.h + 1)
        hole = g.CreateEllipticRgn(int(self.cx - r), int(self.cy - r),
                                   int(self.cx + r), int(self.cy + r))
        if not whole:
            if hole:
                g.DeleteObject(hole)
            return
        if hole:
            # 全窗口 减去 圆：圆内没有覆盖层，露出下面的新界面
            g.CombineRgn(whole, whole, hole, _RGN_DIFF)
            g.DeleteObject(hole)
        if u.SetWindowRgn(self.hwnd, whole, True) == 0:
            g.DeleteObject(whole)     # 失败时区域没被系统接管，自己释放
            return
        u.RedrawWindow(self.hwnd, None, None, _RDW_FLAGS)

    # ---- 播放 ----
    def play(self, duration: int = DURATION_MS):
        t0 = time.perf_counter()
        span = max(1, duration)

        def tick():
            if self.closed:
                return
            try:
                t = (time.perf_counter() - t0) * 1000.0 / span
                if t >= 1.0:
                    # 此刻圆已盖满整窗，覆盖层本来就不可见，销毁不会有跳变
                    self.close()
                    return
                self._set_region(self.max_r * ease_out(t))
                self.top.after(FRAME_MS, tick)
            except tk.TclError:
                self.close()

        tick()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if getattr(self.master, "_iris_overlay", None) is self:
            self.master._iris_overlay = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass


def abort(master) -> None:
    """掐掉还没播完的揭示（连点主题按钮时不让两层叠在一起）。"""
    ov = getattr(master, "_iris_overlay", None)
    if ov is not None:
        ov.close()


def origin_of(master, widget=None):
    """扩散圆心：控件中心在客户区坐标系里的位置。"""
    box = client_box(master)
    if box is None:
        return None
    x, y, w, h = box
    if widget is not None:
        try:
            wx = widget.winfo_rootx() + widget.winfo_width() // 2 - x
            wy = widget.winfo_rooty() + widget.winfo_height() // 2 - y
            return (max(0, min(w, wx)), max(0, min(h, wy)))
        except tk.TclError:
            pass
    return (w // 2, h // 3)


def play(master, origin, apply_theme, duration: int = DURATION_MS) -> bool:
    """从 origin 扩散揭示 ``apply_theme()`` 之后的界面。

    返回是否真的播了动画——没播（Windows 之外的平台、抓图失败）时调用方
    什么都不用做，主题已经在下面切好了。
    """
    abort(master)
    overlay = None
    try:
        box = client_box(master)
        if box is None:
            raise RuntimeError("client box unavailable")
        png = capture_png(master, box[2], box[3])
        if png is None:
            raise RuntimeError("capture failed")
        if origin is None:
            origin = (box[2] // 2, box[3] // 3)
        overlay = IrisReveal(master, png, box, origin)
        master._iris_overlay = overlay
    except Exception:
        if overlay is not None:
            overlay.close()
        overlay = None

    try:
        apply_theme()
    except Exception:
        if overlay is not None:
            overlay.close()
        raise

    if overlay is None:
        return False
    # 让重建后的首帧先落到位再开始计时。
    #
    # 不这么做的话：重建只是把控件树搭起来，工具栏按钮要等 <Configure> 派发、
    # 磁贴要等页面扫描完成，这些都在后面的主循环里排队。动画一旦同时开跑，
    # 主线程前半段全在处理重绘，圆滚开时露出的是「有顶栏、没内容」的半空页面
    # ——实测磁贴和工具栏会比圆弧晚 200ms 才出现。update() 把这批事件一次做
    # 完（此时覆盖层挡着，用户看到的仍是旧界面），动画才从一张完整的画面上开始。
    try:
        master.update_idletasks()
        master.update()
    except tk.TclError:
        pass
    overlay.play(duration)
    return True
