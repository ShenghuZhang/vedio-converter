"""
视频服务层
协调数据库持久化 和 内存中的 TaskManager
"""
from typing import List, Optional
from datetime import datetime
from sqlalchemy.orm import Session
from ..models import VideoModel
from ..core import get_task_manager, TranscodeStatus


class VideoService:
    """视频服务：DB + TaskManager 协调"""

    def __init__(self, db: Session):
        self.db = db
        self.task_manager = get_task_manager()

    # ============================================================
    # 从 DB 加载数据到 TaskManager（启动时调用）
    # ============================================================
    def load_all_to_memory(self):
        """
        启动时从数据库加载所有视频到内存中的 TaskManager
        转码状态统一重置为 idle（因为进程已不存在，运行中的转码会丢失）
        """
        videos = self.db.query(VideoModel).all()
        for v in videos:
            self._sync_db_to_task(v, reset_status=True)

    # ============================================================
    # 创建视频
    # ============================================================
    def create_from_file(self, task_id: str, filename: str, original_path: str) -> VideoModel:
        """本地上传创建"""
        now = datetime.utcnow()
        db_video = VideoModel(
            id=task_id,
            filename=filename,
            source_type='local',
            source_url=None,
            original_path=original_path,
            created_at=now,
            updated_at=now,
        )
        self.db.add(db_video)
        self.db.commit()
        self.db.refresh(db_video)
        return db_video

    def create_from_url(self, task_id: str, filename: str, source_url: str, original_path: str) -> VideoModel:
        """URL 导入创建"""
        now = datetime.utcnow()
        db_video = VideoModel(
            id=task_id,
            filename=filename,
            source_type='url',
            source_url=source_url,
            original_path=original_path,
            created_at=now,
            updated_at=now,
        )
        self.db.add(db_video)
        self.db.commit()
        self.db.refresh(db_video)
        return db_video

    # ============================================================
    # 查询
    # ============================================================
    def get(self, video_id: str) -> Optional[VideoModel]:
        return self.db.query(VideoModel).filter(VideoModel.id == video_id).first()

    def list_all(self) -> List[VideoModel]:
        return self.db.query(VideoModel).order_by(VideoModel.created_at.desc()).all()

    # ============================================================
    # 更新视频信息（检测完成后调用）
    # ============================================================
    def update_video_info(self, video_id: str, video_info: dict, cover_path: Optional[str] = None):
        """检测元数据 + 封面生成完成后，更新 DB"""
        db_video = self.get(video_id)
        if not db_video:
            return

        db_video.duration = video_info.get('duration', 0.0)
        db_video.video_codec = video_info.get('video_codec')
        db_video.audio_codec = video_info.get('audio_codec')
        db_video.width = video_info.get('width')
        db_video.height = video_info.get('height')
        db_video.format = video_info.get('format')
        db_video.size = video_info.get('size')
        if cover_path:
            db_video.cover_path = cover_path
        db_video.updated_at = datetime.utcnow()
        self.db.commit()

    # ============================================================
    # 转码完成更新
    # ============================================================
    def set_hls_ready(self, video_id: str, hls_dir: str):
        db_video = self.get(video_id)
        if not db_video:
            return
        db_video.hls_ready = 1
        db_video.hls_dir = hls_dir
        db_video.updated_at = datetime.utcnow()
        self.db.commit()

    def set_mp4_ready(self, video_id: str, mp4_path: str):
        db_video = self.get(video_id)
        if not db_video:
            return
        db_video.mp4_ready = 1
        db_video.mp4_path = mp4_path
        db_video.updated_at = datetime.utcnow()
        self.db.commit()

    def set_transcode_error(self, video_id: str, error_message: str):
        """转码出错时记录错误信息（存到 task，DB 里不单独存错误字段，主要靠内存）"""
        # 转码状态是内存管理，DB 只持久化静态信息，这里不用更新
        pass

    # ============================================================
    # 默认起始时间
    # ============================================================
    def set_default_start_time(self, video_id: str, start_time: float) -> Optional[VideoModel]:
        db_video = self.get(video_id)
        if not db_video:
            return None
        db_video.default_start_time = max(0.0, float(start_time))
        db_video.updated_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(db_video)
        # 同步更新内存中的 task
        task = self.task_manager.get_task(video_id)
        if task:
            task.default_start_time = db_video.default_start_time
        return db_video

    # ============================================================
    # 删除
    # ============================================================
    def delete(self, video_id: str) -> bool:
        db_video = self.get(video_id)
        if not db_video:
            return False
        self.db.delete(db_video)
        self.db.commit()
        return True

    # ============================================================
    # 内部工具：DB 模型 → 内存 Task 同步
    # ============================================================
    def _sync_db_to_task(self, db_video: VideoModel, reset_status: bool = False):
        """将 DB 记录同步到内存 TaskManager"""
        from ..core.task_manager import Task, FormatTranscodeState

        task = self.task_manager.get_task(db_video.id)
        if task:
            # 已存在，更新字段
            task.filename = db_video.filename
            task.cover_path = db_video.cover_path
            task.default_start_time = db_video.default_start_time
            task.video_info = {
                'duration': db_video.duration,
                'video_codec': db_video.video_codec,
                'audio_codec': db_video.audio_codec,
                'width': db_video.width,
                'height': db_video.height,
                'format': db_video.format,
                'size': db_video.size,
            }
            # 更新 HLS 状态
            if db_video.hls_ready and db_video.hls_dir:
                task.hls.ready = True
                task.hls.output_path = db_video.hls_dir
                task.hls.status = TranscodeStatus.READY
                task.hls.progress = 1.0
                task.hls.status_message = "HLS 就绪"
            elif reset_status:
                task.hls.status = TranscodeStatus.IDLE
                task.hls.ready = False
                task.hls.progress = 0.0
                task.hls.status_message = "未转码"
            # 更新 MP4 状态
            if db_video.mp4_ready and db_video.mp4_path:
                task.mp4.ready = True
                task.mp4.output_path = db_video.mp4_path
                task.mp4.status = TranscodeStatus.READY
                task.mp4.progress = 1.0
                task.mp4.status_message = "MP4 就绪"
            elif reset_status:
                task.mp4.status = TranscodeStatus.IDLE
                task.mp4.ready = False
                task.mp4.progress = 0.0
                task.mp4.status_message = "未转码"
        else:
            # 不存在，创建新 task
            # 构造 HLS 状态
            hls_state = FormatTranscodeState(
                status=TranscodeStatus.READY if (db_video.hls_ready and db_video.hls_dir) else TranscodeStatus.IDLE,
                ready=bool(db_video.hls_ready and db_video.hls_dir),
                output_path=db_video.hls_dir if (db_video.hls_ready and db_video.hls_dir) else None,
                progress=1.0 if (db_video.hls_ready and db_video.hls_dir) else 0.0,
                status_message="HLS 就绪" if (db_video.hls_ready and db_video.hls_dir) else "未转码",
            )
            # 构造 MP4 状态
            mp4_state = FormatTranscodeState(
                status=TranscodeStatus.READY if (db_video.mp4_ready and db_video.mp4_path) else TranscodeStatus.IDLE,
                ready=bool(db_video.mp4_ready and db_video.mp4_path),
                output_path=db_video.mp4_path if (db_video.mp4_ready and db_video.mp4_path) else None,
                progress=1.0 if (db_video.mp4_ready and db_video.mp4_path) else 0.0,
                status_message="MP4 就绪" if (db_video.mp4_ready and db_video.mp4_path) else "未转码",
            )
            task = Task(
                id=db_video.id,
                filename=db_video.filename,
                original_path=db_video.original_path,
                source_type=db_video.source_type,
                source_url=db_video.source_url,
                cover_path=db_video.cover_path,
                default_start_time=db_video.default_start_time,
                status_message='点击播放开始转码',
                video_info={
                    'duration': db_video.duration,
                    'video_codec': db_video.video_codec,
                    'audio_codec': db_video.audio_codec,
                    'width': db_video.width,
                    'height': db_video.height,
                    'format': db_video.format,
                    'size': db_video.size,
                },
                hls=hls_state,
                mp4=mp4_state,
                created_at=db_video.created_at,
                updated_at=db_video.updated_at,
            )
            with self.task_manager._lock:
                self.task_manager.tasks[db_video.id] = task
                if db_video.id not in self.task_manager._log_queues:
                    from queue import Queue
                    self.task_manager._log_queues[db_video.id] = Queue()
