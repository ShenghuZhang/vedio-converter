"""
任务管理模块
管理转码任务队列和状态
支持按需转码：上传时只检测+生成封面，播放时才触发转码
HLS 和 MP4 转码完全独立，各自维护状态、进度和队列
"""
import uuid
import threading
import time
import shutil
from pathlib import Path
from typing import Dict, List, Optional
from enum import Enum
from queue import Queue
from dataclasses import dataclass, field, asdict
from datetime import datetime

from .detector import VideoDetector
from .converter import VideoConverter
from .logger import get_logger
from .context import get_trace_id, set_trace_id

logger = get_logger('task_manager')


class TranscodeStatus(str, Enum):
    """单种格式的转码状态枚举"""
    IDLE = "idle"               # 未开始转码
    QUEUED = "queued"           # 排队中
    PREPARING = "preparing"     # 准备转码中
    TRANSCODING = "transcoding" # 转码中
    READY = "ready"             # 已就绪
    ERROR = "error"             # 出错
    CANCELLED = "cancelled"     # 已取消


@dataclass
class FormatTranscodeState:
    """单种格式的转码状态"""
    status: TranscodeStatus = TranscodeStatus.IDLE
    progress: float = 0.0
    status_message: str = "未转码"
    error_message: Optional[str] = None
    output_path: Optional[str] = None   # hls 目录或 mp4 文件路径
    ready: bool = False
    trace_id: Optional[str] = None      # 最后一次操作的 trace_id


@dataclass
class Task:
    """转码任务"""
    id: str
    filename: str
    original_path: str                    # 本地路径 或 URL 字符串（FFmpeg 原生支持 HTTP 输入）
    source_type: str = 'local'            # 'local' | 'url'
    source_url: Optional[str] = None      # source_type='url' 时的原始 URL
    status_message: str = "已上传"        # 整体状态描述
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    video_info: dict = field(default_factory=dict)
    logs: List[str] = field(default_factory=list)
    cover_path: Optional[str] = None     # 封面图路径
    default_start_time: float = 0.0      # 默认播放起始时间（秒）
    trace_id: Optional[str] = None       # 创建时的 trace_id

    # 两种格式各自独立的转码状态
    hls: FormatTranscodeState = field(default_factory=FormatTranscodeState)
    mp4: FormatTranscodeState = field(default_factory=FormatTranscodeState)

    @property
    def hls_ready(self) -> bool:
        return self.hls.ready

    @property
    def mp4_ready(self) -> bool:
        return self.mp4.ready

    @property
    def hls_dir(self) -> Optional[str]:
        return self.hls.output_path if self.hls.ready else None

    @property
    def mp4_path(self) -> Optional[str]:
        return self.mp4.output_path if self.mp4.ready else None

    @property
    def status(self) -> str:
        """整体状态（兼容旧代码）"""
        return self._overall_status()

    @property
    def progress(self) -> float:
        """整体进度（兼容旧代码）"""
        return self._overall_progress()

    @property
    def error_message(self) -> Optional[str]:
        """整体错误消息（兼容旧代码）"""
        if self.hls.status == TranscodeStatus.ERROR and self.hls.error_message:
            return self.hls.error_message
        if self.mp4.status == TranscodeStatus.ERROR and self.mp4.error_message:
            return self.mp4.error_message
        return None

    def to_dict(self) -> dict:
        """转换为字典"""
        d = asdict(self)
        d['created_at'] = self.created_at.isoformat()
        d['updated_at'] = self.updated_at.isoformat()
        # 兼容旧字段
        d['hls_ready'] = self.hls.ready
        d['mp4_ready'] = self.mp4.ready
        d['hls_dir'] = self.hls.output_path if self.hls.ready else None
        d['mp4_path'] = self.mp4.output_path if self.mp4.ready else None
        # 整体状态：取"最高优先级"的状态（正在转码的优先）
        d['status'] = self._overall_status()
        d['progress'] = self._overall_progress()
        return d

    def _overall_status(self) -> str:
        """整体状态：优先展示正在转码的那个格式的状态"""
        if self.hls.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
            return self.hls.status.value
        if self.mp4.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
            return self.mp4.status.value
        if self.hls.status == TranscodeStatus.ERROR or self.mp4.status == TranscodeStatus.ERROR:
            return TranscodeStatus.ERROR.value
        if self.hls.ready or self.mp4.ready:
            return TranscodeStatus.READY.value
        return "uploaded"

    def _overall_progress(self) -> float:
        """整体进度：取正在转码的那个格式的进度"""
        if self.hls.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
            return self.hls.progress
        if self.mp4.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
            return self.mp4.progress
        return 1.0 if (self.hls.ready or self.mp4.ready) else 0.0


class TaskManager:
    """任务管理器 - HLS 和 MP4 转码独立管理"""

    def __init__(self, upload_dir: str, output_dir: str, hls_dir: str):
        self.upload_dir = Path(upload_dir)
        self.output_dir = Path(output_dir)
        self.hls_dir = Path(hls_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.hls_dir.mkdir(parents=True, exist_ok=True)

        self.tasks: Dict[str, Task] = {}
        # 两个独立的转码队列
        self.hls_queue: List[str] = []       # HLS 转码等待队列
        self.mp4_queue: List[str] = []       # MP4 转码等待队列

        self.detector = VideoDetector()
        self.converter = VideoConverter()

        self._lock = threading.Lock()
        self._worker_thread: Optional[threading.Thread] = None
        self._running = False
        self._log_queues: Dict[str, Queue] = {}

        # 钩子回调：视频检测/封面完成时调用（用于持久化到 DB）
        self._on_prepare_done: Optional[callable] = None
        # 钩子回调：转码完成时调用
        self._on_transcode_done: Optional[callable] = None

    def set_hooks(self, on_prepare_done=None, on_transcode_done=None):
        """设置生命周期钩子"""
        if on_prepare_done is not None:
            self._on_prepare_done = on_prepare_done
        if on_transcode_done is not None:
            self._on_transcode_done = on_transcode_done

    def create_task(self, filename: str, file_content: bytes) -> Task:
        """
        创建新任务（上传时调用）
        - 保存原始文件
        - 检测视频元数据
        - 生成封面图
        - 状态: UPLOADED（不自动转码）
        """
        task_id = str(uuid.uuid4())
        trace_id = get_trace_id()

        logger.info(f"创建上传任务: {filename}, size={len(file_content)} bytes, task_id={task_id}")

        # 保存上传的文件
        original_path = self.upload_dir / f"{task_id}_{filename}"
        original_path.write_bytes(file_content)

        # 创建任务对象
        task = Task(
            id=task_id,
            filename=filename,
            original_path=str(original_path),
            trace_id=trace_id,
        )

        with self._lock:
            self.tasks[task_id] = task
            self._log_queues[task_id] = Queue()

        # 后台线程执行：检测元数据 + 生成封面
        threading.Thread(
            target=self._run_with_trace,
            args=(trace_id, self._prepare_task, task_id),
            daemon=True
        ).start()

        logger.info(f"上传任务已创建: {task_id}")
        return task

    def _run_with_trace(self, trace_id: str, func, *args, **kwargs):
        """在后台线程中设置 trace_id 后执行函数"""
        set_trace_id(trace_id)
        try:
            func(*args, **kwargs)
        except Exception as e:
            logger.exception(f"后台任务异常: {e}")

    def create_task_from_url(self, url: str, filename: Optional[str] = None) -> Task:
        """
        从 URL 创建任务（流式读取，不下载完整文件到本地）
        - FFmpeg/ffprobe 原生支持 HTTP/HTTPS 输入，直接把 URL 作为 -i 参数
        - 如果是阿里云 OSS URL 且配置了凭证，自动生成签名 URL
        - 后台线程：探测元数据 + 生成封面（都走 HTTP 输入）
        - 封面图仍然落盘到 uploads 目录
        """
        from .oss_utils import generate_signed_url

        task_id = str(uuid.uuid4())

        # OSS 签名（如果适用）
        signed_url = generate_signed_url(url)

        # 从 URL 推断文件名
        if not filename:
            try:
                from urllib.parse import urlparse
                parsed = urlparse(url)
                filename = parsed.path.split('/')[-1] or 'video'
            except Exception:
                filename = 'video'

        trace_id = get_trace_id()
        logger.info(f"创建 URL 导入任务: {url}, filename={filename}, task_id={task_id}")

        # original_path 存签名后的 URL（FFmpeg 实际读取用）
        # source_url 存原始 URL（用于展示）
        task = Task(
            id=task_id,
            filename=filename,
            original_path=signed_url,
            source_type='url',
            source_url=url,
            status_message="正在检测视频信息...",
            trace_id=trace_id,
        )

        with self._lock:
            self.tasks[task_id] = task
            self._log_queues[task_id] = Queue()

        # 后台线程执行：检测元数据 + 生成封面
        threading.Thread(
            target=self._run_with_trace,
            args=(trace_id, self._prepare_task, task_id),
            daemon=True
        ).start()

        logger.info(f"URL 导入任务已创建: {task_id}")
        return task

    def _prepare_task(self, task_id: str):
        """上传后准备工作：检测视频信息 + 生成封面"""
        task = self.tasks.get(task_id)
        if not task:
            return

        try:
            # 1. 检测视频元数据
            self._update_task(
                task_id,
                status_message="正在检测视频信息..."
            )
            video_info = self.detector.get_video_info(task.original_path)
            self._update_task(task_id, video_info=video_info)

            # 2. 生成封面图
            cover_path = str(self.upload_dir / f"{task_id}_cover.jpg")
            # 取视频 10% 处的帧作为封面（比第1秒更有代表性）
            duration = video_info.get('duration', 0)
            thumb_time = min(max(duration * 0.1, 1.0), 30.0) if duration > 0 else 1.0

            cover_ok = self.detector.generate_thumbnail(
                task.original_path,
                cover_path,
                timestamp=thumb_time
            )
            if cover_ok:
                self._update_task(task_id, cover_path=cover_path)

            # 3. 检查 HLS 缓存是否已存在（理论上不会，但以防万一）
            task_hls_dir = self.hls_dir / task_id
            playlist = task_hls_dir / "playlist.m3u8"
            if playlist.exists():
                self._update_format_state(
                    task_id,
                    'hls',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=str(task_hls_dir),
                    progress=1.0,
                    status_message="HLS 就绪（缓存）"
                )

            # 4. 检查 MP4 缓存是否已存在
            mp4_file = self.output_dir / f"{task_id}.mp4"
            if mp4_file.exists():
                self._update_format_state(
                    task_id,
                    'mp4',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=str(mp4_file),
                    progress=1.0,
                    status_message="MP4 就绪（缓存）"
                )

            # 准备完成，等待用户点击播放
            self._update_task(
                task_id,
                status_message="点击播放开始转码"
            )

            # 通知钩子：检测+封面完成
            if self._on_prepare_done:
                try:
                    task = self.tasks.get(task_id)
                    if task:
                        self._on_prepare_done(task_id, task.video_info, task.cover_path)
                except Exception:
                    pass

        except Exception as e:
            logger.error(f"任务准备失败: {task_id}, {e}")
            self._update_task(
                task_id,
                status_message="准备失败",
            )
            # 两种格式都标记为错误
            self._update_format_state(
                task_id, 'hls',
                status=TranscodeStatus.ERROR,
                status_message="准备失败",
                error_message=str(e)
            )
            self._update_format_state(
                task_id, 'mp4',
                status=TranscodeStatus.ERROR,
                status_message="准备失败",
                error_message=str(e)
            )
            return

        logger.info(f"视频检测+封面生成完成: {task_id}, duration={task.video_info.get('duration', 0)}s")

    def start_transcode(self, task_id: str, output_format: str = 'hls') -> Task:
        """
        触发转码（用户点击播放时调用）
        output_format: 'hls' 或 'mp4'
        - 如果对应格式已就绪，直接返回
        - 如果对应格式正在转码，直接返回
        - 否则加入对应格式的转码队列
        两种格式完全独立，互不影响
        """
        if output_format not in ('hls', 'mp4'):
            raise ValueError(f"Invalid output_format: {output_format}")

        with self._lock:
            task = self.tasks.get(task_id)
            if not task:
                raise ValueError(f"Task {task_id} not found")

            state = task.hls if output_format == 'hls' else task.mp4
            queue = self.hls_queue if output_format == 'hls' else self.mp4_queue

            # 对应格式已就绪，直接返回
            if state.ready:
                logger.debug(f"{output_format} 转码已就绪，跳过: {task_id}")
                return task

            # 对应格式正在转码或排队中，直接返回
            if state.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED):
                logger.debug(f"{output_format} 转码进行中，跳过: {task_id}")
                return task

            # 加入对应格式的转码队列
            if task_id not in queue:
                queue.append(task_id)
                logger.info(f"加入 {output_format} 转码队列: {task_id}, queue_size={len(queue)}")

            trace_id = get_trace_id()
            self._update_format_state_locked(
                task,
                output_format,
                status=TranscodeStatus.QUEUED,
                status_message="等待转码...",
                progress=0.0,
                trace_id=trace_id,
            )

        # 启动工作线程
        self._start_worker()
        return task

    # 兼容旧方法名
    def start_hls_transcode(self, task_id: str) -> Task:
        """兼容旧接口：触发 HLS 转码"""
        return self.start_transcode(task_id, output_format='hls')

    def get_task(self, task_id: str) -> Optional[Task]:
        """获取任务"""
        return self.tasks.get(task_id)

    def get_all_tasks(self) -> List[Task]:
        """获取所有任务"""
        return list(self.tasks.values())

    def delete_task(self, task_id: str) -> bool:
        """删除任务（清理所有相关文件）"""
        logger.info(f"删除任务: {task_id}")
        with self._lock:
            task = self.tasks.get(task_id)
            if not task:
                logger.warning(f"删除任务失败: 任务不存在 {task_id}")
                return False

            # 取消正在进行的转码（两种格式都要取消）
            is_transcoding = (
                task.hls.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED) or
                task.mp4.status in (TranscodeStatus.TRANSCODING, TranscodeStatus.PREPARING, TranscodeStatus.QUEUED)
            )
            if is_transcoding:
                logger.info(f"取消正在进行的转码: {task_id}")
                self.converter.cancel(task_id)
                task.hls.status = TranscodeStatus.CANCELLED
                task.mp4.status = TranscodeStatus.CANCELLED

            # 删除原始文件（仅本地文件）
            if task.source_type == 'local':
                try:
                    if task.original_path and Path(task.original_path).exists():
                        Path(task.original_path).unlink()
                except Exception:
                    pass

            # 删除封面图
            try:
                if task.cover_path and Path(task.cover_path).exists():
                    Path(task.cover_path).unlink()
            except Exception:
                pass

            # 删除 HLS 目录
            try:
                if task.hls.output_path and Path(task.hls.output_path).exists():
                    shutil.rmtree(task.hls.output_path)
            except Exception:
                pass

            # 同时清理默认命名的 hls 目录
            try:
                default_hls = self.hls_dir / task_id
                if default_hls.exists():
                    shutil.rmtree(default_hls)
            except Exception:
                pass

            # 删除 MP4 文件
            try:
                if task.mp4.output_path and Path(task.mp4.output_path).exists():
                    Path(task.mp4.output_path).unlink()
            except Exception:
                pass
            try:
                mp4_file = self.output_dir / f"{task_id}.mp4"
                if mp4_file.exists():
                    mp4_file.unlink()
            except Exception:
                pass

            # 从两个队列移除
            if task_id in self.hls_queue:
                self.hls_queue.remove(task_id)
            if task_id in self.mp4_queue:
                self.mp4_queue.remove(task_id)
            if task_id in self._log_queues:
                del self._log_queues[task_id]

            del self.tasks[task_id]
            return True

    def _start_worker(self):
        """启动工作线程"""
        if self._worker_thread and self._worker_thread.is_alive():
            return

        self._running = True
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    def _update_task(self, task_id: str, **kwargs):
        """更新任务状态（线程安全）"""
        with self._lock:
            task = self.tasks.get(task_id)
            if task:
                self._update_task_locked(task, **kwargs)

    def _update_task_locked(self, task: Task, **kwargs):
        """更新任务（调用方需持有锁）"""
        for key, value in kwargs.items():
            setattr(task, key, value)
        task.updated_at = datetime.now()

    def _update_format_state(self, task_id: str, fmt: str, **kwargs):
        """更新指定格式的转码状态（线程安全）"""
        with self._lock:
            task = self.tasks.get(task_id)
            if task:
                self._update_format_state_locked(task, fmt, **kwargs)

    def _update_format_state_locked(self, task: Task, fmt: str, **kwargs):
        """更新指定格式的转码状态（调用方需持有锁）"""
        state = task.hls if fmt == 'hls' else task.mp4
        for key, value in kwargs.items():
            setattr(state, key, value)
        task.updated_at = datetime.now()

    def _worker_loop(self):
        """工作线程主循环 - 轮询处理 HLS 和 MP4 两个转码队列"""
        while self._running:
            task_id = None
            fmt = None
            task = None

            with self._lock:
                # 优先从 HLS 队列取（公平起见，交替取也可以，这里简单实现：有就取）
                if self.hls_queue:
                    task_id = self.hls_queue.pop(0)
                    fmt = 'hls'
                elif self.mp4_queue:
                    task_id = self.mp4_queue.pop(0)
                    fmt = 'mp4'

                if task_id:
                    task = self.tasks.get(task_id)

            if task_id and task and fmt:
                state = task.hls if fmt == 'hls' else task.mp4
                trace_id = state.trace_id or task.trace_id or get_trace_id()
                set_trace_id(trace_id)
                logger.info(f"开始处理 {fmt} 转码任务: {task_id}")
                self._process_transcode(task_id, fmt)
            else:
                time.sleep(0.5)

    def _process_transcode(self, task_id: str, fmt: str):
        """处理单个转码任务（根据格式分发）"""
        if fmt == 'mp4':
            self._process_mp4_transcode(task_id)
        else:
            self._process_hls_transcode(task_id)

    def _process_hls_transcode(self, task_id: str):
        """处理 HLS 转码任务"""
        task = self.tasks.get(task_id)
        if not task:
            return

        log_queue = self._log_queues.get(task_id)
        task_hls_dir = str(self.hls_dir / task_id)

        try:
            # 检查缓存
            playlist_path = Path(task_hls_dir) / "playlist.m3u8"
            if playlist_path.exists():
                self._update_format_state(
                    task_id, 'hls',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=task_hls_dir,
                    progress=1.0,
                    status_message="HLS 就绪（缓存命中）"
                )
                return

            # 开始转码
            self._update_format_state(
                task_id, 'hls',
                status=TranscodeStatus.TRANSCODING,
                status_message="正在转码为 HLS..."
            )

            def progress_callback(progress: float, message: str):
                self._update_format_state(
                    task_id, 'hls',
                    progress=progress,
                    status_message=message
                )

            result = self.converter.convert_to_hls(
                task_id,
                task.original_path,
                task_hls_dir,
                segment_time=10,
                progress_callback=progress_callback,
                log_queue=log_queue
            )

            if result['success']:
                logger.info(f"HLS 转码完成: {task_id}")
                self._update_format_state(
                    task_id, 'hls',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=task_hls_dir,
                    progress=1.0,
                    status_message="HLS 就绪"
                )
                # 钩子回调：HLS 转码完成
                if self._on_transcode_done:
                    try:
                        self._on_transcode_done(task_id, 'hls', True, task_hls_dir)
                    except Exception:
                        pass
            else:
                err_msg = result.get('error_message') or f"FFmpeg 返回码: {result['returncode']}"
                logger.error(f"HLS 转码失败: {task_id}, {err_msg}")
                self._update_format_state(
                    task_id, 'hls',
                    status=TranscodeStatus.ERROR,
                    status_message="HLS 转码失败",
                    error_message=err_msg
                )

        except Exception as e:
            logger.exception(f"HLS 转码异常: {task_id}, {e}")
            self._update_format_state(
                task_id, 'hls',
                status=TranscodeStatus.ERROR,
                status_message="HLS 转码出错",
                error_message=str(e)
            )

    def _process_mp4_transcode(self, task_id: str):
        """处理 MP4 转码任务"""
        task = self.tasks.get(task_id)
        if not task:
            return

        log_queue = self._log_queues.get(task_id)
        output_path = str(self.output_dir / f"{task_id}.mp4")

        try:
            # 检查缓存
            if Path(output_path).exists():
                self._update_format_state(
                    task_id, 'mp4',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=output_path,
                    progress=1.0,
                    status_message="MP4 就绪（缓存命中）"
                )
                return

            # 开始转码
            self._update_format_state(
                task_id, 'mp4',
                status=TranscodeStatus.TRANSCODING,
                status_message="正在转码为 MP4..."
            )

            def progress_callback(progress: float, message: str):
                # 接近 100% 时，FFmpeg 可能在做 faststart (moov 前移)，提示用户
                display_message = message
                if progress >= 0.99 and progress < 1.0:
                    display_message = "转码完成，处理文件中..."
                self._update_format_state(
                    task_id, 'mp4',
                    progress=progress,
                    status_message=display_message,
                )

            result = self.converter.convert_to_mp4(
                task_id,
                task.original_path,
                output_path,
                progress_callback=progress_callback,
                log_queue=log_queue
            )

            if result['success']:
                logger.info(f"MP4 转码完成: {task_id}")
                self._update_format_state(
                    task_id, 'mp4',
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=output_path,
                    progress=1.0,
                    status_message="MP4 就绪"
                )
                # 钩子回调：MP4 转码完成
                if self._on_transcode_done:
                    try:
                        self._on_transcode_done(task_id, 'mp4', True, output_path)
                    except Exception:
                        pass
            else:
                err_msg = result.get('error_message') or f"FFmpeg 返回码: {result['returncode']}"
                logger.error(f"MP4 转码失败: {task_id}, {err_msg}")
                self._update_format_state(
                    task_id, 'mp4',
                    status=TranscodeStatus.ERROR,
                    status_message="MP4 转码失败",
                    error_message=err_msg
                )

        except Exception as e:
            logger.exception(f"MP4 转码异常: {task_id}, {e}")
            self._update_format_state(
                task_id, 'mp4',
                status=TranscodeStatus.ERROR,
                status_message="MP4 转码出错",
                error_message=str(e)
            )

    def stop(self):
        """停止任务管理器"""
        self._running = False
        if self._worker_thread:
            self._worker_thread.join(timeout=5)


# 全局任务管理器实例
_task_manager: Optional[TaskManager] = None


def get_task_manager() -> TaskManager:
    """获取全局任务管理器实例"""
    global _task_manager
    if _task_manager is None:
        base_dir = Path(__file__).parent.parent.parent
        _task_manager = TaskManager(
            upload_dir=str(base_dir / "uploads"),
            output_dir=str(base_dir / "outputs"),
            hls_dir=str(base_dir / "hls")
        )
    return _task_manager
