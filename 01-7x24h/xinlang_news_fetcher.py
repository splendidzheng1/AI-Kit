#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""新浪财经 7×24 快讯 —— 桌面悬浮窗。

这是 **入口与兼容门面**。真正的实现已拆分到 ``app/`` 包中：

============================  ==========================================
模块                          职责
============================  ==========================================
``app.theme``                 设计令牌 + 全局样式表（全应用只挂一份 QSS）
``app.config``                配置读写与边界校验
``app.logging_setup``         滚动日志
``app.models``                新闻 / 行情解析（纯函数，可单测）
``app.net``                   HTTP 层（连接复用、重试、退避）
``app.workers``               后台抓取线程
``app.icons``                 QPainter 矢量图标
``app.widgets``               卡片、虚拟列表、标题栏、状态栏
``app.windows``               主窗口 / 迷你窗 / 设置对话框
============================  ==========================================

本文件保留旧版的全部公开符号（类名、模块级常量、``main()``），因此
PyInstaller 打包配置与既有调用方无需改动即可继续工作。

运行::

    python xinlang_news_fetcher.py

快捷键：

- ``Shift+Space``  全局显隐（可在源码顶部 ``GLOBAL_HOTKEY`` 修改）
- ``Ctrl+F``       搜索
- ``Ctrl+R``       立即抓取
- ``Ctrl+M``       迷你模式
- ``Ctrl+,``       设置
- ``Ctrl+Shift+F`` 仅焦点 / 全部快讯切换（默认仅焦点）
- ``↑/↓/PgUp/PgDn/Home/End``  列表滚动
"""

from __future__ import annotations

import logging
import sys
import tempfile
from pathlib import Path

# ── 兼容门面：旧版公开符号全部从这里再导出 ────────────────────────── #
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: F401

from app import theme
from app.config import APP_NAME, ORG_NAME, AppConfig  # noqa: F401
from app.logging_setup import setup_logging
from app.models import (INST_BY_CODE, INSTRUMENTS,  # noqa: F401
                        FeedParseError, normalize_news, parse_feed, parse_hq)
from app.net import NetworkError, NewsClient, PriceClient  # noqa: F401
from app.widgets import (AutoHeightTextEdit, HorizontalWheelScrollArea,  # noqa: F401
                         IconButton, NewsCard, PriceCard, SparklineWidget,
                         StatusBar, TextButton, TitleBar, VirtualNewsList)
from app.windows import MainWindow, MiniNewsWindow, SettingsDialog  # noqa: F401
from app.workers import (MANUAL_FETCH_MIN_GAP, NewsFetcherThread,  # noqa: F401
                         PriceFetcherThread)

log = logging.getLogger(__name__)

# 全局快捷键。改这里即可。
GLOBAL_HOTKEY = "shift+space"
# 迷你窗默认透明度（0 = 鼠标移开即完全隐形，移上去才显形）。
MINI_MODE_DEFAULT_OPACITY = 0.0

__all__ = [
    "MainWindow",
    "MiniNewsWindow",
    "SettingsDialog",
    "NewsCard",
    "PriceCard",
    "SparklineWidget",
    "AutoHeightTextEdit",
    "HorizontalWheelScrollArea",
    "VirtualNewsList",
    "TitleBar",
    "StatusBar",
    "IconButton",
    "TextButton",
    "NewsFetcherThread",
    "PriceFetcherThread",
    "NewsClient",
    "PriceClient",
    "AppConfig",
    "INSTRUMENTS",
    "INST_BY_CODE",
    "FeedParseError",
    "NetworkError",
    "normalize_news",
    "parse_feed",
    "parse_hq",
    "GLOBAL_HOTKEY",
    "MANUAL_FETCH_MIN_GAP",
    "MINI_MODE_DEFAULT_OPACITY",
    "main",
]


def _install_excepthook() -> None:
    """把未捕获异常写进日志，而不是让窗口模式的进程静默消失。"""
    import threading

    def handle(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        log.critical("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = handle

    def handle_thread(args):
        log.critical("后台线程未捕获异常",
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    if hasattr(threading, "excepthook"):
        threading.excepthook = handle_thread


def _acquire_single_instance_lock():
    """保证同一时刻只有一个实例。

    旧版允许重复启动：两个实例会各自注册 ``Shift+Space`` 全局热键、各自占一个
    托盘图标，热键行为变得不可预测。这里用 ``QLockFile`` 挡住第二个实例。

    Returns:
        拿到锁返回锁对象（需保持引用）；已有实例在运行返回 ``None``。
    """
    from PyQt6.QtCore import QLockFile

    lock_path = Path(tempfile.gettempdir()) / "ai-kit-xinlangnews.lock"
    lock = QLockFile(str(lock_path))
    lock.setStaleLockTime(0)
    if lock.tryLock(100):
        return lock
    log.info("检测到已有实例在运行，本次启动取消")
    return None


def main() -> int:
    """应用入口。"""
    setup_logging()
    _install_excepthook()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # 托盘应用：关掉窗口不等于退出
    app.setOrganizationName(ORG_NAME)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")               # 统一控件观感，避免平台原生主题跑偏
    app.setStyleSheet(theme.build_global_qss())

    lock = _acquire_single_instance_lock()
    if lock is None:
        QMessageBox.information(
            None, APP_NAME,
            "已经在运行了。\n\n请查看系统托盘，或按 Shift+Space 唤出窗口。",
        )
        return 0

    window = MainWindow()
    window.show()

    if not window._global_hotkey_active:
        log.warning("全局热键不可用：%s", window._hotkey_error)
        window.status_bar.set_state(
            "error", f"全局热键 {GLOBAL_HOTKEY} 不可用（可能被安全软件拦截）"
        )

    try:
        return app.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
