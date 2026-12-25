"""价格卡片与迷你折线图。

相比旧实现的改进：

- **折线图**。旧版只有一条 1.5px 折线，看不出基线与波动幅度。现在加了
  面积渐变、基线虚线（首点）、末端圆点，并在数据不足时给出占位提示，
  不再是"一片空白"。
- **价格不抖**。旧版每次轮询都重设文本与样式表；现在值没变就跳过刷新，
  且数字用等宽字体，跳动时不会左右抖。
- **历史有界**。旧版 ``data_history`` 无限增长，5 秒一条、一天就是 1.7 万条
  × 9 个品种。现在按节点数保留固定窗口。
- **变化反馈**。价格跳动时卡片底色短暂闪烁（红涨绿跌），扫一眼就知道哪个
  品种在动。
"""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import theme
from .common import dpr, set_prop

# 历史保留窗口下限：即便用户把节点数调得很小，也留够数据避免折线突然消失。
MIN_HISTORY = 120
# 价格跳动闪烁的持续时间（毫秒）。
FLASH_MS = 550


class SparklineWidget(QWidget):
    """迷你折线图：涨红跌绿，带面积渐变与基线。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._points: list[float] = []
        self.setMinimumHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_points(self, points) -> None:
        new_points = list(points) if points else []
        if new_points == self._points:
            return  # 值没变就不重绘
        self._points = new_points
        self.update()

    def points(self) -> list[float]:
        return list(self._points)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            painter.end()
            return

        points = self._points
        if len(points) < 2:
            # 数据不足时画一条基线占位，而不是留白
            pen = QPen(QColor(theme.BORDER_STRONG))
            pen.setWidthF(1.0)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(2, h / 2), QPointF(w - 2, h / 2))
            painter.end()
            return

        pmin, pmax = min(points), max(points)
        prange = pmax - pmin
        if prange <= 0:
            prange = 1.0

        # 涨红跌绿（中国市场惯例）；首尾相等视为持平
        if points[-1] > points[0]:
            color = QColor(theme.UP)
        elif points[-1] < points[0]:
            color = QColor(theme.DOWN)
        else:
            color = QColor(theme.FLAT)

        pad = 3.0
        usable_h = max(1.0, h - 2 * pad)
        n = len(points)

        def to_xy(i: int, value: float) -> QPointF:
            x = (i / (n - 1)) * (w - 2) + 1
            y = h - pad - ((value - pmin) / prange) * usable_h
            return QPointF(x, y)

        coords = [to_xy(i, v) for i, v in enumerate(points)]

        # 基线：首点高度，提示"相对起点涨了多少"
        base_y = coords[0].y()
        base_pen = QPen(QColor(theme.BORDER_STRONG))
        base_pen.setWidthF(1.0)
        base_pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(base_pen)
        painter.drawLine(QPointF(1, base_y), QPointF(w - 1, base_y))

        # 面积渐变
        area = QPainterPath(coords[0])
        for pt in coords[1:]:
            area.lineTo(pt)
        area.lineTo(QPointF(coords[-1].x(), h))
        area.lineTo(QPointF(coords[0].x(), h))
        area.closeSubpath()

        gradient = QLinearGradient(0, 0, 0, h)
        fill = QColor(color)
        fill.setAlpha(70)
        gradient.setColorAt(0.0, fill)
        fill.setAlpha(0)
        gradient.setColorAt(1.0, fill)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(area)

        # 折线
        line = QPainterPath(coords[0])
        for pt in coords[1:]:
            line.lineTo(pt)
        pen = QPen(color)
        pen.setWidthF(1.6)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)

        # 末端圆点：标出"当前价"所在位置
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        radius = 2.4
        end = coords[-1]
        painter.drawEllipse(QRectF(end.x() - radius, end.y() - radius,
                                   radius * 2, radius * 2))
        painter.end()


class PriceCard(QFrame):
    """单个品种卡片：名称 + 涨跌幅 / 价格 / 折线图。"""

    def __init__(self, inst: dict, node_count: int = 30, parent=None):
        super().__init__(parent)
        self.inst = inst
        self.node_count = node_count
        # [(timestamp, price, change_pct), ...]，只保留固定窗口
        self.data_history: list[tuple] = []
        self._last_price: float | None = None
        self._last_change: float | None = None

        self.setObjectName("PriceCard")
        self.setFixedHeight(96)
        self.setMinimumWidth(134)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(2)

        # ① 名称（左）+ 涨跌幅（右）
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        self.lbl_name = QLabel(inst["name"])
        self.lbl_name.setObjectName("PriceName")
        top.addWidget(self.lbl_name)
        top.addStretch(1)

        self.lbl_change = QLabel("--")
        self.lbl_change.setObjectName("PriceChange")
        self.lbl_change.setStyleSheet(f"color: {theme.FLAT};")
        top.addWidget(self.lbl_change)
        layout.addLayout(top)

        # ② 价格
        self.lbl_price = QLabel("--")
        self.lbl_price.setObjectName("PriceValue")
        self.lbl_price.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_price)

        # ③ 折线图
        self.spark = SparklineWidget()
        layout.addWidget(self.spark, 1)

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._clear_flash)

    # ── 更新 ────────────────────────────────────────────────────── #
    def update_price(self, data: dict) -> None:
        """接收一轮新报价。值未变化时跳过重绘。"""
        price = data.get("price")
        change = data.get("change_pct")
        ts = data.get("timestamp") or datetime.now()

        if price is None:
            return  # 无报价（停牌/未开盘），保留上一帧画面

        # 外汇无涨跌幅字段 → 相对历史首点自算
        if change is None and self.data_history:
            first_price = self.data_history[0][1]
            if first_price:
                change = (price - first_price) / first_price * 100

        unchanged = (price == self._last_price and change == self._last_change)

        if not unchanged:
            decimals = self.inst.get("decimals", 2)
            self.lbl_price.setText(f"{price:.{decimals}f}")
            self._apply_change(change)
            self._flash(price)

        self._last_price = price
        self._last_change = change

        self.data_history.append((ts, price, change))
        self._trim_history()

        if not unchanged:
            recent = [p for _, p, _ in self.data_history[-self.node_count:] if p is not None]
            self.spark.set_points(recent)

    def _apply_change(self, change: float | None) -> None:
        if change is None:
            self.lbl_change.setText("--")
            self.lbl_change.setStyleSheet(f"color: {theme.FLAT};")
            return
        sign = "+" if change > 0 else ""
        self.lbl_change.setText(f"{sign}{change:.2f}%")
        self.lbl_change.setStyleSheet(f"color: {theme.price_color(change)};")

    def _trim_history(self) -> None:
        cap = max(MIN_HISTORY, self.node_count * 2)
        if len(self.data_history) > cap:
            del self.data_history[: len(self.data_history) - cap]

    def _flash(self, price: float) -> None:
        """价格变化时底色短暂闪烁，红涨绿跌。"""
        if not self.data_history:
            return
        prev = self.data_history[-1][1]
        if prev is None or price == prev:
            return
        direction = "up" if price > prev else "down"
        set_prop(self, "flash", direction)
        self._flash_timer.start(FLASH_MS)

    def _clear_flash(self) -> None:
        set_prop(self, "flash", "")

    # ── 设置 ────────────────────────────────────────────────────── #
    def set_node_count(self, n: int) -> None:
        self.node_count = max(2, int(n))
        self._trim_history()
        recent = [p for _, p, _ in self.data_history[-self.node_count:] if p is not None]
        self.spark.set_points(recent)
