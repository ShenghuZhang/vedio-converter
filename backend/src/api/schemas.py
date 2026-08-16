"""
API 数据模型
分为 Videos（用户侧）和 Transcode（转码侧）两组
"""
from pydantic import BaseModel
from typing import Optional, List, Dict, Any


class HealthResponse(BaseModel):
    """健康检查响应"""
    status: str
    ffmpeg_available: bool


# ============================================================
# Videos API - 用户侧视频模型
# ============================================================

class VideoResponse(BaseModel):
    """视频信息（用户侧）"""
    id: str
    filename: str
    source_type: str = 'local'      # 'local' | 'url'
    source_url: Optional[str] = None  # source_type='url' 时的原始 URL
    status: str                     # uploaded / ready / transcoding / error
    status_message: str
    progress: float = 0.0           # 转码进度 0.0 ~ 1.0
    error_message: Optional[str] = None
    created_at: str
    updated_at: str
    cover_url: Optional[str] = None
    hls_ready: bool = False
    hls_url: Optional[str] = None
    mp4_ready: bool = False
    mp4_url: Optional[str] = None
    duration: float = 0.0
    video_info: Dict[str, Any] = {}
    default_start_time: float = 0.0     # 默认播放起始时间（秒）
    can_download: bool = False
    can_delete: bool = True


class VideoListResponse(BaseModel):
    """视频列表响应"""
    videos: List[VideoResponse]


class ImportUrlRequest(BaseModel):
    """URL 导入请求"""
    url: str


class UpdateDefaultStartTimeRequest(BaseModel):
    """更新默认播放起始时间请求"""
    start_time: float


# ============================================================
# Transcode API - 转码侧模型
# ============================================================

class FormatState(BaseModel):
    """单种格式的转码状态"""
    status: str                     # idle / queued / preparing / transcoding / ready / error / cancelled
    progress: float = 0.0
    status_message: str = ""
    error_message: Optional[str] = None
    ready: bool = False


class TranscodeStatusResponse(BaseModel):
    """转码状态/进度响应 - HLS 和 MP4 各自独立"""
    video_id: str
    status: str                     # 整体状态（兼容旧字段，取正在转码的格式状态）
    progress: float                 # 整体进度（兼容旧字段）
    status_message: str
    output_format: str = 'hls'      # 兼容旧字段
    hls_ready: bool
    mp4_ready: bool = False
    error_message: Optional[str] = None
    # 各自独立的详细状态
    hls: FormatState
    mp4: FormatState


class MessageResponse(BaseModel):
    """通用消息响应"""
    message: str
