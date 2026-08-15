"""
请求上下文
使用 contextvars 保存 trace_id 等请求级变量，协程安全
"""
from contextvars import ContextVar
import uuid

# 当前请求的 trace_id
trace_id_var: ContextVar[str] = ContextVar('trace_id', default='-')


def get_trace_id() -> str:
    """获取当前 trace_id"""
    return trace_id_var.get()


def set_trace_id(trace_id: str) -> None:
    """设置 trace_id"""
    trace_id_var.set(trace_id)


def generate_trace_id() -> str:
    """生成新的 trace_id（UUID 前 12 位，简短易读）"""
    return uuid.uuid4().hex[:12]
