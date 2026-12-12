# -*- coding: utf-8 -*-
"""ai_history 单元测试：记录转 messages、轮次裁剪、字符预算。

运行：
    python -m unittest tests.test_ai_history -v
"""
import unittest

from core import ai_history

WAIT = "墨墨正在翻一遍桌面…"


class TestNormalize(unittest.TestCase):
    def test_role_mapping(self):
        msgs = ai_history.normalize([("me", "你好"), ("momo", "嗨")])
        self.assertEqual(msgs, [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "嗨"},
        ])

    def test_wait_bubble_is_skipped(self):
        """等待气泡不是模型真说过的话，进了历史会让它误以为上轮就这么答的。"""
        log = [("me", "有几个没整理"), ("momo", WAIT), ("momo", "有 3 个")]
        msgs = ai_history.normalize(log, skip_texts=(WAIT,))
        self.assertEqual([m["content"] for m in msgs], ["有几个没整理", "有 3 个"])

    def test_blank_and_unknown_dropped(self):
        log = [("me", ""), ("momo", "   "), ("system", "提示"),
               ("me", None), ("momo", " 好 ")]
        msgs = ai_history.normalize(log)
        self.assertEqual(msgs, [{"role": "assistant", "content": "好"}])

    def test_malformed_entry_dropped(self):
        """记录里混进奇怪结构也不能抛异常（聊天窗是长期活着的对象）。"""
        msgs = ai_history.normalize(["坏条目", ("me", "好"), None])
        self.assertEqual(msgs, [{"role": "user", "content": "好"}])

    def test_empty_input(self):
        self.assertEqual(ai_history.normalize(None), [])
        self.assertEqual(ai_history.normalize([]), [])


class TestTrim(unittest.TestCase):
    @staticmethod
    def _turns(n):
        """造 n 轮问答。"""
        out = []
        for i in range(n):
            out.append({"role": "user", "content": "问%d" % i})
            out.append({"role": "assistant", "content": "答%d" % i})
        return out

    def test_keeps_recent_turns(self):
        msgs = self._turns(5)          # 5 轮 = 10 条
        out = ai_history.trim(msgs, max_turns=2, max_chars=0)
        self.assertEqual(len(out), 4)
        self.assertEqual(out[0], {"role": "user", "content": "问3"})
        self.assertEqual(out[-1], {"role": "assistant", "content": "答4"})

    def test_short_history_untouched(self):
        msgs = self._turns(2)
        out = ai_history.trim(msgs, max_turns=8, max_chars=0)
        self.assertEqual(out, msgs)

    def test_window_starts_at_user(self):
        """裁剪后若开头是 assistant，模型会看到一段自说自话。"""
        msgs = self._turns(3)
        out = ai_history.trim(msgs[1:], max_turns=3, max_chars=0)  # 从 assistant 起
        self.assertEqual(out[0]["role"], "user")

    def test_char_budget_drops_oldest(self):
        msgs = [
            {"role": "user", "content": "长" * 100},
            {"role": "assistant", "content": "长" * 100},
            {"role": "user", "content": "短问"},
            {"role": "assistant", "content": "短答"},
        ]
        out = ai_history.trim(msgs, max_turns=8, max_chars=10)
        self.assertEqual([m["content"] for m in out], ["短问", "短答"])

    def test_char_budget_never_empty(self):
        """预算比最后一条还小，也得留下它 —— 空历史等于没带上下文。"""
        msgs = [{"role": "user", "content": "很长" * 100}]
        out = ai_history.trim(msgs, max_turns=8, max_chars=1)
        self.assertEqual(len(out), 1)

    def test_bad_args_fall_back(self):
        for bad in (0, None, "x"):
            out = ai_history.trim(self._turns(2), max_turns=bad, max_chars=0)
            self.assertTrue(out)        # 不抛异常、不返回空

    def test_input_not_mutated(self):
        msgs = self._turns(5)
        snapshot = [dict(m) for m in msgs]
        ai_history.trim(msgs, max_turns=1, max_chars=0)
        self.assertEqual(msgs, snapshot)

    def test_empty_input(self):
        self.assertEqual(ai_history.trim([]), [])


class TestBuildHistory(unittest.TestCase):
    def test_combined_flow(self):
        log = [("momo", "开场白")]
        for i in range(10):
            log.append(("me", "问%d" % i))
            log.append(("momo", "答%d" % i))
        out = ai_history.build_history(log, max_turns=3, skip_texts=(WAIT,))
        self.assertEqual(len(out), 6)                       # 3 轮
        self.assertEqual(out[0], {"role": "user", "content": "问7"})
        self.assertEqual(out[-1], {"role": "assistant", "content": "答9"})

    def test_first_call_has_no_history(self):
        """首次提问：只有一句开场白，历史里不该有 user 消息。"""
        out = ai_history.build_history([("momo", "开场白")], skip_texts=(WAIT,))
        self.assertEqual(out, [{"role": "assistant", "content": "开场白"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
