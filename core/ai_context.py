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

# 未分类项目最多列这么多个名字（再多就只报总数）
UNCAT_LIMIT = 15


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

    try:
        cds = cfg.countdowns() or []
    except Exception:
        cds = []
    if cds:
        lines.append("专属倒计时：%d 个" % len(cds))

    try:
        plans = cfg.plans() or []
    except Exception:
        plans = []
    if plans:
        left = sum(1 for p in plans if not p.get("done"))
        lines.append("日程计划：共 %d 项，未完成 %d 项" % (len(plans), left))

    return "\n".join(lines)
