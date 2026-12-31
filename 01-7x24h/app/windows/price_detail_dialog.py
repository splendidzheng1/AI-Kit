"""品种详细图表窗口。

点击迷你窗实盘卡片上的折线图后打开，用本地已采集的报价序列画出带时间轴、
价格轴、基线与极值统计的详细走势；行情继续到达时自动刷新，长时间无新报价
时显式标注「数据停滞」及最后更新时间，避免用户把静默冻结误认为程序卡死。

数据源与迷你窗一致（PriceCard.data_history），不额外请求第三方历史接口。
"""

from __future__ import annotations

import time
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QCursor, QFont, QLinearGradient, QPainter,
                         QPainterPath, QPen)
from PyQt6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import theme
from ..widgets.price_card import PriceCard

# 图表内边距（紧凑，左留给价格刻度，底留给时间刻度）
PAD_L, PAD_R, PAD_T, PAD_B = 50, 10, 10, 22


def _fmt_time(ts) -> str:
    if isinstance(ts, datetime):
        return ts.strftime("%H:%M:%S")
    text = str(ts or "")
    return text[-8:] if len(text) >= 8 else (text or "--")


class PriceDetailChart(QWidget):
    """详细折线图：价格轴 + 时间轴 + 基线 + 悬停十字线；滚轮缩放、按住左右平移。"""

    hover_changed = pyqtSignal()

    # 单屏展示点数与缩放上下限；滚轮缩小可见点数即放大，放大后即可拖动平移
    DEFAULT_VISIBLE_POINTS = 60
    MIN_VISIBLE_POINTS = 6
    MAX_VISIBLE_POINTS = 240
    ZOOM_STEP = 1.25

    def __init__(self, card: PriceCard, parent=None):
        super().__init__(parent)
        self.card = card
        self._history: list[tuple] = []
        self._stale = False
        self._hover_x: int | None = None
        self._visible_points = self.DEFAULT_VISIBLE_POINTS
        self._pan_offset = 0.0
        self._pan_init = False
        self._follow_latest = True
        self._panning = False
        self._pan_press_x = 0.0
        self._pan_start_offset = 0.0
        self.setObjectName("PriceDetailChart")
        self.setMinimumHeight(120)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.refresh()

    def refresh(self) -> None:
        old_len = len(self._history)
        old_stale = self._stale
        self._history = self.card.history()
        self._stale = self.card.is_stale
        if self._history:
            count = min(len(self._history), self._visible_points)
            max_start = max(0.0, len(self._history) - count)
            if not self._pan_init:
                self._pan_offset = max_start
                self._pan_init = True
            elif old_len != len(self._history):
                # 停在最新一屏时随新报价前进；已翻看历史或手动缩放时保持当前视窗
                if self._follow_latest:
                    self._pan_offset = max_start
                else:
                    self._pan_offset = min(self._pan_offset, max_start)
            self._pan_offset = max(0.0, min(max_start, self._pan_offset))
            self._follow_latest = self._pan_offset >= max_start - 0.5
        if (len(self._history) != old_len or self._stale != old_stale
                or self._hover_x is not None or self._panning):
            self.update()

    def _visible_slice(self) -> tuple[int, list[tuple]]:
        """返回当前可见区间的起始索引与数据切片。"""
        total = len(self._history)
        count = min(total, self._visible_points)
        max_start = max(0.0, float(total - count))
        self._pan_offset = max(0.0, min(max_start, self._pan_offset))
        self._follow_latest = self._pan_offset >= max_start - 0.5
        start = int(round(self._pan_offset))
        return start, self._history[start:start + count]

    def wheelEvent(self, event) -> None:
        """滚轮缩放：向上放大（显示更少点），向下缩小（显示更多点），以光标位置为锚点。"""
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta == 0 or not self._history:
            super().wheelEvent(event)
            return
        event.accept()
        _, visible = self._visible_slice()
        plot_w = max(1.0, self.width() - PAD_L - PAD_R)
        x = event.position().x()
        ratio = max(0.0, min(1.0, (x - PAD_L) / plot_w))
        anchor_idx = self._pan_offset + ratio * max(1, len(visible) - 1)

        # 以当前实际显示的点数为基准：历史不足默认一屏时，每次滚轮也能立刻看到变化
        old_count = len(visible)
        if delta > 0:
            new_count = max(self.MIN_VISIBLE_POINTS, int(old_count / self.ZOOM_STEP))
        else:
            new_count = min(self.MAX_VISIBLE_POINTS, int(old_count * self.ZOOM_STEP))
        if new_count == old_count:
            return
        self._visible_points = new_count
        count = min(len(self._history), self._visible_points)
        max_start = max(0.0, len(self._history) - count)
        self._pan_offset = max(0.0, min(
            max_start, anchor_idx - ratio * max(1, count - 1)))
        self._follow_latest = self._pan_offset >= max_start - 0.5
        self.update()
        if self._hover_x is not None:
            self.hover_changed.emit()

    def hovered_point(self) -> tuple | None:
        """当前十字线命中的 ``(ts, price, change)``；不在绘图区或未悬停时返回 None。"""
        if self._hover_x is None or self._panning:
            return None
        _, history = self._visible_slice()
        if len(history) < 2:
            return None
        w = self.width()
        plot_w = w - PAD_L - PAD_R
        if plot_w <= 0 or not (PAD_L <= self._hover_x <= w - PAD_R):
            return None
        ratio = (self._hover_x - PAD_L) / plot_w
        idx = max(0, min(len(history) - 1, round(ratio * (len(history) - 1))))
        return history[idx]

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._panning = True
            self._pan_press_x = event.position().x()
            self._pan_start_offset = self._pan_offset
            self._hover_x = None
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
            self.hover_changed.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            _, visible = self._visible_slice()
            plot_w = max(1.0, self.width() - PAD_L - PAD_R)
            step = plot_w / max(1, len(visible) - 1)
            dx = event.position().x() - self._pan_press_x
            # 向右拖看更早（减小起始索引），向左拖看更新；立即夹紧到合法区间
            self._pan_offset = self._pan_start_offset - dx / max(1.0, step)
            self._visible_slice()
            self.update()
            event.accept()
            return
        self._hover_x = event.position().toPoint().x()
        self.update()
        self.hover_changed.emit()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning and event.button() == Qt.MouseButton.LeftButton:
            self._panning = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.update()
            self.hover_changed.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_x = None
        self.update()
        self.hover_changed.emit()
        super().leaveEvent(event)

    def _color(self) -> QColor:
        if self._stale:
            return QColor(theme.WARN)
        if len(self._history) < 2:
            return QColor(theme.FLAT)
        first, last = self._history[0][1], self._history[-1][1]
        if last > first:
            return QColor(theme.UP)
        if last < first:
            return QColor(theme.DOWN)
        return QColor(theme.FLAT)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if w <= PAD_L + PAD_R + 10 or h <= PAD_T + PAD_B + 10:
            painter.end()
            return

        plot_w = w - PAD_L - PAD_R
        plot_h = h - PAD_T - PAD_B
        color = self._color()
        decimals = self.card.inst.get("decimals", 2)
        _, history = self._visible_slice()

        if len(history) < 2:
            painter.setPen(QColor(theme.TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "暂无足够报价数据，等待行情到达…")
            painter.end()
            return

        prices = [p for _, p, _ in history]
        pmin, pmax = min(prices), max(prices)
        if pmax <= pmin:
            span = max(abs(pmax) * 0.001, 0.01)
            pmin, pmax = pmin - span, pmax + span
        else:
            pad = (pmax - pmin) * 0.08
            pmin, pmax = pmin - pad, pmax + pad

        def to_xy(i: int, value: float) -> QPointF:
            x = PAD_L + (i / (len(history) - 1)) * plot_w
            y = PAD_T + plot_h - ((value - pmin) / (pmax - pmin)) * plot_h
            return QPointF(x, y)

        # 横向网格与价格刻度
        grid_pen = QPen(QColor(theme.BORDER_SUBTLE))
        grid_pen.setWidthF(1.0)
        font = QFont()
        font.setPointSizeF(7.5)
        painter.setFont(font)
        for k in range(5):
            y = PAD_T + plot_h * k / 4
            val = pmax - (pmax - pmin) * k / 4
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(PAD_L, y), QPointF(w - PAD_R, y))
            painter.setPen(QColor(theme.TEXT_MUTED))
            painter.drawText(QRectF(2, y - 7, PAD_L - 6, 14),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             f"{val:.{decimals}f}")

        # 基线（首点价格）
        base_y = to_xy(0, history[0][1]).y()
        base_pen = QPen(QColor(theme.BORDER_STRONG))
        base_pen.setWidthF(1.0)
        base_pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(base_pen)
        painter.drawLine(QPointF(PAD_L, base_y), QPointF(w - PAD_R, base_y))

        coords = [to_xy(i, p) for i, (_, p, _) in enumerate(history)]

        # 面积渐变
        area = QPainterPath(coords[0])
        for pt in coords[1:]:
            area.lineTo(pt)
        area.lineTo(QPointF(coords[-1].x(), PAD_T + plot_h))
        area.lineTo(QPointF(coords[0].x(), PAD_T + plot_h))
        area.closeSubpath()
        gradient = QLinearGradient(0, PAD_T, 0, PAD_T + plot_h)
        fill = QColor(color)
        fill.setAlpha(65 if not self._stale else 30)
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
        pen.setWidthF(1.8)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        if self._stale:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)

        # 末端圆点
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        end = coords[-1]
        painter.drawEllipse(QRectF(end.x() - 3.5, end.y() - 3.5, 7, 7))

        # 时间轴刻度（首 / 中 / 末）
        for idx in (0, len(history) // 2, len(history) - 1):
            align = (Qt.AlignmentFlag.AlignLeft if idx == 0 else
                     Qt.AlignmentFlag.AlignRight if idx == len(history) - 1 else
                     Qt.AlignmentFlag.AlignHCenter)
            if idx == 0:
                rect = QRectF(PAD_L - 8, PAD_T + plot_h + 3, 62, 16)
            elif idx == len(history) - 1:
                rect = QRectF(w - PAD_R - 62, PAD_T + plot_h + 3, 62, 16)
            else:
                rect = QRectF(coords[idx].x() - 36, PAD_T + plot_h + 3, 72, 16)
            painter.setPen(QColor(theme.TEXT_MUTED))
            painter.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter,
                             _fmt_time(history[idx][0]))

        # 悬停十字线与点位提示
        if self._hover_x is not None and PAD_L <= self._hover_x <= w - PAD_R:
            ratio = (self._hover_x - PAD_L) / plot_w
            idx = max(0, min(len(history) - 1, round(ratio * (len(history) - 1))))
            pt = coords[idx]
            ts, price, change = history[idx]
            cross_pen = QPen(QColor(theme.BORDER_STRONG))
            cross_pen.setWidthF(1.0)
            cross_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(cross_pen)
            painter.drawLine(QPointF(pt.x(), PAD_T), QPointF(pt.x(), PAD_T + plot_h))
            painter.drawLine(QPointF(PAD_L, pt.y()), QPointF(w - PAD_R, pt.y()))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(pt.x() - 3, pt.y() - 3, 6, 6))

            label = f"{_fmt_time(ts)}  {price:.{decimals}f}"
            if change is not None:
                label += f"  ({change:+.2f}%)"
            tip_font = QFont()
            tip_font.setPointSizeF(7.5)
            painter.setFont(tip_font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(label) + 10
            tx = min(max(PAD_L, pt.x() + 6), w - PAD_R - tw)
            ty = max(PAD_T + 1, pt.y() - 20)
            painter.setPen(QColor(theme.BORDER_STRONG))
            painter.setBrush(QColor(theme.BG_ELEVATED))
            painter.drawRoundedRect(QRectF(tx, ty, tw, 17), 3, 3)
            painter.setPen(QColor(theme.TEXT_PRIMARY))
            painter.drawText(QRectF(tx + 5, ty, tw - 10, 17),
                             Qt.AlignmentFlag.AlignVCenter, label)

        # 停滞提示
        if self._stale:
            last_str = _fmt_time(history[-1][0])
            painter.setFont(font)
            painter.setPen(QColor(theme.WARN))
            painter.drawText(QRectF(PAD_L, PAD_T, plot_w, 18),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                             f"数据停滞 · 最后更新 {last_str} · 图形保留最后值")

        painter.end()


class PriceDetailDialog(QDialog):
    """固定浮层的详细图表（无边框、无图标、无关闭按钮、窗口不可拖动）。

    鼠标悬停即显示，移出范围自动收起并返回原视图，不关闭迷你窗与主窗口。
    图表内滚轮缩放、按住左右平移历史点位，窗口本身保持不动；随新报价自动刷新。
    """

    # 打开后给鼠标一点宽限期，避免刚 show 出来、事件尚未稳定就误关
    HOVER_GRACE_MS = 250
    HOVER_POLL_MS = 80

    def __init__(self, card: PriceCard, parent=None):
        super().__init__(parent)
        self.card = card
        self._shown_at = time.monotonic()
        self.setObjectName("PriceDetailDialog")
        self.setWindowTitle(f"{card.inst['name']} · 详细图表")
        self.setWindowFlags(Qt.WindowType.Tool
                            | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(420, 250)
        self.setMinimumSize(340, 200)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        root = QFrame()
        root.setObjectName("PriceDetailRoot")
        self.root = root
        outer.addWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(3)

        # ① 头部：名称 / 最新价 / 涨跌幅（无关闭按钮、无图标）
        header = QHBoxLayout()
        header.setSpacing(6)
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("PriceDetailTitle")
        header.addWidget(self.lbl_title)
        header.addStretch(1)
        self.lbl_price = QLabel("--")
        self.lbl_price.setObjectName("PriceDetailPrice")
        header.addWidget(self.lbl_price)
        self.lbl_change = QLabel("--")
        self.lbl_change.setObjectName("PriceDetailChange")
        header.addWidget(self.lbl_change)
        layout.addLayout(header)

        # ② 统计行
        self.lbl_stats = QLabel()
        self.lbl_stats.setObjectName("PriceDetailStats")
        layout.addWidget(self.lbl_stats)

        # ③ 详细图表
        self.chart = PriceDetailChart(card, root)
        self.chart.hover_changed.connect(self._update_header)
        layout.addWidget(self.chart, 1)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(1000)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start()
        self.refresh()

        # 鼠标离开组件即关闭
        self._hover_poll = QTimer(self)
        self._hover_poll.setInterval(self.HOVER_POLL_MS)
        self._hover_poll.timeout.connect(self._poll_hover)
        self._hover_poll.start()

    def _poll_hover(self) -> None:
        if not self.isVisible() or self.chart._panning:
            return
        if (time.monotonic() - self._shown_at) * 1000 < self.HOVER_GRACE_MS:
            return
        if not self.frameGeometry().contains(QCursor.pos()):
            self.close()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._shown_at = time.monotonic()

    def enterEvent(self, event) -> None:
        # 浮窗为 Tool 窗口，进入时激活一次，保证滚轮与拖动事件稳定投递到图表
        if self.isVisible():
            self.activateWindow()
        super().enterEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def _update_header(self) -> None:
        """右上角价格/涨跌幅：悬停十字线时跟选中点位走，否则显示最新报价。"""
        decimals = self.card.inst.get("decimals", 2)
        pt = self.chart.hovered_point()
        if pt is not None:
            price, change = pt[1], pt[2]
        else:
            price, change = self.card._last_price, self.card._last_change
        if price is not None:
            self.lbl_price.setText(f"{price:.{decimals}f}")
        else:
            self.lbl_price.setText("--")
        if change is None:
            self.lbl_change.setText("--")
            self.lbl_change.setStyleSheet(f"color: {theme.FLAT};")
        else:
            sign = "+" if change > 0 else ""
            self.lbl_change.setText(f"{sign}{change:.2f}%")
            self.lbl_change.setStyleSheet(f"color: {theme.price_color(change)};")

    def refresh(self) -> None:
        decimals = self.card.inst.get("decimals", 2)
        history = self.card.history()
        self.lbl_title.setText(self.card.inst["name"])
        self.chart.refresh()
        self._update_header()

        if history:
            prices = [p for _, p, _ in history]
            high, low = max(prices), min(prices)
            last_str = _fmt_time(history[-1][0])
        else:
            high = low = 0.0
            last_str = "--"
        state = "数据停滞" if self.card.is_stale else "实时"
        self.lbl_stats.setText(
            f"最高 {high:.{decimals}f}   最低 {low:.{decimals}f}   "
            f"采样 {len(history)} 点   最后更新 {last_str}   [{state}]"
        )

    def closeEvent(self, event) -> None:
        self._refresh_timer.stop()
        self._hover_poll.stop()
        super().closeEvent(event)
