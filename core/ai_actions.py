# -*- coding: utf-8 -*-
"""AI 可调用的「动作」——让对话能操作界面（切主题、开番茄钟、翻页、叫桌宠、提出归类）。

与 `core/ai_tools.py` 的分工：
    * ai_tools    只读查询，返回值就是答案；
    * ai_actions  有副作用（改主题、启动计时、切页面），必须先「校验」再「下发」。

线程模型：工具是在 ask 的工作线程里被调用的，而 Tk 控件只能在主线程碰。
所以本模块**不直接执行**任何界面动作，只把校验过的参数交给 `dispatch`；
真正的跨线程调度（after + Event 等待）在 `gui/app.py` 的 `run_on_main`。
这样本模块保持纯逻辑，可以无 GUI 单测。

写用户的权限边界
----------------
**模型不得直接改用户数据。** 但「归类」是产品的核心功能，完全不给也说不通，
于是拆成提案：`propose_assign` 只算「哪些项会变成哪个分类」，产出交给界面渲染
成一张待确认卡片，用户点「应用」后才真正写 config.json，并且可撤销。
所以这个函数是安全的：它本身没有任何写操作。
"""
import copy
import json

from core.ai_data import MAX_CATEGORY, clean_text, normalize_date
from core.ai_tools import TOOLS as QUERY_TOOLS

SET_THEME = "set_theme"
START_POMO = "start_pomodoro"
STOP_POMO = "stop_pomodoro"
OPEN_PAGE = "open_page"
SHOW_PET = "show_pet"
HIDE_PET = "hide_pet"
SET_POMO_DEFAULTS = "set_pomodoro_defaults"
ADD_COUNTDOWN = "add_countdown"
ADD_PLAN = "add_plan"
SET_PLAN_DONE = "set_plan_done"
REMOVE_ITEM = "remove_item"
ADD_CATEGORY = "add_category"
RENAME_CATEGORY = "rename_category"
PROPOSE_ASSIGN = "propose_assign"

# `remove_item` 的 kind：一个函数覆盖三类删除，避免工具表里顶出三个几乎同名的
# 「remove_xxx」，模型在十几个函数里挑更容易选错。
REMOVABLE = {
    "countdown": "倒计时",
    "plan": "日程计划",
    "category": "分类",
}
_KIND_ALIASES = {
    "countdown": "countdown", "countdowns": "countdown",
    "倒计时": "countdown", "倒数日": "countdown",
    "plan": "plan", "plans": "plan",
    "计划": "plan", "日程": "plan", "日程计划": "plan", "待办": "plan",
    "category": "category", "categories": "category",
    "分类": "category",
}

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
    {
        "type": "function",
        "function": {
            "name": SHOW_PET,
            "description": (
                "把桌宠（墨墨的小人）召唤到桌面上。用户说「打开桌宠 / 召唤墨墨 / "
                "让墨墨出来 / 把它放桌面上 / 桌宠怎么不见了」时调用。"
                "这个函数只负责「打开」，重复调用不会把它关掉；要收起请用 hide_pet。"
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": HIDE_PET,
            "description": (
                "把桌面上的桌宠收起来（关掉那个悬浮小人）。用户说「收起桌宠 / "
                "关掉桌宠 / 让墨墨回去 / 别挡着我」时调用。只负责「收起」，"
                "重复调用无副作用；要重新召唤请用 show_pet。"
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": SET_POMO_DEFAULTS,
            "description": (
                "修改番茄钟的**默认时长**（以后每次开始都用它）。用户说「以后番茄钟"
                "默认 30 分钟 / 休息改成 10 分钟 / 把专注时长设成 50」时调用。"
                "只改默认值，不会开始计时；要立刻开始一个请用 start_pomodoro。"
                "两个参数至少给一个，单位都是分钟。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "focus_minutes": {"type": "integer",
                                      "description": "默认专注时长（分钟）"},
                    "break_minutes": {"type": "integer",
                                      "description": "默认休息时长（分钟）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": ADD_COUNTDOWN,
            "description": (
                "新建一个倒计时（倒数日）。用户说「加一个考研倒计时，12 月 20 号」"
                "「记一下离生日还有多少天（每年都过）」时调用。"
                "date 必须是具体日期，格式 2026-12-20；用户说「明天」「下周五」"
                "这种相对说法，请按快照里的当前日期自己换算成具体日期再传。"
                "repeat=true 表示每年循环（生日、纪念日）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "倒计时名称"},
                    "date": {"type": "string",
                             "description": "目标日期，YYYY-MM-DD"},
                    "note": {"type": "string", "description": "备注，可不传"},
                    "repeat": {"type": "boolean",
                               "description": "是否每年循环，默认 false"},
                },
                "required": ["title", "date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": ADD_PLAN,
            "description": (
                "新建一条日程计划（待办）。用户说「加个计划：周五交周报」"
                "「记一下我要买菜」时调用。date 可不传，表示不限日期的待办；"
                "传就必须是具体日期 YYYY-MM-DD（相对说法请先换算）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "计划内容"},
                    "date": {"type": "string",
                             "description": "计划日期 YYYY-MM-DD，不传=不限日期"},
                    "note": {"type": "string", "description": "备注，可不传"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": SET_PLAN_DONE,
            "description": (
                "把某条日程计划标记为已完成 / 未完成。用户说「周报做完了」"
                "「把买菜那条勾掉」「刚才那条重新标成没做」时调用。"
                "title 用计划的原标题；done 不传等于 true。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "计划标题"},
                    "done": {"type": "boolean",
                             "description": "true=已完成，false=改回未完成"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": REMOVE_ITEM,
            "description": (
                "删除一条倒计时 / 日程计划 / 分类。**这个函数不会立刻删除**："
                "只会生成一张待确认卡片，用户点「确认删除」后才真正删掉，"
                "所以你可以放心调用。用户说「删掉考研倒计时」「把买菜那个计划去掉」"
                "「不要「娱乐」这个分类了」时调用。"
                "kind 取 countdown / plan / category；title（分类就是分类名）"
                "用原名，不确定就先按快照里的名字传，找不到会把现有清单回给你。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string",
                             "enum": list(REMOVABLE.keys()),
                             "description": "countdown=倒计时, plan=日程计划, "
                                            "category=分类"},
                    "title": {"type": "string",
                              "description": "要删除的那一条的名字 / 标题"},
                },
                "required": ["kind", "title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": ADD_CATEGORY,
            "description": (
                "新建一个分类。用户说「加一个「学习」分类」「建个娱乐分类」时调用。"
                "只能建空的分类，把项目放进去要用 propose_assign。名字不能和现有分类重复。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string",
                             "description": "新分类名（不超过 20 个字）"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": RENAME_CATEGORY,
            "description": (
                "给分类改名，已经归在这个分类下的项目会一起转到新名字下。"
                "用户说「把「工具」改叫「开发」」「娱乐分类改名叫游戏」时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "old": {"type": "string", "description": "现有分类名"},
                    "new": {"type": "string", "description": "新分类名"},
                },
                "required": ["old", "new"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": PROPOSE_ASSIGN,
            "description": (
                "把桌面项目归到某个分类。**这个函数不会立刻改动数据**：它只会生成"
                "一张待确认卡片，用户点「应用」后才真正归档，所以你可以放心调用。"
                "用户说「把这几个归到办公」「帮我把没整理的都放工具里」「把它们"
                "整理到娱乐」这类要求时调用。"
                "category 必须是用户已经有的分类（不能临时新建）；items 传桌面项目的"
                "名字，就是快照或 list_by_category 里看到的那个名字。"
                "items 留空表示把所有**未分类**的项目都归到这个分类——"
                "用户说「没整理的都归到 X」时就这样传，不要自己一个个列名字。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string",
                                 "description": "目标分类名，必须是已有分类"},
                    "items": {"type": "array", "items": {"type": "string"},
                              "description": "要归类的项目名字列表；"
                                             "留空=所有未分类的项目"},
                },
                "required": ["category"],
            },
        },
    },
]

# 交给模型看的完整工具表：查询 + 动作
ALL_TOOLS = list(QUERY_TOOLS) + TOOLS

ACTION_NAMES = frozenset((SET_THEME, START_POMO, STOP_POMO, OPEN_PAGE,
                          SHOW_PET, HIDE_PET, SET_POMO_DEFAULTS,
                          ADD_COUNTDOWN, ADD_PLAN, SET_PLAN_DONE, REMOVE_ITEM,
                          ADD_CATEGORY, RENAME_CATEGORY, PROPOSE_ASSIGN))


def tool_schemas(pomo_default=None, categories=None, pomo_break=None) -> list:
    """本次请求要用的工具表（深拷贝，绝不改 ALL_TOOLS）。

    三处「把当前状态写进描述」的处理，都是为了少让模型自己猜：

    * 番茄钟默认时长：只说「不填用默认时长」，模型会自行脑补成 25 分钟
      （番茄工作法的经典值），把用户在设置页填的 45 悄悄改掉。给它具体数字，
      它才会老实留空。
    * 已有分类名：注入成 `category` 的 enum。不给的话模型会现编一个
      「开发工具」「办公软件」之类的名字，然后被校验拦下来，白白多一轮往返。
    * 改默认时长时同理：得先知道现在是多少，用户说「休息改成 10 分钟」时
      才能只动休息那一项。
    """
    tools = copy.deepcopy(ALL_TOOLS)
    cats = [str(c) for c in (categories or ()) if str(c).strip()]
    for t in tools:
        fn = t["function"]
        if fn["name"] == START_POMO and pomo_default:
            fn["description"] += (
                "用户当前设置的默认时长是 %d 分钟：用户没说分钟数时"
                "不要传 minutes，应用会自动用它。" % int(pomo_default))
        if fn["name"] == SET_POMO_DEFAULTS and pomo_default:
            now = "当前默认专注 %d 分钟" % int(pomo_default)
            if pomo_break:
                now += "、休息 %d 分钟" % int(pomo_break)
            fn["description"] += now + "。只改用户提到的那一项，另一项别动。"
        if fn["name"] == PROPOSE_ASSIGN and cats:
            fn["parameters"]["properties"]["category"]["enum"] = cats
            fn["description"] += ("用户现有的分类是：%s。category 只能从这些里面选。"
                                  % " / ".join(cats))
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

    if name in (STOP_POMO, SHOW_PET, HIDE_PET):
        return {}

    if name == OPEN_PAGE:
        raw = str(args.get("page", "")).strip()
        page = _PAGE_ALIASES.get(raw) or _PAGE_ALIASES.get(raw.lower())
        if page not in PAGES:
            raise ValueError("page 只能是 %s 之一（收到 %r）"
                             % (" / ".join(PAGES), raw))
        return {"page": page}

    if name == SET_POMO_DEFAULTS:
        vals = {}
        for key, label in (("focus_minutes", "专注时长"),
                           ("break_minutes", "休息时长")):
            raw = args.get(key)
            if raw is None or raw == "":
                continue
            if isinstance(raw, bool):        # bool 是 int 子类，先排掉
                raise ValueError("%s必须是整数分钟数" % label)
            try:
                mins = int(raw)
            except (TypeError, ValueError):
                raise ValueError("%s必须是整数分钟数（收到 %r）" % (label, raw))
            if not (POMO_MIN <= mins <= POMO_MAX):
                raise ValueError("%s需在 %d～%d 分钟之间（收到 %d）"
                                 % (label, POMO_MIN, POMO_MAX, mins))
            vals[key] = mins
        if not vals:
            raise ValueError("focus_minutes 与 break_minutes 至少要给一个")
        return vals

    if name == ADD_COUNTDOWN:
        repeat = bool(args.get("repeat"))
        return {
            "title": clean_text(args.get("title"), "倒计时标题"),
            # 循环倒计时只给「3-5」时顺延到下一次，正好对上「下次过生日」
            "date": normalize_date(args.get("date"), "到期日期",
                                   required=True, future_if_past=repeat),
            "note": clean_text(args.get("note"), "备注", required=False),
            "repeat": repeat,
        }

    if name == ADD_PLAN:
        return {
            "title": clean_text(args.get("title"), "计划标题"),
            "date": normalize_date(args.get("date"), "计划日期", required=False),
            "note": clean_text(args.get("note"), "备注", required=False),
        }

    if name == SET_PLAN_DONE:
        raw = args.get("done", True)
        if isinstance(raw, str):
            # 模型偶尔把布尔写成字符串；"false"/"否"/"0" 才当成未完成
            done = raw.strip().lower() not in ("false", "0", "no", "否", "没")
        else:
            done = bool(raw)
        return {"title": clean_text(args.get("title"), "计划标题"), "done": done}

    if name == REMOVE_ITEM:
        raw_kind = str(args.get("kind", "")).strip()
        kind = _KIND_ALIASES.get(raw_kind.lower()) or _KIND_ALIASES.get(raw_kind)
        if kind not in REMOVABLE:
            raise ValueError("kind 只能是 %s 之一（收到 %r）"
                             % (" / ".join(REMOVABLE), raw_kind))
        label = REMOVABLE[kind]
        # 分类名上限更小；标题允许 40 字
        limit = MAX_CATEGORY if kind == "category" else None
        title = clean_text(args.get("title") or args.get("name"),
                           "%s名字" % label,
                           limit=limit if limit else 40)
        return {"kind": kind, "title": title}

    if name == ADD_CATEGORY:
        return {"name": clean_text(args.get("name"), "分类名",
                                   limit=MAX_CATEGORY)}

    if name == RENAME_CATEGORY:
        return {
            "old": clean_text(args.get("old"), "原分类名", limit=MAX_CATEGORY),
            "new": clean_text(args.get("new"), "新分类名", limit=MAX_CATEGORY),
        }

    if name == PROPOSE_ASSIGN:
        category = str(args.get("category", "")).strip()
        if not category:
            raise ValueError("category 不能为空，必须是已有分类之一")
        raw = args.get("items")
        if raw is None or raw == "":
            return {"category": category, "items": None}
        if isinstance(raw, str):           # 容错：模型把单个名字当字符串传
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            raise ValueError("items 必须是项目名字的数组（收到 %r）" % (raw,))
        names = []
        for x in raw:
            s = str(x or "").strip()
            if s and s not in names:
                names.append(s)
        # 空数组等价于「所有未分类项」，与不传 items 同义
        return {"category": category, "items": names or None}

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
