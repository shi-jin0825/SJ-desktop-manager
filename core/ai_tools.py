# -*- coding: utf-8 -*-
"""AI 可调用的查询函数（GLM function calling 的本地实现）。

只做「查」，不做「改」：归类是有副作用的操作，必须先让用户在界面上确认，
这一版不开放写工具。工具只读 cfg 与 items，不碰 Tk、不发网络，可无 GUI 单测。

新增一个工具要同步三处，否则最容易出现「模型会调、但本地没实现」的静默失败：
    1. 本文件 `TOOLS` 加 schema（名字 / 描述 / 参数）；
    2. `make_runner()` 加同名分支（未登记的名字会被兜底成 error JSON）；
    3. `tests/test_ai_tools.py` 加用例。

描述文本要写「什么时候该调」，不是「这个函数做什么」——模型靠它决定要不要
动手。写成「统计未分类数量」它会犹豫；写成「用户问还有几个没整理时先调这个」
才会真的去调。
"""
import json

from core.ai_context import item_category

COUNT_UNCAT = "count_uncategorized"
LIST_BY_CAT = "list_by_category"

# 一次最多返回多少个项目名。分类里几百个图标全吐给模型，
# 既烧 token 又容易让它只总结前几个，不如给个上限并告知还有多少。
ITEMS_LIMIT = 50

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": COUNT_UNCAT,
            "description": (
                "统计桌面上一共有多少个项目、其中多少个还没有归入任何分类，"
                "并返回各分类的现有数量。用户问「还有几个没整理 / 还剩多少没归类」"
                "这类问题时先调用它，不要凭上下文里的印象回答。"
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": LIST_BY_CAT,
            "description": (
                "列出某个分类里的项目名称。用户问「工具分类里都有什么 / 办公里放了哪些」"
                "时调用。分类名必须是已有分类，传错会返回可用分类列表。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "分类名，例如 工具、办公、娱乐",
                    }
                },
                "required": ["category"],
            },
        },
    },
]


def _dump(obj) -> str:
    """工具结果统一成 JSON 字符串（tool 消息的 content 必须是字符串）。"""
    return json.dumps(obj, ensure_ascii=False)


def _count_uncat(cfg, items) -> str:
    uncat = sum(1 for it in items if not item_category(cfg, it))
    try:
        counts = cfg.category_counts(items) if items else {}
    except Exception:
        counts = {}
    cats = list(getattr(cfg, "categories", None) or [])
    return _dump({
        "total": len(items),
        "uncategorized": uncat,
        "categories": {c: counts.get(c, 0) for c in cats},
    })


def _list_by_cat(cfg, items, category) -> str:
    name = (category or "").strip()
    cats = list(getattr(cfg, "categories", None) or [])
    if not name:
        return _dump({"error": "缺少 category 参数", "categories": cats})
    if name not in cats:
        return _dump({"error": "没有这个分类：%s" % name, "categories": cats})
    hits = [it for it in items if item_category(cfg, it) == name]
    names = [getattr(it, "display_name", "") or getattr(it, "name", "")
             for it in hits]
    out = {"category": name, "count": len(names),
           "items": names[:ITEMS_LIMIT], "truncated": len(names) > ITEMS_LIMIT}
    if out["truncated"]:
        out["omitted"] = len(names) - ITEMS_LIMIT
    return _dump(out)


def make_runner(cfg, items):
    """绑定当前数据，返回 `runner(name, arguments_json) -> json_str`。

    cfg / items 在闭包里只读；arguments 是模型给的 JSON 字符串，
    解析失败一律当空参数处理（模型偶尔会吐坏 JSON，不能因此让整轮对话崩）。
    """
    items = list(items or ())

    def run(name: str, arguments: str = "") -> str:
        try:
            args = json.loads(arguments or "{}")
        except Exception:
            args = {}
        if not isinstance(args, dict):
            args = {}
        if name == COUNT_UNCAT:
            return _count_uncat(cfg, items)
        if name == LIST_BY_CAT:
            return _list_by_cat(cfg, items, args.get("category", ""))
        return _dump({"error": "未知函数：%s" % name})

    return run
