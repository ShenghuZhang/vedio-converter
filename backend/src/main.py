
"""
视频转码器 - 后端主入口
"""
import time
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import router
from .db import init_db, SessionLocal
from .core import get_task_manager
from .services.video_service import VideoService


app = FastAPI(title="Video Converter API", version="1.0.0")

# 配置 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 在 Docker 环境中允许所有来源（生产环境应限制）
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(router)


@app.on_event("startup")
async def on_startup():
    """服务启动时初始化数据库 + 加载数据"""
    # 等待 MySQL 就绪（Docker Compose 中 MySQL 启动需要时间）
    for attempt in range(30):
        try:
            init_db()
            break
        except Exception as e:
            if attempt < 29:
                time.sleep(2)
            else:
                print(f"[WARN] 数据库初始化失败: {e}")
                return

    # 从 DB 加载视频记录到内存
    try:
        db = SessionLocal()
        service = VideoService(db)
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
        print("[INFO] 数据库初始化完成，视频记录已加载到内存")
    except Exception as e:
        print(f"[WARN] 加载视频数据失败: {e}")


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

