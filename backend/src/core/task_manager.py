"""
任务管理模块
管理 MP4 转码任务队列和状态
支持按需转码：上传时只检测+生成封面，播放时才触发 MP4 转码
"""
import uuid
import threading
import time
import shutil
import os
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
from .config import is_oss_storage_enabled
from .oss_utils import (
    upload_file, delete_prefix, delete_object, object_exists, generate_signed_url
)

logger = get_logger('task_manager')


class TranscodeStatus(str, Enum):
    """转码状态枚举"""
    IDLE = "idle"               # 未开始转码
    QUEUED = "queued"           # 排队中
    PREPARING = "preparing"     # 准备转码中
    TRANSCODING = "transcoding" # 转码中
    READY = "ready"             # 已就绪
    ERROR = "error"             # 出错
    CANCELLED = "cancelled"     # 已取消


@dataclass
class MP4TranscodeState:
    """MP4 转码状态"""
    status: TranscodeStatus = TranscodeStatus.IDLE
    progress: float = 0.0
    status_message: str = "未转码"
    error_message: Optional[str] = None
    output_path: Optional[str] = None   # MP4 文件路径（本地路径或 OSS key）
    output_source: str = 'local'        # 'local' 或 'oss'
    ready: bool = False
    trace_id: Optional[str] = None      # 最后一次操作的 trace_id


@dataclass
class Task:
    """转码任务"""
    id: str
    filename: str
    original_path: str                    # 本地路径 / URL / OSS key
    source_type: str = 'local'            # 'local' | 'url' | 'oss'
    source_url: Optional[str] = None      # source_type='url' 时的原始 URL
    status_message: str = "已上传"        # 整体状态描述
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    video_info: dict = field(default_factory=dict)
    logs: List[str] = field(default_factory=list)
    cover_path: Optional[str] = None     # 封面图路径（本地路径或 OSS key）
    cover_source: str = 'local'          # 'local' 或 'oss'
    default_start_time: float = 0.0      # 默认播放起始时间（秒）
    trace_id: Optional[str] = None       # 创建时的 trace_id

    mp4: MP4TranscodeState = field(default_factory=MP4TranscodeState)

    @property
    def mp4_ready(self) -> bool:
        return self.mp4.ready

    @property
    def mp4_path(self) -> Optional[str]:
        return self.mp4.output_path if self.mp4.ready else None

    @property
    def status(self) -> str:
        """整体状态（兼容旧代码）"""
        return self.mp4.status.value

    @property
    def progress(self) -> float:
        """整体进度（兼容旧代码）"""
        return self.mp4.progress

    @property
    def error_message(self) -> Optional[str]:
        """整体错误消息（兼容旧代码）"""
        return self.mp4.error_message

    def to_dict(self) -> dict:
        """转换为字典"""
        d = asdict(self)
        d['created_at'] = self.created_at.isoformat()
        d['updated_at'] = self.updated_at.isoformat()
        d['status'] = self.status
        d['progress'] = self.progress
        d['mp4_ready'] = self.mp4_ready
        d['mp4_path'] = self.mp4_path
        return d


class TaskManager:
    """任务管理器 - MP4 转码"""

    def __init__(self, upload_dir: str, output_dir: str, hls_dir: str = None, tmp_dir: str = None):
        self.upload_dir = Path(upload_dir)
        self.output_dir = Path(output_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # 临时目录（转码中转用）
        if tmp_dir:
            self.tmp_dir = Path(tmp_dir)
        else:
            self.tmp_dir = Path(__file__).parent.parent.parent / "tmp"
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

        self.tasks: Dict[str, Task] = {}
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

    # ============================================================
    # 上传 / 创建任务
    # ============================================================

    def create_task(self, filename: str, file_content: bytes) -> Task:
        """
        创建新任务（上传时调用）
        - 保存原始文件（本地或 OSS，取决于配置）
        - 检测视频元数据
        - 生成封面图
        - 状态: UPLOADED（不自动转码）
        """
        task_id = str(uuid.uuid4())
        trace_id = get_trace_id()

        logger.info(f"创建上传任务: {filename}, size={len(file_content)} bytes, task_id={task_id}")

        # 保存原始文件
        logger.info(f"OSS_STORAGE_ENABLED={is_oss_storage_enabled()}")
        if is_oss_storage_enabled():
            # OSS 存储：先写本地临时文件，上传后删除
            tmp_path = self.tmp_dir / f"{task_id}_{filename}"
            tmp_path.write_bytes(file_content)

            oss_key = f"uploads/{task_id}_{filename}"
            file_size_mb = len(file_content) / 1024 / 1024
            logger.info(f"开始上传原始文件到 OSS: {task_id}, key={oss_key}, size={file_size_mb:.2f}MB")

            import time
            upload_start = time.time()
            upload_ok = upload_file(str(tmp_path), oss_key)
            upload_cost = time.time() - upload_start

            if upload_ok:
                logger.info(f"原始文件上传 OSS 成功: {task_id}, cost={upload_cost:.1f}s")
                # 上传成功，删除本地临时文件
                try:
                    tmp_path.unlink()
                except Exception as e:
                    logger.warning(f"删除临时文件失败: {tmp_path}, {e}")
                original_path = oss_key
                source_type = 'oss'
            else:
                # 上传失败，退回本地存储
                logger.error(f"原始文件上传 OSS 失败: {task_id}, cost={upload_cost:.1f}s，退回本地存储")
                local_path = self.upload_dir / f"{task_id}_{filename}"
                tmp_path.rename(local_path)
                original_path = str(local_path)
                source_type = 'local'
        else:
            # 本地存储
            original_path = str(self.upload_dir / f"{task_id}_{filename}")
            Path(original_path).write_bytes(file_content)
            source_type = 'local'

        # 创建任务对象
        task = Task(
            id=task_id,
            filename=filename,
            original_path=original_path,
            source_type=source_type,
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
        - 封面图仍然落盘（本地或 OSS）
        """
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

    # ============================================================
    # 准备任务：检测 + 封面
    # ============================================================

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
            # 获取可用于 ffprobe 的输入路径（OSS key 的话转成签名 URL）
            probe_input = self._get_input_path(task)
            video_info = self.detector.get_video_info(probe_input)
            self._update_task(task_id, video_info=video_info)

            # 2. 生成封面图
            cover_filename = f"{task_id}_cover.jpg"
            # 封面先存本地临时目录
            cover_local_path = str(self.tmp_dir / cover_filename)
            # 取视频 10% 处的帧作为封面
            duration = video_info.get('duration', 0)
            thumb_time = min(max(duration * 0.1, 1.0), 30.0) if duration > 0 else 1.0

            cover_ok = self.detector.generate_thumbnail(
                probe_input,
                cover_local_path,
                timestamp=thumb_time
            )

            if cover_ok:
                if is_oss_storage_enabled():
                    # 上传到 OSS
                    oss_key = f"covers/{cover_filename}"
                    logger.info(f"上传封面到 OSS: {task_id}, key={oss_key}")
                    if upload_file(cover_local_path, oss_key):
                        logger.info(f"封面上传 OSS 成功: {task_id}")
                        self._update_task(
                            task_id,
                            cover_path=oss_key,
                            cover_source='oss',
                        )
                        # 删除本地临时封面
                        try:
                            os.unlink(cover_local_path)
                        except Exception as e:
                            logger.warning(f"删除临时封面失败: {cover_local_path}, {e}")
                    else:
                        # 上传失败，存本地
                        logger.error(f"封面上传 OSS 失败，退回本地存储: {task_id}")
                        final_cover = str(self.upload_dir / cover_filename)
                        shutil.move(cover_local_path, final_cover)
                        self._update_task(task_id, cover_path=final_cover)
                else:
                    # 本地存储：移到 uploads 目录
                    final_cover = str(self.upload_dir / cover_filename)
                    shutil.move(cover_local_path, final_cover)
                    self._update_task(task_id, cover_path=final_cover)

            # 3. 检查 MP4 缓存是否已存在
            mp4_oss_key = f"outputs/{task_id}.mp4"
            if is_oss_storage_enabled() and object_exists(mp4_oss_key):
                self._update_mp4_state(
                    task_id,
                    status=TranscodeStatus.READY,
                    ready=True,
                    output_path=mp4_oss_key,
                    output_source='oss',
                    progress=1.0,
                    status_message="MP4 就绪（缓存命中）"
                )
            else:
                local_mp4 = self.output_dir / f"{task_id}.mp4"
                if local_mp4.exists():
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=str(local_mp4),
                        output_source='local',
                        progress=1.0,
                        status_message="MP4 就绪（缓存命中）"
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
            self._update_mp4_state(
                task_id,
                status=TranscodeStatus.ERROR,
                status_message="准备失败",
                error_message=str(e)
            )
            return

        logger.info(f"视频检测+封面生成完成: {task_id}, duration={task.video_info.get('duration', 0)}s")

    # ============================================================
    # 转码：MP4
    # ============================================================

    def start_transcode(self, task_id: str, output_format: str = 'mp4') -> Task:
        """
        触发转码（用户点击播放时调用）
        output_format: 目前只支持 'mp4'
        - 如果已就绪，直接返回
        - 如果正在转码，直接返回
        - 否则加入转码队列
        """
        if output_format != 'mp4':
            raise ValueError(f"Unsupported output_format: {output_format}, only 'mp4' is supported")

        with self._lock:
            task = self.tasks.get(task_id)
            if not task:
                raise ValueError(f"Task {task_id} not found")

            # 已就绪，直接返回
            if task.mp4.ready:
                logger.debug(f"MP4 转码已就绪，跳过: {task_id}")
                return task

            # 正在转码或排队中，直接返回
            if task.mp4.status in (
                TranscodeStatus.TRANSCODING,
                TranscodeStatus.PREPARING,
                TranscodeStatus.QUEUED
            ):
                logger.debug(f"MP4 转码进行中，跳过: {task_id}")
                return task

            # 加入转码队列
            if task_id not in self.mp4_queue:
                self.mp4_queue.append(task_id)
                logger.info(f"加入 MP4 转码队列: {task_id}, queue_size={len(self.mp4_queue)}")

            trace_id = get_trace_id()
            self._update_mp4_state_locked(
                task,
                status=TranscodeStatus.QUEUED,
                status_message="等待转码...",
                progress=0.0,
                trace_id=trace_id,
            )

        # 启动工作线程
        self._start_worker()
        return task

    def start_mp4_transcode(self, task_id: str) -> Task:
        """兼容旧接口：触发 MP4 转码"""
        return self.start_transcode(task_id, output_format='mp4')

    # ============================================================
    # 查询 / 删除
    # ============================================================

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

            # 取消正在进行的转码
            if task.mp4.status in (
                TranscodeStatus.TRANSCODING,
                TranscodeStatus.PREPARING,
                TranscodeStatus.QUEUED
            ):
                logger.info(f"取消正在进行的转码: {task_id}")
                self.converter.cancel(task_id)
                task.mp4.status = TranscodeStatus.CANCELLED

            # 清理文件
            self._cleanup_task_files(task)

            # 从队列移除
            if task_id in self.mp4_queue:
                self.mp4_queue.remove(task_id)
            if task_id in self._log_queues:
                del self._log_queues[task_id]

            del self.tasks[task_id]
            return True

    def _cleanup_task_files(self, task: Task):
        """清理任务相关的所有文件（本地 + OSS）"""
        task_id = task.id

        # 删除 OSS 上的文件（如果启用了 OSS 存储）
        if is_oss_storage_enabled():
            # 原始文件
            if task.source_type == 'oss':
                delete_object(task.original_path)
            # 封面
            if task.cover_source == 'oss' and task.cover_path:
                delete_object(task.cover_path)
            # MP4 输出
            if task.mp4.output_source == 'oss' and task.mp4.output_path:
                delete_object(task.mp4.output_path)

        # 删除本地原始文件
        if task.source_type == 'local':
            try:
                if task.original_path and Path(task.original_path).exists():
                    Path(task.original_path).unlink()
            except Exception:
                pass

        # 删除本地封面
        if task.cover_source == 'local' and task.cover_path:
            try:
                if Path(task.cover_path).exists():
                    Path(task.cover_path).unlink()
            except Exception:
                pass

        # 删除本地 MP4 输出
        if task.mp4.output_source == 'local' and task.mp4.output_path:
            try:
                mp4_file = Path(task.mp4.output_path)
                if mp4_file.exists():
                    mp4_file.unlink()
            except Exception:
                pass

        # 兜底：清理可能存在的本地文件
        try:
            mp4_file = self.output_dir / f"{task_id}.mp4"
            if mp4_file.exists():
                mp4_file.unlink()
        except Exception:
            pass

        # 清理临时目录中的残留
        try:
            for p in self.tmp_dir.glob(f"{task_id}_*"):
                if p.is_file():
                    p.unlink()
        except Exception:
            pass

    # ============================================================
    # 工作线程
    # ============================================================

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

    def _update_mp4_state(self, task_id: str, **kwargs):
        """更新 MP4 转码状态（线程安全）"""
        with self._lock:
            task = self.tasks.get(task_id)
            if task:
                self._update_mp4_state_locked(task, **kwargs)

    def _update_mp4_state_locked(self, task: Task, **kwargs):
        """更新 MP4 转码状态（调用方需持有锁）"""
        for key, value in kwargs.items():
            setattr(task.mp4, key, value)
        task.updated_at = datetime.now()

    def _worker_loop(self):
        """工作线程主循环 - 处理 MP4 转码队列"""
        while self._running:
            task_id = None
            task = None

            with self._lock:
                if self.mp4_queue:
                    task_id = self.mp4_queue.pop(0)
                    task = self.tasks.get(task_id)

            if task_id and task:
                trace_id = task.mp4.trace_id or task.trace_id or get_trace_id()
                set_trace_id(trace_id)
                logger.info(f"开始处理 MP4 转码任务: {task_id}")
                self._process_mp4_transcode(task_id)
            else:
                time.sleep(0.5)

    def get_input_path(self, task: Task) -> str:
        """
        获取 FFmpeg/ffprobe 可用的输入路径
        - local: 直接返回本地路径
        - url: 用原始 source_url 重新生成签名 URL（避免过期）
        - oss: 用 OSS key 生成签名 URL 返回
        """
        if task.source_type == 'oss':
            # OSS 存储模式：original_path 是 OSS key
            return generate_signed_url(task.original_path)
        if task.source_type == 'url':
            # URL 导入：用原始 source_url 重新签名，避免过期
            original_url = getattr(task, 'source_url', None) or task.original_path
            return generate_signed_url(original_url)
        return task.original_path

    # 兼容旧方法名
    _get_input_path = get_input_path

    def _process_mp4_transcode(self, task_id: str):
        """处理 MP4 转码任务"""
        task = self.tasks.get(task_id)
        if not task:
            return

        log_queue = self._log_queues.get(task_id)

        try:
            # 检查缓存
            if is_oss_storage_enabled():
                oss_key = f"outputs/{task_id}.mp4"
                if object_exists(oss_key):
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=oss_key,
                        output_source='oss',
                        progress=1.0,
                        status_message="MP4 就绪（缓存命中）"
                    )
                    return
            else:
                output_path = str(self.output_dir / f"{task_id}.mp4")
                if Path(output_path).exists():
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=output_path,
                        output_source='local',
                        progress=1.0,
                        status_message="MP4 就绪（缓存命中）"
                    )
                    return

            # 快速检测：源文件如果本身就是 faststart H.264/AAC MP4，直接复用
            input_path = self.get_input_path(task)
            logger.info(f"MP4 转码检测: {task_id}, source_type={task.source_type}, oss_enabled={is_oss_storage_enabled()}")

            if self._is_direct_playable_mp4(input_path):
                logger.info(f"源文件符合直用条件，跳过转码: {task_id} (H.264/AAC + faststart MP4)")

                if is_oss_storage_enabled() and task.source_type == 'oss':
                    # 源文件已经在 OSS 上了，直接指向它
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=task.original_path,
                        output_source='oss',
                        progress=1.0,
                        status_message="MP4 就绪（直用源文件）"
                    )
                elif task.source_type == 'url':
                    # 源文件是 URL 导入的，直接指向原始 URL
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=getattr(task, 'source_url', task.original_path),
                        output_source='url',
                        progress=1.0,
                        status_message="MP4 就绪（直用源文件）"
                    )
                else:
                    # 本地存储，直接用源文件
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=task.original_path,
                        output_source='local',
                        progress=1.0,
                        status_message="MP4 就绪（直用源文件）"
                    )

                if self._on_transcode_done:
                    try:
                        self._on_transcode_done(task_id, 'mp4', True, task.original_path)
                    except Exception:
                        pass
                return

            # 决定输出路径
            if is_oss_storage_enabled():
                # OSS 存储：先输出到本地临时目录
                tmp_output = str(self.tmp_dir / f"{task_id}.mp4")
            else:
                tmp_output = str(self.output_dir / f"{task_id}.mp4")

            # 开始转码
            self._update_mp4_state(
                task_id,
                status=TranscodeStatus.TRANSCODING,
                status_message="正在转码为 MP4..."
            )

            def progress_callback(progress: float, message: str):
                display_message = message
                if progress >= 0.99 and progress < 1.0:
                    display_message = "转码完成，处理文件中..."
                self._update_mp4_state(
                    task_id,
                    progress=progress,
                    status_message=display_message,
                )

            result = self.converter.convert_to_mp4(
                task_id,
                input_path,
                tmp_output,
                progress_callback=progress_callback,
                log_queue=log_queue
            )

            if result['success']:
                # 获取输出文件大小
                file_size = 0
                try:
                    file_size = os.path.getsize(tmp_output)
                except Exception:
                    pass

                logger.info(f"MP4 转码完成: {task_id}, size={file_size/1024/1024:.2f}MB, oss_enabled={is_oss_storage_enabled()}")

                if is_oss_storage_enabled():
                    # 上传到 OSS
                    oss_key = f"outputs/{task_id}.mp4"
                    logger.info(f"开始上传 MP4 到 OSS: {task_id}, key={oss_key}, size={file_size/1024/1024:.2f}MB")

                    import time
                    upload_start = time.time()
                    upload_ok = upload_file(tmp_output, oss_key)
                    upload_cost = time.time() - upload_start

                    if upload_ok:
                        logger.info(f"MP4 上传 OSS 成功: {task_id}, key={oss_key}, cost={upload_cost:.1f}s")
                        # 删除本地临时文件
                        try:
                            os.unlink(tmp_output)
                        except Exception as e:
                            logger.warning(f"删除临时文件失败: {tmp_output}, {e}")

                        self._update_mp4_state(
                            task_id,
                            status=TranscodeStatus.READY,
                            ready=True,
                            output_path=oss_key,
                            output_source='oss',
                            progress=1.0,
                            status_message="MP4 就绪"
                        )
                    else:
                        # 上传失败，退回本地存储
                        logger.error(f"MP4 上传 OSS 失败: {task_id}, key={oss_key}, cost={upload_cost:.1f}s，退回本地存储")
                        local_path = str(self.output_dir / f"{task_id}.mp4")
                        shutil.move(tmp_output, local_path)
                        self._update_mp4_state(
                            task_id,
                            status=TranscodeStatus.READY,
                            ready=True,
                            output_path=local_path,
                            output_source='local',
                            progress=1.0,
                            status_message="MP4 就绪（本地，OSS上传失败）"
                        )
                else:
                    self._update_mp4_state(
                        task_id,
                        status=TranscodeStatus.READY,
                        ready=True,
                        output_path=tmp_output,
                        output_source='local',
                        progress=1.0,
                        status_message="MP4 就绪"
                    )

                # 钩子回调：MP4 转码完成
                if self._on_transcode_done:
                    try:
                        task = self.tasks.get(task_id)
                        output_path = task.mp4.output_path if task else tmp_output
                        self._on_transcode_done(task_id, 'mp4', True, output_path)
                    except Exception:
                        pass
            else:
                err_msg = result.get('error_message') or f"FFmpeg 返回码: {result['returncode']}"
                logger.error(f"MP4 转码失败: {task_id}, {err_msg}")

                # 清理失败的输出文件
                try:
                    if os.path.exists(tmp_output):
                        os.unlink(tmp_output)
                except Exception:
                    pass

                self._update_mp4_state(
                    task_id,
                    status=TranscodeStatus.ERROR,
                    status_message="MP4 转码失败",
                    error_message=err_msg
                )

        except Exception as e:
            logger.exception(f"MP4 转码异常: {task_id}, {e}")
            self._update_mp4_state(
                task_id,
                status=TranscodeStatus.ERROR,
                status_message="MP4 转码出错",
                error_message=str(e)
            )

    def _is_direct_playable_mp4(self, input_path: str) -> bool:
        """
        检测源文件是否可以直接作为 MP4 缓存播放：
        - MP4 格式
        - H.264 视频编码
        - AAC 音频编码（或无音频）
        - 有 faststart（moov atom 在头部）
        """
        try:
            video_info = self.detector.get_video_info(input_path)
            if not video_info:
                logger.debug(f"直用检测: 无法获取视频信息")
                return False

            fmt = video_info.get('format', '')
            vcodec = video_info.get('video_codec', '')
            acodec = video_info.get('audio_codec', '')

            # 格式检查
            if 'mp4' not in fmt and 'mov' not in fmt and 'm4v' not in fmt:
                logger.debug(f"直用检测: 格式不兼容 format={fmt}")
                return False

            # 视频编码检查
            if vcodec != 'h264':
                logger.debug(f"直用检测: 视频编码不兼容 video_codec={vcodec}")
                return False

            # 音频编码检查（允许无音频）
            audio_codec = video_info.get('audio_codec', '')
            if acodec and acodec != 'aac':
                logger.debug(f"直用检测: 音频编码不兼容 audio_codec={acodec}")
                return False

            # faststart 检测
            has_fast = self.detector.has_faststart(input_path)
            if not has_fast:
                logger.debug(f"直用检测: 没有 faststart")
                return False

            logger.info(f"直用检测通过: format={fmt}, vcodec={vcodec}, acodec={acodec}, faststart={has_fast}")
            return True
        except Exception as e:
            logger.debug(f"直用检测失败: {e}")
            return False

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
            tmp_dir=str(base_dir / "tmp"),
        )
    return _task_manager
