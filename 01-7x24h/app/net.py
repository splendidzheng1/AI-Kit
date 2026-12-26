"""HTTP 访问层。

旧实现每个线程各调 ``requests.get()``，问题：

- **无连接复用**。每次请求重新建 TCP + TLS，5 秒一次的价格轮询里握手开销
  占比很高。
- **无重试**。一次网络抖动就让这一轮颗粒无收，界面毫无提示。
- **超时只有一个值**。``timeout=10`` 同时覆盖连接与读取，连接被黑洞吞掉时
  要白等 10 秒才失败。
- **裸 ``except:`` 返回空**。用户看到的"暂无新闻"其实可能是断网。

这里用 ``requests.Session`` + ``HTTPAdapter`` 挂载 urllib3 的 ``Retry``，
把连接与读取超时分开，并区分"网络失败"与"业务上就是空的"两种情况。

另外补一条**代理兜底**：``requests`` 默认继承环境变量 / 系统代理设置，而代理
（企业网关、VPN、内容过滤器）经常对不认识的域名直接回 400/403。此时请求
其实没到新浪，但界面只会看到"行情空白"。所以命中疑似代理拒绝码、且当前确实
走了代理时，追加一次直连尝试；直连成功就整体切到直连，不再每轮白等一次代理。
"""

from __future__ import annotations

import logging
import threading

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .models import FeedParseError, parse_feed_page, parse_hq

log = logging.getLogger(__name__)

NEWS_API = "http://zhibo.sina.com.cn/api/zhibo/feed"
HQ_API = "http://hq.sinajs.cn/list="
ZHIBO_ID = "152"
# 默认单页抓取条数。上游白天平均约 1.3~1.5 条/分钟，默认 10 分钟间隔下若只拉
# 20 条，开盘等密集时段一旦单轮超过 20 条就会漏快讯；提到 50 条后足够覆盖。
DEFAULT_PAGE_SIZE = 50

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# (连接超时, 读取超时)。连接给 5 秒足够，读取放宽到 10 秒。
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
TIMEOUT = (CONNECT_TIMEOUT, READ_TIMEOUT)

# 疑似"代理/网关直接拒绝"的状态码。新浪自己的接口不会返回这些码里的大部分
# （400/403 只在缺 Referer 时出现，而 Referer 我们固定带上了），所以命中即
# 优先怀疑代理。
PROXY_SUSPECT_STATUS = frozenset({400, 403, 407, 408, 502, 503, 504, 522, 524})


class NetworkError(Exception):
    """网络层失败（连接、超时、HTTP 状态异常）。"""


def _build_session() -> requests.Session:
    """构造带自动重试与连接池的 Session。"""
    session = requests.Session()
    retry = Retry(
        total=2,                    # 最多重试 2 次（共 3 次尝试）
        connect=2,
        read=2,
        backoff_factor=0.6,         # 0.6s → 1.2s → 2.4s 指数退避
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,      # 状态异常交给上层统一处理
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=8)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _proxy_in_use(session: requests.Session, url: str) -> bool:
    """这次请求是否真的会经过代理。"""
    if session.proxies:
        return True
    if not session.trust_env:
        return False
    return bool(requests.utils.get_environ_proxies(url))


class ResilientSession:
    """``requests.Session`` 的薄封装：代理拒绝时自动降级直连。

    语义完全不变，只是多了一层兜底：

    - 默认照常走系统/环境代理（企业网用户需要）。
    - 观察到"走了代理 + 返回疑似代理拒绝码"时，用一个 ``trust_env=False``
      的直连会话重试一次。
    - 直连成功就**记住**这个判断，后续请求直接走直连，不再每轮白等一次代理。
    - 直连也失败则原样返回代理的响应，交给上层按原有逻辑报错。

    外部注入 ``session=`` 时禁用降级：调用方自己管理连接，兜底会掩盖它想
    观察到的行为（测试里的假 Session 也靠这一点保持可预测）。
    """

    def __init__(self, session: requests.Session, *, allow_fallback: bool = True):
        self._session = session
        self._allow_fallback = allow_fallback
        self._direct: requests.Session | None = None
        self._pinned_direct = False
        self._lock = threading.Lock()

    def get(self, url: str, timeout):
        if self._pinned_direct:
            return self._direct.get(url, timeout=timeout)

        response = self._session.get(url, timeout=timeout)
        if not self._allow_fallback:
            return response
        if response.status_code not in PROXY_SUSPECT_STATUS:
            return response
        if not _proxy_in_use(self._session, url):
            return response

        direct = self._ensure_direct()
        try:
            fallback = direct.get(url, timeout=timeout)
        except requests.RequestException as exc:
            log.debug("直连降级失败：%s", exc)
            return response
        if fallback.status_code != 200:
            return response

        with self._lock:
            if not self._pinned_direct:
                self._pinned_direct = True
                log.warning(
                    "代理返回 HTTP %s，直连可用，后续请求改走直连",
                    response.status_code,
                )
        return fallback

    def _ensure_direct(self) -> requests.Session:
        with self._lock:
            if self._direct is None:
                direct = _build_session()
                direct.trust_env = False
                # 带上原会话的 UA / Referer 等头，直连时鉴权行为保持一致。
                direct.headers.update(self._session.headers)
                self._direct = direct
            return self._direct

    @property
    def pinned_direct(self) -> bool:
        """是否已经判定代理不可用并固定走直连。"""
        return self._pinned_direct

    def close(self) -> None:
        for session in (self._session, self._direct):
            if session is None:
                continue
            try:
                session.close()
            except Exception:
                log.debug("关闭 Session 时出错", exc_info=True)


class NewsClient:
    """新浪 7x24 快讯接口客户端。"""

    def __init__(self, session: requests.Session | None = None):
        self._session = session or _build_session()
        self._transport = ResilientSession(self._session, allow_fallback=session is None)

    def fetch(self, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> list[dict]:
        """抓取一页快讯（默认每页 50 条，避免密集时段漏新闻）。

        Returns:
            解析后的新闻列表，可能为空（上游本轮确实没有新内容）。

        Raises:
            NetworkError: 网络失败。
            FeedParseError: 返回结构非预期。
        """
        return self.fetch_page(page, page_size)[0]

    def fetch_page(self, page: int = 1,
                   page_size: int = DEFAULT_PAGE_SIZE) -> tuple[list[dict], dict]:
        """抓取一页快讯并同时返回 ``page_info`` 分页信息（供「加载更早」用）。"""
        url = f"{NEWS_API}?page={page}&page_size={page_size}&zhibo_id={ZHIBO_ID}"
        try:
            response = self._transport.get(url, TIMEOUT)
        except requests.RequestException as exc:
            raise NetworkError(f"快讯请求失败: {exc}") from exc

        if response.status_code != 200:
            raise NetworkError(f"快讯接口返回 HTTP {response.status_code}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise FeedParseError(f"快讯响应不是合法 JSON: {exc}") from exc

        return parse_feed_page(payload)

    def close(self) -> None:
        self._transport.close()


class PriceClient:
    """新浪 hq 行情接口客户端（一次请求拿全部品种）。"""

    def __init__(self, session: requests.Session | None = None):
        self._session = session or _build_session()
        # hq 接口校验 Referer，缺失会返回空内容
        self._session.headers.update({"Referer": "https://finance.sina.com.cn/"})
        self._transport = ResilientSession(self._session, allow_fallback=session is None)

    def fetch(self, codes: list[str]) -> dict[str, dict]:
        """抓取一批品种的实时报价。

        Returns:
            ``{code: {price, change_pct, name, timestamp}}``，可能只含部分品种
            （上游对已收盘/停牌品种返回空行）。

        Raises:
            NetworkError: 网络失败。
        """
        if not codes:
            return {}
        url = HQ_API + ",".join(codes)
        try:
            response = self._transport.get(url, TIMEOUT)
        except requests.RequestException as exc:
            raise NetworkError(f"行情请求失败: {exc}") from exc

        if response.status_code != 200:
            raise NetworkError(f"行情接口返回 HTTP {response.status_code}")

        # 新浪 hq 返回 GBK 编码
        response.encoding = "gbk"
        return parse_hq(response.text)

    def close(self) -> None:
        self._transport.close()
