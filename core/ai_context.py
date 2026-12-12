# -*- coding: utf-8 -*-
"""把应用当前状态压成一段「事实文本」，供 AI 对话做上下文注入。

为什么单独成模块：
    * `core/ai_client.py` 只负责「怎么发请求」，不该知道分类 / 桌面项这些业务；
    * 这里是纯函数（只读 cfg 与 items，不碰 Tk、不发网络），可以无 GUI 单测。

两条硬约束：
    * 数字必须和界面一致 —— 分类计数一律走 `cfg.category_counts()`，不自己
      遍历 assignments 重算，否则又会出现「首页说 12、AI 说 11」；
    * 体积受控 —— 未分类项目只给前 N 个名字 + 总数。桌面有几百个图标时，
      全量灌进 prompt 只会让模型抓不住重点，也白烧 token。
"""
import time

from core import countdown as cd

# 未分类项目最多列这么多个名字（再多就只报总数）
UNCAT_LIMIT = 15
# 倒计时 / 计划最多列这么多个标题：模型要能说出「删哪一条」，但不该被清单淹掉
TITLE_LIMIT = 8


def _short_date(text) -> str:
    """2027-12-20 -> 12-20；解析不出来就原样给（用户自己填的也可能就是错的）。"""
    d = cd.parse_date(text)
    return d.strftime("%m-%d") if d else (str(text or "") or "无日期")


def _as_list(value) -> list:
    """取 cfg 上的集合，兼容 property 与普通方法。

    ConfigManager 的 `countdowns` / `plans` 是 **@property**，写成
    `cfg.countdowns()` 会 TypeError，而外层 `except` 一吞，快照里这两行就
    永远不出现——界面上明明有三个倒计时，模型却说没有。测试替身恰好把它写成
    方法，于是谁都没发现。这里两种都认。
    """
    if callable(value):
        try:
            value = value()
        except Exception:
            return []
    return list(value or [])


def item_category(cfg, item) -> str:
    """取某个桌面项的分类。

    items 来自页面扫描结果，通常已经带好 `category`；刚扫描出来还没回填的
    才走 `cfg.get_category()` 再解析一次（顺带完成旧配置迁移，与页面一致）。
    """
    got = getattr(item, "category", "") or ""
    if got:
        return got
    try:
        return cfg.get_category(item.path, getattr(item, "name", "")) or ""
    except Exception:
        return ""


def _app_state(cfg) -> list:
    """主题、番茄钟与桌宠的当前状态。

    这几行是「动作类」提问的前提：模型得先知道现在是不是深色、番茄钟有没有
    在跑、桌宠在不在，才不会重复切换、也不会在已在专注时又开一个。取不到就
    整段跳过，不能因为缺一项设置把上下文弄没。
    """
    lines = []
    get = getattr(cfg, "get_setting", None)
    if get is None:
        return lines
    try:
        theme = get("theme", "light")
        lines.append("主题：%s" % ("深色" if theme == "dark" else "浅色"))
    except Exception:
        pass
    try:
        p = get("pomodoro")
    except Exception:
        p = None
    if not p:
        try:
            default = int(get("pomodoro_minutes", 45))
        except Exception:
            default = 45
        lines.append("番茄钟：未在运行（用户设置的默认时长 %d 分钟）" % default)
    else:
        left = max(0, int(p.get("pause_left", 0) if p.get("paused")
                         else p.get("end", 0) - time.time()))
        m, s = divmod(left, 60)
        phase = "休息" if p.get("phase") == "rest" else "专注"
        state = "%s中（已暂停）" % phase if p.get("paused") else "%s中" % phase
        lines.append("番茄钟：%s，剩余 %02d:%02d（本轮设定 %d 分钟）"
                     % (state, m, s, int(p.get("minutes", 0))))
    try:
        # 桌宠开着时说「打开」是多余的，关着时说「收起」也没有意义；
        # 给它一个当前值，措辞才不会反着来。取的是持久化状态（运行时开关
        # 会同步写回这一项），不是 Tk 控件的实时状态。
        visible = bool(get("pet_visible", False))
        lines.append("桌宠：%s" % ("已召唤（在桌面上）" if visible else "未召唤"))
    except Exception:
        pass
    return lines


def build_context(cfg, items, page_label: str = "",
                  uncat_limit: int = UNCAT_LIMIT, stamp: str = "") -> str:
    """生成给模型的上下文快照（纯文本，可直接塞进 system 消息）。

    :param cfg:        ConfigManager（只读：categories / category_counts /
                       countdowns / plans / unresolved_count）
    :param items:      桌面项列表（DesktopItem），允许为空
    :param page_label: 用户当前所在页面名，空串则不写这一行
    :param uncat_limit: 未分类项目最多列几个名字
    :param stamp:      快照时间文本，留空取当前时间（测试里固定它）
    """
    items = list(items or ())
    cats = list(getattr(cfg, "categories", None) or [])
    try:
        counts = cfg.category_counts(items) if items else {}
    except Exception:
        counts = {}

    uncat = [getattr(i, "display_name", "") or getattr(i, "name", "")
             for i in items if not item_category(cfg, i)]

    lines = ["【当前状态快照｜%s】" % (stamp or time.strftime("%Y-%m-%d %H:%M"))]
    if page_label:
        lines.append("用户所在页面：%s" % page_label)
    lines.extend(_app_state(cfg))
    lines.append("桌面项目：共 %d 个，其中未分类 %d 个" % (len(items), len(uncat)))

    if cats:
        lines.append("分类与数量： " + "、".join(
            "%s %d" % (c, counts.get(c, 0)) for c in cats))
    else:
        lines.append("分类：还没有建过任何分类")

    if uncat:
        shown = "、".join(uncat[:uncat_limit])
        rest = len(uncat) - uncat_limit
        lines.append("未分类项目：%s%s" % (shown,
                                          "（另有 %d 个未列出）" % rest if rest > 0 else ""))

    # 归类了但原文件当前不在桌面（OneDrive 未同步 / 外接盘没插）
    unresolved = getattr(cfg, "unresolved_count", 0)
    if unresolved:
        lines.append("待重新关联的归类：%d 项（原文件当前不在桌面上）" % unresolved)

    cds = _as_list(getattr(cfg, "countdowns", None))
    if cds:
        # 带标题：不然用户说「把考研那个删了」，模型手里只有「3 个」没法对上号
        brief = ["%s %s" % (str(x.get("title") or ""), _short_date(x.get("date")))
                 for x in cds[:TITLE_LIMIT]]
        rest = len(cds) - TITLE_LIMIT
        lines.append("专属倒计时：%d 个（%s%s）"
                     % (len(cds), "、".join(brief),
                        "，另有 %d 个未列出" % rest if rest > 0 else ""))

    plans = _as_list(getattr(cfg, "plans", None))
    if plans:
        left = [p for p in plans if not p.get("done")]
        line = "日程计划：共 %d 项，未完成 %d 项" % (len(plans), len(left))
        if left:
            brief = [str(p.get("title") or "") for p in left[:TITLE_LIMIT]]
            rest = len(left) - TITLE_LIMIT
            line += "（%s%s）" % ("、".join(brief),
                                 "，另有 %d 个未列出" % rest if rest > 0 else "")
        lines.append(line)

    return "\n".join(lines)
