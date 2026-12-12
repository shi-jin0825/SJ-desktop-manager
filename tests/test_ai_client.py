# -*- coding: utf-8 -*-
"""ai_client 单元测试：验证不崩、兜底文案、请求体构造、响应解析。

运行：
    python -m unittest tests.test_ai_client -v
"""
import io
import json
import os
import unittest
import urllib.error

from core import ai_client, ai_tools


class TestApiKey(unittest.TestCase):
    def test_missing_key_returns_friendly(self):
        os.environ.pop("ZHIPU_API_KEY", None)
        r = ai_client.ask_ai("你好")
        self.assertIn("API Key", r)   # 返回友好提示而非崩溃

    def test_env_key_is_read(self):
        os.environ["ZHIPU_API_KEY"] = "test-key"
        self.assertEqual(ai_client._api_key(), "test-key")


class TestBody(unittest.TestCase):
    def test_build_body_shape(self):
        body = ai_client._build_body("问题", "系统提示")
        self.assertEqual(body["model"], "glm-4-flash")
        msgs = body["messages"]
        self.assertEqual(msgs[0], {"role": "system", "content": "系统提示"})
        self.assertEqual(msgs[1], {"role": "user", "content": "问题"})


class TestContext(unittest.TestCase):
    """上下文注入：只并进 system，不新增消息、不改问答归属。"""

    def test_context_merged_into_system(self):
        body = ai_client._build_body("问题", "系统提示", "桌面项目：共 3 个")
        msgs = body["messages"]
        self.assertEqual(len(msgs), 2)                      # 消息条数不变
        self.assertIn("系统提示", msgs[0]["content"])
        self.assertIn("桌面项目：共 3 个", msgs[0]["content"])
        self.assertIn("事实来源", msgs[0]["content"])        # 授权抬头
        self.assertEqual(msgs[1], {"role": "user", "content": "问题"})

    def test_blank_context_is_ignored(self):
        for blank in ("", "   ", "\n"):
            body = ai_client._build_body("问题", "系统提示", blank)
            self.assertEqual(body["messages"][0]["content"], "系统提示",
                             "没有上下文时 system 必须与旧版逐字一致")

    def test_ask_ai_accepts_context(self):
        """签名向后兼容：老调用（只给 question）仍然走同一个分支。"""
        os.environ.pop("ZHIPU_API_KEY", None)
        self.assertIn("API Key", ai_client.ask_ai("你好"))
        self.assertIn("API Key",
                      ai_client.ask_ai("你好", context="桌面项目：共 3 个"))


class TestExtract(unittest.TestCase):
    def test_extract_answer(self):
        payload = {"choices": [{"message": {"content": "答案"}}]}
        self.assertEqual(ai_client._extract_answer(payload), "答案")

    def test_extract_empty(self):
        self.assertEqual(ai_client._extract_answer({"choices": []}), "")


class TestNetworkFallback(unittest.TestCase):
    def test_fake_key_returns_auth_hint(self):
        os.environ["ZHIPU_API_KEY"] = "fake-key"
        # 假 Key 会触发 401，走 HTTPError 分支返回鉴权提示，不抛异常
        r = ai_client.ask_ai("你好")
        self.assertIn("Key", r)


class TestToolLoop(unittest.TestCase):
    """function calling 循环：只 mock 网络，不碰真实 API。

    这几条卡的是「模型说要用工具 → 本地真的执行了 → 结果回填了 → 拿到结论」
    这条链，以及两个退化路径（接口不认 tools / 模型一直调不给结论）。
    """

    def setUp(self):
        os.environ["ZHIPU_API_KEY"] = "test-key"
        self.posted = []
        self._orig_post = ai_client._post

    def tearDown(self):
        ai_client._post = self._orig_post
        os.environ.pop("ZHIPU_API_KEY", None)

    def _script(self, payloads):
        """按顺序返回预设响应，并记下每次请求体。"""
        queue = list(payloads)

        def fake_post(body):
            self.posted.append(json.loads(json.dumps(body)))   # 深拷贝留档
            return queue.pop(0)

        ai_client._post = fake_post

    @staticmethod
    def _tool_call(name, args="{}", cid="call_1"):
        return {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": cid, "type": "function",
                            "function": {"name": name, "arguments": args}}],
        }}]}

    @staticmethod
    def _answer(text):
        return {"choices": [{"message": {"role": "assistant",
                                         "content": text}}]}

    def test_tool_result_is_fed_back(self):
        self._script([self._tool_call("count_uncategorized"),
                      self._answer("还有 2 个没整理")])
        calls = []
        answer = ai_client.ask_ai(
            "还有几个没整理", tools=ai_tools.TOOLS,
            tool_runner=lambda n, a: calls.append((n, a)) or '{"uncategorized": 2}')

        self.assertEqual(answer, "还有 2 个没整理")
        self.assertEqual(calls, [("count_uncategorized", "{}")])
        # 第一次请求带 tools，第二次带上了 assistant tool_calls + tool 结果
        self.assertIn("tools", self.posted[0])
        self.assertEqual(self.posted[0]["tool_choice"], "auto")
        msgs = self.posted[1]["messages"]
        self.assertEqual(msgs[-2]["role"], "assistant")
        self.assertEqual(msgs[-2]["tool_calls"][0]["id"], "call_1")
        self.assertEqual(msgs[-1], {"role": "tool", "tool_call_id": "call_1",
                                    "content": '{"uncategorized": 2}'})

    def test_tools_hint_added_to_system(self):
        self._script([self._answer("好")])
        ai_client.ask_ai("你好", tools=ai_tools.TOOLS, tool_runner=lambda n, a: "{}")
        system = self.posted[0]["messages"][0]["content"]
        self.assertIn("先调用", system)

    def test_runner_exception_becomes_error_json(self):
        def boom(_n, _a):
            raise RuntimeError("db down")

        self._script([self._tool_call("count_uncategorized"),
                      self._answer("查不了")])
        answer = ai_client.ask_ai("还有几个", tools=ai_tools.TOOLS,
                                  tool_runner=boom)
        self.assertEqual(answer, "查不了")
        content = self.posted[1]["messages"][-1]["content"]
        self.assertIn("工具执行失败", content)

    def test_unsupported_tools_degrades_to_plain(self):
        """接口不认 tools（400）时降级重试，不能让主功能陪葬。"""
        def fake_post(body):
            self.posted.append(json.loads(json.dumps(body)))
            if "tools" in body:
                raise urllib.error.HTTPError(
                    ai_client.API_URL, 400, "Bad Request", {},
                    io.BytesIO(b'{"error":{"message":"tools not supported"}}'))
            return self._answer("纯问答也能答")

        ai_client._post = fake_post
        answer = ai_client.ask_ai("你好", tools=ai_tools.TOOLS,
                                  tool_runner=lambda n, a: "{}")
        self.assertEqual(answer, "纯问答也能答")
        self.assertEqual(len(self.posted), 2)
        self.assertNotIn("tools", self.posted[1])
        self.assertNotIn("tools", self.posted[1]["messages"][0]["content"].lower())

    def test_tool_loop_is_capped(self):
        """模型一直要调函数也得收口：最后一轮撤掉 tools，仍不答就给兜底文案。"""
        loop = [self._tool_call("count_uncategorized", cid="c%d" % i)
                for i in range(ai_client.MAX_TOOL_ROUNDS + 1)]
        self._script(loop)
        answer = ai_client.ask_ai("还有几个", tools=ai_tools.TOOLS,
                                  tool_runner=lambda n, a: "{}")
        self.assertEqual(len(self.posted), ai_client.MAX_TOOL_ROUNDS + 1)
        self.assertNotIn("tools", self.posted[-1])       # 末轮已撤工具
        self.assertIn("换个问法", answer)

    def test_no_runner_means_plain_qa(self):
        """只给 schema 不给执行器 = 不启用工具，别让模型给个空回答。"""
        self._script([self._answer("普通回答")])
        answer = ai_client.ask_ai("你好", tools=ai_tools.TOOLS)
        self.assertEqual(answer, "普通回答")
        self.assertNotIn("tools", self.posted[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
