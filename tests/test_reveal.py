# -*- coding: utf-8 -*-
"""主题扩散动画的纯逻辑测试：缓动、半径、PNG 编码、DIB 裁剪。

真正的动画（Win32 窗口区域裁剪 + 截图）只能在 Windows 实机上看，这里不
假装能测。但「扩散到哪儿停」「图编得对不对」这些算错了会直接表现为
「圆铺不满」或「画面错位」，是纯函数，值得锁住。

运行：python -m unittest discover -s tests -v
"""
import os
import struct
import sys
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gui.reveal import (MAX_SAFE_PIXELS, cut_rows, ease_out,  # noqa: E402
                        is_blank, max_radius, png_bytes)


def _parse_png(data):
    """拆 PNG：返回 (宽, 高, 位深, 色彩类型, 解压后的扫描行)。"""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "PNG 签名不对"
    pos = 8
    out = {}
    idat = b""
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
        assert crc == (zlib.crc32(tag + body) & 0xFFFFFFFF), \
            "chunk %s 的 CRC 不对" % tag
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            out.update(w=w, h=h, depth=depth, ctype=ctype)
        elif tag == b"IDAT":
            idat += body
        pos += 12 + length
    out["raw"] = zlib.decompress(idat)
    return out


class TestEaseOut(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(ease_out(0.0), 0.0)
        self.assertEqual(ease_out(1.0), 1.0)
        self.assertEqual(ease_out(-0.5), 0.0)     # 越界要夹住，不能返回负半径
        self.assertEqual(ease_out(1.5), 1.0)

    def test_monotonic(self):
        vals = [ease_out(i / 40.0) for i in range(41)]
        for a, b in zip(vals, vals[1:]):
            self.assertLessEqual(a, b, "半径必须单调不减，否则圆会往回缩")

    def test_front_loaded(self):
        """先快后慢：走完一半时间就要铺过 80%，否则开头像卡住了。"""
        self.assertGreater(ease_out(0.5), 0.8)
        self.assertLess(ease_out(0.9), 1.0)


class TestMaxRadius(unittest.TestCase):
    def test_from_origin_corner(self):
        # 圆心在左上角：最远点是右下角
        self.assertAlmostEqual(max_radius(100, 50, 0, 0),
                               (100 ** 2 + 50 ** 2) ** 0.5)

    def test_from_center(self):
        self.assertAlmostEqual(max_radius(100, 100, 50, 50), 50 * 2 ** 0.5)

    def test_covers_far_corner(self):
        """半径必须能盖住每个角，否则最后会剩一个角的旧图没揭掉。"""
        w, h, cx, cy = 1280, 840, 1198, 64
        r = max_radius(w, h, cx, cy)
        for x, y in ((0, 0), (w, 0), (0, h), (w, h)):
            self.assertLessEqual(((x - cx) ** 2 + (y - cy) ** 2) ** 0.5, r)


class TestPng(unittest.TestCase):
    def test_header_and_size(self):
        rows = [bytes([255, 0, 0] * 3) for _ in range(2)]
        info = _parse_png(png_bytes(3, 2, rows))
        self.assertEqual((info["w"], info["h"]), (3, 2))
        self.assertEqual(info["depth"], 8)
        self.assertEqual(info["ctype"], 2)        # 2 = truecolor
        self.assertEqual(len(info["raw"]), 2 * (3 * 3 + 1))

    def test_pixels_roundtrip(self):
        rows = [bytes([1, 2, 3, 4, 5, 6]), bytes([7, 8, 9, 10, 11, 12])]
        raw = _parse_png(png_bytes(2, 2, rows))["raw"]
        stride = 2 * 3 + 1
        self.assertEqual(raw[0], 0)               # 每行一个 filter 字节
        self.assertEqual(raw[1:1 + 6], rows[0])
        self.assertEqual(raw[stride + 1:stride + 7], rows[1])


class TestCutRows(unittest.TestCase):
    def test_rgb_from_bgra(self):
        """DIB 是 BGRA 且倒序，转出来必须是 RGB 且行序不乱。"""
        # 2×1 像素，BGRA
        raw = bytes([30, 20, 10, 255,   60, 50, 40, 255])
        rows = cut_rows(raw, 2, 0, 0, 2, 1)
        self.assertEqual(rows[0], bytes([10, 20, 30, 40, 50, 60]))

    def test_offset_crop(self):
        """裁客户区：3×3 窗口里取 (1,1) 起的 2×2。"""
        px = [(i, i + 1, i + 2) for i in range(9)]     # (r, g, b)
        raw = b"".join(bytes([b, g, r, 255]) for r, g, b in px)
        rows = cut_rows(raw, 3, 1, 1, 2, 2)
        # 第 2 行第 2、3 个像素 = idx 4、5，各自 (r,g,b) = (4,5,6) / (5,6,7)
        self.assertEqual(rows[0], bytes([4, 5, 6, 5, 6, 7]))
        # 第 3 行同理 = idx 7、8
        self.assertEqual(rows[1], bytes([7, 8, 9, 8, 9, 10]))

    def test_truncated_buffer(self):
        """缓冲比声明的尺寸短就返回 None，不能拿半张图去当截图。"""
        self.assertIsNone(cut_rows(b"\x00" * 8, 4, 0, 0, 4, 4))


class TestIsBlank(unittest.TestCase):
    def test_all_black_is_blank(self):
        """PrintWindow 在部分驱动上返回全黑位图，必须识别出来走降级路线。"""
        self.assertTrue(is_blank([bytes(30) for _ in range(4)]))

    def test_dark_theme_is_not_blank(self):
        """深色主题画布 #0b0e14 不是纯黑，不能被误判成抓取失败。"""
        row = bytes([0x14, 0x0e, 0x0b] * 5)
        self.assertFalse(is_blank([row for _ in range(4)]))

    def test_empty(self):
        self.assertTrue(is_blank([]))
        self.assertTrue(is_blank(None))


class TestConstants(unittest.TestCase):
    def test_pixel_guard_covers_4k(self):
        self.assertGreater(MAX_SAFE_PIXELS, 3840 * 2160)


if __name__ == "__main__":
    unittest.main()
