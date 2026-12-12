# -*- coding: utf-8 -*-
"""归类提案：把「模型说要把这些东西归到某个分类」变成一份可核对的清单。

为什么是「提案」而不是直接写
----------------------------
归类会改用户的 config.json，而里面的分类往往是多年攒下来的。模型理解错一个
名字就静默改掉，用户根本发现不了。所以链路拆两段：

    propose（本模块）  → 算出 changes / skipped / unknown，**不写盘**
    apply（gui/app.py）→ 用户点「应用」后才 assign_batch，并且可撤销

判定规则集中在这里还有个好处：纯数据逻辑，不碰 Tk、不写配置，可以脱离界面
大规模单测。UI 只负责把结果画成卡片。

一条容易踩的坑
--------------
`ai_context.item_category()` 会优先读 `item.category` 缓存（那是页面刷新时
回填的）。提案必须用「当前真实分类」，所以这里一律直接问 `cfg.get_category`：
否则刚归类完的项还带着旧缓存，会被误判成「已经在目标分类里」而跳过。
"""
import os

# 一次提案最多改多少项。模型偶尔会一口气塞几百个名字（比如把整份清单复制
# 过来），直接拒绝比静默截断安全——用户点「应用」时少改几个会更困惑。
MAX_ITEMS = 200

# 卡片上最多列几个名字（完整清单太长会把对话窗撑爆，UI 侧再截一次）
CARD_PREVIEW = 6


def _current_category(cfg, item) -> str:
    """当前真实分类。不用 item.category 缓存，理由见模块 docstring。"""
    try:
        return cfg.get_category(getattr(item, "path", ""),
                                getattr(item, "name", "") or "") or ""
    except Exception:
        return ""


def _name_of(item) -> str:
    return (getattr(item, "name", "") or
            os.path.basename(getattr(item, "path", "") or ""))


def _norm(text) -> str:
    return str(text or "").strip().lower()


def _stem(name) -> str:
    """去掉扩展名：用户 / 模型常说「QQ」，实际项目叫「QQ.lnk」。"""
    return os.path.splitext(str(name or ""))[0]


def _wanted(names):
    """把用户/模型给的 items 参数整理成有序去重的名字列表（可能为空）。"""
    if names is None or names == "":
        return []
    if isinstance(names, str):        # 单个名字容错
        names = [names]
    if not isinstance(names, (list, tuple, set)):
        raise ValueError("items 必须是项目名字的数组")
    out = []
    seen = set()
    for raw in names:
        s = str(raw or "").strip()
        if not s or s.lower() in seen:
            continue
        seen.add(s.lower())
        out.append(s)
    return out


def _index(items):
    """名字 -> [item]，建立多种写法（原名 / 去扩展名 / basename）。"""
    idx = {}
    for it in items:
        path = getattr(it, "path", "")
        if not path:
            continue
        keys = set()
        for raw in (_name_of(it), os.path.basename(path)):
            if not raw:
                continue
            keys.add(_norm(raw))
            keys.add(_norm(_stem(raw)))
        for k in keys:
            if not k:
                continue
            bucket = idx.setdefault(k, [])
            if it not in bucket:
                bucket.append(it)
    return idx


def build_proposal(cfg, items, category, names=None, limit=MAX_ITEMS) -> dict:
    """生成一份归类提案（不写任何数据）。

    :param items:    桌面扫描结果。
    :param category: 目标分类，必须是 `cfg.categories` 里已有的名字。
    :param names:    要归类的项目名字列表。**传空 / None 表示把所有未分类项
                     都归到这个分类**——这是「把没整理的都归到办公」的意图。
    :return: {"category", "changes":[{path,name,old}], "skipped":[{name,reason}],
              "unknown":[名字], "total": len(changes)}

    :raises ValueError: 分类不存在、items 类型不对、一次要改的项超过 limit。
                        文案直接回给模型，让它自己纠正或向用户解释。
    """
    cat = str(category or "").strip()
    cats = list(getattr(cfg, "categories", None) or ())
    if not cat:
        raise ValueError("category 不能为空")
    if cat not in cats:
        raise ValueError("没有叫「%s」的分类。现有分类：%s"
                         % (cat, " / ".join(cats) if cats else "（还没有任何分类）"))

    items = [it for it in (items or ()) if getattr(it, "path", "")]
    wanted = _wanted(names)

    hits, skipped, unknown = [], [], []
    if wanted:
        idx = _index(items)
        for name in wanted:
            found = idx.get(_norm(name))
            if not found:
                # 再退一步：用去扩展名的形式找（「QQ」对上「QQ.lnk」）
                found = idx.get(_norm(_stem(name)))
            if not found:
                unknown.append(name)
            elif len(found) > 1:
                skipped.append({"name": name,
                                "reason": "对应 %d 个项目，请用完整名字" % len(found)})
            else:
                hits.append(found[0])
    else:
        hits = [it for it in items if not _current_category(cfg, it)]

    changes = []
    seen = set()
    for it in hits:
        path = getattr(it, "path", "")
        if path in seen:
            continue
        seen.add(path)
        old = _current_category(cfg, it)
        if old == cat:
            skipped.append({"name": _name_of(it),
                            "reason": "已经在「%s」里" % cat})
            continue
        changes.append({"path": path, "name": _name_of(it), "old": old})

    if len(changes) > limit:
        raise ValueError("一次最多改 %d 项，这次要改 %d 项，请分批处理"
                         % (limit, len(changes)))

    return {
        "category": cat,
        "changes": changes,
        "skipped": skipped,
        "unknown": unknown,
        "total": len(changes),
    }
