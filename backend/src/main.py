
"""
视频转码器 - 后端主入口
"""
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .api import router
from .db import init_db, SessionLocal
from .core import (
    get_task_manager,
    setup_logger,
    get_logger,
    get_trace_id,
    set_trace_id,
    generate_trace_id,
)
from .services.video_service import VideoService


# 初始化日志
setup_logger()
logger = get_logger('main')


app = FastAPI(title="Video Converter API", version="1.0.0")

# 配置 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 在 Docker 环境中允许所有来源（生产环境应限制）
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ========= TraceId + 请求日志中间件 =========
@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    """
    为每个请求生成/传递 trace_id
    - 优先从请求头 X-Trace-Id 获取
    - 没有则生成新的
    - 存入 contextvars，日志中自动携带
    - 响应头返回 X-Trace-Id
    """
    # 从请求头获取或生成 trace_id
    trace_id = request.headers.get("X-Trace-Id") or generate_trace_id()
    set_trace_id(trace_id)

    start_time = time.time()
    client_ip = request.client.host if request.client else "-"

    log = get_logger('http')
    log.info(f"→ {request.method} {request.url.path} (from {client_ip})")

    response = await call_next(request)

    # 响应头返回 trace_id
    response.headers["X-Trace-Id"] = trace_id

    duration_ms = int((time.time() - start_time) * 1000)
    log.info(f"← {request.method} {request.url.path} → {response.status_code} ({duration_ms}ms)")

    return response


# 注册路由
app.include_router(router)


@app.on_event("startup")
async def on_startup():
    """服务启动时初始化数据库 + 加载数据"""
    log = get_logger('startup')
    log.info("正在初始化数据库...")

    # 等待 MySQL 就绪（Docker Compose 中 MySQL 启动需要时间）
    for attempt in range(30):
        try:
            init_db()
            log.info("数据库连接成功")
            break
        except Exception as e:
            if attempt < 29:
                time.sleep(2)
            else:
                log.warning(f"数据库初始化失败: {e}")
                return

    # 从 DB 加载视频记录到内存
    try:
        db = SessionLocal()
        service = VideoService(db)
        count = len(service.list_all())
        service.load_all_to_memory()

        # 注册生命周期钩子：状态变化时同步到 DB
        task_manager = get_task_manager()
        task_manager.set_hooks(
            on_prepare_done=lambda tid, vinfo, cover: service.update_video_info(tid, vinfo, cover),
            on_transcode_done=lambda tid, fmt, ok, path: (
                service.set_hls_ready(tid, path) if (fmt == 'hls' and ok) else
                service.set_mp4_ready(tid, path) if (fmt == 'mp4' and ok) else None
            ),
        )

        db.close()
        log.info(f"数据库初始化完成，已加载 {count} 个视频记录")
    except Exception as e:
        log.warning(f"加载视频数据失败: {e}")


@app.get("/")
async def root():
    """根路径"""
    return {
        "name": "Video Converter API",
        "version": "1.0.0",
        "docs": "/docs"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

