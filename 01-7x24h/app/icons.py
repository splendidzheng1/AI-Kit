"""矢量图标。

旧实现用 PIL 画托盘图标，文字用默认位图字体，在 64px 画布上几乎糊成一团；
界面按钮则直接用 emoji（🔍 📋 🗑 ⟳），在不同 Windows 版本上字形和基线都不
一致，甚至可能显示成方块。

这里全部用 ``QPainter`` 在 ``QPixmap`` 上画矢量路径：任意 DPI 下都清晰，
颜色跟随主题令牌，不再依赖系统 emoji 字体。结果按 (名称, 颜色, 尺寸, 缩放比)
缓存，避免滚动时重复绘制。
"""

from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

from . import theme

DEFAULT_SIZE = 16


def _stroke(color: str, width: float = 1.6) -> QPen:
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


# ── 各图标绘制函数：p 为已设好画笔的 QPainter，s 为逻辑边长 ─────────── #
def _draw_refresh(p: QPainter, s: float) -> None:
    """环形箭头：立即抓取。"""
    p.drawArc(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64), 40 * 16, 280 * 16)
    tip = QPointF(s * 0.80, s * 0.32)
    path = QPainterPath(tip)
    path.lineTo(QPointF(s * 0.80, s * 0.13))
    path.moveTo(tip)
    path.lineTo(QPointF(s * 0.61, s * 0.32))
    p.drawPath(path)


def _draw_search(p: QPainter, s: float) -> None:
    """放大镜：搜索。"""
    p.drawEllipse(QRectF(s * 0.17, s * 0.15, s * 0.47, s * 0.47))
    p.drawLine(QPointF(s * 0.61, s * 0.61), QPointF(s * 0.84, s * 0.84))


def _draw_trash(p: QPainter, s: float) -> None:
    """垃圾桶：清空。"""
    # 桶盖与提手
    p.drawLine(QPointF(s * 0.14, s * 0.27), QPointF(s * 0.86, s * 0.27))
    p.drawLine(QPointF(s * 0.38, s * 0.27), QPointF(s * 0.38, s * 0.17))
    p.drawLine(QPointF(s * 0.38, s * 0.17), QPointF(s * 0.62, s * 0.17))
    p.drawLine(QPointF(s * 0.62, s * 0.17), QPointF(s * 0.62, s * 0.27))
    # 桶身
    p.drawLine(QPointF(s * 0.24, s * 0.27), QPointF(s * 0.29, s * 0.84))
    p.drawLine(QPointF(s * 0.29, s * 0.84), QPointF(s * 0.71, s * 0.84))
    p.drawLine(QPointF(s * 0.71, s * 0.84), QPointF(s * 0.76, s * 0.27))
    # 桶内竖纹
    p.drawLine(QPointF(s * 0.42, s * 0.40), QPointF(s * 0.42, s * 0.71))
    p.drawLine(QPointF(s * 0.58, s * 0.40), QPointF(s * 0.58, s * 0.71))


def _draw_mini(p: QPainter, s: float) -> None:
    """小窗：迷你模式。"""
    p.drawRoundedRect(QRectF(s * 0.12, s * 0.20, s * 0.76, s * 0.60),
                      s * 0.10, s * 0.10)
    p.drawLine(QPointF(s * 0.12, s * 0.36), QPointF(s * 0.88, s * 0.36))
    p.drawLine(QPointF(s * 0.12, s * 0.62), QPointF(s * 0.56, s * 0.62))


def _draw_settings(p: QPainter, s: float) -> None:
    """三条滑杆：设置。"""
    for row, (y, knob) in enumerate(((0.26, 0.66), (0.50, 0.34), (0.74, 0.56))):
        p.drawLine(QPointF(s * 0.14, s * y), QPointF(s * 0.86, s * y))
        p.drawEllipse(QRectF(s * knob - s * 0.09, s * y - s * 0.09,
                             s * 0.18, s * 0.18))


def _draw_close(p: QPainter, s: float) -> None:
    """叉：关闭。"""
    p.drawLine(QPointF(s * 0.24, s * 0.24), QPointF(s * 0.76, s * 0.76))
    p.drawLine(QPointF(s * 0.76, s * 0.24), QPointF(s * 0.24, s * 0.76))


def _draw_expand(p: QPainter, s: float) -> None:
    """放大 / 恢复：小窗方框 + 向右上外扩箭头。"""
    p.drawRoundedRect(QRectF(s * 0.14, s * 0.28, s * 0.56, s * 0.56),
                      s * 0.08, s * 0.08)
    p.drawLine(QPointF(s * 0.52, s * 0.12), QPointF(s * 0.88, s * 0.12))
    p.drawLine(QPointF(s * 0.88, s * 0.12), QPointF(s * 0.88, s * 0.48))
    p.drawLine(QPointF(s * 0.44, s * 0.56), QPointF(s * 0.86, s * 0.14))


def _draw_chevron_up(p: QPainter, s: float) -> None:
    p.drawLine(QPointF(s * 0.24, s * 0.62), QPointF(s * 0.50, s * 0.34))
    p.drawLine(QPointF(s * 0.50, s * 0.34), QPointF(s * 0.76, s * 0.62))


def _draw_chevron_down(p: QPainter, s: float) -> None:
    p.drawLine(QPointF(s * 0.24, s * 0.38), QPointF(s * 0.50, s * 0.66))
    p.drawLine(QPointF(s * 0.50, s * 0.66), QPointF(s * 0.76, s * 0.38))


def _draw_latest(p: QPainter, s: float) -> None:
    """跳到最新：竖线 + 双箭头。"""
    p.drawLine(QPointF(s * 0.20, s * 0.22), QPointF(s * 0.20, s * 0.78))
    for offset in (0.0, 0.22):
        p.drawLine(QPointF(s * (0.40 + offset), s * 0.26),
                   QPointF(s * (0.62 + offset), s * 0.50))
        p.drawLine(QPointF(s * (0.62 + offset), s * 0.50),
                   QPointF(s * (0.40 + offset), s * 0.74))


def _draw_chart(p: QPainter, s: float) -> None:
    """折线：实盘盯盘。"""
    path = QPainterPath(QPointF(s * 0.14, s * 0.70))
    path.lineTo(QPointF(s * 0.36, s * 0.46))
    path.lineTo(QPointF(s * 0.54, s * 0.60))
    path.lineTo(QPointF(s * 0.86, s * 0.24))
    p.drawPath(path)


def _draw_news(p: QPainter, s: float) -> None:
    """文稿：快讯。"""
    p.drawRoundedRect(QRectF(s * 0.16, s * 0.14, s * 0.68, s * 0.72),
                      s * 0.08, s * 0.08)
    for y in (0.34, 0.50, 0.66):
        p.drawLine(QPointF(s * 0.30, s * y), QPointF(s * 0.70, s * y))


_PAINTERS = {
    "refresh": _draw_refresh,
    "search": _draw_search,
    "trash": _draw_trash,
    "mini": _draw_mini,
    "settings": _draw_settings,
    "close": _draw_close,
    "expand": _draw_expand,
    "up": _draw_chevron_up,
    "down": _draw_chevron_down,
    "latest": _draw_latest,
    "chart": _draw_chart,
    "news": _draw_news,
}


@lru_cache(maxsize=256)
def pixmap(name: str, color: str = theme.TEXT_SECONDARY,
           size: int = DEFAULT_SIZE, ratio: float = 1.0) -> QPixmap:
    """按名称渲染图标位图。

    Args:
        name: ``_PAINTERS`` 中的键。
        color: 线条颜色（十六进制）。
        size: 逻辑边长（px）。
        ratio: 设备像素比。HiDPI 屏传 2.0 才能得到清晰结果。

    Raises:
        KeyError: 图标名不存在（属于编程错误，应当尽早暴露）。
    """
    draw = _PAINTERS[name]
    px = max(1, int(round(size * ratio)))
    canvas = QPixmap(px, px)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # 逻辑坐标系固定为 size×size，缩放交给变换矩阵，线宽随之等比变化
    if ratio != 1.0:
        painter.scale(ratio, ratio)
    painter.setPen(_stroke(color, width=max(1.2, size * 0.10)))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    draw(painter, float(size))
    painter.end()
    return canvas


def icon(name: str, color: str = theme.TEXT_SECONDARY,
         size: int = DEFAULT_SIZE, ratio: float = 1.0) -> QIcon:
    """按名称取 ``QIcon``。"""
    return QIcon(pixmap(name, color, size, ratio))


def app_icon(size: int = 64) -> QIcon:
    """应用/托盘图标：圆角底板 + 上升折线。

    不再依赖 Pillow，直接用 QPainter 画，任意 DPI 都清晰。
    """
    ratio = 2.0
    px = size * int(ratio)
    canvas = QPixmap(px, px)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(ratio, ratio)
    s = float(size)

    # 底板：强调色渐变感的圆角方块
    from PyQt6.QtGui import QLinearGradient
    gradient = QLinearGradient(0, 0, s, s)
    gradient.setColorAt(0.0, QColor("#2f7fd6"))
    gradient.setColorAt(1.0, QColor("#1c4f8f"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92),
                            s * 0.22, s * 0.22)

    # 折线：白色主笔 + 末端圆点，暗示"实时行情"
    pen = _stroke("#ffffff", width=s * 0.075)
    painter.setPen(pen)
    path = QPainterPath(QPointF(s * 0.20, s * 0.66))
    path.lineTo(QPointF(s * 0.38, s * 0.46))
    path.lineTo(QPointF(s * 0.54, s * 0.58))
    path.lineTo(QPointF(s * 0.78, s * 0.28))
    painter.drawPath(path)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(QRectF(s * 0.70, s * 0.20, s * 0.16, s * 0.16))
    painter.end()

    result = QIcon(canvas)
    result.addPixmap(canvas, QIcon.Mode.Disabled, QIcon.State.Off)
    return result
