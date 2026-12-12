# -*- coding: utf-8 -*-
"""对话历史：把聊天窗的记录压成 API 能吃的 messages 列表。

为什么单独成模块
----------------
这是纯数据变换（不碰 Tk、不联网），可以脱离界面单测。把「保留几轮 /
超长怎么丢 / 哪些气泡不算历史」三类规则集中在一处，将来想换策略
（比如改成摘要压缩）只动这里，不用碰 UI 和请求层。

两个容易踩的坑，本模块负责挡掉
------------------------------
1. **等待气泡不能进历史**。`_on_send` 会先塞一条「墨墨正在翻一遍桌面…」，
   回答回来后用 `_replace_last` 原地替换。但窗口关掉 / 请求失败时那条
   可能残留，一旦进历史，模型会以为上一轮它就是那么答的。
2. **超长历史会吃爆 token**。窗口按「轮」裁剪之外还要有字符预算兜底，
   否则某个超长回答（比如一次性列 50 项）就把上下文挤没了。
"""

# 聊天窗的记录用 who 标记说话人，这里映射成 API 的 role。
ROLE_OF = {"me": "user", "momo": "assistant"}

# 保留最近 8 轮。实测 6 轮起「刚才说的那个」就能稳定接上，
# 8 轮留点余量，再多对 glm-4-flash 的收益就很小了。
DEFAULT_MAX_TURNS = 8

# 字符预算：中文大约 1 字 1 token，12000 字符 ≈ 8k token，
# 远低于模型上限，但足以挡住「一次列 50 个文件」这类长回答堆叠。
DEFAULT_MAX_CHARS = 12000


def normalize(log, skip_texts=()):
    """[(who, text)] -> [{"role": "user"/"assistant", "content": text}]。

    :param skip_texts: 要跳过的文本。等待气泡（「墨墨正在翻一遍桌面…」）
                       由调用方传进来，避免模型把它当成自己的上轮回答。

    未知 who、空文本、纯空白一律丢弃——宁可少一条历史，
    也不给模型喂一条语义不明的内容。
    """
    skip = set(t for t in (skip_texts or ()) if t)
    out = []
    for entry in log or ():
        try:
            who, text = entry
        except (TypeError, ValueError):
            continue                     # 结构不对的条目直接跳过
        role = ROLE_OF.get(who)
        if not role:
            continue                     # 未知角色（如系统提示）不进对话历史
        body = (text or "").strip()
        if not body or body in skip:
            continue
        out.append({"role": role, "content": body})
    return out


def trim(msgs, max_turns=DEFAULT_MAX_TURNS, max_chars=DEFAULT_MAX_CHARS):
    """按轮裁剪 + 字符预算，返回新的列表（不改动入参）。

    按轮裁剪的作用不只是省 token：保证窗口**从 user 开始**，模型才不会
    看到一段「assistant 自说自话」的开场。字符预算再砍时也会重新对齐
    到 user 边界。
    """
    if not msgs:
        return []
    out = list(msgs)

    # 1) 轮次裁剪：找所有 user 的下标，从倒数第 max_turns 个切起
    try:
        turns = max(1, int(max_turns or 1))
    except (TypeError, ValueError):
        turns = DEFAULT_MAX_TURNS
    starts = [i for i, m in enumerate(out) if m.get("role") == "user"]
    if len(starts) > turns:
        out = out[starts[-turns]:]

    # 2) 字符预算：从最早一条丢，防止单条超长把窗口挤爆
    try:
        budget = max(0, int(max_chars or 0))
    except (TypeError, ValueError):
        budget = DEFAULT_MAX_CHARS
    if budget:
        total = sum(len(m.get("content") or "") for m in out)
        while total > budget and len(out) > 1:
            total -= len(out[0].get("content") or "")
            out = out[1:]

    # 3) 无论哪种裁剪，开头都要落在 user 上：模型看到「assistant 自说自话」
    #    会把那段当成它自己的上轮发言，容易接着胡编。只剩一条时保留不动
    #    ——那次对话可能确实只有开场白。
    while len(out) > 1 and out[0].get("role") != "user":
        out = out[1:]

    return out


def build_history(log, max_turns=DEFAULT_MAX_TURNS,
                  max_chars=DEFAULT_MAX_CHARS, skip_texts=()):
    """一步到位：聊天记录 -> 可直接塞进请求的 messages（已裁剪）。

    调用方**不要**把当前这句问题留在 log 里传进来：`_build_body` 会把
    `question` 单独追加在最后，重复传会让模型看到同一个问题两遍，
    容易理解成「用户在追问同一件事」。
    """
    return trim(normalize(log, skip_texts), max_turns, max_chars)
