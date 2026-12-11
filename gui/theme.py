# -*- coding: utf-8 -*-
"""界面主题：浅色 / 深色两套配色，用户在「设置」里切换并持久化到 config.json。

配色版本：「靛墨」（v1.16.0 起）
------------------------------
旧版是蓝紫渐变主色（#3d5bf0 → #5a4fe8）。从用户桌面 16 个真实图标的像素
聚类看，色相集中在三处：青蓝 30.1%、蓝 17.8%、青绿 14.9%，紫 9.4%，
暖沙 9.2%——而旧的 232° 蓝紫只覆盖了其中约四分之一，青段完全没有对应。

本版取「靛蓝主色 + 暖沙侧栏」：

    主色   accent #1f47c9（226°），接 Edge / 飞书 / VS Code 那批深蓝图标；
           accent_2 拉到 243° 取紫，渐变两端只跨 17.7°，是「蓝→靛」不是彩虹。
    暖区   235px 侧栏整块用暖沙 #faf6f0，是全界面唯一的暖色区域，与冷
           内容区形成冷暖分区。暖色被严格限制在 sidebar / sidebar_hover /
           warn 三处，别处一律不用，否则分区感会垮。
    语义   ok / warn / danger 三色的明度阶梯在 1.14–1.27 之间，且两种主题下
           danger 都是与背景对比最高的一档——语义优先级不会被主题翻转掉。

规范
----
    表面  canvas / card / subtle / raised      —— 四档，相邻差 ≥1.08:1
    文字  text_1 / text_2 / text_3 / text_4    —— 四档，前三档在所有表面上 ≥4.5:1
    描边  border / border_strong / divider     —— 边界与分隔分开表达
    强调  accent / accent_2 / accent_soft / accent_fg
    语义  ok / warn / danger

所有数值都在 tests/test_design.py 里被自动校验，改色前先看那里有什么门槛。
逐项对比度见 CHANGELOG v1.16.0 的自检表。

**兼容**：旧键（app_bg、panel_bg、text_muted、sidebar_muted …）全部保留为
别名，数值指向对应的新键。60 多处调用点不必同批改动，也不会出现「有的地方
用了新色、有的地方还是旧的」这种半迁移状态。新代码请只写新键。

新增配色项时，在 PALETTE 的两套字典里各加同名 key；别名表只在重命名时才动。
"""

# ---------------------------------------------------------------- 规范色板
PALETTE = {
    "light": {
        # ---- 表面：从最深（画布）到最浅（卡片）----
        # 画布是「带蓝偏的冷灰」而不是中性灰，冷调来自桌面图标的青蓝主色
        "canvas": "#dde2ec",          # 页面背景 / 内容区（L*89.8）
        "card": "#ffffff",            # 卡片、磁贴、弹窗内容、顶栏（画布上 1.30:1）
        "subtle": "#e8ecf4",          # 搜索框、输入区（画布上 1.10:1）
        "raised": "#f4f6fa",          # 卡片之上的卡片（subtle 上 1.09:1）

        # ---- 描边 ----
        "border": "#bec6d6",          # 卡片 / 磁贴 / 输入框的可见边界（画布 1.32:1）
        "border_strong": "#a4aec2",   # hover、强化边界（画布 1.72:1）
        "divider": "#cbd2e1",         # 分隔线（只用在不承担边界职责的地方）
        # 勾选框 / 单选圈的描边：这两个控件是 **20pt 的小图形**，用 border
        # 那档 1.3:1 的线等于没画——屏幕上只剩一团糊影。这里按「只要轮廓
        # 就够、不能糊」单独取一档：对画布 3.1:1、对白底 4.0:1。
        "control_border": "#747f99",

        # ---- 文字：四级，前三档 AA ----
        "text_1": "#101526",          # 标题、正文强调、数字（画布 14.0:1）
        "text_2": "#3a4460",          # 正文（画布 7.4:1）
        "text_3": "#4a5572",          # 次要信息，最小可用档（画布 5.7 / 卡片 7.4）
        "text_4": "#6f7891",          # 仅大字（≥18px）或纯装饰，禁止用于正文

        # ---- 强调 ----
        "accent": "#1f47c9",          # 选中、主操作（白底 7.5 / 画布 5.8，色相 226°）
        "accent_hover": "#193aa8",
        "accent_2": "#3c34b8",        # 渐变另一端（243°），与 accent 只跨 17.7°
        "accent_2_hover": "#312a9a",
        "accent_soft": "#e2e7f9",     # 选中底、统计底槽（其上的强调色 6.1:1）
        "accent_fg": "#ffffff",       # 强调色上的文字（7.5:1）

        # ---- 语义 ----
        # 三色明度阶梯 danger 34.0 → warn 37.5 → ok 41.8（L*），danger 恒最醒目
        "ok": "#2e6f45",
        "warn": "#92400e",            # 暖色三处之一：色相 22.7°
        "danger": "#99202e",

        # ---- 结构件 ----
        # 侧栏是暖沙：全界面唯一的暖区，与冷色内容区形成分区（本版核心纪律）
        "sidebar": "#faf6f0",
        "sidebar_hover": "#f0e8dc",
        "sidebar_active": "#dde3f7",  # 选中项仍用冷色，避免和暖底混成一片
        "topbar": "#ffffff",
        "dialog": "#dde2ec",
        "menu": "#ffffff",
        "menu_fg": "#101526",
        "menu_active": "#e2e7f9",
        "list_sel": "#e2e7f9",

        # ---- 控件 ----
        "panel_hover": "#ecf0f7",     # 磁贴 / 按钮 hover（比 subtle 再实一点）
        "nav_icon": "#454f6b",
        "search": "#e8ecf4",
        "tile_border": "#bec6d6",
        "folder": "#e2e7f9",
        "folder_hover": "#d3daf4",
        "folder_panel": "#ffffff",
        "folder_panel_outline": "#bec6d6",
        "placeholder": "#f4f6fa",
        "placeholder_outline": "#bec6d6",
        "empty_text": "#6f7891",
        "scroll_trough": "#e8ecf4",
        "scroll_thumb": "#b8c1d4",
        "scroll_thumb_active": "#99a5bd",
        "stat_bar": "#1f47c9",
        # 底槽是「100% 有多长」的参照物，必须能从画布上认出来：旧的 #d0d7e6
        # 与画布只差 1.11:1，0% 的行剩一条看不见的浅影，读者只能靠数字补脑。
        # 现在 1.59:1（对卡片 2.06:1），填充色仍压得住（3.63:1）
        "stat_bar_bg": "#a9b5cd",
        # 阴影取「偏冷的深靛」而不是浅灰：它是以 alpha 叠加的（见
        # gui/elevation），浅灰叠上去几乎看不出来，深靛才能在画布上压出投影
        "shadow": "#1c2338",
    },
    "dark": {
        # 深色不是把浅色反过来：卡片要比画布「更亮」才有抬升感，
        # 阴影在近黑背景上几乎不可见，层级只能靠表面明度差表达。
        # 画布 L*3.9 不能再黑：再往下会被误读成「窗口露底」
        "canvas": "#0b0e14",
        "card": "#1c2130",
        "subtle": "#141822",
        "raised": "#242a38",

        "border": "#313848",
        "border_strong": "#454d61",
        "divider": "#283041",
        # 深色下 border 只有 1.65:1，勾选框会糊成一块。对画布 3.4:1 / 卡片 2.8:1
        "control_border": "#5c6780",

        "text_1": "#eaecf4",
        "text_2": "#aab2c6",
        "text_3": "#8e97ad",          # 卡片上 5.5:1，深色下最紧的一档
        "text_4": "#737d93",

        # 深色下强调色提亮 + 降饱和（S 73%→64%），避免近黑底上「发光刺眼」
        "accent": "#8c9ce6",
        "accent_hover": "#9caaec",
        "accent_2": "#a296e2",
        "accent_2_hover": "#b3a8ea",
        "accent_soft": "#1e2438",
        "accent_fg": "#0d1017",

        "ok": "#3fa26f",
        "warn": "#d09a52",
        "danger": "#ec9aa6",

        # 深色侧栏不做暖沙：暖色在近黑底上会变成一块脏黄，冷暖分区只在浅色成立
        "sidebar": "#0f131d",
        "sidebar_hover": "#191d29",
        "sidebar_active": "#232a3e",
        "topbar": "#0f131d",
        "dialog": "#0b0e14",
        "menu": "#1c2130",
        "menu_fg": "#eaecf4",
        "menu_active": "#1e2438",
        "list_sel": "#1e2438",

        "panel_hover": "#1f2533",
        "nav_icon": "#8f99b0",
        "search": "#141822",
        "tile_border": "#313848",
        "folder": "#1e2438",
        "folder_hover": "#252d45",
        "folder_panel": "#1c2130",
        "folder_panel_outline": "#313848",
        "placeholder": "#242a38",
        "placeholder_outline": "#313848",
        "empty_text": "#737d93",
        "scroll_trough": "#141822",
        "scroll_thumb": "#3d4557",
        "scroll_thumb_active": "#525d72",
        "stat_bar": "#8c9ce6",
        # 深色下槽要比画布亮一档才看得见（1.69:1；旧 #171c28 只有 1.13:1）
        "stat_bar_bg": "#303a4e",
        # 近黑底上阴影只能靠「更黑」表达深浅，再淡就等于没画
        "shadow": "#000000",
    },
}

# 旧键 → 新键。只做单向别名：读旧键拿到的就是新值。
ALIASES = {
    "app_bg": "canvas",
    "panel_bg": "card",
    "card_bg": "card",
    "panel_active": "panel_hover",
    "text": "text_1",
    "text_muted": "text_3",          # 2.52:1 → 5.7:1，这是本次可读性修复的核心一条
    "sidebar_bg": "sidebar",
    "sidebar_muted": "text_3",
    "topbar_bg": "topbar",
    "dialog_bg": "dialog",
    "menu_bg": "menu",
    "search_bg": "search",
    "folder_bg": "folder",
    "folder_bg_hover": "folder_hover",
}


def _expand(base: dict) -> dict:
    """把别名摊平进主题字典：新旧键都能取到，值始终来自同一处。"""
    out = dict(base)
    for old, new in ALIASES.items():
        out.setdefault(old, base[new])
    return out


THEMES = {name: _expand(palette) for name, palette in PALETTE.items()}

THEME_NAMES = {
    "light": "浅色模式",
    "dark": "深色模式",
}

DEFAULT_THEME = "light"

# 参与对比度校验的键（text_4 只允许用于大字/装饰，单独一档阈值）
TEXT_KEYS = ("text_1", "text_2", "text_3")
SURFACE_KEYS = ("canvas", "card", "subtle")


def get_theme(name: str) -> dict:
    """取主题配色；未知名字回退到浅色。"""
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def style_menu(menu, c: dict) -> None:
    """给右键菜单套上主题色。"""
    menu.configure(bg=c["menu"], fg=c["menu_fg"],
                   activebackground=c["menu_active"],
                   activeforeground=c["menu_fg"],
                   relief="flat", bd=1)
