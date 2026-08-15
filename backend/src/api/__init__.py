"""
API 层
- videos: 用户侧视频接口
- transcode: 转码侧接口
- stream: 实时流接口（纯内存管道）
"""
from fastapi import APIRouter

from .videos import router as videos_router
from .transcode import router as transcode_router
from .stream import router as stream_router

# 聚合路由（统一 /api 前缀）
router = APIRouter(prefix="/api")
router.include_router(videos_router)
router.include_router(transcode_router)
router.include_router(stream_router)

# 健康检查（放在 API 根路径下）
import os
import shutil


@router.get("/health")
async def health_check():
    """健康检查
    检查 FFmpeg/FFprobe 可执行文件是否存在（避免在容器内启动进程慢导致超时）
    """
    ffmpeg_path = shutil.which('ffmpeg') or '/usr/bin/ffmpeg'
    ffprobe_path = shutil.which('ffprobe') or '/usr/bin/ffprobe'

    ffmpeg_ok = (
        os.path.isfile(ffmpeg_path)
        and os.access(ffmpeg_path, os.X_OK)
        and os.path.isfile(ffprobe_path)
        and os.access(ffprobe_path, os.X_OK)
    )

    return {
        "status": "ok" if ffmpeg_ok else "ffmpeg_missing",
        "ffmpeg_available": ffmpeg_ok
    }


__all__ = ['router']
