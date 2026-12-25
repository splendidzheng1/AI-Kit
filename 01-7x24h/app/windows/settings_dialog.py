"""设置对话框。

旧版是固定 420×600 的表单，每行「标签 + 数字框 + 自绘 −/+ 按钮」，问题：

- **窗口不能缩放也不能滚动**。小屏幕上内容会被裁掉，且各组挤在一起，
  分不清哪些属于新闻、哪些属于盯盘。
- **−/+ 按钮是自绘的**，和 QSpinBox 的取值范围、步进耦合在闭包里，
  想改步进得同时改三处。

现在按「新闻 / 盯盘 / 卡片顺序」分组，每组一张卡片；数字框保留原生上下
箭头（比自绘按钮更省空间也更符合直觉），整个内容区可滚动。属性名保持
不变（``spin_max_cards`` 等），既有调用方无需调整。
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import (QAbstractSpinBox, QCheckBox, QDialog,
                             QDoubleSpinBox, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPushButton,
                             QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import theme
from ..config import AppConfig
from ..models import INST_BY_CODE, INSTRUMENTS
from ..widgets.buttons import IconButton
from ..widgets.common import set_prop


class SettingsDialog(QDialog):
    """模态设置对话框。点击「确定」后由 ``apply_settings()`` 落盘并生效。

    与主窗口一致采用**无原生标题栏**形态：Windows 原生标题栏即使 ``QIcon``
    为空也会强行画一个默认图标，无法单独去掉；这里用自绘头部（标题 + 副标题 +
    右上角关闭按钮）彻底消除左上角图标，并支持按住头部拖动窗口。
    """

    def __init__(self, parent=None, config: AppConfig | None = None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setObjectName("SettingsDialog")
        self.setWindowFlags(
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
        )
        self.main_window = parent
        self._config = config or AppConfig.load()
        self._drag_offset: QPoint | None = None

        # 宽度按内容真实 sizeHint 兜底（单行说明文字不换行，窄了会被裁掉）：
        # 内容为胶囊卡片 + 左右内边距 + 数字框，实测需要约 530px，
        # 加上滚动条与边框余量取 620，保证「打开就显示全部」。
        self.setMinimumSize(560, 420)
        self.resize(620, 700)
        self._setup_ui()
        self._fit_width_to_content()

    def _fit_width_to_content(self) -> None:
        """按内容实际宽度校正窗口宽度，避免说明文字被右侧裁切。"""
        content = self.findChild(QWidget, "SettingsContent")
        if content is None:
            return
        self.ensurePolished()
        content.ensurePolished()
        needed = content.sizeHint().width() + 60  # 左右内边距 + 滚动条 + 边框余量
        if needed > self.width():
            self.resize(needed, self.height())

    # ── 头部拖动 ────────────────────────────────────────────────── #
    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and hasattr(self, "_header")
                and self._header.geometry().contains(event.position().toPoint())):
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    # ── 构建 ────────────────────────────────────────────────────── #
    def _setup_ui(self) -> None:
        cfg = self._config
        ranges = AppConfig.RANGES

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 自绘头部（无图标），右上角关闭
        header = QWidget()
        self._header = header
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(20, 14, 12, 10)
        header_row.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title = QLabel("设置")
        title.setObjectName("SettingsTitle")
        title_col.addWidget(title)
        subtitle = QLabel("修改后点击「确定」立即生效，并保存到下次启动")
        subtitle.setObjectName("SettingsSubtitle")
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        self.btn_close = IconButton("close", "关闭设置", danger=True)
        self.btn_close.clicked.connect(self.reject)
        header_row.addWidget(self.btn_close, 0, Qt.AlignmentFlag.AlignTop)
        outer.addWidget(header)

        # 可滚动内容区
        scroll = QScrollArea()
        scroll.setObjectName("ScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameStyle(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("SettingsContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(20, 4, 20, 12)
        body.setSpacing(12)

        # ── 分组：新闻 ──
        group_news = self._make_group("新闻")
        self.spin_max_cards = self._make_spin(
            ranges["max_cards"], cfg.max_cards, step=10, suffix=" 条"
        )
        group_news.layout().addLayout(self._make_row(
            "历史保留条数", "超出后自动丢弃最旧的快讯", self.spin_max_cards
        ))
        self.spin_interval = self._make_spin(
            ranges["fetch_interval"], cfg.fetch_interval, step=30, suffix=" 秒"
        )
        group_news.layout().addLayout(self._make_row(
            "自动抓取间隔", "越短越及时，但请求更频繁", self.spin_interval
        ))
        self.spin_opacity = self._make_double_spin(
            ranges["mini_opacity"], cfg.mini_opacity, step=0.1
        )
        group_news.layout().addLayout(self._make_row(
            "迷你窗透明度", "平时生效，鼠标悬停或有焦点时始终不透明；0 也只会很淡，不会隐形",
            self.spin_opacity
        ))
        self.check_focus_only = QCheckBox("只显示焦点快讯")
        self.check_focus_only.setObjectName("SettingsCheck")
        self.check_focus_only.setChecked(bool(cfg.focus_only))
        focus_hint = QLabel("默认开启；也可在标题栏或迷你窗一键切换")
        focus_hint.setObjectName("SettingsHint")
        focus_col = QVBoxLayout()
        focus_col.setSpacing(1)
        focus_col.addWidget(self.check_focus_only)
        focus_col.addWidget(focus_hint)
        group_news.layout().addLayout(focus_col)
        body.addWidget(group_news)

        # ── 分组：盯盘 ──
        group_price = self._make_group("实盘盯盘")
        self.spin_price_interval = self._make_spin(
            ranges["price_interval"], cfg.price_interval, step=1, suffix=" 秒"
        )
        group_price.layout().addLayout(self._make_row(
            "行情刷新间隔", "9 个品种合并为一次请求", self.spin_price_interval
        ))
        self.spin_price_nodes = self._make_spin(
            ranges["price_node_count"], cfg.price_node_count, step=5, suffix=" 点"
        )
        group_price.layout().addLayout(self._make_row(
            "折线图节点数", "每个品种保留多少个采样点", self.spin_price_nodes
        ))
        body.addWidget(group_price)

        # ── 分组：卡片顺序 ──
        group_order = self._make_group("卡片排列顺序")
        hint = QLabel("选中一项后用右侧按钮上下移动；实盘视图按此顺序从左到右排列")
        hint.setObjectName("SettingsHint")
        hint.setWordWrap(True)
        group_order.layout().addWidget(hint)

        order_row = QHBoxLayout()
        order_row.setSpacing(8)

        self.list_order = QListWidget()
        self.list_order.setObjectName("SettingsList")
        self.list_order.setMinimumHeight(180)
        for code in cfg.price_card_order:
            inst = INST_BY_CODE.get(code)
            if inst is None:
                continue
            item = QListWidgetItem(inst["name"])
            item.setData(Qt.ItemDataRole.UserRole, code)
            self.list_order.addItem(item)
        order_row.addWidget(self.list_order, 1)

        order_btns = QVBoxLayout()
        order_btns.setSpacing(4)
        self.btn_order_up = IconButton("up", "上移", size=30)
        self.btn_order_up.clicked.connect(lambda: self._move_card_item(-1))
        order_btns.addWidget(self.btn_order_up)
        self.btn_order_down = IconButton("down", "下移", size=30)
        self.btn_order_down.clicked.connect(lambda: self._move_card_item(1))
        order_btns.addWidget(self.btn_order_down)
        order_btns.addStretch(1)
        order_row.addLayout(order_btns)

        group_order.layout().addLayout(order_row)
        body.addWidget(group_order)

        body.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # 底部按钮
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 10, 20, 14)
        footer_layout.addStretch(1)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("TextButton")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        footer_layout.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("确定")
        self.btn_ok.setObjectName("PrimaryButton")
        self.btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        footer_layout.addWidget(self.btn_ok)

        outer.addWidget(footer)

    # ── 构件工厂 ────────────────────────────────────────────────── #
    def _make_group(self, title: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("SettingsGroup")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        label = QLabel(title)
        label.setObjectName("SettingsGroupTitle")
        layout.addWidget(label)
        return frame

    def _make_row(self, label_text: str, hint_text: str, spin: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        label = QLabel(label_text)
        label.setObjectName("SettingsLabel")
        text_col.addWidget(label)
        if hint_text:
            hint = QLabel(hint_text)
            hint.setObjectName("SettingsHint")
            text_col.addWidget(hint)
        row.addLayout(text_col, 1)

        row.addWidget(spin, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _make_spin(self, bounds: tuple[int, int], value: int,
                   step: int = 1, suffix: str = "") -> QSpinBox:
        spin = QSpinBox()
        spin.setObjectName("SettingsSpin")
        spin.setRange(*bounds)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.setFixedWidth(110)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        if suffix:
            spin.setSuffix(suffix)
        return spin

    def _make_double_spin(self, bounds: tuple[float, float], value: float,
                          step: float = 0.1) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setObjectName("SettingsSpin")
        spin.setRange(*bounds)
        spin.setSingleStep(step)
        spin.setDecimals(1)
        spin.setValue(value)
        spin.setFixedWidth(110)
        spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        return spin

    # ── 交互 ────────────────────────────────────────────────────── #
    def _move_card_item(self, direction: int) -> None:
        """把选中的卡片顺序项上移（-1）或下移（+1）。"""
        row = self.list_order.currentRow()
        if row < 0:
            return
        new_row = row + direction
        if not (0 <= new_row < self.list_order.count()):
            return
        item = self.list_order.takeItem(row)
        self.list_order.insertItem(new_row, item)
        self.list_order.setCurrentRow(new_row)

    # ── 落盘 ────────────────────────────────────────────────────── #
    def collected_config(self) -> AppConfig:
        """把界面上的值收成一份已过校验的配置。"""
        order = [
            self.list_order.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list_order.count())
        ]
        return self._config.replace(
            max_cards=self.spin_max_cards.value(),
            mini_opacity=self.spin_opacity.value(),
            fetch_interval=self.spin_interval.value(),
            price_interval=self.spin_price_interval.value(),
            price_node_count=self.spin_price_nodes.value(),
            price_card_order=order,
            focus_only=self.check_focus_only.isChecked(),
        )

    def apply_settings(self) -> AppConfig:
        """保存配置并立即应用到主窗口。

        Returns:
            生效后的配置对象。
        """
        new_config = self.collected_config()
        new_config.save()

        mw = self.main_window
        if mw is not None and hasattr(mw, "apply_config"):
            mw.apply_config(new_config)
        return new_config
