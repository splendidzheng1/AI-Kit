"""后台线程：快讯抓取与行情轮询。

保留旧类的公开接口（``news_updated`` / ``fetch_finished`` / ``_filter_new`` /
``request_fetch_now`` / ``reset_seen`` / ``stop`` 等），因此既有调用方与测试
无需改动。在此之上补齐：

- **失败可见**：新增 ``fetch_failed`` 信号，界面能区分"没有新快讯"和"断网了"。
- **失败退避**：连续失败时拉长轮询间隔，避免在断网时把上游打满。
- **去重集合有界**：旧实现 ``seen_ids`` 无限增长，长时间运行必然吃掉越来越多
  内存。改为有界 FIFO，容量 20000 条。
- **行情线程可中断等待**：旧实现用 ``msleep(1000)`` 循环凑间隔，``stop()`` 最多
  迟滞 1 秒；改用 Condition 等待，``stop()`` 立即返回。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from PyQt6.QtCore import QThread, pyqtSignal

from .models import FeedParseError
from .net import DEFAULT_PAGE_SIZE, NetworkError, NewsClient, PriceClient

log = logging.getLogger(__name__)

# 手动"立即抓取"的最小间隔（秒）：防止连点导致频繁请求上游接口。
MANUAL_FETCH_MIN_GAP = 3.0
# 去重集合容量。20000 条足以覆盖默认 600 秒间隔下约 4 天的快讯量，
# 同时把内存占用钉在一个确定的上界。
SEEN_IDS_CAPACITY = 20000
# 连续失败时的退避上限倍数。
MAX_BACKOFF_FACTOR = 8


class BoundedIdSet:
    """有界的 ID 集合：超过容量时按 FIFO 淘汰最旧的。

    语义与 ``set`` 足够接近（``in`` / ``add`` / ``clear`` / ``len``），
    可以直接替换旧实现里的 ``seen_ids``。
    """

    def __init__(self, capacity: int = SEEN_IDS_CAPACITY):
        self._capacity = capacity
        self._members: set[str] = set()
        self._order: deque[str] = deque()

    def __contains__(self, item) -> bool:
        return item in self._members

    def __len__(self) -> int:
        return len(self._members)

    def __iter__(self):
        return iter(self._members)

    def add(self, item: str) -> None:
        if item in self._members:
            return
        self._members.add(item)
        self._order.append(item)
        while len(self._order) > self._capacity:
            evicted = self._order.popleft()
            self._members.discard(evicted)

    def clear(self) -> None:
        self._members.clear()
        self._order.clear()


class NewsFetcherThread(QThread):
    """定时抓取新浪 7x24 快讯。"""

    news_updated = pyqtSignal(list)
    # 每轮抓取结束后发出，携带本轮"新增"条数。
    fetch_finished = pyqtSignal(int)
    # 本轮抓取失败时发出，携带人类可读的原因。
    fetch_failed = pyqtSignal(str)

    def __init__(self, fetch_interval: int = 600, client: NewsClient | None = None):
        super().__init__()
        self.seen_ids = BoundedIdSet()
        self.running = True
        self.fetch_interval = fetch_interval

        self._client = client or NewsClient()
        self._owns_client = client is None

        # 用 Condition（而不是裸 Event）保证"立即抓取"和 stop() 的唤醒都不会
        # 因为 clear/wait 的先后顺序而丢失。
        self._cond = threading.Condition()
        self._fetch_requested = False
        self.is_fetching = False
        self._last_fetch_start = 0.0
        self._consecutive_failures = 0

    # ── 线程主体 ────────────────────────────────────────────────── #
    def run(self) -> None:
        while self.running:
            self.is_fetching = True
            self._last_fetch_start = time.time()
            new_count = 0
            try:
                news_list = self._client.fetch(page=1, page_size=DEFAULT_PAGE_SIZE)
                self._consecutive_failures = 0
                if news_list:
                    new_items = self._filter_new(news_list)
                    if new_items:
                        new_items.sort(key=lambda x: x.get("time", ""))
                        new_count = len(new_items)
                        self.news_updated.emit(new_items)
            except NetworkError as exc:
                self._consecutive_failures += 1
                log.warning("快讯抓取失败（连续 %d 次）: %s",
                            self._consecutive_failures, exc)
                self.fetch_failed.emit(str(exc))
            except FeedParseError as exc:
                self._consecutive_failures += 1
                log.warning("快讯解析失败（连续 %d 次）: %s",
                            self._consecutive_failures, exc)
                self.fetch_failed.emit(str(exc))
            except Exception as exc:  # 兜底：线程绝不能因未预期异常而静默死掉
                self._consecutive_failures += 1
                log.exception("快讯抓取出现未预期异常")
                self.fetch_failed.emit(f"内部错误: {exc}")
            finally:
                self.is_fetching = False
                self.fetch_finished.emit(new_count)

            if not self.running:
                return

            wait_for = self._effective_interval()
            # 注意：running 也要在锁内判断，否则 stop() 的 notify 可能先于
            # worker 进入 wait，导致白等一个完整间隔。
            with self._cond:
                if not self._fetch_requested and self.running:
                    self._cond.wait(timeout=wait_for)
                self._fetch_requested = False
            if not self.running:
                return

    def _effective_interval(self) -> float:
        """实际等待时长：连续失败时按指数退避拉长，避免断网时打满上游。"""
        if self._consecutive_failures <= 0:
            return float(self.fetch_interval)
        factor = min(2 ** self._consecutive_failures, MAX_BACKOFF_FACTOR)
        return float(self.fetch_interval) * factor

    # ── 去重 ────────────────────────────────────────────────────── #
    def _filter_new(self, news_list: list[dict]) -> list[dict]:
        """过滤掉此前已推送过的条目，并把新条目登记到去重集合。

        Returns:
            本轮真正"新"的条目（保持传入顺序，未排序）。
        """
        new_items = []
        for news in news_list:
            news_id = news.get("id")
            if news_id is None:
                continue
            if news_id not in self.seen_ids:
                self.seen_ids.add(news_id)
                new_items.append(news)
        return new_items

    def reset_seen(self) -> None:
        """清空去重缓存，并清零抓取冷却。

        界面上把新闻清空后必须调用本方法，否则下一次抓取会认为所有条目
        都推送过了，清空后再点"立即抓取"一条都不会显示。
        """
        self.seen_ids.clear()
        self._last_fetch_start = 0.0

    # ── 手动抓取 ────────────────────────────────────────────────── #
    def request_fetch_now(self) -> bool:
        """立即抓取一次（打断当前的等待间隔）。

        Returns:
            请求被受理返回 True；正在抓取中、或距上次抓取不足
            ``MANUAL_FETCH_MIN_GAP`` 秒时返回 False。
        """
        if not self.running or self.is_fetching:
            return False
        if time.time() - self._last_fetch_start < MANUAL_FETCH_MIN_GAP:
            return False
        with self._cond:
            self._fetch_requested = True
            self._cond.notify_all()
        return True

    # ── 退出 ────────────────────────────────────────────────────── #
    def stop(self) -> None:
        """停止线程并等待退出。等待带超时，避免界面在退出时卡死。"""
        self.running = False
        with self._cond:
            self._cond.notify_all()
        if not self.wait(5000):
            log.warning("快讯线程 5 秒内未退出，强制终止")
            self.terminate()
            self.wait(1000)
        if self._owns_client:
            self._client.close()


class OlderNewsLoaderThread(QThread):
    """单次拉取更早一页快讯（用于主列表触底 / 右键「加载更早」）。

    独立于实时抓取线程运行，避免阻塞界面或打断定时轮询节奏；自建
    ``NewsClient`` 实例（``requests.Session`` 不跨线程并发共享）。
    """

    loaded = pyqtSignal(int, list, dict)   # page, items, page_info
    failed = pyqtSignal(int, str)          # page, reason

    def __init__(self, page: int, page_size: int = DEFAULT_PAGE_SIZE,
                 client: NewsClient | None = None):
        super().__init__()
        self.page = max(1, int(page))
        self.page_size = page_size
        self._client = client
        self._owns_client = client is None

    def run(self) -> None:
        client = self._client or NewsClient()
        try:
            items, page_info = client.fetch_page(
                page=self.page, page_size=self.page_size
            )
            self.loaded.emit(self.page, items, page_info or {})
        except (NetworkError, FeedParseError) as exc:
            self.failed.emit(self.page, str(exc))
        except Exception as exc:
            log.exception("加载更早快讯出现未预期异常")
            self.failed.emit(self.page, f"内部错误: {exc}")
        finally:
            if self._owns_client:
                client.close()


class PriceFetcherThread(QThread):
    """定时从新浪财经拉取全部品种实时价格（单次 HTTP 请求）。"""

    prices_updated = pyqtSignal(dict)
    fetch_failed = pyqtSignal(str)

    def __init__(self, interval: int = 5, client: PriceClient | None = None,
                 codes: list[str] | None = None):
        super().__init__()
        self.interval = interval
        self.running = True
        self._client = client or PriceClient()
        self._owns_client = client is None
        self._codes = codes or [inst["code"] for inst in _default_codes()]
        self._cond = threading.Condition()
        self._consecutive_failures = 0

    def run(self) -> None:
        while self.running:
            try:
                data = self._client.fetch(self._codes)
                self._consecutive_failures = 0
                if data:
                    self.prices_updated.emit(data)
            except NetworkError as exc:
                self._consecutive_failures += 1
                log.warning("行情抓取失败（连续 %d 次）: %s",
                            self._consecutive_failures, exc)
                self.fetch_failed.emit(str(exc))
            except Exception as exc:
                self._consecutive_failures += 1
                log.exception("行情抓取出现未预期异常")
                self.fetch_failed.emit(f"内部错误: {exc}")

            wait_for = self._effective_interval()
            with self._cond:
                if self.running:
                    self._cond.wait(timeout=wait_for)

    def _effective_interval(self) -> float:
        if self._consecutive_failures <= 0:
            return float(self.interval)
        factor = min(2 ** self._consecutive_failures, MAX_BACKOFF_FACTOR)
        return float(self.interval) * factor

    def set_interval(self, interval: int) -> None:
        """修改轮询间隔并立即生效（打断当前等待）。"""
        self.interval = interval
        with self._cond:
            self._cond.notify_all()

    def stop(self) -> None:
        self.running = False
        with self._cond:
            self._cond.notify_all()
        if not self.wait(5000):
            log.warning("行情线程 5 秒内未退出，强制终止")
            self.terminate()
            self.wait(1000)
        if self._owns_client:
            self._client.close()


def _default_codes():
    from .models import INSTRUMENTS
    return INSTRUMENTS
