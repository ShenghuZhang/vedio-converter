"""
Transcode API - 转码侧接口
面向转码任务的触发、进度查询、取消
HLS 和 MP4 转码完全独立
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .schemas import TranscodeStatusResponse, FormatState, MessageResponse
from ..core import get_task_manager, TranscodeStatus, get_logger

logger = get_logger('transcode_api')

router = APIRouter(prefix="/transcode", tags=["transcode"])


class StartTranscodeRequest(BaseModel):
    output_format: str = 'hls'   # hls 或 mp4


def _format_state_to_response(state) -> FormatState:
    """将 FormatTranscodeState 转为 API 响应模型"""
    return FormatState(
        status=state.status.value if hasattr(state.status, 'value') else str(state.status),
        progress=state.progress,
        status_message=state.status_message,
        error_message=state.error_message,
        ready=state.ready,
    )


def _build_transcode_response(task) -> TranscodeStatusResponse:
    """构建转码状态响应"""
    overall_status = task._overall_status()
    overall_progress = task._overall_progress()

    # 推断 output_format（哪个正在转码就是哪个，否则取已就绪的，默认 hls）
    output_format = 'hls'
    if task.hls.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
        output_format = 'hls'
    elif task.mp4.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
        output_format = 'mp4'
    elif task.hls.ready and not task.mp4.ready:
        output_format = 'hls'
    elif task.mp4.ready and not task.hls.ready:
        output_format = 'mp4'

    # 错误消息：优先取正在转码的格式的错误
    error_message = None
    if task.hls.status == TranscodeStatus.ERROR:
        error_message = task.hls.error_message
    elif task.mp4.status == TranscodeStatus.ERROR:
        error_message = task.mp4.error_message

    return TranscodeStatusResponse(
        video_id=task.id,
        status=overall_status,
        progress=overall_progress,
        status_message=task.status_message,
        output_format=output_format,
        hls_ready=task.hls.ready,
        mp4_ready=task.mp4.ready,
        error_message=error_message,
        hls=_format_state_to_response(task.hls),
        mp4=_format_state_to_response(task.mp4),
    )


@router.post("/{video_id}/start", response_model=TranscodeStatusResponse)
async def start_transcode(video_id: str, body: StartTranscodeRequest = StartTranscodeRequest()):
    """
    触发转码（按需转码）
    - output_format: 'hls' 或 'mp4'，默认 'hls'
    - 两种格式完全独立，各自有自己的状态和队列
    - 如果对应格式已就绪，直接返回 ready
    - 如果对应格式正在转码，返回当前进度
    - 如果对应格式还没转，加入转码队列开始转码
    """
    logger.info(f"开始转码: {video_id}, format={body.output_format}")
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if body.output_format not in ('hls', 'mp4'):
        raise HTTPException(status_code=400, detail="Invalid output_format, must be 'hls' or 'mp4'")

    # 检查对应格式是否为错误状态
    state = task.hls if body.output_format == 'hls' else task.mp4
    if state.status == TranscodeStatus.ERROR:
        # 错误状态下允许重试，重置状态后重新加入队列
        logger.info(f"重试 {body.output_format} 转码: {video_id}")

    task = task_manager.start_transcode(video_id, output_format=body.output_format)

    return _build_transcode_response(task)


@router.get("/{video_id}/status", response_model=TranscodeStatusResponse)
async def get_transcode_status(video_id: str):
    """
    查询转码进度/状态
    返回 HLS 和 MP4 各自独立的状态
    前端轮询这个接口来获取实时进度
    """
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    return _build_transcode_response(task)


@router.post("/{video_id}/cancel", response_model=MessageResponse)
async def cancel_transcode(video_id: str, output_format: str = 'hls'):
    """
    取消正在进行的转码（保留视频原文件）
    - output_format: 'hls' 或 'mp4'，默认 'hls'
    只取消指定格式的转码
    """
    logger.info(f"取消转码: {video_id}, format={output_format}")
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if output_format not in ('hls', 'mp4'):
        raise HTTPException(status_code=400, detail="Invalid output_format")

    state = task.hls if output_format == 'hls' else task.mp4
    if state.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
        task_manager.converter.cancel(video_id)
        logger.info(f"{output_format} 转码已取消: {video_id}")

    return MessageResponse(message="Transcode cancelled")
