"""设计令牌与全局样式表。

为什么要有这一层
----------------
旧实现把颜色、圆角、字号散落在 40 多处 ``setStyleSheet()`` 里，改一处配色要翻
整个文件，而且同一个控件在主窗口和迷你窗里各写一遍，很容易漂移。

这里把全部视觉常量收敛成 **一组令牌**，并生成 **一份** 全局 QSS。控件只通过
``setObjectName()`` 挂到样式上，不再各自 ``setStyleSheet()``。好处：

1. 配色/圆角/字号改一处即全局生效；
2. 控件不再持有样式表，销毁与重建更快（虚拟列表滚动时这点很关键）；
3. 状态（hover / pressed / disabled / checked）统一由 QSS 伪状态描述，
   交互反馈一致。

配色方向：深色、克制的专业金融终端观感。信息密度优先，装饰降到最低；
用一条强调色（蓝）标示"可交互/当前选中"，涨跌沿用中国市场惯例 **红涨绿跌**。
"""

from __future__ import annotations

# ── 调色板 ──────────────────────────────────────────────────────────── #
# 背景分四档：窗口底 < 卡片 < 卡片悬停 < 输入框/浮层。相邻两档的亮度差
# 控制在 3~5%，保证层次可辨但不刺眼。
BG_WINDOW = "#14161a"        # 最外层窗口底
BG_CARD = "#1b1e24"          # 新闻卡片 / 价格卡片
BG_CARD_HOVER = "#20242b"    # 卡片悬停
BG_ELEVATED = "#252a33"      # 输入框、菜单、浮层
BG_ELEVATED_HOVER = "#2d333e"

# 边框两档：常态几乎不可见，悬停/聚焦时才明显，避免"网格感"。
BORDER_SUBTLE = "#262b33"
BORDER_STRONG = "#3a4250"

# 文字三档：主文 / 次要 / 弱化（时间戳、占位符）。
TEXT_PRIMARY = "#e6e9ee"
TEXT_SECONDARY = "#a0a8b4"
TEXT_MUTED = "#6b7380"

# 强调色：只用于"可点 / 当前选中 / 链接"。
ACCENT = "#4da6ff"
ACCENT_DIM = "#2b6cb0"

# 涨跌：中国市场惯例 **红涨绿跌**（与欧美相反，勿改）。
UP = "#f04848"
DOWN = "#1fbf75"
FLAT = "#8a93a1"

# 语义色：警告 / 危险操作。
WARN = "#f0a93b"
DANGER = "#ef5a5a"

# ── 迷你窗配色 ──────────────────────────────────────────────────────── #
# 迷你窗用这一组：底色更透、边框几乎不可见、正文降到次要亮度，整条压在桌面上
# 不抢视线。刻意不用强调色与红绿，避免成为视觉焦点。
STEALTH_BG = "rgba(18, 20, 24, 0.78)"
STEALTH_BORDER = "rgba(58, 66, 80, 0.45)"
STEALTH_TEXT = "#9aa2ad"
STEALTH_TEXT_DIM = "#6b7380"

# 悬停 / 有焦点时的「全实」态。
#
# 关键：``setWindowOpacity(1.0)`` 只把**窗口**变实，窗口里那块底板如果自己
# 带 alpha，底下的桌面照样会透出来——实测悬停后面板像素是 (75,77,81) 而不是
# 纯底色 (18,20,24)，差 57 级灰，看起来就是「悬停了还是没变实」。所以「全实」
# 必须同时做两件事：窗口透明度 1.0 **且** 底板换成不带 alpha 的纯色。
SOLID_BG = "rgb(18, 20, 24)"
SOLID_BORDER = "rgba(96, 104, 120, 0.90)"
SOLID_TEXT = "#e6e9ee"
SOLID_TEXT_DIM = "#a4acb8"
# 正文选中色：用高饱和亮蓝 + 纯白文字，在深色面板上足够跳、一眼能认出选了哪段。
SELECTION_BG = "#2f7ef7"

# ── 尺寸令牌 ────────────────────────────────────────────────────────── #
RADIUS_SM = 4
RADIUS_MD = 6
RADIUS_LG = 10

GAP_XS = 4
GAP_SM = 6
GAP_MD = 10
GAP_LG = 14

# 字号（px）。正文 13px 是长时间阅读的舒适下限；价格用 17px 突出但不喧宾夺主。
FS_CAPTION = 11
FS_SMALL = 12
FS_BODY = 13
FS_PRICE = 17
FS_TITLE = 14

# ── 字体 ────────────────────────────────────────────────────────────── #
# 中文优先落到系统自带的黑体，避免落到宋体；数字用等宽变体让价格跳动时不抖。
FONT_SANS = '"Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif'
FONT_MONO = '"Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace'


def card_qss(object_name: str = "NewsCard") -> str:
    """新闻/价格卡片的通用样式。

    常态边框用 ``BORDER_SUBTLE``（几乎隐形），悬停时提亮到 ``BORDER_STRONG``，
    靠边框变化而非位移来表达"可交互"，避免列表滚动时的抖动。
    """
    return f"""
    #{object_name} {{
        background-color: {BG_CARD};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_LG}px;
    }}
    #{object_name}:hover {{
        background-color: {BG_CARD_HOVER};
        border-color: {BORDER_STRONG};
    }}
    """


def build_global_qss() -> str:
    """生成全应用唯一的全局样式表。

    所有控件样式都通过 objectName 选择器挂载，控件本身不再调
    ``setStyleSheet()``，因此新增/销毁卡片时不需要重新解析样式。
    """
    return f"""
    /* ── 全局基线 ─────────────────────────────────────────────── */
    QWidget {{
        color: {TEXT_PRIMARY};
        font-family: {FONT_SANS};
        font-size: {FS_BODY}px;
    }}
    QToolTip {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_STRONG};
        border-radius: {RADIUS_SM}px;
        padding: 4px 8px;
    }}

    /* ── 窗口底板 ─────────────────────────────────────────────── */
    #MainWindowRoot {{
        background-color: {BG_WINDOW};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_LG}px;
    }}
    /* 迷你窗：底色半透明、边框几乎隐形，贴在任何背景上都不突兀 */
    #MiniWindowRoot {{
        background-color: {STEALTH_BG};
        border: 1px solid {STEALTH_BORDER};
        border-radius: {RADIUS_MD}px;
    }}
    /* 全实态：悬停或拿到焦点。底板换成**不带 alpha 的纯色**——只把窗口透明度
       拉到 1.0 是不够的，底板自带 alpha 时桌面照样会从面板里透出来。 */
    #MiniWindowRoot[engaged="true"] {{
        background-color: {SOLID_BG};
        border: 1px solid {SOLID_BORDER};
    }}

    /* ── 迷你快讯条（隐蔽形态的正文区）───────────────────────── */
    #MiniTicker {{
        background-color: transparent;
        border: none;
    }}
    #MiniTickerTime {{
        color: {STEALTH_TEXT_DIM};
        font-size: {FS_CAPTION}px;
        font-family: {FONT_MONO};
    }}
    #MiniTickerBody {{
        color: {STEALTH_TEXT};
        font-size: {FS_BODY}px;
        background-color: transparent;
        border: none;
        padding: 0px;
        selection-background-color: {SELECTION_BG};
        selection-color: #ffffff;
    }}
    /* 实盘区外框：透明无边框，把高度全留给价格卡片和横向滚动条 */
    #PriceFrame {{
        background-color: transparent;
        border: none;
    }}
    #MiniWindowRoot[engaged="true"] #MiniTickerTime {{
        color: {SOLID_TEXT_DIM};
    }}
    #MiniWindowRoot[engaged="true"] #MiniTickerBody {{
        color: {SOLID_TEXT};
    }}
    /* 迷你窗顶部一行右侧放大/关闭图标：不画底色，不压住时间行 */
    #MiniTopBar {{
        background-color: transparent;
        border: none;
    }}

    /* 迷你按钮栏：只在鼠标移上去时浮出，自身不画底色 */
    #MiniBar {{
        background-color: transparent;
        border: none;
    }}
    #MiniBar #TextButton {{
        padding: 1px 6px;
        font-size: {FS_CAPTION}px;
        background-color: transparent;
        border: 1px solid transparent;
        color: {TEXT_MUTED};
    }}
    #MiniBar #TextButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        color: {TEXT_PRIMARY};
        border-color: {BORDER_STRONG};
    }}
    #MiniBar #TextButton:disabled {{
        color: {BORDER_STRONG};
        background-color: transparent;
        border-color: transparent;
    }}
    #MiniBar #TextButton:checked {{
        background-color: {ACCENT_DIM};
        color: {TEXT_PRIMARY};
        border-color: {ACCENT};
    }}
    /* 全实态下按钮文字跟着提亮，否则白底黑字会显得发灰 */
    #MiniWindowRoot[engaged="true"] #MiniBar #TextButton {{
        color: {TEXT_SECONDARY};
    }}
    #MiniWindowRoot[engaged="true"] #MiniBar #NewsTime {{
        color: {SOLID_TEXT_DIM};
    }}

    /* ── 标签徽章（主卡片 + 迷你窗时间行）───────────────────────── */
    #NewsTag, #MiniTickerTag {{
        background-color: rgba(58, 66, 80, 0.55);
        border: 1px solid {BORDER_STRONG};
        border-radius: 3px;
        color: {TEXT_SECONDARY};
        font-size: {FS_CAPTION}px;
        padding: 0px 5px;
    }}
    /* 焦点标签用琥珀色区分，扫一眼就能定位重要快讯 */
    #NewsTag[focusTag="true"], #MiniTickerTag[focusTag="true"] {{
        background-color: rgba(240, 169, 59, 0.18);
        border-color: {WARN};
        color: {WARN};
        font-weight: 600;
    }}
    #MiniTickerTag {{
        color: {STEALTH_TEXT_DIM};
        border-color: rgba(58, 66, 80, 0.45);
        background-color: rgba(58, 66, 80, 0.25);
        font-size: 10px;
        padding: 0px 4px;
    }}
    #MiniWindowRoot[engaged="true"] #MiniTickerTag {{
        color: {SOLID_TEXT_DIM};
    }}
    #MiniWindowRoot[engaged="true"] #MiniTickerTag[focusTag="true"] {{
        color: {WARN};
        border-color: {WARN};
    }}

    /* ── 焦点筛选快速开关（标题栏 / 迷你窗按钮栏）───────────────── */
    #FocusToggleButton {{
        background-color: transparent;
        color: {TEXT_MUTED};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
        padding: 1px 6px;
        font-size: {FS_CAPTION}px;
    }}
    #FocusToggleButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        color: {TEXT_PRIMARY};
        border-color: {BORDER_STRONG};
    }}
    #FocusToggleButton:checked {{
        background-color: rgba(240, 169, 59, 0.16);
        border-color: {WARN};
        color: {WARN};
        font-weight: 600;
    }}

    /* ── 标题栏 ───────────────────────────────────────────────── */
    #TitleBar {{
        background-color: transparent;
    }}
    #TitleText {{
        color: {TEXT_SECONDARY};
        font-size: {FS_SMALL}px;
        font-weight: 600;
    }}
    #TitleStatus {{
        color: {TEXT_MUTED};
        font-size: {FS_CAPTION}px;
    }}

    /* ── 图标按钮（标题栏 / 迷你窗按钮栏 / 工具条）─────────────── */
    #IconButton {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {RADIUS_SM}px;
        padding: 0px;
    }}
    #IconButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        border-color: {BORDER_STRONG};
    }}
    #IconButton:pressed {{
        background-color: {BG_ELEVATED};
    }}
    #IconButton:disabled {{
        background-color: transparent;
        border-color: transparent;
    }}
    #IconButton:checked {{
        background-color: {ACCENT_DIM};
        border-color: {ACCENT};
    }}

    /* 危险操作（清空 / 关闭）悬停时转红，给出明确的"这里会删东西"信号 */
    #IconButton[danger="true"]:hover {{
        background-color: rgba(239, 90, 90, 0.16);
        border-color: {DANGER};
    }}

    /* ── 文本按钮 ─────────────────────────────────────────────── */
    #TextButton {{
        background-color: {BG_ELEVATED};
        color: {TEXT_SECONDARY};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
        padding: 3px 10px;
        font-size: {FS_SMALL}px;
    }}
    #TextButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        color: {TEXT_PRIMARY};
        border-color: {BORDER_STRONG};
    }}
    #TextButton:pressed {{
        background-color: {BG_CARD};
    }}
    #TextButton:disabled {{
        color: {TEXT_MUTED};
        background-color: {BG_CARD};
        border-color: {BORDER_SUBTLE};
    }}
    #TextButton:checked {{
        background-color: {ACCENT_DIM};
        color: {TEXT_PRIMARY};
        border-color: {ACCENT};
    }}

    /* ── 搜索框 ───────────────────────────────────────────────── */
    #SearchInput {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_MD}px;
        padding: 4px 10px;
        font-size: {FS_BODY}px;
        selection-background-color: {ACCENT_DIM};
    }}
    #SearchInput:focus {{
        border-color: {ACCENT};
        background-color: {BG_ELEVATED_HOVER};
    }}

    /* ── 正常模式顶部标签多选筛选条 ───────────────────────────── */
    #TagFilterBar {{
        background-color: {BG_CARD};
        border-bottom: 1px solid {BORDER_SUBTLE};
    }}
    #TagFilterAll, #TagFilterChip {{
        background-color: transparent;
        color: {TEXT_SECONDARY};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: 13px;
        padding: 5px 14px;
        min-height: 20px;
        font-size: {FS_BODY}px;
    }}
    #TagFilterAll:hover, #TagFilterChip:hover {{
        background-color: {BG_ELEVATED_HOVER};
        color: {TEXT_PRIMARY};
        border-color: {BORDER_STRONG};
    }}
    #TagFilterAll:checked, #TagFilterChip:checked {{
        background-color: {ACCENT_DIM};
        color: {TEXT_PRIMARY};
        border-color: {ACCENT};
        font-weight: 600;
    }}
    #TagFilterChip[focusTag="true"]:unchecked {{
        border-color: {WARN};
        color: {WARN};
    }}

    /* ── 新闻卡片 ─────────────────────────────────────────────── */
    {card_qss("NewsCard")}
    /* 未读：左侧一条强调色竖线，扫一眼就能定位"哪些还没看" */
    #NewsCard[unread="true"] {{
        border-left: 3px solid {ACCENT};
    }}
    /* 搜索命中当前项：整圈强调色 + 略微提亮 */
    #NewsCard[active="true"] {{
        border: 1px solid {ACCENT};
        background-color: {BG_CARD_HOVER};
    }}
    #NewsTime {{
        color: {TEXT_MUTED};
        font-size: {FS_CAPTION}px;
        font-family: {FONT_MONO};
    }}
    #NewsSource {{
        color: {TEXT_MUTED};
        font-size: {FS_CAPTION}px;
    }}
    #NewsBody {{
        background-color: transparent;
        border: none;
        color: {TEXT_PRIMARY};
        font-size: {FS_BODY}px;
        selection-background-color: {SELECTION_BG};
        selection-color: #ffffff;
    }}
    #NewsImageHint {{
        color: {ACCENT};
        font-size: {FS_SMALL}px;
    }}

    /* ── 价格卡片 ─────────────────────────────────────────────── */
    {card_qss("PriceCard")}
    /* 价格跳动时底色短暂闪烁，红涨绿跌，扫一眼就能看出哪个品种在动 */
    #PriceCard[flash="up"] {{
        background-color: rgba(240, 72, 72, 0.16);
        border-color: {UP};
    }}
    #PriceCard[flash="down"] {{
        background-color: rgba(31, 191, 117, 0.16);
        border-color: {DOWN};
    }}
    /* 长时间未收到新报价：细边框转警告色，配合折线虚线与「停滞」提示 */
    #PriceCard[stale="true"] {{
        border-color: rgba(240, 169, 59, 0.45);
    }}
    #PriceName {{
        color: {TEXT_SECONDARY};
        font-size: {FS_CAPTION}px;
        font-weight: 600;
    }}
    #PriceValue {{
        color: {TEXT_PRIMARY};
        font-size: {FS_PRICE}px;
        font-weight: 700;
        font-family: {FONT_MONO};
    }}
    #PriceChange {{
        font-size: {FS_CAPTION}px;
        font-weight: 600;
        font-family: {FONT_MONO};
    }}

    /* ── 品种详细图表窗口：紧凑低对比，不抢视线 ───────────────── */
    #PriceDetailDialog {{
        background-color: transparent;
    }}
    #PriceDetailRoot {{
        background-color: rgba(20, 22, 26, 0.94);
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_MD}px;
    }}
    #PriceDetailTitle {{
        color: {TEXT_SECONDARY};
        font-size: 11px;
        font-weight: 600;
    }}
    #PriceDetailPrice {{
        color: {TEXT_PRIMARY};
        font-size: 15px;
        font-weight: 700;
        font-family: {FONT_MONO};
    }}
    #PriceDetailChange {{
        font-size: 10px;
        font-weight: 600;
        font-family: {FONT_MONO};
    }}
    #PriceDetailStats {{
        color: {TEXT_MUTED};
        font-size: 9px;
        font-family: {FONT_MONO};
    }}
    #PriceDetailChart {{
        background-color: rgba(27, 30, 36, 0.55);
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
    }}

    /* ── 空态 / 错误态 ────────────────────────────────────────── */
    #EmptyHint {{
        color: {TEXT_MUTED};
        font-size: {FS_BODY}px;
    }}
    #ErrorHint {{
        color: {WARN};
        font-size: {FS_SMALL}px;
    }}

    /* ── 加载更早条（纯手动点击）────────────────────────────────── */
    #OlderBar {{
        background-color: {BG_CARD};
        border-top: 1px solid {BORDER_SUBTLE};
    }}
    #LoadOlderButton {{
        background-color: transparent;
        color: {TEXT_MUTED};
        border: none;
        border-radius: 0px;
        padding: 3px 10px;
        font-size: {FS_CAPTION}px;
    }}
    #LoadOlderButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        color: {TEXT_PRIMARY};
    }}
    #LoadOlderButton:disabled {{
        background-color: transparent;
        color: {TEXT_MUTED};
        border: none;
    }}

    /* ── 状态栏 ───────────────────────────────────────────────── */
    #StatusBar {{
        background-color: transparent;
        border-top: 1px solid {BORDER_SUBTLE};
    }}
    #StatusText {{
        color: {TEXT_MUTED};
        font-size: {FS_CAPTION}px;
    }}
    #StatusDot {{
        background-color: {FLAT};
        border-radius: 4px;
        min-width: 8px;
        max-width: 8px;
        min-height: 8px;
        max-height: 8px;
    }}
    #StatusDot[state="ok"]      {{ background-color: {DOWN}; }}
    #StatusDot[state="loading"] {{ background-color: {ACCENT}; }}
    #StatusDot[state="error"]   {{ background-color: {WARN}; }}
    #StatusDot[state="idle"]    {{ background-color: {FLAT}; }}

    /* ── 滚动条：细、无箭头、常驻轨道透明 ─────────────────────── */
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px 2px 2px 0px;
        border: none;
    }}
    QScrollBar::handle:vertical {{
        background: {BORDER_STRONG};
        min-height: 28px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {TEXT_MUTED};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
        border: none;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 0px 2px 2px 2px;
        border: none;
    }}
    QScrollBar::handle:horizontal {{
        background: {BORDER_STRONG};
        min-width: 28px;
        border-radius: 4px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {TEXT_MUTED};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
        border: none;
    }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
    }}
    #ScrollArea, #NewsViewport, #PriceViewport, #TagFilterScroll, #TagFilterViewport {{
        background-color: transparent;
        border: none;
    }}

    /* ── 菜单 ─────────────────────────────────────────────────── */
    QMenu {{
        background-color: {BG_ELEVATED};
        border: 1px solid {BORDER_STRONG};
        border-radius: {RADIUS_MD}px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 5px 22px 5px 10px;
        border-radius: {RADIUS_SM}px;
        color: {TEXT_PRIMARY};
    }}
    QMenu::item:selected {{
        background-color: {ACCENT_DIM};
    }}
    QMenu::item:disabled {{
        color: {TEXT_MUTED};
    }}
    QMenu::separator {{
        height: 1px;
        background: {BORDER_SUBTLE};
        margin: 4px 6px;
    }}

    /* ── 设置对话框 ───────────────────────────────────────────── */
    #SettingsDialog {{
        background-color: {BG_WINDOW};
        border: 1px solid {BORDER_SUBTLE};
    }}
    #SettingsTitle {{
        color: {TEXT_PRIMARY};
        font-size: 16px;
        font-weight: 700;
    }}
    #SettingsSubtitle {{
        color: {TEXT_MUTED};
        font-size: {FS_SMALL}px;
    }}
    #SettingsGroup {{
        background-color: {BG_CARD};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_LG}px;
    }}
    #SettingsGroupTitle {{
        color: {ACCENT};
        font-size: {FS_SMALL}px;
        font-weight: 700;
    }}
    #SettingsLabel {{
        color: {TEXT_PRIMARY};
        font-size: {FS_BODY}px;
    }}
    #SettingsCheck {{
        color: {TEXT_PRIMARY};
        font-size: {FS_BODY}px;
        spacing: 8px;
    }}
    #SettingsCheck::indicator {{
        width: 16px;
        height: 16px;
        border: 1px solid {BORDER_STRONG};
        border-radius: 3px;
        background-color: {BG_ELEVATED};
    }}
    #SettingsCheck::indicator:checked {{
        background-color: {ACCENT_DIM};
        border-color: {ACCENT};
    }}
    #SettingsHint {{
        color: {TEXT_MUTED};
        font-size: {FS_CAPTION}px;
    }}
    #SettingsSpin {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
        padding: 3px 8px;
        font-size: {FS_BODY}px;
        font-family: {FONT_MONO};
        min-height: 24px;
    }}
    #SettingsSpin:focus {{
        border-color: {ACCENT};
    }}
    #SettingsSpin::up-button, #SettingsSpin::down-button {{
        width: 0px;
        height: 0px;
        border: none;
    }}
    #SettingsList {{
        background-color: {BG_ELEVATED};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
        padding: 3px;
        font-size: {FS_BODY}px;
    }}
    #SettingsList::item {{
        padding: 3px 6px;
        border-radius: 3px;
    }}
    #SettingsList::item:selected {{
        background-color: {ACCENT_DIM};
        color: {TEXT_PRIMARY};
    }}
    #PrimaryButton {{
        background-color: {ACCENT_DIM};
        color: {TEXT_PRIMARY};
        border: 1px solid {ACCENT};
        border-radius: {RADIUS_SM}px;
        padding: 6px 22px;
        font-size: {FS_BODY}px;
        font-weight: 600;
    }}
    #PrimaryButton:hover {{
        background-color: {ACCENT};
        color: #0d1117;
    }}
    #PrimaryButton:pressed {{
        background-color: {ACCENT_DIM};
    }}

    /* ── 消息框（清空确认等）──────────────────────────────────── */
    QMessageBox {{
        background-color: {BG_WINDOW};
    }}
    QMessageBox QLabel {{
        color: {TEXT_PRIMARY};
        font-size: {FS_BODY}px;
    }}
    QMessageBox QPushButton {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_SUBTLE};
        border-radius: {RADIUS_SM}px;
        padding: 5px 18px;
        min-width: 64px;
        font-size: {FS_BODY}px;
    }}
    QMessageBox QPushButton:hover {{
        background-color: {BG_ELEVATED_HOVER};
        border-color: {BORDER_STRONG};
    }}
    QMessageBox QPushButton:default {{
        background-color: {ACCENT_DIM};
        border-color: {ACCENT};
    }}
    """


def price_color(change: float | None) -> str:
    """按涨跌幅取色：红涨绿跌，持平用灰。"""
    if change is None:
        return FLAT
    if change > 0:
        return UP
    if change < 0:
        return DOWN
    return FLAT
