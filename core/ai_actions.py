# -*- coding: utf-8 -*-
"""AI 可调用的「动作」——让对话能操作界面（切主题、开番茄钟、翻页）。

与 `core/ai_tools.py` 的分工：
    * ai_tools    只读查询，返回值就是答案；
    * ai_actions  有副作用（改主题、启动计时、切页面），必须先「校验」再「下发」。

线程模型：工具是在 ask 的工作线程里被调用的，而 Tk 控件只能在主线程碰。
所以本模块**不直接执行**任何界面动作，只把校验过的参数交给 `dispatch`；
真正的跨线程调度（after + Event 等待）在 `gui/app.py` 的 `run_on_main`。
这样本模块保持纯逻辑，可以无 GUI 单测。

只放「可逆、不弹窗、不写用户数据」的动作。归类、删文件这类必须用户点确认的，
一律不做成工具——模型不该有直接改用户数据的权限。
"""
import copy
import json

from core.ai_tools import TOOLS as QUERY_TOOLS

SET_THEME = "set_theme"
START_POMO = "start_pomodoro"
STOP_POMO = "stop_pomodoro"
OPEN_PAGE = "open_page"

# 页面 key -> 中文名。与 gui/app.py 的 NAV_ITEMS 一一对应（有测试卡一致性）。
PAGES = {
    "home": "首页",
    "categories": "分类管理",
    "stats": "数据统计",
    "countdowns": "时间管理",
    "settings": "设置",
}

# 番茄钟时长范围，与 gui/app.py 的 POMO_MIN / POMO_MAX 一致；那边还会再夹一次。
POMO_MIN, POMO_MAX = 1, 600

# 用户嘴里的说法 -> 内部值。模型按 schema 传 light/dark，但人可能直接说中文，
# 多认几种写法不会出错，反而少一次「我听不懂」。
_THEME_ALIASES = {
    "light": "light", "浅色": "light", "日间": "light", "白色": "light",
    "dark": "dark", "深色": "dark", "夜间": "dark", "黑色": "dark", "暗色": "dark",
}
# 页面别名表：key 映射到自己（模型按 enum 传 home/stats），中文名映射回 key
# （用户嘴上说的是「统计」「设置」）。注意值必须是 key，不能是中文名——
# 校验后面要拿它去 PAGES 里查。
_PAGE_ALIASES = {k: k for k in PAGES}
_PAGE_ALIASES.update({v: k for k, v in PAGES.items()})
# 口语里的简称也认：「统计」「分类」比「数据统计」「分类管理」更常说
_PAGE_ALIASES.update({"统计": "stats", "数据": "stats", "分类": "categories",
                      "时间": "countdowns", "倒计时": "countdowns",
                      "番茄钟": "countdowns", "设置页": "settings"})

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": SET_THEME,
            "description": (
                "切换应用主题（浅色 / 深色）。用户说「切换深色模式 / 换成浅色 / "
                "开夜间模式 / 太亮了」这类要求时调用。只接受 light 或 dark。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "theme": {"type": "string", "enum": ["light", "dark"],
                              "description": "light=浅色，dark=深色"},
                },
                "required": ["theme"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": START_POMO,
            "description": (
                "开始一个番茄钟（专注计时）。用户说「设置一个番茄钟 / 开始专注 "
                "25 分钟 / 帮我计时」时调用。用户没说时长就不要传 minutes，"
                "会用应用里设置的默认时长。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "minutes": {"type": "integer",
                                "description": "专注分钟数，不填用默认时长"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": STOP_POMO,
            "description": "结束当前的番茄钟。用户说「停掉番茄钟 / 不专注了 / 取消计时」时调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": OPEN_PAGE,
            "description": (
                "跳到应用里的某个页面。用户说「打开统计 / 去设置页 / 看看时间管理」"
                "时调用。page 只接受 home / categories / stats / countdowns / settings。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "page": {"type": "string",
                             "enum": list(PAGES.keys()),
                             "description": "home=首页, categories=分类管理, "
                                            "stats=数据统计, countdowns=时间管理, "
                                            "settings=设置"},
                },
                "required": ["page"],
            },
        },
    },
]

# 交给模型看的完整工具表：查询 + 动作
ALL_TOOLS = list(QUERY_TOOLS) + TOOLS

ACTION_NAMES = frozenset((SET_THEME, START_POMO, STOP_POMO, OPEN_PAGE))


def tool_schemas(pomo_default=None) -> list:
    """本次请求要用的工具表（深拷贝，绝不改 ALL_TOOLS）。

    为什么要把「用户当前默认时长」写进描述：只说「不填用默认时长」，模型
    会自行脑补成 25 分钟（番茄工作法的经典值），把用户在设置页填的 45 悄悄
    改掉。给它一个具体数字，它才会老老实实留空让应用用默认值。
    """
    tools = copy.deepcopy(ALL_TOOLS)
    if pomo_default:
        for t in tools:
            if t["function"]["name"] == START_POMO:
                t["function"]["description"] += (
                    "用户当前设置的默认时长是 %d 分钟：用户没说分钟数时"
                    "不要传 minutes，应用会自动用它。" % int(pomo_default))
    return tools


def is_action(name: str) -> bool:
    return name in ACTION_NAMES


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def validate(name: str, args: dict) -> dict:
    """校验并归一化参数，失败抛 ValueError（文案直接给模型看）。"""
    if name == SET_THEME:
        raw = str(args.get("theme", "")).strip()
        theme = _THEME_ALIASES.get(raw.lower()) or _THEME_ALIASES.get(raw)
        if not theme:
            raise ValueError("theme 只能是 light 或 dark（收到 %r）" % raw)
        return {"theme": theme}

    if name == START_POMO:
        raw = args.get("minutes")
        if raw is None or raw == "":
            return {}                      # 交给 App 用默认时长
        if isinstance(raw, bool):          # bool 是 int 子类，得先排掉
            raise ValueError("minutes 必须是整数分钟数")
        try:
            minutes = int(raw)
        except (TypeError, ValueError):
            raise ValueError("minutes 必须是整数分钟数（收到 %r）" % (raw,))
        if not (POMO_MIN <= minutes <= POMO_MAX):
            raise ValueError("minutes 需在 %d～%d 之间（收到 %d）"
                             % (POMO_MIN, POMO_MAX, minutes))
        return {"minutes": minutes}

    if name == STOP_POMO:
        return {}

    if name == OPEN_PAGE:
        raw = str(args.get("page", "")).strip()
        page = _PAGE_ALIASES.get(raw) or _PAGE_ALIASES.get(raw.lower())
        if page not in PAGES:
            raise ValueError("page 只能是 %s 之一（收到 %r）"
                             % (" / ".join(PAGES), raw))
        return {"page": page}

    raise ValueError("未知函数：%s" % name)


def make_runner(dispatch):
    """`dispatch(name, clean_args) -> dict` 负责真正执行（由 App 切主线程）。

    返回 `runner(name, arguments_json) -> json_str`，与 ai_client 的约定一致：
    参数非法、执行抛异常，都变成 `{"ok": false, "error": ...}` 喂回模型，
    让它自己纠正或向用户解释，而不是把整轮对话打断。
    """
    def run(name: str, arguments: str = "") -> str:
        try:
            args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip() else {}
        except Exception:
            args = {}
        if not isinstance(args, dict):
            args = {}
        try:
            clean = validate(name, args)
        except ValueError as e:
            return _dump({"ok": False, "error": str(e)})
        try:
            out = dispatch(name, clean)
        except Exception as e:
            return _dump({"ok": False, "error": "执行失败：%s" % e})
        if not isinstance(out, dict):
            out = {"ok": True, "result": out}
        return _dump(out)

    return run
