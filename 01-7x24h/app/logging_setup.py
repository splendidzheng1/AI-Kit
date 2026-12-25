"""日志初始化。

旧实现用 ``print`` 报错。在窗口模式下（PyInstaller ``console=False``）这些
输出直接丢失，出问题时无从查证。这里统一走 ``logging``，落到用户目录下的
滚动日志文件，同时保留 stderr 输出便于命令行调试。
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path

_CONFIGURED = False
_LOG_PATH: Path | None = None


def default_log_dir() -> Path:
    """选一个可写的日志目录：Windows 走 LOCALAPPDATA，其余走 ~/.local/state。"""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / "AI-Kit" / "XinlangNews" / "logs"
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "ai-kit" / "xinlang-news" / "logs"


def setup_logging(level: int = logging.INFO) -> Path | None:
    """初始化根日志。重复调用是安全的（只生效一次）。

    Returns:
        实际写入的日志文件路径；目录不可写时返回 ``None``（仅 stderr）。
    """
    global _CONFIGURED, _LOG_PATH
    if _CONFIGURED:
        return _LOG_PATH
    _CONFIGURED = True

    root = logging.getLogger()
    root.setLevel(level)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)-7s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(fmt)
    root.addHandler(stream)

    try:
        log_dir = default_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "app.log"
        file_handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
        _LOG_PATH = path
    except OSError as exc:
        root.warning("日志文件不可用，仅输出到 stderr: %s", exc)

    # 第三方库降噪：requests/urllib3 的重试日志会淹没我们自己的信息
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)
    return _LOG_PATH


def log_path() -> Path | None:
    return _LOG_PATH
