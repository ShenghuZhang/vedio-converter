"""
Videos API - 用户侧视频接口
面向播放、浏览、上传、删除
"""
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, HTTPException, Request, Query, Depends
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session

from .schemas import (
    VideoResponse,
    VideoListResponse,
    MessageResponse,
    ImportUrlRequest,
    UpdateDefaultStartTimeRequest,
)
from ..core import (
    get_task_manager,
    get_logger,
    is_oss_storage_enabled,
    generate_signed_url,
)
from ..db import get_db
from ..services.video_service import VideoService

logger = get_logger('videos_api')

router = APIRouter(prefix="/videos", tags=["videos"])


def _safe_exists(path: str) -> bool:
    """安全地检查文件是否存在，权限问题等异常返回 False"""
    try:
        return Path(path).exists()
    except Exception:
        return False


def _get_cover_url(task) -> str:
    """获取封面图 URL（OSS 签名 URL 或 API 路径）"""
    base = "/api/videos"
    if not task.cover_path:
        return None
    if is_oss_storage_enabled() and getattr(task, 'cover_source', 'local') == 'oss':
        return generate_signed_url(task.cover_path)
    return f"{base}/{task.id}/cover"


def _get_mp4_url(task) -> str:
    """获取 MP4 播放 URL（OSS 签名 URL 或 API 路径）"""
    base = "/api/videos"
    if not task.mp4_ready or not task.mp4.output_path:
        return None
    # OSS 存储模式 + OSS 源输出 → 签名 URL
    if is_oss_storage_enabled() and task.mp4.output_source == 'oss':
        return generate_signed_url(task.mp4.output_path)
    # URL 源直接复用（直用源文件的情况）→ 生成签名 URL（如果是 OSS 的话）
    if task.mp4.output_source == 'url':
        return generate_signed_url(task.mp4.output_path)
    return f"{base}/{task.id}/mp4"


def video_to_response(task, db_video=None) -> VideoResponse:
    """
    将内存 Task + DB 记录合并为响应模型
    - task 提供动态状态（status/progress/error_message）
    - db_video 提供持久化字段（default_start_time 等）
    """
    # 封面 URL
    cover_url = _get_cover_url(task)

    # MP4 URL
    mp4_url = _get_mp4_url(task)

    # 可下载：仅本地文件源支持下载原文件
    source_type = getattr(task, 'source_type', 'local')
    can_download = (
        task.status not in ['error', 'cancelled']
        and source_type in ('local', 'oss', 'url')
    )

    # 视频时长
    duration = float(task.video_info.get('duration', 0)) if task.video_info else 0.0

    # 默认起始时间：优先从 task（内存）读，否则从 db_video 读
    default_start_time = getattr(task, 'default_start_time', 0.0) or 0.0
    if default_start_time == 0 and db_video:
        default_start_time = db_video.default_start_time or 0.0

    return VideoResponse(
        id=task.id,
        filename=task.filename,
        source_type=source_type,
        source_url=getattr(task, 'source_url', None),
        status=task.status,
        status_message=task.status_message,
        progress=task.progress,
        error_message=task.error_message,
        created_at=task.created_at.isoformat(),
        updated_at=task.updated_at.isoformat(),
        cover_url=cover_url,
        mp4_ready=task.mp4_ready,
        mp4_url=mp4_url,
        duration=duration,
        video_info=task.video_info,
        default_start_time=default_start_time,
        can_download=can_download,
        can_delete=True,
    )


@router.post("", response_model=VideoResponse)
async def upload_video(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """上传视频
    - 保存原始文件（本地或 OSS）
    - 后台自动检测元数据 + 生成封面
    - 不自动转码，需要调用 transcode API 触发
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    logger.info(f"上传请求: filename={file.filename}, size={len(content)} bytes")

    task_manager = get_task_manager()
    task = task_manager.create_task(file.filename, content)

    # 写入 DB
    service = VideoService(db)
    service.create_from_file(task.id, task.filename, task.original_path)

    logger.info(f"上传成功: task_id={task.id}")
    return video_to_response(task)


@router.post("/import-url", response_model=VideoResponse)
async def import_video_from_url(body: ImportUrlRequest, db: Session = Depends(get_db)):
    """
    从 URL 导入视频（流式读取，不下载完整文件到本地）
    - 支持任意公开 HTTP/HTTPS URL
    - 支持阿里云 OSS URL（配置了凭证时自动签名）
    - FFmpeg 直接以 URL 作为输入进行转码/播放
    """
    url = body.url.strip()

    # 基本校验
    if not url:
        raise HTTPException(status_code=400, detail="URL is required")

    if not url.startswith(('http://', 'https://', 'oss://')):
        raise HTTPException(
            status_code=400,
            detail="URL must start with http://, https://, or oss://"
        )

    logger.info(f"URL 导入请求: url={url}")

    task_manager = get_task_manager()
    task = task_manager.create_task_from_url(url)

    # 写入 DB
    service = VideoService(db)
    service.create_from_url(task.id, task.filename, task.source_url or url, task.original_path)

    logger.info(f"URL 导入成功: task_id={task.id}")
    return video_to_response(task)


@router.get("", response_model=VideoListResponse)
async def list_videos(db: Session = Depends(get_db)):
    """获取视频列表（按创建时间倒序）"""
    service = VideoService(db)
    task_manager = get_task_manager()

    # 从 DB 读列表，以 DB 为准（持久化）
    db_videos = service.list_all()
    result = []
    for db_v in db_videos:
        # 确保内存中有对应的 task
        task = task_manager.get_task(db_v.id)
        if not task:
            # DB 有但内存没有（异常情况），同步到内存
            service._sync_db_to_task(db_v, reset_status=True)
            task = task_manager.get_task(db_v.id)
        if task:
            result.append(video_to_response(task, db_v))

    return VideoListResponse(videos=result)


@router.get("/{video_id}", response_model=VideoResponse)
async def get_video(video_id: str, db: Session = Depends(get_db)):
    """获取单个视频详情"""
    service = VideoService(db)
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)
    db_video = service.get(video_id)

    if not task and not db_video:
        raise HTTPException(status_code=404, detail="Video not found")

    # 如果内存没有但 DB 有，同步过来
    if not task and db_video:
        service._sync_db_to_task(db_video, reset_status=True)
        task = task_manager.get_task(video_id)

    return video_to_response(task, db_video)


@router.delete("/{video_id}", response_model=MessageResponse)
async def delete_video(video_id: str, db: Session = Depends(get_db)):
    """删除视频（清理 DB 记录 + 所有相关文件）"""
    logger.info(f"删除视频: {video_id}")
    service = VideoService(db)
    task_manager = get_task_manager()

    # 先从 DB 删除
    db_deleted = service.delete(video_id)
    # 再从内存删除（清理文件）
    task_deleted = task_manager.delete_task(video_id)

    if not db_deleted and not task_deleted:
        logger.warning(f"删除失败: 视频不存在 {video_id}")
        raise HTTPException(status_code=404, detail="Video not found")

    logger.info(f"删除成功: {video_id}")
    return MessageResponse(message="Video deleted")


@router.patch("/{video_id}/default-start-time", response_model=VideoResponse)
async def update_default_start_time(
    video_id: str,
    body: UpdateDefaultStartTimeRequest,
    db: Session = Depends(get_db),
):
    """更新视频的默认播放起始时间"""
    logger.info(f"设置默认起始时间: {video_id}, start_time={body.start_time}")
    service = VideoService(db)
    task_manager = get_task_manager()

    if not service.get(video_id) and not task_manager.get_task(video_id):
        raise HTTPException(status_code=404, detail="Video not found")

    db_video = service.set_default_start_time(video_id, body.start_time)
    task = task_manager.get_task(video_id)

    if not task:
        # 内存没有，从 DB 同步
        service._sync_db_to_task(db_video, reset_status=True)
        task = task_manager.get_task(video_id)

    logger.info(f"默认起始时间设置成功: {video_id}, start_time={body.start_time}")
    return video_to_response(task, db_video)


@router.get("/{video_id}/cover")
async def get_video_cover(video_id: str):
    """获取视频封面图
    - OSS 存储: 302 重定向到签名 URL
    - 本地存储: 直接返回文件
    """
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if not task.cover_path:
        raise HTTPException(status_code=404, detail="Cover not found")

    # OSS 存储：重定向到签名 URL
    if is_oss_storage_enabled() and task.cover_source == 'oss':
        signed_url = generate_signed_url(task.cover_path)
        return RedirectResponse(url=signed_url)

    # 本地存储：直接返回文件
    if not Path(task.cover_path).exists():
        raise HTTPException(status_code=404, detail="Cover not found")

    return FileResponse(
        path=task.cover_path,
        media_type='image/jpeg'
    )


@router.get("/{video_id}/download")
async def download_video(video_id: str):
    """下载原始视频文件
    - OSS 存储: 302 重定向到签名 URL
    - 本地存储: 直接返回文件
    """
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if task.status in ['error', 'cancelled']:
        raise HTTPException(status_code=400, detail="Video not available")

    # OSS 存储：重定向到签名 URL
    if is_oss_storage_enabled() and task.source_type == 'oss':
        signed_url = generate_signed_url(task.original_path)
        # 添加下载文件名
        from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
        parsed = urlparse(signed_url)
        # 尝试在签名 URL 中加入 response-content-disposition（OSS 支持）
        # 简化处理：直接重定向，浏览器会根据 URL 判断
        return RedirectResponse(url=signed_url)

    # URL 源：重定向到原始 URL
    if task.source_type == 'url':
        return RedirectResponse(url=task.original_path)

    # 本地存储
    if not task.original_path or not Path(task.original_path).exists():
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(
        path=str(task.original_path),
        filename=task.filename,
        media_type='application/octet-stream'
    )


@router.get("/{video_id}/mp4")
async def get_mp4_video(
    video_id: str,
    request: Request,
    start: float = Query(0, ge=0, description="从第几秒开始播放"),
):
    """获取转码后的 MP4 文件
    - 无 start 参数：
      - OSS 存储: 302 重定向到签名 URL（OSS 原生支持 Range 拖动）
      - 本地存储: 返回完整文件，支持 HTTP Range 拖动
    - 有 start 参数：从指定时间开始流式输出（FFmpeg -ss，秒开）
    """
    task_manager = get_task_manager()
    task = task_manager.get_task(video_id)

    if not task:
        raise HTTPException(status_code=404, detail="Video not found")

    if not task.mp4_ready or not task.mp4.output_path:
        raise HTTPException(status_code=400, detail="MP4 not ready, start transcode first")

    # 指定起始时间：用 FFmpeg -ss 快速跳转后流式输出
    if start > 0:
        import uuid
        stream_id = f"mp4seek-{video_id}-{uuid.uuid4().hex[:8]}"

        # 获取可用于 FFmpeg 输入的路径
        if is_oss_storage_enabled() and task.mp4.output_source == 'oss':
            input_path = generate_signed_url(task.mp4.output_path)
        elif task.mp4.output_source == 'url':
            # URL 源：重新生成签名（避免过期）
            input_path = generate_signed_url(task.mp4.output_path)
        else:
            input_path = task.mp4.output_path
            if not Path(input_path).exists():
                raise HTTPException(status_code=404, detail="MP4 file not found")

        def stream_from_start():
            process = task_manager.converter.stream_mp4_pipe(
                stream_id=stream_id,
                input_path=input_path,
                start_time=start,
                copy=True,        # MP4 缓存肯定是 H.264/AAC，直接 copy
                use_fmp4=False,   # 输出 faststart MP4
            )
            try:
                while True:
                    chunk = process.stdout.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                task_manager.converter.cancel(stream_id)

        return StreamingResponse(
            stream_from_start(),
            media_type='video/mp4',
            headers={
                "Accept-Ranges": "none",
                "Cache-Control": "no-cache",
            },
        )

    # 无 start 参数
    # OSS 存储：重定向到签名 URL（OSS 原生支持 Range）
    if is_oss_storage_enabled() and task.mp4.output_source == 'oss':
        signed_url = generate_signed_url(task.mp4.output_path)
        return RedirectResponse(url=signed_url)

    # URL 源：重新生成签名后重定向
    if task.mp4.output_source == 'url':
        signed_url = generate_signed_url(task.mp4.output_path)
        return RedirectResponse(url=signed_url)

    # 本地存储：支持 HTTP Range
    mp4_path = Path(task.mp4.output_path)
    if not mp4_path.exists():
        raise HTTPException(status_code=404, detail="MP4 file not found")

    file_size = mp4_path.stat().st_size
    range_header = request.headers.get("range")

    # 无 Range 请求：返回完整文件
    if not range_header:
        return FileResponse(
            path=str(mp4_path),
            media_type='video/mp4',
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(file_size),
            },
        )

    # 解析 Range（只支持 bytes=start-end 格式）
    try:
        range_val = range_header.strip().lower()
        if not range_val.startswith("bytes="):
            raise ValueError("Unsupported range unit")
        range_part = range_val[6:]
        if "," in range_part:
            # 多段 Range 简化处理：只返回第一段
            range_part = range_part.split(",")[0]

        start_str, end_str = range_part.split("-", 1)
        byte_start = int(start_str) if start_str else 0
        byte_end = int(end_str) if end_str else file_size - 1

        # 边界校验
        if byte_start >= file_size or byte_end < byte_start:
            raise HTTPException(status_code=416, detail="Range Not Satisfiable")
        byte_end = min(byte_end, file_size - 1)
        chunk_size = byte_end - byte_start + 1
    except HTTPException:
        raise
    except Exception:
        # Range 解析失败，回退到完整文件
        return FileResponse(
            path=str(mp4_path),
            media_type='video/mp4',
            headers={"Accept-Ranges": "bytes"},
        )

    # 流式返回指定范围
    def iter_file():
        with open(mp4_path, 'rb') as f:
            f.seek(byte_start)
            remaining = chunk_size
            while remaining > 0:
                chunk = f.read(min(64 * 1024, remaining))  # 64KB 块
                if not chunk:
                    break
                yield chunk
                remaining -= len(chunk)

    return StreamingResponse(
        iter_file(),
        status_code=206,
        media_type='video/mp4',
        headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {byte_start}-{byte_end}/{file_size}",
            "Content-Length": str(chunk_size),
        },
    )
