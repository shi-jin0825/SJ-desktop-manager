# -*- coding: utf-8 -*-
"""智谱 AI（GLM）大模型调用客户端。

独立封装：UI 主程序只 import 本模块的两个函数，绝不含任何网络请求代码。
API Key 通过环境变量 ZHIPU_API_KEY 注入，绝不出现在源码里。
"""
import json
import os
import urllib.error
import urllib.request

# ---- 配置 ----
# 智谱开放平台免费模型（Flash 系列）：速度快、额度免费，适合桌面助手。
# 也可换 glm-4-flashx / glm-4-plus 等，改这个常量即可。
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
DEFAULT_MODEL = "glm-4-flash"

# 默认系统提示词：让墨墨以「桌面助手」人设回答
DEFAULT_SYSTEM_PROMPT = (
    "你是「墨墨」，一只住在用户电脑桌面上的小助手。"
    "回答简洁、口语化、友好，必要时可以带一点可爱的语气。"
    "用中文回答。"
    "回答只基于你确实掌握的信息：不确定、或手上没有这项数据时，直接说明"
    "缺什么，不要编造，也不要把用户已经说过的话再问一遍。"
)

# 注入上下文时的抬头。没有这段「授权说明」，模型即使看到数据也会当普通文本
# 忽略掉，转而反问用户「请把清单发给我」——实测就是这么败下阵来的。
CONTEXT_HEADER = (
    "以下是你现在能看到的用户真实数据（事实来源）：\n"
    "- 直接用它回答，不要要求用户再把里面的内容说一遍；\n"
    "- 数字与名字必须来自这里，不要估算、不要编造；\n"
    "- 这里没有的信息（比如某个文件的用途），就直说不知道或需要用户补充。\n"
)

# 网络/鉴权出错的兜底文案（用户要求：不能让程序崩溃，返回这句话）
NETWORK_ERROR_MSG = "墨墨现在有点头晕（网络错误）"

# 工具调用最多来回几轮。给三轮足够「查数 → 补查细节 → 作答」，
# 再多就是模型在绕圈子，不如强制收口。
MAX_TOOL_ROUNDS = 3

# 带了 tools 才追加的一句行为约束：不写这句，模型常常宁可空口回答也不调函数。
TOOLS_HINT = (
    "\n\n你可以调用提供的函数。必须遵守："
    "\n- 需要具体数字或清单时先调用对应函数，不要凭印象作答；函数返回什么就按什么回答。"
    "\n- 用户要求做一件事（新建、修改、删除、改名、切换、开始、停止、归类、召唤桌宠）时，"
    "必须真的调用对应函数。**没有调用函数就绝不能说「已经帮你做好了」**，"
    "那等于骗用户——宁可说「我还没能做，需要你确认」。"
    "\n- 按函数返回值说话：ok=false 就把 error 转述给用户；"
    "status=awaiting_confirmation 表示等用户在卡片上点确认，此时不能说已经生效。"
)

# 漏调兜底：模型有时只在嘴上答应（「已经帮你记下了」）却一次函数都没调。
# 这类「幻觉执行」比不支持更危险——用户会以为事情已经办好。命中下面这些
# 动作意图却没有工具调用时，追加一句提示重问一轮。
_ACTION_WORDS = (
    "加", "新建", "建个", "创建", "删", "去掉", "移除", "改", "重命名",
    "设成", "设为", "设置", "默认", "开始", "停", "结束", "切换", "换成",
    "标记", "勾掉", "完成", "归类", "归到", "整理", "召唤", "收起",
    "打开", "跳到", "关闭", "记一下", "记下", "记录", "叫出", "开个", "开一个",
)
# 「还有几个 / 是什么 / 怎么弄」是问句，不该逼它调工具（查询类想调自然会调）
_QUESTION_WORDS = ("吗", "什么", "哪些", "几个", "多少", "怎么", "如何",
                   "为什么", "？", "?")


def looks_like_action(text: str) -> bool:
    """这句话是不是在要求「做一件事」，而不是在问情况。"""
    s = str(text or "")
    if not s.strip():
        return False
    if any(q in s for q in _QUESTION_WORDS):
        return False
    return any(w in s for w in _ACTION_WORDS)


ACTION_RETRY_HINT = (
    "注意：上一条回答没有调用任何函数，但用户是在要求你做一件事。"
    "如果这件事需要改数据或改界面，现在就调用对应函数；"
    "如果确实不需要（只是闲聊或你已经有足够信息），就明确说明你没有做任何改动。"
)


def _api_key() -> str:
    """从环境变量读取 API Key。未配置时抛 ValueError，由调用方兜底。"""
    key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if not key:
        raise ValueError(
            "未配置 ZHIPU_API_KEY 环境变量。\n"
            "请在系统环境变量中设置后重启，或参考 README 的说明。"
        )
    return key


def _build_body(question: str, system_prompt: str, context: str = "",
                tools: list = None, history: list = None) -> dict:
    """构造智谱 API 请求体（与 OpenAI 兼容的 chat/completions 格式）。

    context 非空时并进 system 消息：它是「环境事实」而不是用户说的话，
    放 system 里模型才会当权威数据用；也没有多一条 user 消息去干扰
    「谁在提问」的判断。context 为空时消息结构与旧版完全一致（两条）。

    history 是之前几轮对话 [{"role","content"}]，夹在 system 与当前问题之间。
    只认 user / assistant 两种角色：工具调用的中间态（assistant.tool_calls、
    role=tool）在上一轮就已经收敛成最终回答了，没必要把原始工具结果
    再塞一遍——那既占 token，又可能让模型以为工具结果是最新数据。
    history 为空时结构与旧版逐字一致（两条消息），旧行为零影响。

    tools 非空时带上 function calling 定义，并追加一句「先调函数、别凭印象」
    的行为约束 —— 实测不写这句，模型面对「还有几个」仍会直接算个大概。
    """
    system = system_prompt
    ctx = (context or "").strip()
    if ctx:
        system = "%s\n\n%s%s" % (system_prompt, CONTEXT_HEADER, ctx)
    messages = [{"role": "system", "content": system}]
    for m in history or ():
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = (m.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})
    body = {
        "model": DEFAULT_MODEL,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 1024,
    }
    if tools:
        body["messages"][0]["content"] = system + TOOLS_HINT
        body["tools"] = tools
        body["tool_choice"] = "auto"
    return body


def _extract_answer(payload: dict) -> str:
    """从响应 JSON 里取出模型回复文本。"""
    choices = payload.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    return (msg.get("content") or "").strip()


def _extract_message(payload: dict) -> dict:
    """取出 assistant 消息（含可能的 tool_calls）。"""
    choices = payload.get("choices") or []
    if not choices:
        return {}
    return choices[0].get("message") or {}


def _http_error_text(e) -> str:
    """HTTP 错误 -> 用户能看懂的一句话（401 / 429 / 其它）。"""
    detail = ""
    try:
        err = json.loads(e.read().decode("utf-8"))
        detail = err.get("error", {}).get("message", "")
    except Exception:
        detail = ""
    if e.code == 401:
        return "墨墨的 API Key 好像不对，帮我检查一下～"
    if e.code == 429:
        return "墨墨今天的免费额度用完了（或请求太快），休息一下再来吧～"
    if detail:
        return f"墨墨有点头晕（{e.code}）：{detail}"
    return f"{NETWORK_ERROR_MSG}（{e.code}）"


def _post(body: dict) -> dict:
    """发一次请求。网络 / HTTP 异常原样抛出，由 ask_ai 统一映射成文案。"""
    try:
        key = _api_key()
    except ValueError as e:
        raise _NoKeyError(str(e))
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


class _NoKeyError(Exception):
    """Key 没配：与网络错误区分开，文案不同。"""


def ask_ai(question: str, system_prompt: str = DEFAULT_SYSTEM_PROMPT,
           context: str = "", tools: list = None,
           tool_runner=None, history: list = None) -> str:
    """同步调用智谱 GLM，返回模型回复文本。

    :param context:     环境事实快照（`core.ai_context.build_context()` 的产物）。
                        传空串就是纯问答，行为与旧版一致。
    :param tools:       function calling 的 schema 列表（`core.ai_tools.TOOLS`）。
    :param tool_runner: `runner(name, arguments_json) -> json_str`，真正执行函数。
                        两个都给了才会启用工具，否则就是普通问答。
    :param history:     之前的对话 [{"role","content"}]，一般由
                        `core.ai_history.build_history()` 生成（已裁剪）。
                        传了它模型才记得「你刚才说的那些」，否则每轮失忆。

    工具循环：模型要调函数 → 本地执行 → 结果回填 → 再问一轮。最多
    MAX_TOOL_ROUNDS 轮，最后一轮强制不带 tools，逼它拿现有信息作答，
    防「一直调函数不给结论」的死循环。

    这是「子线程里执行」的同步函数——UI 侧应另起线程调用它，
    切不可在主线程直接调用（会阻塞界面 1-3 秒）。

    任何异常（断网 / Key 无效 / 余额不足 / 服务端错误）都会被捕获，
    统一返回兜底文案，绝不向上抛出导致程序崩溃。
    """
    use_tools = bool(tools and tool_runner)
    body = _build_body(question, system_prompt, context,
                       tools if use_tools else None, history)
    stripped_plain = False     # 已因「接口不支持 tools」降级过一次
    used = 0                   # 本轮真正执行过的函数调用次数
    retried = False            # 「漏调」兜底是否已用过

    for round_no in range(MAX_TOOL_ROUNDS + 1):
        last = round_no >= MAX_TOOL_ROUNDS
        if last and "tools" in body:
            # 最后一轮：撤掉工具，让它必须给结论
            body.pop("tools", None)
            body.pop("tool_choice", None)

        try:
            payload = _post(body)
        except _NoKeyError as e:
            return f"墨墨还没拿到 API Key：{e}"
        except urllib.error.HTTPError as e:
            # 400/404/422：模型或网关不认 tools 参数。工具是增强功能，
            # 不能因为它让主功能（问答）挂掉 —— 降级成纯问答重试一次。
            if (body.get("tools") and not stripped_plain
                    and e.code in (400, 404, 422)):
                stripped_plain = True
                body.pop("tools", None)
                body.pop("tool_choice", None)
                continue
            return _http_error_text(e)
        except (urllib.error.URLError, TimeoutError, OSError):
            return NETWORK_ERROR_MSG
        except Exception:
            return NETWORK_ERROR_MSG

        msg = _extract_message(payload)
        calls = msg.get("tool_calls") or []
        if calls and tool_runner is not None:
            used += len(calls)
            # 原样回填 assistant 的 tool_calls（含 id），再接每条 tool 结果
            body["messages"].append({
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": calls,
            })
            for call in calls:
                fn = call.get("function") or {}
                body["messages"].append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": _run_tool(tool_runner, fn.get("name", ""),
                                         fn.get("arguments", "")),
                })
            continue

        answer = (msg.get("content") or "").strip()
        # 一次函数都没调，但用户在要求「做一件事」：它多半只是嘴上答应了。
        # 追加一句提示重问一轮（只做一次），别让用户以为事情已经办好。
        #
        # 提示要并进**第一条 system**，不能新插一条 system 在末尾：实测这样
        # 重问，模型仍然照旧只答应不调函数；写进开头那条系统提示才生效。
        if (used == 0 and not retried and body.get("tools")
                and looks_like_action(question)):
            retried = True
            first = body["messages"][0]
            if first.get("role") == "system":
                first["content"] += "\n\n" + ACTION_RETRY_HINT
            else:
                body["messages"].insert(0, {"role": "system",
                                           "content": ACTION_RETRY_HINT})
            continue
        return answer if answer else "墨墨想了半天，没想出来～"

    return "墨墨查了半天也没整理出头绪，换个问法试试？～"


def _run_tool(tool_runner, name: str, arguments) -> str:
    """执行一次工具调用；任何异常都变成 error JSON 喂回模型，不打断对话。"""
    try:
        out = tool_runner(name, arguments if isinstance(arguments, str) else "")
    except Exception as exc:      # 工具自身 bug 不该拖垮整轮
        return json.dumps({"error": "工具执行失败：%s" % exc}, ensure_ascii=False)
    if isinstance(out, str):
        return out
    try:
        return json.dumps(out, ensure_ascii=False)
    except Exception:
        return json.dumps({"error": "工具返回了无法序列化的结果"})

