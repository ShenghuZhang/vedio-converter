
"""
视频转码模块
封装 FFmpeg 调用（HLS / MP4 / 实时流）
"""
import os
import signal
import subprocess
import threading
from typing import Callable, Optional, Dict, Any
from queue import Queue

from .logger import get_logger

logger = get_logger('converter')

# 转码线程数限制：避免占用过多内存导致 OOM
# 默认使用 CPU 核心数的一半，最少 2 线程，最多 4 线程
def _get_transcode_threads() -> int:
    try:
        cpu_count = os.cpu_count() or 4
        return max(2, min(4, cpu_count // 2))
    except Exception:
        return 2


TRANSCODE_THREADS = _get_transcode_threads()


class VideoConverter:
    """视频转码器（HLS / MP4 / 实时流）"""

    def __init__(self):
        self._running_processes: Dict[str, subprocess.Popen] = {}

    def get_duration(self, filepath: str) -> float:
        """获取视频时长（秒）"""
        try:
            cmd = [
                'ffprobe',
                '-v', 'error',
                '-show_entries', 'format=duration',
                '-of', 'default=noprint_wrappers=1:nokey=1',
                filepath
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30
            )
            if result.returncode == 0:
                return float(result.stdout.strip())
        except Exception:
            pass
        return 0.0

    def convert_to_mp4(
        self,
        task_id: str,
        input_path: str,
        output_path: str,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        log_queue: Optional[Queue] = None
    ) -> Dict[str, Any]:
        """
        转码为 MP4 (H.264 + AAC, faststart)
        支持 HTTP Range 拖动播放
        """
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        duration = self.get_duration(input_path)

        # 用 -progress pipe:1 让 FFmpeg 以 key=value 格式输出进度到 stdout
        # 比从 stderr 解析 time= 更稳定可靠
        cmd = [
            'ffmpeg',
            '-i', input_path,
            '-y',
            '-c:v', 'libx264',
            '-pix_fmt', 'yuv420p',
            '-profile:v', 'high',
            '-level', '4.0',
            '-crf', '23',
            '-preset', 'medium',
            '-threads', str(TRANSCODE_THREADS),
            '-c:a', 'aac',
            '-b:a', '128k',
            '-ac', '2',
            '-ar', '44100',
            '-movflags', '+faststart',
            '-progress', 'pipe:1',
            '-nostats',
            output_path
        ]

        cmd_str = ' '.join(cmd)
        logger.info(f"MP4 转码命令: {cmd_str}")
        if log_queue:
            log_queue.put(f"执行 MP4 转码命令: {cmd_str}")

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,  # stderr 单独拿，避免干扰进度解析
            bufsize=1,
            universal_newlines=True,
        )
        self._running_processes[task_id] = process

        out_time_ms = 0

        def read_progress():
            """读取 -progress 输出的 key=value 进度信息"""
            nonlocal out_time_ms
            try:
                for line in process.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    if '=' in line:
                        key, val = line.split('=', 1)
                        if key == 'out_time_ms':
                            try:
                                out_time_ms = int(val)
                            except ValueError:
                                continue
                        elif key == 'progress' and val == 'continue':
                            # 每收到一个 continue 就更新一次进度
                            if progress_callback and duration > 0:
                                current_time = out_time_ms / 1_000_000.0  # 微秒 → 秒
                                progress = min(current_time / duration, 1.0)
                                progress_callback(progress, f"MP4 转码中: {progress:.1%}")
            except Exception:
                pass

        def read_stderr():
            """读取 stderr 日志（用于调试）"""
            try:
                for line in process.stderr:
                    if log_queue:
                        log_queue.put(line.rstrip())
            except Exception:
                pass

        progress_thread = threading.Thread(target=read_progress, daemon=True)
        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        progress_thread.start()
        stderr_thread.start()

        process.wait()
        progress_thread.join(timeout=5)
        stderr_thread.join(timeout=5)

        if task_id in self._running_processes:
            del self._running_processes[task_id]

        success = process.returncode == 0
        error_msg = None

        if not success:
            error_msg = self._format_error_message(process.returncode, "MP4 转码")

        # 确保结束时进度为 100%
        if success and progress_callback:
            progress_callback(1.0, "MP4 转码完成")

        return {
            'success': success,
            'output_path': output_path if success else None,
            'returncode': process.returncode,
            'error_message': error_msg,
        }

    def convert_to_hls(
        self,
        task_id: str,
        input_path: str,
        output_dir: str,
        segment_time: int = 10,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        log_queue: Optional[Queue] = None
    ) -> Dict[str, Any]:
        """
        转码为 HLS fMP4 (CMAF) 格式
        支持任意拖动秒开的流媒体播放
        使用 -progress pipe:1 获取可靠的进度信息
        """
        os.makedirs(output_dir, exist_ok=True)

        duration = self.get_duration(input_path)
        playlist_path = os.path.join(output_dir, 'playlist.m3u8')
        segment_pattern = os.path.join(output_dir, 'segment_%03d.m4s')

        # FFmpeg HLS 命令
        # 使用 fMP4 (CMAF) 分片格式，浏览器 MSE 兼容性更好
        # -pix_fmt yuv420p 确保浏览器兼容（大多数浏览器只支持 4:2:0 采样）
        # -profile:v high -level 4.0 确保 H.264 High profile
        # -progress pipe:1 -nostats 让进度信息以 key=value 格式输出到 stdout，解析更可靠
        cmd = [
            'ffmpeg',
            '-i', input_path,
            '-y',
            '-c:v', 'libx264',
            '-pix_fmt', 'yuv420p',
            '-profile:v', 'high',
            '-level', '4.0',
            '-crf', '23',
            '-preset', 'medium',
            '-threads', str(TRANSCODE_THREADS),
            '-c:a', 'aac',
            '-b:a', '128k',
            '-ac', '2',
            '-ar', '44100',
            '-f', 'hls',
            '-hls_time', str(segment_time),
            '-hls_list_size', '0',
            '-hls_segment_filename', segment_pattern,
            '-hls_segment_type', 'fmp4',    # 使用 fMP4 分片（CMAF），浏览器兼容性更好
            '-hls_fmp4_init_filename', 'init.mp4',
            '-movflags', '+faststart',
            '-progress', 'pipe:1',
            '-nostats',
            playlist_path
        ]

        cmd_str = ' '.join(cmd)
        logger.info(f"HLS 转码命令: {cmd_str}")
        if log_queue:
            log_queue.put(f"执行 HLS 转码命令: {cmd_str}")

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,  # stderr 单独拿，避免干扰进度解析
            bufsize=1,
            universal_newlines=True,
        )
        self._running_processes[task_id] = process

        out_time_ms = 0

        def read_progress():
            """读取 -progress 输出的 key=value 进度信息"""
            nonlocal out_time_ms
            try:
                for line in process.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    if '=' in line:
                        key, val = line.split('=', 1)
                        if key == 'out_time_ms':
                            try:
                                out_time_ms = int(val)
                            except ValueError:
                                continue
                        elif key == 'progress' and val == 'continue':
                            # 每收到一个 continue 就更新一次进度
                            if progress_callback and duration > 0:
                                current_time = out_time_ms / 1_000_000.0  # 微秒 → 秒
                                progress = min(current_time / duration, 1.0)
                                progress_callback(progress, f"HLS 转码中: {progress:.1%}")
            except Exception:
                pass

        def read_stderr():
            """读取 stderr 日志（用于调试）"""
            try:
                for line in process.stderr:
                    if log_queue:
                        log_queue.put(line.rstrip())
            except Exception:
                pass

        progress_thread = threading.Thread(target=read_progress, daemon=True)
        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        progress_thread.start()
        stderr_thread.start()

        process.wait()
        progress_thread.join(timeout=5)
        stderr_thread.join(timeout=5)

        if task_id in self._running_processes:
            del self._running_processes[task_id]

        success = process.returncode == 0
        error_msg = None

        if not success:
            error_msg = self._format_error_message(process.returncode, "HLS 转码")

        # 确保结束时进度为 100%
        if success and progress_callback:
            progress_callback(1.0, "HLS 转码完成")

        return {
            'success': success,
            'playlist_path': playlist_path if success else None,
            'output_dir': output_dir,
            'returncode': process.returncode,
            'error_message': error_msg,
        }

    def _format_error_message(self, returncode: int, operation: str) -> str:
        """将 FFmpeg 返回码格式化为人类可读的错误消息"""
        if returncode < 0:
            # 负的返回码表示被信号终止
            signum = -returncode
            try:
                sig_name = signal.Signals(signum).name
            except (ValueError, AttributeError):
                sig_name = f"SIG{signum}"

            if signum == signal.SIGKILL:
                return (f"{operation}失败：进程被强制终止 (SIGKILL)。"
                        f"可能原因：内存不足(OOM)、系统资源耗尽或手动终止。"
                        f"建议：尝试降低视频分辨率或使用实时流模式。")
            elif signum == signal.SIGTERM:
                return f"{operation}失败：进程被正常终止 (SIGTERM)。可能是用户取消或系统关闭。"
            elif signum == signal.SIGSEGV:
                return f"{operation}失败：进程段错误 (SIGSEGV)。可能是 FFmpeg bug 或损坏的视频文件。"
            else:
                return f"{operation}失败：进程被信号 {sig_name} 终止"
        else:
            return f"{operation}失败：FFmpeg 返回码 {returncode}"

    def stream_mp4_pipe(
        self,
        stream_id: str,
        input_path: str,
        start_time: float = 0.0,
        copy: bool = False,
        use_fmp4: bool = False,
    ) -> subprocess.Popen:
        """
        启动 FFmpeg 进程，输出 MP4/fMP4 到 stdout（纯内存管道）
        用于实时流式播放
        - copy=True: 转封装模式 (-c copy)，极快，要求源编码兼容
        - copy=False: 实时重编码模式 (libx264+aac)
        - use_fmp4=True: 输出碎片化 MP4，适合 MSE / HLS 流
        - use_fmp4=False: 输出标准 MP4 (faststart)，适合原生 video 标签
        """
        cmd = ['ffmpeg']

        # -ss 放在 -i 前面，启用快速关键帧跳转
        if start_time > 0:
            cmd += ['-ss', str(start_time)]

        cmd += ['-i', input_path, '-y']

        if copy:
            # 转封装模式
            cmd += ['-c', 'copy']
            # 音频也 copy，但有些源可能没有音轨，-map 0 会报错，所以不加 -map
        else:
            # 重编码模式
            cmd += [
                '-c:v', 'libx264',
                '-pix_fmt', 'yuv420p',
                '-profile:v', 'high',
                '-level', '4.0',
                '-crf', '23',
                '-preset', 'veryfast',  # 实时转码用更快的 preset
                '-threads', str(TRANSCODE_THREADS),
                '-c:a', 'aac',
                '-b:a', '128k',
                '-ac', '2',
                '-ar', '44100',
            ]

        if use_fmp4:
            # 碎片化 MP4（fMP4），适合 MSE/HLS 流式播放
            cmd += [
                '-f', 'mp4',
                '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
                '-reset_timestamps', '1',
            ]
        else:
            # 标准流式 MP4，faststart 让 moov 在前面
            cmd += [
                '-f', 'mp4',
                '-movflags', '+faststart',
            ]

        # 输出到 stdout
        cmd += ['-']

        cmd_str = ' '.join(cmd)
        logger.info(f"实时流命令 [{stream_id}]: {cmd_str}")

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,   # 不丢 stderr，线程读取后记录日志
            bufsize=1024 * 1024,  # 1MB 缓冲
        )
        self._running_processes[stream_id] = process

        # 后台线程读取 stderr，前 N 行错误记录到日志
        def _read_stderr():
            try:
                error_lines = []
                for line in process.stderr:
                    line_str = line.decode('utf-8', errors='replace').rstrip()
                    if line_str:
                        error_lines.append(line_str)
                        # 只保留最后 20 行，避免日志太多
                        if len(error_lines) > 40:
                            error_lines = error_lines[-20:]
                # 进程结束后，如果非 0 退出，记录错误
                if process.returncode and process.returncode != 0 and error_lines:
                    logger.error(f"实时流 FFmpeg 错误 [{stream_id}]:\n" + '\n'.join(error_lines[-10:]))
            except Exception:
                pass

        stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        stderr_thread.start()
        return process

    def cancel(self, task_id: str):
        """取消/终止转码任务或流进程"""
        if task_id in self._running_processes:
            try:
                self._running_processes[task_id].terminate()
                self._running_processes[task_id].wait(timeout=5)
            except Exception:
                try:
                    self._running_processes[task_id].kill()
                except Exception:
                    pass
            if task_id in self._running_processes:
                del self._running_processes[task_id]

