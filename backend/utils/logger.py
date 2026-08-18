"""
统一日志工具。

提供 setup_logger / get_logger 两个函数，避免各模块重复配置 StreamHandler / 格式。
格式与项目其他模块一致：[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s
"""

import logging
import threading
from typing import Dict, Optional

# 模块级锁，保证多线程下 logger 配置不重复
_lock = threading.Lock()

# 已配置过的 logger 名集合（避免重复添加 handler）
_configured: Dict[str, bool] = {}

# 统一日志格式
LOG_FORMAT = "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"


def setup_logger(name: str, level: int = logging.INFO) -> logging.Logger:
    """
    创建并配置一个 Logger 实例（线程安全，重复调用不会重复加 handler）。

    用法：
        from backend.utils.logger import setup_logger
        logger = setup_logger("my_module", level=logging.DEBUG)
        logger.info("服务启动")

    Args:
        name:  Logger 名称（通常传 __name__）
        level: 日志级别，默认 logging.INFO

    Returns:
        配置好的 logging.Logger
    """
    logger = logging.getLogger(name)
    logger.setLevel(level)

    with _lock:
        if name in _configured:
            return logger

        # 已经有 handler（可能被其他模块配置过），只保证 level
        if logger.handlers:
            _configured[name] = True
            return logger

        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)
        )
        logger.addHandler(handler)
        # 不向上传播，避免与 root logger 重复打印
        logger.propagate = False
        _configured[name] = True

    return logger


def get_logger(name: str) -> logging.Logger:
    """
    获取 Logger：如果该名称尚未配置，则按默认 INFO 级别配置一次。

    用法：
        from backend.utils.logger import get_logger
        logger = get_logger(__name__)
        logger.info("hello")

    Args:
        name: Logger 名称

    Returns:
        logging.Logger
    """
    logger = logging.getLogger(name)
    if name in _configured:
        return logger
    return setup_logger(name, level=logging.INFO)
