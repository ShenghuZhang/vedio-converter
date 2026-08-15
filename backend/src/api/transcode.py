"""
Transcode API - 转码侧接口
面向转码任务的触发、进度查询、取消
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .schemas import TranscodeStatusResponse, MessageResponse
from ..core import get_task_manager, TaskStatus, get_logger

logger = get_logger('transcode_api')

router = APIRouter(prefix="/transcode", tags=["transcode"])


class StartTranscodeRequest(BaseModel):
    output_format: str = 'hls'   # hls 或 mp4


@router.post("/{video_id}/start", response_model=TranscodeStatusResponse)
async def start_transcode(video_id: str, body: StartTranscodeRequest = StartTranscodeRequest()):
    """
    触发转码（按需转码）
    - output_format: 'hls' 或 'mp4'，默认 'hls'
    - 如果已就绪，直接返回 ready
    - 如果正在转码，返回当前进度
    - 如果还没转，加入转码队列开始转码
    """
    logger.info(f"开始转码: {video_id}, format={body.output_format}")
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if task.status == TaskStatus.ERROR:
        raise HTTPException(status_code=400, detail="Video in error state")

    if body.output_format not in ('hls', 'mp4'):
        raise HTTPException(status_code=400, detail="Invalid output_format, must be 'hls' or 'mp4'")

    task = task_manager.start_transcode(video_id, output_format=body.output_format)

    status_val = task.status.value if hasattr(task.status, 'value') else str(task.status)

    return TranscodeStatusResponse(
        video_id=task.id,
        status=status_val,
        progress=task.progress,
        status_message=task.status_message,
        output_format=task.output_format or 'hls',
        hls_ready=task.hls_ready,
        mp4_ready=task.mp4_ready,
        error_message=task.error_message,
    )


@router.get("/{video_id}/status", response_model=TranscodeStatusResponse)
async def get_transcode_status(video_id: str):
    """
    查询转码进度/状态
    前端轮询这个接口来获取实时进度
    """
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    status_val = task.status.value if hasattr(task.status, 'value') else str(task.status)

    return TranscodeStatusResponse(
        video_id=task.id,
        status=status_val,
        progress=task.progress,
        status_message=task.status_message,
        output_format=task.output_format or 'hls',
        hls_ready=task.hls_ready,
        mp4_ready=task.mp4_ready,
        error_message=task.error_message,
    )


@router.post("/{video_id}/cancel", response_model=MessageResponse)
async def cancel_transcode(video_id: str):
    """取消正在进行的转码（保留视频原文件）"""
    logger.info(f"取消转码: {video_id}")
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if task.status in [TaskStatus.TRANSCODING, TaskStatus.PREPARING]:
        task_manager.converter.cancel(video_id)
        logger.info(f"转码已取消: {video_id}")

    return MessageResponse(message="Transcode cancelled")
