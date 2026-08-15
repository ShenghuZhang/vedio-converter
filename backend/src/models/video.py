"""
视频 ORM 模型
"""
from datetime import datetime
from sqlalchemy import Column, String, Integer, Float, BigInteger, DateTime
from ..db.database import Base


class VideoModel(Base):
    """视频记录表"""
    __tablename__ = "videos"

    id = Column(String(36), primary_key=True, index=True)
    filename = Column(String(255), nullable=False)
    source_type = Column(String(16), nullable=False, default='local')  # local / url
    source_url = Column(String(1024), nullable=True)  # source_type=url 时的原始 URL
    original_path = Column(String(1024), nullable=False)  # 本地路径 或 URL（FFmpeg 输入）
    cover_path = Column(String(1024), nullable=True)
    hls_dir = Column(String(1024), nullable=True)
    hls_ready = Column(Integer, default=0)
    mp4_path = Column(String(1024), nullable=True)
    mp4_ready = Column(Integer, default=0)
    default_start_time = Column(Float, default=0.0)  # 默认播放起始时间（秒）
    duration = Column(Float, default=0.0)
    video_codec = Column(String(64), nullable=True)
    audio_codec = Column(String(64), nullable=True)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    format = Column(String(64), nullable=True)
    size = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
