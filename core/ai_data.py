# -*- coding: utf-8 -*-
"""AI 数据类动作的支撑：倒计时 / 日程计划 / 分类的校验、匹配与删除提案。

分工：
    * core.ai_tools   只读查询（桌面项）
    * core.ai_assign  归类提案（桌面项 → 分类）
    * core.ai_data    其它实体的增删（倒计时 / 计划 / 分类）

两条原则：

1. **标题只认唯一命中**。模型说「考研」而实际有两条含「考研」时，返回清单让它
   自己说清楚，绝不替用户猜——删错一条倒计时的代价，比多问一句高得多。
2. **删除一律先出提案**（`build_delete_proposal`），落盘由用户在卡片上点确认。
   config.json 没有回收站，模型不该有「一句话就删掉」的权限。
"""
import datetime as dt
import time

from core import countdown as cd

MAX_TITLE = 40          # 标题 / 备注的长度上限（界面上也是单行显示）
MAX_CATEGORY = 20       # 分类名长度上限

KIND_COUNTDOWN = "countdown_delete"
KIND_PLAN = "plan_delete"
KIND_CATEGORY = "category_delete"

_KIND_LABEL = {
    KIND_COUNTDOWN: "倒计时",
    KIND_PLAN: "日程计划",
    KIND_CATEGORY: "分类",
}

# 短名 -> 完整名：工具层（`remove_item` 的 kind 参数）用短名，卡片 payload
# 用完整名，两个入口都要能用，不然 dispatch 会收到「不支持的删除类型」。
_KIND_FULL = {
    "countdown": KIND_COUNTDOWN,
    "plan": KIND_PLAN,
    "category": KIND_CATEGORY,
}


def _norm(text) -> str:
    return str(text or "").strip().lower()


def clean_text(value, label, required=True, limit=MAX_TITLE) -> str:
    """标题 / 备注的清洗：去空白、限长、拒绝换行。

    换行必须挡：界面上这些字段是单行 Label，带了 \n 会把行高撑乱。
    """
    s = str(value or "").strip()
    if not s:
        if required:
            raise ValueError("%s不能为空" % label)
        return ""
    if "\n" in s or "\r" in s:
        raise ValueError("%s不能包含换行" % label)
    if len(s) > limit:
        raise ValueError("%s太长（最多 %d 个字，收到 %d 个）"
                         % (label, limit, len(s)))
    return s


def normalize_date(value, label="日期", required=False,
                   future_if_past=False) -> str:
    """把模型给的日期归一成 YYYY-MM-DD。

    支持 2026-12-20 / 2026/12/20 / 2026年12月20日 这几种写法（沿用
    `core.countdown.parse_date` 的容错），也接受只写「3-5」这种月日——
    生日、纪念日用户本来就不说年份。

    只写月日时补**今年**；`future_if_past=True`（循环的倒计时）如果算出来
    已经过去，就顺延到明年，正好对上「下一次过生日」。

    「明天」「下周五」这类相对说法**不在这里换算**：模型看得到快照里的当前
    时间，让它自己算成具体日期，比我们在服务端猜时区、猜「下周几」可靠。
    """
    s = str(value or "").strip()
    if not s:
        if required:
            raise ValueError("%s不能为空，请给一个具体日期（如 2026-12-20）" % label)
        return ""

    d = cd.parse_date(s)
    if d is None:
        # parse_date 只认「年 / 月」，口语里的「12 月 20 号」会卡在「号」上。
        # 先按中文单位清洗一遍再解析，别让模型因为一个「号」字被驳回。
        norm = s
        for sep in ("/", ".", "年", "月"):
            norm = norm.replace(sep, "-")
        norm = norm.replace("号", "").replace("日", "").strip("-")
        d = cd.parse_date(norm)
        if d is None:                       # 只给了月-日
            parts = [p for p in norm.split("-") if p]
            if len(parts) == 2:
                try:
                    d = dt.date(cd.today().year, int(parts[0]), int(parts[1]))
                except (ValueError, TypeError):
                    d = None
                if d is not None and future_if_past and d < cd.today():
                    try:
                        d = dt.date(d.year + 1, d.month, d.day)
                    except ValueError:
                        d = None

    if d is None:
        raise ValueError(
            "%s看不懂：%r。请换成 2026-12-20 这种具体日期"
            "（相对说法如「明天」请先按当前日期换算）" % (label, s))
    return cd.fmt_date(d)


def match_title(items, name, label):
    """按标题找唯一一条，返回 `(item, err)`。

    精确匹配优先（忽略大小写与首尾空白），其次「双向包含」——模型常把整句
    话塞进来（「帮我把考研那个倒计时删了」），包含匹配能接住。命中多条时
    返回候选清单，交给模型自己收敛。
    """
    key = _norm(name)
    if not key:
        return None, {"error": "要操作哪一条？请给出%s的名字" % label}

    exact = [i for i in items if _norm(i.get("title")) == key]
    loose = [i for i in items
             if key in _norm(i.get("title")) or _norm(i.get("title")) in key]
    pool = exact or loose

    if len(pool) == 1:
        return pool[0], None

    titles = [str(i.get("title") or "") for i in items][:12]
    if not pool:
        return None, {
            "error": "没有标题匹配「%s」的%s。现有的是：%s"
                     % (name, label, "、".join(titles) or "（还没有）"),
            "candidates": titles,
        }
    return None, {
        "error": "「%s」可能对应多个%s：%s。请用完整标题再说一次"
                 % (name, label,
                    "、".join(str(i.get("title")) for i in pool[:8])),
        "candidates": [str(i.get("title")) for i in pool[:8]],
    }


def _as_list(value) -> list:
    """取 cfg 上的集合，兼容 property 与普通方法。

    `ConfigManager.countdowns` / `plans` 是 **@property**，写成 `cfg.plans()`
    会 TypeError；外层一旦 `except` 吞掉，就会变成「清单永远是空的」。
    """
    if callable(value):
        try:
            value = value()
        except Exception:
            return []
    return list(value or [])


def _category_items(cfg, category, items=None) -> int:
    """某个分类下有多少个项目（与首页磁贴同源）。"""
    if items:
        try:
            return int(cfg.category_counts(items).get(category, 0))
        except Exception:
            pass
    try:
        return sum(1 for v in (cfg.data.get("assignments") or {}).values()
                   if v == category)
    except Exception:
        return 0


def _payload(kind, label, target, title, desc) -> dict:
    return {
        # 卡片 id 只用于日志排查，用户看不到
        "id": "del%d" % int(time.time() * 1000),
        "kind": kind,
        "state": "pending",
        "target": target,
        "label": label,
        "title": title,
        "desc": desc,
    }


def build_delete_proposal(kind, cfg, name, items=None) -> dict:
    """生成「要删哪一条」的确认卡片数据；找不到 / 有歧义时抛 ValueError。

    抛出的文案直接喂回模型（`{"ok": false, "error": ...}`），让它自己纠正，
    所以必须写清「现有的是哪些」这类可用信息。
    """
    kind = _KIND_FULL.get(kind, kind)
    label = _KIND_LABEL.get(kind)
    if label is None:
        raise ValueError("不支持的删除类型：%s" % kind)

    if kind == KIND_CATEGORY:
        cats = list(getattr(cfg, "categories", None) or [])
        key = _norm(name)
        hit = [c for c in cats if _norm(c) == key]
        if not hit:
            raise ValueError("没有叫「%s」的分类。现有分类：%s"
                             % (name, "、".join(cats) or "（还没有）"))
        target = hit[0]
        n = _category_items(cfg, target, items)
        return _payload(
            KIND_CATEGORY, label, target, target,
            "这个分类下有 %d 个项目，删除后它们会回到「未分类」" % n
            if n else "这个分类下没有项目")

    pool = _as_list(getattr(cfg, "countdowns" if kind == KIND_COUNTDOWN
                            else "plans", None))
    name = clean_text(name, label, limit=MAX_TITLE)
    item, err = match_title(pool, name, label)
    if err:
        raise ValueError(err["error"])

    if kind == KIND_COUNTDOWN:
        info = cd.describe(item)
        desc = "到期日 %s（%s）" % (item.get("date") or "未设置", info["text"])
        if item.get("repeat"):
            desc += "，每年循环"
        if item.get("note"):
            desc += "；备注：%s" % item["note"]
    else:
        info = cd.plan_describe(item)
        date = item.get("date") or ""
        desc = ("日期 %s（%s）" % (date, info["text"]) if date
                else "未设日期（随时可做）")
        if item.get("done"):
            desc += "；已标记完成"
        if item.get("note"):
            desc += "；备注：%s" % item["note"]

    return _payload(kind, label, item.get("id"),
                    str(item.get("title") or ""), desc)
