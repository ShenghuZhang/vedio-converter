"""
统一日志配置
- 格式：[时间] [级别] [trace_id] [模块名] 消息
- trace_id 从 contextvars 读取
- 输出到 stdout（Docker 标准做法）
"""
import os
import logging
from .context import get_trace_id


class TraceIdFilter(logging.Filter):
    """日志过滤器：将 trace_id 注入到日志记录"""
    def filter(self, record):
        record.trace_id = get_trace_id()
        return True


def setup_logger(name: str = None, level: str = None) -> logging.Logger:
    """
    获取/配置 logger
    :param name: logger 名称，不传则返回 root logger
    :param level: 日志级别，默认从环境变量 LOG_LEVEL 读取，否则 INFO
    """
    if level is None:
        level = os.getenv('LOG_LEVEL', 'INFO').upper()

    # 只配置一次 root logger
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        root_logger.setLevel(level)

        # 控制台 handler
        handler = logging.StreamHandler()
        handler.setLevel(level)

        # 格式化
        formatter = logging.Formatter(
            fmt='[%(asctime)s] [%(levelname)s] [%(trace_id)s] [%(name)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        handler.setFormatter(formatter)

        # 注入 trace_id
        handler.addFilter(TraceIdFilter())

        root_logger.addHandler(handler)

    return logging.getLogger(name) if name else root_logger


def get_logger(name: str) -> logging.Logger:
    """获取指定名称的 logger（自动配置）"""
    setup_logger()  # 确保 root 已配置
    return logging.getLogger(name)
