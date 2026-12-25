"""AI-Kit 7x24 财经快讯 —— 应用包。

分层结构：

- ``theme``      设计令牌 + 全局样式表（全应用只挂一份 QSS）
- ``config``     配置读写与边界校验
- ``logging_setup`` 日志初始化
- ``models``     新闻 / 行情数据模型与容错解析
- ``net``        HTTP 层（会话复用、重试、退避、超时）
- ``workers``    后台线程
- ``icons``      QPainter 矢量图标
- ``widgets``    可复用控件（新闻卡片、价格卡片、虚拟列表、标题栏、状态栏）
- ``windows``    主窗口 / 迷你窗 / 设置对话框

入口仍是 ``xinlang_news_fetcher.py``，它从这里再导出全部公开符号，
保证旧的调用方与 PyInstaller 打包配置继续可用。
"""

__version__ = "2.0.0"
