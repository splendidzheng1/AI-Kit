"""主窗口。

结构（自上而下）：标题栏 → 搜索条（可折叠）→ 标签多选筛选条 → 虚拟新闻列表 → 「加载更早」条 → 状态栏。

相比旧实现的关键变化：

- **列表虚拟化**。用 :class:`VirtualNewsList` 取代「每条新闻一个控件」，
  1000 条历史也只渲染十几个控件，滚动与搜索都不再卡。
- **状态可见**。新增状态栏：连接状态圆点、上次更新时间、新增条数、总数与
  未读数。断网时会明确显示原因，而不是像旧版那样安静地显示"暂无新闻"。
- **搜索即时化**。旧版必须按回车才搜，且遍历所有控件切换高亮；现在输入即
  防抖搜索，匹配走数据层，未渲染的条目也能命中。
- **按钮不再硬摆**。4 个悬浮按钮从绝对坐标改成标题栏的一部分。
- **异常不再静默**。线程里的失败通过 ``fetch_failed`` 传到界面。
"""

from __future__ import annotations

import ctypes
import logging
import sys
import time
import webbrowser
from datetime import datetime

from PyQt6.QtCore import QEvent, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCursor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel,
                             QLineEdit, QMainWindow, QMenu, QMessageBox,
                             QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import icons, models, theme
from ..config import APP_NAME, ORG_NAME, AppConfig
from ..net import DEFAULT_PAGE_SIZE
from ..widgets.buttons import IconButton, TextButton
from ..widgets.tag_filter_bar import TagFilterBar
from ..widgets.titlebar import StatusBar, TitleBar
from ..widgets.virtual_list import VirtualNewsList
from ..workers import OlderNewsLoaderThread, NewsFetcherThread, PriceFetcherThread
from .mini_window import MiniNewsWindow
from .settings_dialog import SettingsDialog

log = logging.getLogger(__name__)

# 全局快捷键。可在这里直接改。
GLOBAL_HOTKEY = "shift+space"
# 搜索输入防抖时长（毫秒）。
SEARCH_DEBOUNCE_MS = 220
# 手动抓取按钮的兜底恢复时间（毫秒）：万一线程没回调也别一直灰着。
FETCH_BUSY_TIMEOUT_MS = 20000
# 「加载更早」悬浮条高度；虚拟列表尾部预留同高留白，保证最后一条不被遮挡。
OLDER_BAR_H = 30
# 主窗口空闲（仅鼠标不在窗口上）时的透明度。0.45 足够看清内容，又不会在
# 别人屏幕上成为焦点；鼠标移上去立刻恢复 1.0。
IDLE_OPACITY = 0.45
# 悬停兜底轮询间隔（毫秒）。与迷你窗保持一致。
HOVER_POLL_MS = 150


class MainWindow(QMainWindow):
    toggle_visibility_signal = pyqtSignal()

    # 兜底默认值；实际值来自 AppConfig.load()
    max_cards = 1000

    def __init__(self, config: AppConfig | None = None):
        super().__init__()
        self.config = config or AppConfig.load()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # 宽 480：标题改为「新浪快讯」后，标题栏右侧完整状态文字有足够空间露出来
        self.resize(480, 640)

        self.old_pos = None
        self.search_matches: list[int] = []
        self.current_match_index = -1
        self.mini_mode_active = False
        self.latest_news: dict | None = None
        # 全量历史（新→旧）与焦点过滤视图：news_list / mini_window 只展示过滤结果
        self.all_news_history: list[dict] = []
        self.focus_only = bool(self.config.focus_only)
        self._unread_ids: set[str] = set()
        # 「加载更早」分页状态：实时轮询拉第 1 页（50 条），更早从第 2 页开始拉
        self.older_page = 2
        self._has_more_older = True
        self._loading_older = False
        self._older_thread: OlderNewsLoaderThread | None = None
        self._data_gen = 0  # 清空新闻时递增，丢弃清空前的迟到分页结果
        self._pending_manual_fetch = False
        self._last_error: str | None = None
        self._has_fetched_once = False

        # 悬停状态 + 兜底轮询。
        #
        # 只靠 enterEvent/leaveEvent 不够：窗口在光标正下方 show() 出来时系统
        # 不会补发 enter，几何变化后 Windows 也可能把事件吞掉。这里按真实光标
        # 位置周期校正一次，事件丢了也能自愈。
        self._hovered = False
        self._hover_poll = QTimer(self)
        self._hover_poll.setInterval(HOVER_POLL_MS)
        self._hover_poll.timeout.connect(self._poll_hover)

        # 从配置同步到实例属性（保持旧属性名，便于外部读取）
        self.max_cards = self.config.max_cards
        self.mini_opacity = self.config.mini_opacity
        self.fetcher_interval = self.config.fetch_interval
        self.price_interval = self.config.price_interval

        self.setup_ui()
        self.setup_shortcuts()
        self.setup_global_hotkey()
        self.setup_tray()

        self.mini_window = MiniNewsWindow(default_opacity=self.mini_opacity,
                                          config=self.config)
        self.mini_window.return_to_normal_mode.connect(self.exit_mini_mode)
        self.mini_window.clear_news_requested.connect(self._on_mini_clear_request)
        self.mini_window.fetch_now_requested.connect(self.fetch_news_now)
        self.mini_window.focus_only_changed.connect(self._on_mini_focus_only_changed)
        self.mini_window.older_news_loaded.connect(self._on_mini_older_news)

        self.fetcher_thread = NewsFetcherThread(fetch_interval=self.fetcher_interval)
        self.fetcher_thread.news_updated.connect(self.add_news)
        self.fetcher_thread.fetch_finished.connect(self._on_fetch_finished)
        self.fetcher_thread.fetch_failed.connect(self._on_fetch_failed)
        self.fetcher_thread.start()

        self.price_fetcher_thread = PriceFetcherThread(interval=self.price_interval)
        self.price_fetcher_thread.prices_updated.connect(self.mini_window.update_prices)
        self.price_fetcher_thread.fetch_failed.connect(self._on_price_failed)
        self.price_fetcher_thread.start()

        self._set_state("loading", "正在连接…")

    # ── 构建 ────────────────────────────────────────────────────── #
    def setup_ui(self) -> None:
        root = QWidget()
        root.setObjectName("MainWindowRoot")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(1, 1, 1, 1)
        main_layout.setSpacing(0)

        # 标题栏
        self.title_bar = TitleBar()
        self.title_bar.searchRequested.connect(self.toggle_search)
        self.title_bar.refreshRequested.connect(self.fetch_news_now)
        self.title_bar.miniRequested.connect(self.enter_mini_mode)
        self.title_bar.settingsRequested.connect(self.open_settings)
        self.title_bar.closeRequested.connect(self.close)
        self.title_bar.focusRequested.connect(self.toggle_focus_only)
        self.title_bar.set_focus_only(self.focus_only)
        main_layout.addWidget(self.title_bar)

        # 旧属性名保留为别名，兼容既有调用方
        self.refresh_news_btn = self.title_bar.btn_refresh
        self.mini_btn = self.title_bar.btn_mini
        self.close_btn = self.title_bar.btn_close

        # 搜索条
        self.search_widget = QWidget()
        self.search_widget.setStyleSheet("background-color: transparent;")
        self.search_widget.hide()
        search_layout = QHBoxLayout(self.search_widget)
        search_layout.setContentsMargins(10, 2, 10, 6)
        search_layout.setSpacing(6)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText("输入关键字即时搜索…")
        self.search_input.setClearButtonEnabled(True)
        # 输入即搜（防抖），回车跳到下一个命中
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(
            lambda: self.perform_search(self.search_input.text())
        )
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        self.search_input.returnPressed.connect(self.search_next)
        # 打字时必须挂起全局热键，否则输入空格会触发窗口显隐。
        # QLineEdit 没有 focusIn/focusOut 信号，只能用事件过滤器拦。
        self.search_input.installEventFilter(self)
        search_layout.addWidget(self.search_input, 1)

        self.lbl_match_count = QLabel("")
        self.lbl_match_count.setObjectName("NewsSource")
        search_layout.addWidget(self.lbl_match_count)

        self.btn_prev = IconButton("up", "上一个命中 (Shift+Enter)", size=24)
        self.btn_prev.clicked.connect(self.search_prev)
        search_layout.addWidget(self.btn_prev)

        self.btn_next = IconButton("down", "下一个命中 (Enter)", size=24)
        self.btn_next.clicked.connect(self.search_next)
        search_layout.addWidget(self.btn_next)

        self.btn_search = IconButton("close", "关闭搜索 (Esc)", size=24)
        self.btn_search.clicked.connect(self.toggle_search)
        search_layout.addWidget(self.btn_search)

        main_layout.addWidget(self.search_widget)

        # 标签多选筛选条（卡片列表最顶上）：标签来自已加载快讯，可多选并集筛选
        self.tag_filter_bar = TagFilterBar()
        self.tag_filter_bar.selection_changed.connect(self._on_tag_filter_changed)
        main_layout.addWidget(self.tag_filter_bar)

        # 虚拟新闻列表
        self.news_list = VirtualNewsList()
        # 尾部预留悬浮「加载更早」条的高度，滚到底时最后一条完整露出
        self.news_list.set_bottom_padding(OLDER_BAR_H)
        self.news_list.contextMenuRequested.connect(self._news_context_menu)
        self.news_list.countChanged.connect(lambda _: self._refresh_counts())
        self.news_list.atTopChanged.connect(self._on_at_top_changed)
        self.news_list.cardActivated.connect(self._on_card_activated)
        # 仅刷新「加载更早」按钮的可用态，绝不因滚动触发任何网络请求
        bar = self.news_list.verticalScrollBar()
        bar.valueChanged.connect(lambda _: self._sync_older_button())
        bar.rangeChanged.connect(lambda *_: self._sync_older_button())
        main_layout.addWidget(self.news_list, 1)

        # 状态栏
        self.status_bar = StatusBar()
        main_layout.addWidget(self.status_bar)

        # 加载更早条：悬浮覆盖在状态栏上方，不占列表布局高度
        # （出现/消失不会改变虚拟列表视口与滚动条范围，滚动不会跳）。
        self.older_bar = QWidget(root)
        self.older_bar.setObjectName("OlderBar")
        older_layout = QHBoxLayout(self.older_bar)
        older_layout.setContentsMargins(8, 3, 8, 3)
        older_layout.setSpacing(0)
        self.btn_load_older = TextButton(
            "加载更早快讯",
            "点击拉取下一页更早快讯（50 条/页）；仅在点击时加载，滚动到底不会自动请求",
        )
        self.btn_load_older.setObjectName("LoadOlderButton")
        self.btn_load_older.clicked.connect(self.load_older_news)
        older_layout.addWidget(self.btn_load_older, 1)
        self._position_older_bar()
        self._sync_older_button()

        self._show_empty_hint()

    def _position_older_bar(self) -> None:
        """把「加载更早」条贴着状态栏上沿悬浮，不参与主布局。

        列表尾部已预留同高留白，所以这里只覆盖空白区、不会挡住任何卡片。
        """
        bar = getattr(self, "older_bar", None)
        status = getattr(self, "status_bar", None)
        root = self.centralWidget()
        if bar is None or status is None or root is None:
            return
        h = OLDER_BAR_H
        status_top = status.geometry().top()
        y = status_top - h if status_top > 0 else root.height() - status.height() - h
        bar.setGeometry(1, max(0, y), max(1, root.width() - 2), h)
        bar.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        # 首次 show 后布局才落定，此时重新贴合状态栏上沿
        self._position_older_bar()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_older_bar()

    def setup_shortcuts(self) -> None:
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self.search_shortcut.activated.connect(self.toggle_search)

        self.mini_mode_shortcut = QShortcut(QKeySequence("Ctrl+M"), self)
        self.mini_mode_shortcut.activated.connect(self.toggle_mini_mode)

        self.settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self)
        self.settings_shortcut.activated.connect(self.open_settings)

        self.refresh_shortcut = QShortcut(QKeySequence("Ctrl+R"), self)
        self.refresh_shortcut.activated.connect(self.fetch_news_now)

        self.focus_shortcut = QShortcut(QKeySequence("Ctrl+Shift+F"), self)
        self.focus_shortcut.activated.connect(self.toggle_focus_only)

        self.escape_shortcut = QShortcut(QKeySequence("Esc"), self)
        self.escape_shortcut.activated.connect(self._on_escape)

    # ── 全局热键 ────────────────────────────────────────────────── #
    def setup_global_hotkey(self) -> None:
        self.toggle_visibility_signal.connect(self.toggle_window_visibility)
        self.last_toggle_time = 0.0
        self._global_hotkey_active = False
        self._hotkey_error: str | None = None

        try:
            import keyboard
            keyboard.add_hotkey(GLOBAL_HOTKEY, self.toggle_visibility_signal.emit)
            self._global_hotkey_active = True
        except Exception as exc:
            # 常见原因：缺少管理员权限、被安全软件拦截、keyboard 库未安装。
            # 这不应该让整个应用起不来，降级为"没有全局热键"并告知用户。
            self._hotkey_error = str(exc)
            log.warning("全局热键 %s 注册失败: %s", GLOBAL_HOTKEY, exc)

    def suspend_global_hotkey(self) -> None:
        if not self._global_hotkey_active:
            return
        try:
            import keyboard
            keyboard.remove_hotkey(GLOBAL_HOTKEY)
            self._global_hotkey_active = False
        except Exception as exc:
            log.warning("挂起全局热键失败: %s", exc)

    def resume_global_hotkey(self) -> None:
        if self._global_hotkey_active:
            return
        try:
            import keyboard
            keyboard.add_hotkey(GLOBAL_HOTKEY, self.toggle_visibility_signal.emit)
            self._global_hotkey_active = True
        except Exception as exc:
            log.warning("恢复全局热键失败: %s", exc)

    def eventFilter(self, obj, event):
        if obj is getattr(self, "search_input", None):
            if event.type() == QEvent.Type.FocusIn:
                self.suspend_global_hotkey()
            elif event.type() == QEvent.Type.FocusOut:
                self.resume_global_hotkey()
        return super().eventFilter(obj, event)

    def toggle_window_visibility(self) -> None:
        # 防抖：全局热键偶尔会重复触发
        now = time.time()
        if now - self.last_toggle_time < 0.3:
            return
        self.last_toggle_time = now

        if self.mini_mode_active:
            if self.mini_window.isVisible():
                self.mini_window.hide()
            else:
                self.mini_window.show()
        elif self.isVisible():
            self.hide()
        else:
            self.show_window()

    # ── 拖动 ────────────────────────────────────────────────────── #
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.old_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.old_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self.old_pos
            self.move(self.pos() + delta)
            self.old_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.old_pos = None
        super().mouseReleaseEvent(event)

    # ── 托盘 ────────────────────────────────────────────────────── #
    def create_icon_image(self):
        return icons.app_icon(64)

    def setup_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(self.create_icon_image())

        self.tray_menu = QMenu()
        show_action = QAction("显示新闻", self)
        show_action.triggered.connect(self.show_window)

        self.mini_action = QAction("迷你模式", self)
        self.mini_action.triggered.connect(self.toggle_mini_mode)

        fetch_action = QAction("立即抓取", self)
        fetch_action.triggered.connect(self.fetch_news_now)

        self.focus_action = QAction("只看焦点快讯", self)
        self.focus_action.triggered.connect(self.toggle_focus_only)

        clear_action = QAction("清空新闻", self)
        clear_action.triggered.connect(lambda: self.clear_all_news(confirm=True))

        settings_action = QAction("设置", self)
        settings_action.triggered.connect(self.open_settings)

        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.quit_app)

        self.tray_menu.addAction(show_action)
        self.tray_menu.addAction(self.mini_action)
        self.tray_menu.addAction(fetch_action)
        self.tray_menu.addAction(self.focus_action)
        self.tray_menu.addAction(clear_action)
        self.tray_menu.addAction(settings_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(quit_action)

        # 菜单打开前刷新文字，保证显示的是"下一步能做的操作"
        self.tray_menu.aboutToShow.connect(self.refresh_tray_menu)

        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()
        self.tray_icon.setToolTip("新浪财经 7×24 快讯（运行中）")

    def refresh_tray_menu(self) -> None:
        self.mini_action.setText("正常模式" if self.mini_mode_active else "迷你模式")
        self.focus_action.setText("显示全部快讯" if self.focus_only else "只看焦点快讯")

    def on_tray_activated(self, reason) -> None:
        if reason != QSystemTrayIcon.ActivationReason.Trigger:
            return
        if self.mini_mode_active:
            if self.mini_window.isVisible():
                self.mini_window.hide()
            else:
                self.mini_window.show()
        elif self.isVisible():
            self.hide()
        else:
            self.show_window()

    # ── 窗口显示 ────────────────────────────────────────────────── #
    def show_window(self) -> None:
        if self.mini_mode_active:
            self.mini_window.show()
            return

        self.show()
        if self.windowState() & Qt.WindowState.WindowMinimized:
            self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized)
                                | Qt.WindowState.WindowActive)
        else:
            self.setWindowState(Qt.WindowState.WindowActive)
        self.activateWindow()
        self.raise_()

        # Windows 上 Qt 抢不到前台焦点，需要借助 Win32 API 强行前置
        if sys.platform == "win32":
            self._force_foreground()

    def _force_foreground(self) -> None:
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            foreground_hwnd = user32.GetForegroundWindow()
            foreground_thread = user32.GetWindowThreadProcessId(foreground_hwnd, None)
            app_thread = user32.GetWindowThreadProcessId(hwnd, None)
            if foreground_thread != app_thread:
                user32.AttachThreadInput(foreground_thread, app_thread, True)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.AttachThreadInput(foreground_thread, app_thread, False)
        except Exception as exc:
            log.debug("强制前置窗口失败: %s", exc)

    def quit_app(self) -> None:
        """停止全部后台线程后退出，避免进程残留。"""
        log.info("正在退出…")
        if hasattr(self, "mini_window"):
            self.mini_window.hide()
        self.suspend_global_hotkey()
        for attr in ("fetcher_thread", "price_fetcher_thread"):
            thread = getattr(self, attr, None)
            if thread is not None:
                try:
                    thread.stop()
                except Exception:
                    log.warning("停止 %s 失败", attr, exc_info=True)
        if self._older_thread is not None and self._older_thread.isRunning():
            self._older_thread.wait(1500)
        if (self.mini_window._older_thread is not None
                and self.mini_window._older_thread.isRunning()):
            self.mini_window._older_thread.wait(1500)
        QApplication.quit()

    # ── 迷你模式 ────────────────────────────────────────────────── #
    def enter_mini_mode(self) -> None:
        if self.mini_mode_active:
            return
        self.mini_mode_active = True
        # 主窗口此前已加载的更早历史同步给迷你窗（保留迷你窗当前浏览锚点）
        self.mini_window.merge_history_items(self.all_news_history)
        self.mini_window.older_page = max(self.mini_window.older_page, self.older_page)
        if not self._has_more_older:
            self.mini_window._has_more_older = False
        self.mini_window._update_nav_buttons()
        self.hide()
        self.mini_window.show()

    def exit_mini_mode(self) -> None:
        # 迷你窗仍可见时一律允许收起，避免因模式标志不同步而卡在迷你窗
        if not self.mini_mode_active and not self.mini_window.isVisible():
            return
        self.mini_mode_active = False
        self.mini_window.hide()
        self.show_window()

    def toggle_mini_mode(self) -> None:
        if self.mini_mode_active:
            self.exit_mini_mode()
        else:
            self.enter_mini_mode()

    # ── 设置 ────────────────────────────────────────────────────── #
    def open_settings(self) -> None:
        dialog = SettingsDialog(parent=self, config=self.config)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            dialog.apply_settings()

    def apply_config(self, new_config: AppConfig) -> None:
        """把新配置落到运行时（由设置对话框调用）。"""
        self.config = new_config
        self.max_cards = new_config.max_cards
        self.mini_opacity = new_config.mini_opacity
        self.fetcher_interval = new_config.fetch_interval
        self.price_interval = new_config.price_interval

        if bool(new_config.focus_only) != self.focus_only:
            self.set_focus_only(new_config.focus_only, save=False)
        if len(self.all_news_history) > self.max_cards:
            self.all_news_history = self.all_news_history[:self.max_cards]
        self.news_list.trim_to(self.max_cards)
        self.mini_window.set_max_cards(self.max_cards)
        self.fetcher_thread.fetch_interval = new_config.fetch_interval
        self.price_fetcher_thread.set_interval(new_config.price_interval)

        self._apply_idle_opacity()

        self.mini_window.default_opacity = new_config.mini_opacity
        self.mini_window.apply_opacity()
        self.mini_window.apply_price_settings(
            new_config.price_interval,
            new_config.price_node_count,
            new_config.price_card_order,
        )
        self._refresh_counts()
        log.info("配置已生效: %s", new_config)

    # ── 主窗口透明度 ────────────────────────────────────────────── #
    def _apply_idle_opacity(self) -> None:
        """只按「鼠标是否在窗口上」重算透明度，焦点不参与判定。

        鼠标在窗口上 → 1.0 完全不透明；鼠标不在（哪怕窗口仍有键盘焦点）→
        淡到 ``IDLE_OPACITY``。主窗口不强制置顶，配合空闲淡化，平时不会抢视线。

        主窗口底板是纯色 ``#14161a``（无 alpha），所以把窗口透明度拉到 1.0
        就是真的全实，不需要像迷你窗那样额外换底板颜色。
        """
        if self._hovered:
            self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(IDLE_OPACITY)

    def _poll_hover(self) -> None:
        """用真实光标位置校正悬停状态（事件丢了也能自愈）。"""
        if not self.isVisible():
            return
        inside = self.frameGeometry().contains(QCursor.pos())
        if inside == self._hovered:
            return
        log.debug("主窗口悬停兜底校正: %s -> %s", self._hovered, inside)
        self._hovered = inside
        self._apply_idle_opacity()

    def enterEvent(self, event):
        self._hovered = True
        self._apply_idle_opacity()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._apply_idle_opacity()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self._apply_idle_opacity()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._apply_idle_opacity()
        super().focusOutEvent(event)

    def changeEvent(self, event):
        # 窗口被激活/失活不一定伴随 focusIn/Out（比如点任务栏、Alt+Tab 切走），
        # ActivationChange 才是可靠的信号。
        if event.type() == QEvent.Type.ActivationChange:
            self._apply_idle_opacity()
        super().changeEvent(event)

    def showEvent(self, event):
        # 窗口可能正好在光标下方弹出来——这种时候系统不会补发 enterEvent，
        # 所以立刻按真实光标位置校正一次，并启动兜底轮询。
        self._poll_hover()
        if not self._hover_poll.isActive():
            self._hover_poll.start()
        self._apply_idle_opacity()
        super().showEvent(event)

    def hideEvent(self, event):
        self._hover_poll.stop()
        self._hovered = False
        super().hideEvent(event)

    def closeEvent(self, event):
        # 关闭窗口 = 收进托盘；真正退出要走托盘菜单
        if self.tray_icon.isVisible():
            self.hide()
            if hasattr(self, "mini_window"):
                self.mini_window.hide()
            event.ignore()
            return
        if hasattr(self, "mini_window"):
            self.mini_window.hide()
        event.accept()

    # ── 新闻数据 ────────────────────────────────────────────────── #
    def add_news(self, news_list) -> None:
        """接收一批新快讯（按"旧→新"给出）。"""
        if not news_list:
            return

        items: list[dict] = []
        for raw in news_list:
            if not isinstance(raw, dict):
                continue
            try:
                news = models.normalize_news(raw)
            except Exception:
                log.warning("跳过无法解析的快讯", exc_info=True)
                continue
            if news is not None:
                items.append(news)
        if not items:
            return

        self._has_fetched_once = True
        self._last_error = None
        self._clear_empty_hint()

        # 全量历史去重（新→旧），再按当前焦点筛选抽出可见部分
        existing_ids = {n.get("id") for n in self.all_news_history}
        fresh = [n for n in items if n.get("id") not in existing_ids]
        if not fresh:
            return
        for news in fresh:
            self.all_news_history.insert(0, news)
        if len(self.all_news_history) > self.max_cards:
            self.all_news_history = self.all_news_history[:self.max_cards]

        self._sync_tag_bar()

        # fresh 与 items 一样按「旧→新」排列，直接交给 insert_at_top 反转
        visible_fresh = [n for n in fresh if self._matches_filters(n)]
        if visible_fresh:
            self.news_list.insert_at_top(visible_fresh, unread=True)
            for item in visible_fresh:
                self._unread_ids.add(item.get("id", ""))
            self.news_list.trim_to(self.max_cards)
            self._unread_ids &= {n.get("id") for n in self.news_list.items()}

        self.latest_news = fresh[-1]
        # 迷你窗历史始终与主窗口同步，无论当前处于哪种模式；
        # 迷你窗自己也会按 focus_only 过滤，非焦点快讯不会出现在翻页历史里。
        self.mini_window.add_news_batch(fresh)

        self._refresh_counts()
        self._show_empty_hint() if self.news_list.count() == 0 else self._clear_empty_hint()

        # 搜索开着时，新内容也要参与匹配；尽量不打断用户当前查看的那一条
        if self.search_widget.isVisible() and self.search_input.text():
            self.perform_search(self.search_input.text(), keep_position=True)

    # ── 加载更早快讯（分页，仅手动点击触发）──────────────────────── #
    def _at_list_bottom(self) -> bool:
        """列表是否已滚到最后一屏（内容未超出视口时视为已在最后）。"""
        bar = self.news_list.verticalScrollBar()
        maximum = bar.maximum()
        return maximum <= 0 or bar.value() >= maximum - 12

    def _sync_older_button(self) -> None:
        """整个「加载更早」条只在滚到列表最后时才呈现。"""
        bar_widget = getattr(self, "older_bar", None)
        btn = getattr(self, "btn_load_older", None)
        if bar_widget is None or btn is None:
            return
        at_bottom = self._at_list_bottom()
        if at_bottom:
            # 布局可能因窗口显隐/缩放变化，出现前重新贴合状态栏上沿
            self._position_older_bar()
        bar_widget.setVisible(at_bottom)
        if not at_bottom:
            return
        if self._loading_older:
            btn.setEnabled(False)
            btn.setText("正在加载更早快讯…")
        elif not self._has_more_older:
            btn.setEnabled(False)
            btn.setText("已到最早快讯")
        else:
            btn.setEnabled(True)
            btn.setText("加载更早快讯")
            btn.setToolTip(
                f"已到最后，点击拉取第 {self.older_page} 页更早快讯"
                f"（{DEFAULT_PAGE_SIZE} 条/页）；滚动不会自动请求"
            )

    def load_older_news(self) -> bool:
        """用户点击后在后台拉取下一页更早快讯，合并到主窗口列表尾部。

        Returns:
            请求已下发返回 True；正在加载或已无更早数据返回 False。
        """
        if self._loading_older or not self._has_more_older:
            return False

        self._loading_older = True
        self._sync_older_button()
        gen = self._data_gen
        page = self.older_page
        self._set_state("loading", "正在加载更早快讯…")

        thread = OlderNewsLoaderThread(page=page, page_size=DEFAULT_PAGE_SIZE)
        self._older_thread = thread
        thread.loaded.connect(
            lambda p, items, info: self._on_older_loaded(p, items, info, gen)
        )
        thread.failed.connect(
            lambda p, reason: self._on_older_failed(p, reason, gen)
        )
        thread.finished.connect(self._on_older_thread_finished)
        thread.start()
        return True

    def _on_older_thread_finished(self) -> None:
        thread = self._older_thread
        self._older_thread = None
        if thread is not None:
            thread.deleteLater()

    def _on_older_loaded(self, page: int, items: list[dict], page_info: dict,
                         gen: int | None = None) -> None:
        self._loading_older = False
        if gen is not None and gen != self._data_gen:
            self._sync_older_button()
            return  # 加载期间用户已清空新闻，丢弃迟到结果

        total_page = 0
        try:
            total_page = int((page_info or {}).get("totalPage", 0) or 0)
        except (TypeError, ValueError):
            total_page = 0
        if (total_page > 0 and page >= total_page) or not items:
            self._has_more_older = False
        self.older_page = max(self.older_page, page + 1)

        existing_ids = {n.get("id") for n in self.all_news_history}
        fresh_older: list[dict] = []
        for raw in items or []:
            try:
                news = models.normalize_news(raw)
            except Exception:
                continue
            if news is None or news.get("id") in existing_ids:
                continue
            existing_ids.add(news.get("id"))
            fresh_older.append(news)

        if fresh_older:
            self.all_news_history.extend(fresh_older)
            # 按时间倒序（新→旧），保证 older 历史确实排在已有列表后面
            self.all_news_history.sort(key=lambda n: n.get("time", ""), reverse=True)
            if len(self.all_news_history) > self.max_cards:
                self.all_news_history = self.all_news_history[:self.max_cards]

        self._sync_tag_bar()
        # 只追加到主列表尾部，不标未读、不动 latest_news、不打乱滚动位置
        visible_older = [n for n in fresh_older if self._matches_filters(n)]
        appended = self.news_list.append_items(visible_older)
        self._refresh_counts()
        self._show_empty_hint() if self.news_list.count() == 0 else self._clear_empty_hint()
        if self.search_widget.isVisible() and self.search_input.text():
            self.perform_search(self.search_input.text(), keep_position=True)

        self._sync_older_button()
        # 同步给迷你窗（若迷你窗已在看更后面页，只向前推进不回退页码）
        if hasattr(self, "mini_window"):
            self.mini_window.older_page = max(self.mini_window.older_page, self.older_page)
            if not self._has_more_older:
                self.mini_window._has_more_older = False
            self.mini_window.merge_history_items(fresh_older)
            self.mini_window._update_nav_buttons()

        if not fresh_older and not appended and not self._has_more_older:
            self._set_state("ok", "已加载到最早快讯")
        elif not self._has_more_older:
            self._set_state("ok", f"已加载更早 {len(appended)} 条 · 已到最早")
        else:
            self._set_state("ok", f"已加载更早 {len(appended)} 条")

    def _on_older_failed(self, page: int, reason: str, gen: int | None = None) -> None:
        self._loading_older = False
        self._sync_older_button()
        if gen is not None and gen != self._data_gen:
            return
        self._set_state("error", f"加载更早失败：{reason}")

    def _on_mini_older_news(self, items: list) -> None:
        """迷你窗手动加载到更早快讯后，同步合并进主窗口历史与列表尾部。"""
        if not items:
            return
        existing_ids = {n.get("id") for n in self.all_news_history}
        fresh: list[dict] = []
        for news in items:
            if news and news.get("id") not in existing_ids:
                existing_ids.add(news.get("id"))
                fresh.append(news)
        if not fresh:
            return
        self.all_news_history.extend(fresh)
        self.all_news_history.sort(key=lambda n: n.get("time", ""), reverse=True)
        if len(self.all_news_history) > self.max_cards:
            self.all_news_history = self.all_news_history[:self.max_cards]
        self._sync_tag_bar()
        visible = [n for n in fresh if self._matches_filters(n)]
        self.news_list.append_items(visible)
        self._refresh_counts()
        self._show_empty_hint() if self.news_list.count() == 0 else self._clear_empty_hint()

    # ── 焦点与标签筛选 ───────────────────────────────────────────── #
    def _on_card_activated(self, _index: int) -> None:
        """虚拟列表标记某条已读时，同步清掉主窗口维护的未读 ID。"""
        self._unread_ids.clear()
        self._unread_ids.update(self.news_list._unread_ids)

    def _tag_counts(self) -> list[tuple[str, int]]:
        """按出现频次降序汇总已加载快讯的 ``(标签, 数量)``（同频按首次出现顺序）。"""
        counts: dict[str, int] = {}
        order: list[str] = []
        for news in self.all_news_history:
            for raw_tag in (news.get("tags") or []):
                tag = str(raw_tag).strip()
                if not tag:
                    continue
                if tag not in counts:
                    counts[tag] = 0
                    order.append(tag)
                counts[tag] += 1
        return [(tag, counts[tag]) for tag in sorted(
            order, key=lambda t: (-counts[t], order.index(t)))]

    def _all_tags(self) -> list[str]:
        return [tag for tag, _ in self._tag_counts()]

    def _sync_tag_bar(self) -> None:
        self.tag_filter_bar.set_available_tags(self._tag_counts())

    def _matches_filters(self, news: dict) -> bool:
        """焦点开关与标签多选（并集）的联合过滤规则。"""
        if self.focus_only and not bool(news.get("is_focus")):
            return False
        selected = self.tag_filter_bar.selected_tags()
        if selected:
            return bool(selected.intersection(news.get("tags") or []))
        return True

    def _visible_news(self) -> list[dict]:
        return [n for n in self.all_news_history if self._matches_filters(n)]

    def _on_tag_filter_changed(self) -> None:
        """用户点选/取消标签：立即重建主列表（不影响迷你窗与全量历史）。"""
        visible = self._visible_news()
        self._unread_ids &= {n.get("id") for n in visible}
        self.news_list.set_items(visible, unread_ids=self._unread_ids)
        self._reset_search_state()
        if self.search_widget.isVisible() and self.search_input.text():
            self.perform_search(self.search_input.text())
        self._show_empty_hint()
        self._refresh_counts()
        self._sync_older_button()

    def set_focus_only(self, enabled: bool, save: bool = True) -> None:
        """切换「仅焦点 / 全部」，同步刷新主列表、迷你窗、标题栏与配置。"""
        enabled = bool(enabled)
        if self.focus_only != enabled:
            self.focus_only = enabled
            self.config = self.config.replace(focus_only=enabled)
            if save:
                self.config.save()

        self.title_bar.set_focus_only(enabled)
        visible = self._visible_news()
        self._unread_ids &= {n.get("id") for n in visible}
        self.news_list.set_items(visible, unread_ids=self._unread_ids)
        self.mini_window.set_focus_only(enabled)
        self._reset_search_state()
        if self.search_widget.isVisible() and self.search_input.text():
            self.perform_search(self.search_input.text())
        self._show_empty_hint()
        self._refresh_counts()

    def toggle_focus_only(self) -> None:
        self.set_focus_only(not self.focus_only)

    def _on_mini_focus_only_changed(self, enabled: bool) -> None:
        self.set_focus_only(enabled)

    def clear_all_news(self, confirm: bool = True, parent_widget=None) -> bool:
        """清空全部新闻（主窗口列表 + 迷你窗历史）。

        Returns:
            真正执行了清空返回 True；用户取消或本来无内容返回 False。
        """
        card_count = self.news_list.count()
        history_count = len(getattr(self.mini_window, "news_history", []))
        total = max(card_count, history_count)
        if total <= 0:
            return False

        if confirm:
            box_parent = parent_widget if parent_widget is not None else self
            reply = QMessageBox.question(
                box_parent,
                "清空新闻",
                f"确定要清空当前 {total} 条新闻吗？\n清空后新抓取的快讯仍会正常显示。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False

        self.all_news_history = []
        self._unread_ids.clear()
        self._sync_tag_bar()
        self.older_page = 2
        self._has_more_older = True
        self._data_gen += 1
        self._sync_older_button()
        self.news_list.clear()
        self._reset_search_state()
        self.latest_news = None
        # 必须重置去重表，否则下次抓取会认为所有条目都已推送过
        if hasattr(self, "fetcher_thread"):
            self.fetcher_thread.reset_seen()
        if hasattr(self, "mini_window"):
            self.mini_window.clear_news_history()

        self._show_empty_hint()
        self._refresh_counts()
        return True

    def _on_mini_clear_request(self) -> None:
        self.clear_all_news(confirm=True, parent_widget=self.mini_window)

    # ── 空态 ────────────────────────────────────────────────────── #
    def _show_empty_hint(self) -> None:
        if self._last_error:
            self.news_list.set_empty_text(f"抓取失败\n{self._last_error}\n\n点击右上角刷新重试")
        elif not self._has_fetched_once:
            self.news_list.set_empty_text("正在连接新浪财经…")
        elif self.tag_filter_bar.selected_tags():
            if self.focus_only and self.all_news_history:
                self.news_list.set_empty_text(
                    "暂无符合所选标签的焦点快讯\n可调整标签、切到「全部」或关闭仅焦点"
                )
            else:
                self.news_list.set_empty_text(
                    "所选标签下暂无快讯\n点「全部」可查看所有标签"
                )
        elif self.focus_only and self.all_news_history:
            self.news_list.set_empty_text("暂无焦点快讯\n切到「全部」可查看全部快讯")
        else:
            self.news_list.set_empty_text("暂无快讯\n新快讯会自动出现")

    def _clear_empty_hint(self) -> None:
        self.news_list.set_empty_text("")

    # ── 状态 ────────────────────────────────────────────────────── #
    def _set_state(self, state: str, text: str) -> None:
        """更新状态栏与标题栏，两处都完整显示状态文案（不截断省略）。"""
        self.status_bar.set_state(state, text)
        self.title_bar.set_status(text)

    def _refresh_counts(self) -> None:
        self.status_bar.set_counts(self.news_list.count(), self.news_list.unread_count())

    def _on_at_top_changed(self, at_top: bool) -> None:
        # 滚回顶部即视为"都看过了"
        if at_top:
            self.news_list.mark_all_read()
            self._unread_ids.clear()
            self._refresh_counts()

    # ── 手动抓取 ────────────────────────────────────────────────── #
    def fetch_news_now(self) -> bool:
        """立即抓取一次新闻。

        标题栏按钮、快捷键、右键菜单、托盘菜单、迷你窗按钮全部走这一个入口。
        抓取在后台线程执行，界面只把按钮置灰表示"已下发"，不弹任何浮层。

        Returns:
            请求是否被受理；冷却中或正在抓取时静默返回 False。
        """
        if not hasattr(self, "fetcher_thread"):
            return False
        if not self.fetcher_thread.request_fetch_now():
            return False
        self._pending_manual_fetch = True
        self._set_fetch_buttons_enabled(False)
        self._set_state("loading", "正在抓取…")
        QTimer.singleShot(FETCH_BUSY_TIMEOUT_MS,
                          lambda: self._set_fetch_buttons_enabled(True))
        return True

    def _set_fetch_buttons_enabled(self, enabled: bool) -> None:
        """只切换抓取按钮的可用状态，不改任何提示语。"""
        self.title_bar.set_refresh_busy(not enabled)
        if hasattr(self, "mini_window"):
            btn = getattr(self.mini_window, "btn_fetch", None)
            if btn is not None:
                btn.setEnabled(enabled)

    def _on_fetch_finished(self, new_count: int) -> None:
        """每轮抓取结束：恢复按钮并把结果写进状态栏（不弹提示）。"""
        stamp = datetime.now().strftime("%H:%M:%S")
        if self._pending_manual_fetch:
            self._pending_manual_fetch = False
            self._set_fetch_buttons_enabled(True)

        if self._last_error:
            return
        if new_count > 0:
            self._set_state("ok", f"已更新 {stamp} · 新增 {new_count} 条")
        else:
            self._set_state("ok", f"已更新 {stamp} · 暂无新快讯")

    def _on_fetch_failed(self, reason: str) -> None:
        """快讯抓取失败：把原因显示出来，而不是让界面安静地空着。"""
        self._last_error = reason
        if self._pending_manual_fetch:
            self._pending_manual_fetch = False
            self._set_fetch_buttons_enabled(True)
        self._set_state("error", f"抓取失败：{reason}")
        if self.news_list.count() == 0:
            self._show_empty_hint()

    def _on_price_failed(self, reason: str) -> None:
        log.debug("行情抓取失败: %s", reason)

    # ── 搜索 ────────────────────────────────────────────────────── #
    def toggle_search(self) -> None:
        if self.search_widget.isVisible():
            self.search_widget.hide()
            self.search_input.clear()
            self.perform_search("")
        else:
            self.search_widget.show()
            self.search_input.setFocus()
            self.search_input.selectAll()

    def _on_escape(self) -> None:
        if self.search_widget.isVisible():
            self.toggle_search()

    def _reset_search_state(self) -> None:
        self.search_matches = []
        self.current_match_index = -1
        self.news_list.set_active(-1)
        if hasattr(self, "lbl_match_count"):
            self.lbl_match_count.setText("")

    def perform_search(self, text: str, keep_position: bool = False) -> None:
        """按关键字搜索并高亮第一条命中。

        Args:
            text: 关键字。
            keep_position: 为 True 时尽量保持当前查看的条目不变（新快讯到达
                触发重搜时用，避免把用户正在读的那条滚走）。
        """
        self._search_timer.stop()
        text = (text or "").strip()

        if not text:
            self._reset_search_state()
            return

        anchor_id = None
        if keep_position:
            current = self.news_list.item(self.news_list.active_index())
            anchor_id = current.get("id") if current else None

        self.search_matches = self.news_list.find_indices(text)
        total = len(self.search_matches)

        if total == 0:
            self.current_match_index = -1
            self.news_list.set_active(-1)
            self.lbl_match_count.setText("无匹配")
            return

        index = 0
        if anchor_id is not None:
            for i, item_index in enumerate(self.search_matches):
                item = self.news_list.item(item_index)
                if item is not None and item.get("id") == anchor_id:
                    index = i
                    break
        self.current_match_index = index
        self.highlight_current_match()

    def highlight_current_match(self) -> None:
        if not (0 <= self.current_match_index < len(self.search_matches)):
            return
        item_index = self.search_matches[self.current_match_index]
        self.news_list.set_active(item_index)
        self.lbl_match_count.setText(
            f"{self.current_match_index + 1}/{len(self.search_matches)}"
        )

    def search_next(self) -> None:
        if not self.search_matches:
            return
        self.current_match_index = (self.current_match_index + 1) % len(self.search_matches)
        self.highlight_current_match()

    def search_prev(self) -> None:
        if not self.search_matches:
            return
        self.current_match_index = (self.current_match_index - 1) % len(self.search_matches)
        self.highlight_current_match()

    # ── 右键菜单 ────────────────────────────────────────────────── #
    def _news_context_menu(self, global_pos, card=None) -> None:
        """新闻右键菜单；``card`` 为被右键的那张卡片（空白处为 None）。"""
        menu = QMenu(self)

        if card is not None:
            edit = card.content_edit
            act_copy = menu.addAction("复制所选文字")
            act_copy.setEnabled(edit.textCursor().hasSelection())
            act_copy.triggered.connect(edit.copy)

            act_all = menu.addAction("全选文字")
            act_all.triggered.connect(edit.selectAll)

            act_full = menu.addAction("复制整条快讯")
            act_full.triggered.connect(
                lambda: QApplication.clipboard().setText(
                    card.news_data.get("plain") or card.news_data.get("rich_text", "")
                )
            )

            if card.news_data.get("images"):
                act_image = menu.addAction("在浏览器查看图片")
                act_image.triggered.connect(card.on_ctrl_click)

            menu.addSeparator()

        act_fetch = menu.addAction("立即抓取一次")
        act_fetch.triggered.connect(self.fetch_news_now)

        act_older = menu.addAction("加载更早快讯")
        act_older.setEnabled(self._has_more_older and not self._loading_older
                             and self._at_list_bottom())
        act_older.triggered.connect(self.load_older_news)

        act_focus = menu.addAction(
            "显示全部快讯" if self.focus_only else "仅显示焦点快讯"
        )
        act_focus.triggered.connect(self.toggle_focus_only)

        count = self.news_list.count()
        act_clear = menu.addAction(f"清空全部新闻 ({count})" if count > 0 else "清空全部新闻")
        act_clear.setEnabled(count > 0)
        act_clear.triggered.connect(lambda: self.clear_all_news(confirm=True))

        menu.addSeparator()
        act_search = menu.addAction("搜索")
        act_search.triggered.connect(self.toggle_search)

        act_mini = menu.addAction("进入迷你模式")
        act_mini.triggered.connect(self.enter_mini_mode)

        act_settings = menu.addAction("设置")
        act_settings.triggered.connect(self.open_settings)

        menu.exec(global_pos)

    def contextMenuEvent(self, event):
        self._news_context_menu(event.globalPos())
        event.accept()

    # ── 键盘 ────────────────────────────────────────────────────── #
    def _copy_card_selection(self) -> str:
        """把卡片正文里当前的选区复制到剪贴板，返回复制到的文本（无选区返回 ""）。"""
        cards = getattr(self.news_list, "_cards", None)
        if not cards:
            return ""
        for card in list(cards.values()):
            edit = getattr(card, "content_edit", None)
            if edit is None:
                continue
            cursor = edit.textCursor()
            if cursor.hasSelection():
                text = cursor.selectedText().replace("\u2029", "\n")
                if text:
                    QApplication.clipboard().setText(text)
                    return text
        return ""

    def keyPressEvent(self, event):
        """列表键盘导航。搜索框获得焦点时不拦截。"""
        if self.search_input.hasFocus():
            super().keyPressEvent(event)
            return

        # 卡片正文不能拿焦点（方向键留给翻列表），所以选完文字按 Ctrl+C
        # 是发给主窗口的 —— 在这里接住。
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and event.key() == Qt.Key.Key_C):
            if self._copy_card_selection():
                event.accept()
                return

        bar = self.news_list.verticalScrollBar()
        step = 80
        key = event.key()
        if key == Qt.Key.Key_Down:
            bar.setValue(bar.value() + step)
        elif key == Qt.Key.Key_Up:
            bar.setValue(bar.value() - step)
        elif key == Qt.Key.Key_PageDown:
            bar.setValue(bar.value() + bar.pageStep())
        elif key == Qt.Key.Key_PageUp:
            bar.setValue(bar.value() - bar.pageStep())
        elif key == Qt.Key.Key_Home:
            bar.setValue(bar.minimum())
        elif key == Qt.Key.Key_End:
            bar.setValue(bar.maximum())
        else:
            super().keyPressEvent(event)
            return
        event.accept()
