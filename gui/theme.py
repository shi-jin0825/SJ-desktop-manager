# -*- coding: utf-8 -*-
"""界面主题：浅色 / 深色两套配色，用户在「设置」里切换并持久化到 config.json。

v2 规范（本次重构）
------------------
旧版只有「背景 / 卡片 / 文字 / 次要文字」几档，结果所有表面（画布、卡片、
顶栏、侧栏）的亮度都挤在 1.03–1.21:1 的区间里——分开它们唯一靠的是 1px、
对比度 1.07–1.24:1 的发丝线，等于没分开。次要文字也只有一档 #999999
（在画布上 2.52:1），既要当脚注又要当统计读数，怎么都不达标。

这里按「语义」而不是「颜色长相」重建：

    表面  canvas / card / subtle / raised      —— 四档，互相差 ≥1.08:1
    文字  text_1 / text_2 / text_3 / text_4    —— 四档，前三档在所有表面上 ≥4.5:1
    描边  border / border_strong / divider     —— 边界与分隔分开表达
    强调  accent / accent_2 / accent_soft / accent_fg
    语义  ok / warn / danger

**兼容**：旧键（app_bg、panel_bg、text_muted、sidebar_muted …）全部保留为
别名，数值指向对应的新键。60 多处调用点不必同批改动，也不会出现「有的地方
用了新色、有的地方还是旧的」这种半迁移状态。新代码请只写新键。

新增配色项时，在 PALETTE 的两套字典里各加同名 key；别名表只在重命名时才动。
"""

# ---------------------------------------------------------------- 规范色板
PALETTE = {
    "light": {
        # ---- 表面：从最深（画布）到最浅（卡片）----
        "canvas": "#eaedf4",          # 页面背景 / 内容区
        "card": "#ffffff",            # 卡片、磁贴、弹窗内容、侧栏、顶栏
        "subtle": "#f4f6fc",          # 搜索框、输入区（比卡片低一档）
        "raised": "#ffffff",          # 卡片之上的卡片（浅色下与 card 同色，靠描边区分）

        # ---- 描边 ----
        "border": "#d5dbe9",          # 卡片 / 磁贴 / 输入框的可见边界（1.39:1）
        "border_strong": "#c0c9da",   # hover、强化边界（1.67:1）
        "divider": "#e8ecf5",         # 分隔线（只用在不承担边界职责的地方）

        # ---- 文字：四级，前三档 AA ----
        "text_1": "#1e2430",          # 标题、正文强调、数字（画布上 13.3:1）
        "text_2": "#4f5a70",          # 正文（画布上 5.9:1）
        "text_3": "#5f697d",          # 次要信息，最小可用档（画布 4.7 / 卡片 5.5 / 浅底 5.1）
        "text_4": "#8b93a6",          # 仅大字（≥18px）或纯装饰，禁止用于正文

        # ---- 强调 ----
        "accent": "#3d5bf0",          # 选中、主操作（白底 5.31 / 画布 4.53）
        "accent_hover": "#3149d8",
        "accent_2": "#5a4fe8",        # 渐变另一端（收敛过，不再紫得跳）
        "accent_2_hover": "#4a3fdc",
        "accent_soft": "#e9edff",     # 选中底、统计底槽（其上的强调色仍达 4.56:1）
        "accent_fg": "#ffffff",       # 强调色上的文字

        # ---- 语义 ----
        "ok": "#0d7a4a",
        "warn": "#9a6400",
        "danger": "#c8323c",

        # ---- 结构件 ----
        "sidebar": "#ffffff",
        "sidebar_hover": "#f4f6fc",
        "sidebar_active": "#e9edff",
        "topbar": "#ffffff",
        "dialog": "#eaedf4",
        "menu": "#ffffff",
        "menu_fg": "#1e2430",
        "menu_active": "#e9edff",
        "list_sel": "#e9edff",

        # ---- 控件 ----
        "panel_hover": "#f1f4fb",     # 磁贴 / 按钮 hover（比 subtle 再实一点）
        "nav_icon": "#4f5a70",
        "search": "#f4f6fc",
        "tile_border": "#d5dbe9",
        "folder": "#e9edff",
        "folder_hover": "#dde4ff",
        "folder_panel": "#ffffff",
        "folder_panel_outline": "#d5dbe9",
        "placeholder": "#eef1f8",
        "placeholder_outline": "#d5dbe9",
        "empty_text": "#8b93a6",
        "scroll_trough": "#e9edf5",
        "scroll_thumb": "#c3cbdb",
        "scroll_thumb_active": "#a7b2c6",
        "stat_bar": "#3d5bf0",
        # 底槽不能复用 accent_soft：统计条直接画在画布上，而 accent_soft 与
        # 画布只差 1.01:1，0% 的行会整条看不见（实测截图确认）。
        "stat_bar_bg": "#d4dcee",
        # 阴影取「偏冷的深蓝灰」而不是浅灰：它是以 alpha 叠加的（见
        # gui/elevation），浅灰叠上去几乎看不出来，深蓝灰才能在暖白画布上
        # 压出一圈柔和的投影
        "shadow": "#4a5670",
    },
    "dark": {
        # 深色不是把浅色反过来：卡片要比画布「更亮」才有抬升感，
        # 阴影在近黑背景上几乎不可见，层级只能靠表面明度差表达。
        "canvas": "#101319",
        "card": "#1c212a",
        "subtle": "#242935",
        "raised": "#2a3039",

        "border": "#343b48",
        "border_strong": "#454e5f",
        "divider": "#2a3040",

        "text_1": "#e9ecf2",
        "text_2": "#a9b1c1",
        "text_3": "#9099ab",
        "text_4": "#6f7889",

        "accent": "#7d95ff",
        "accent_hover": "#94a8ff",
        "accent_2": "#9a86ff",
        "accent_2_hover": "#ab9bff",
        "accent_soft": "#222a3e",
        "accent_fg": "#0f1320",

        "ok": "#4ecb8e",
        "warn": "#e0a63c",
        "danger": "#ff7a84",

        "sidebar": "#1c212a",
        "sidebar_hover": "#242935",
        "sidebar_active": "#222a3e",
        "topbar": "#1c212a",
        "dialog": "#101319",
        "menu": "#1c212a",
        "menu_fg": "#e9ecf2",
        "menu_active": "#222a3e",
        "list_sel": "#222a3e",

        "panel_hover": "#2a303c",
        "nav_icon": "#a9b1c1",
        "search": "#242935",
        "tile_border": "#343b48",
        "folder": "#222a3e",
        "folder_hover": "#2a3450",
        "folder_panel": "#1c212a",
        "folder_panel_outline": "#343b48",
        "placeholder": "#2a3039",
        "placeholder_outline": "#343b48",
        "empty_text": "#6f7889",
        "scroll_trough": "#1a1f27",
        "scroll_thumb": "#414a5a",
        "scroll_thumb_active": "#566174",
        "stat_bar": "#7d95ff",
        "stat_bar_bg": "#2e3547",
        # 近黑底上阴影只能靠「更黑」表达深浅，再淡就等于没画
        "shadow": "#05070b",
    },
}

# 旧键 → 新键。只做单向别名：读旧键拿到的就是新值。
ALIASES = {
    "app_bg": "canvas",
    "panel_bg": "card",
    "card_bg": "card",
    "panel_active": "panel_hover",
    "text": "text_1",
    "text_muted": "text_3",          # 2.52:1 → 4.7:1，这是本次可读性修复的核心一条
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
