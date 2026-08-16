
"""
实时流 API - 纯内存管道，不落盘
fMP4 碎片化流，前端用 MSE 播放
"""
import uuid
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..core import get_task_manager, get_logger

logger = get_logger('stream_api')

router = APIRouter(prefix="/videos", tags=["stream"])


def _get_video_and_check(video_id: str):
    """获取任务并检查视频是否存在（支持本地文件和 URL 源）"""
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)
    if not task:
        raise HTTPException(status_code=404, detail="Video not found")
    if not task.original_path:
        raise HTTPException(status_code=404, detail="Original file not found")

    # 本地文件源需要检查文件是否存在
    source_type = getattr(task, 'source_type', 'local')
    if source_type == 'local' and not Path(task.original_path).exists():
        raise HTTPException(status_code=404, detail="Original file not found")

    return task


def _can_copy(task) -> bool:
    """判断是否可以用 -c copy 转封装（源编码为浏览器兼容的 H.264 + AAC）"""
    video_info = task.video_info or {}
    vcodec = video_info.get('video_codec', '')
    acodec = video_info.get('audio_codec', '')
    return vcodec == 'h264' and acodec in ('aac', 'mp3', None)


def _stream_generator(converter, stream_id, input_path, start_time, copy):
    """生成器：从 FFmpeg stdout 读取 fMP4 数据并逐块产出"""
    process = None
    try:
        logger.info(f"启动实时流 FFmpeg: {stream_id}, input={input_path[:80] if input_path else ''}, copy={copy}")
        process = converter.stream_mp4_pipe(
            stream_id=stream_id,
            input_path=input_path,
            start_time=start_time,
            copy=copy,
            use_fmp4=True,    # 输出 fMP4 碎片化格式，适合流式 MSE 播放
        )
        chunk_count = 0
        while True:
            chunk = process.stdout.read(64 * 1024)  # 64KB 块
            if not chunk:
                break
            chunk_count += 1
            yield chunk
        logger.info(f"实时流结束: {stream_id}, 共输出 {chunk_count} 个数据块")
    except Exception as e:
        logger.exception(f"实时流异常: {stream_id}, {e}")
    finally:
        if process:
            try:
                process.terminate()
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        converter.cancel(stream_id)


@router.get("/{video_id}/stream")
async def stream_video(
    video_id: str,
    start: float = Query(0.0, ge=0, description="起始时间（秒）"),
):
    """
    实时视频流（纯内存管道，不落盘）
    输出 fMP4（碎片化 MP4），前端用 MSE + SourceBuffer 播放
    - 优先转封装 (-c copy)：源为 H.264/AAC 时秒开，CPU 极低
    - 自动 fallback：源编码不兼容时实时重编码 (libx264)
    - 拖动时通过 start 参数重新请求，FFmpeg -ss 快速跳转
    """
    task = _get_video_and_check(video_id)
    task_manager = get_task_manager()

    # 获取正确的 FFmpeg 输入路径（OSS key → 签名 URL，URL → 重新签名）
    input_path = task_manager.get_input_path(task)

    copy = _can_copy(task)
    mode = 'copy' if copy else 'reencode'
    stream_id = f"stream-{video_id}-{uuid.uuid4().hex[:8]}"

    logger.info(f"实时流请求: {video_id}, start={start}s, mode={mode}, stream_id={stream_id}")
    logger.info(f"实时流输入路径类型: {task.source_type}, 输入: {input_path[:100] if input_path else ''}...")

    headers = {
        'X-Transcode-Mode': 'copy' if copy else 'reencode',
        'Cache-Control': 'no-cache',
        'Accept-Ranges': 'none',
    }

    return StreamingResponse(
        _stream_generator(
            converter=task_manager.converter,
            stream_id=stream_id,
            input_path=input_path,
            start_time=start,
            copy=copy,
        ),
        media_type='video/mp4',
        headers=headers,
    )
