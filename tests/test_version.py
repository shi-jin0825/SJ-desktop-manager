# -*- coding: utf-8 -*-
"""版本一致性守护：代码、README 徽章、CHANGELOG 首条必须是同一个版本号。

为什么需要这个文件
------------------
这个项目发版节奏快（71 个版本），版本号却散在三处：`gui/pages.py` 的
APP_VERSION、README 的 shields 徽章（含 releases 链接）、CHANGELOG 的第一条
标题。任何一处忘了改，读者看到的就是三个不同的「最新版本」——实测发生过
README 停在 v1.16.0、代码已经到 v1.18.28 的情况，比版本号写错更难察觉，
因为每一处单看都「没毛病」。

同理，README 里的「累计 N 个版本」「N 项测试」也是手写数字，最容易发版时
漏改。这里把三处版本号 + 两个统计数字都钉成断言，改漏了 CI 直接红。

运行：python -m unittest tests.test_version -v
"""
import io
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gui.pages import APP_VERSION          # noqa: E402


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding="utf-8").read()


class VersionConsistencyTest(unittest.TestCase):
    def test_changelog_top_matches_code(self):
        """CHANGELOG 第一条标题必须是当前版本。"""
        first = re.search(r"^### (v[0-9.]+)", _read("CHANGELOG.md"), re.M)
        self.assertIsNotNone(first, "CHANGELOG 里找不到版本标题")
        self.assertEqual(first.group(1), APP_VERSION,
                         "CHANGELOG 最新条目与 gui/pages.py 的 APP_VERSION 不一致")

    def test_readme_badge_matches_code(self):
        """README 的 version 徽章与 releases 链接都要指向当前版本。"""
        readme = _read("README.md")
        badge = re.search(r"badge/version-(v[0-9.]+)-", readme)
        self.assertIsNotNone(badge, "README 里找不到 version 徽章")
        self.assertEqual(badge.group(1), APP_VERSION,
                         "README 徽章版本与 APP_VERSION 不一致")
        link = re.search(r"/releases/tag/(v[0-9.]+)\)", readme)
        self.assertIsNotNone(link, "README 里找不到 releases 链接")
        self.assertEqual(link.group(1), APP_VERSION,
                         "README 的 releases 链接指向了旧版本 tag")

    def test_release_count_matches_changelog(self):
        """README 声明的版本数必须等于 CHANGELOG 的条目数。"""
        count = len(re.findall(r"^### v[0-9.]+", _read("CHANGELOG.md"), re.M))
        said = re.search(r"累计\s*(\d+)\s*个版本", _read("README.md"))
        self.assertIsNotNone(said, "README 里找不到「累计 N 个版本」")
        self.assertEqual(int(said.group(1)), count,
                         "README 的版本数和 CHANGELOG 条目数对不上")

    def test_test_count_matches_suite(self):
        """README 声明的用例数必须等于当前测试套件的真实用例数。"""
        import unittest as ut
        # tests/ 不是包（没有 __init__.py），不要传 top_level_dir，
        # 否则 discover 会以「不可导入」直接抛 ImportError
        suite = ut.defaultTestLoader.discover(os.path.join(ROOT, "tests"))

        def count(s):
            return sum(count(x) for x in s) if isinstance(s, ut.TestSuite) else 1

        real = count(suite)
        readme = _read("README.md")
        said = re.search(r"badge/tests-(\d+)%20passing", readme)
        self.assertIsNotNone(said, "README 里找不到 tests 徽章")
        self.assertEqual(int(said.group(1)), real,
                         "README 的用例数（%s）与真实套件（%d）对不上"
                         % (said.group(1), real))


if __name__ == "__main__":
    unittest.main(verbosity=2)
