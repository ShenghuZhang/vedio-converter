
"""
视频元数据检测模块
- ffprobe 提取视频信息
- 封面缩略图生成
- MP4 faststart 检测
"""
import subprocess
from pathlib import Path
from typing import Optional

from .logger import get_logger

logger = get_logger('detector')


class VideoDetector:
    """视频元数据检测器"""

    @staticmethod
    def run_ffprobe(filepath: str) -> Optional[dict]:
        """使用 ffprobe 获取视频信息（JSON 格式）"""
        try:
            cmd = [
                'ffprobe',
                '-v', 'quiet',
                '-print_format', 'json',
                '-show_format',
                '-show_streams',
                filepath
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30
            )
            if result.returncode == 0:
                import json
                return json.loads(result.stdout)
        except Exception:
            pass
        return None

    @classmethod
    def get_video_info(cls, filepath: str) -> dict:
        """获取视频详细信息"""
        probe_data = cls.run_ffprobe(filepath)
        if not probe_data:
            return {}

        info = {}
        try:
            format_data = probe_data.get('format', {})
            info['format'] = format_data.get('format_name', '')
            info['duration'] = float(format_data.get('duration', 0))
            info['size'] = int(format_data.get('size', 0))

            video_stream = None
            audio_stream = None
            for stream in probe_data.get('streams', []):
                if stream.get('codec_type') == 'video' and not video_stream:
                    video_stream = stream
                elif stream.get('codec_type') == 'audio' and not audio_stream:
                    audio_stream = stream

            if video_stream:
                info['video_codec'] = video_stream.get('codec_name', '')
                info['width'] = video_stream.get('width', 0)
                info['height'] = video_stream.get('height', 0)

            if audio_stream:
                info['audio_codec'] = audio_stream.get('codec_name', '')

        except Exception:
            pass

        return info

    @staticmethod
    def generate_thumbnail(
        filepath: str,
        output_path: str,
        timestamp: float = 1.0,
        width: int = 320
    ) -> bool:
        """
        生成视频封面缩略图
        取指定时间点的一帧，按宽度等比缩放
        返回是否成功
        """
        try:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)

            cmd = [
                'ffmpeg',
                '-y',
                '-ss', str(timestamp),
                '-i', filepath,
                '-vframes', '1',
                '-q:v', '2',
                '-vf', f'scale={width}:-1',
                output_path
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=30
            )
            return result.returncode == 0 and Path(output_path).exists()
        except Exception:
            return False

    @staticmethod
    def has_faststart(filepath: str) -> bool:
        """
        检测 MP4 文件是否有 faststart（moov atom 在 mdat 前面）

        方法：直接解析 MP4 文件的顶层 box 结构
        - 从头扫描前 1MB 的 box（一般 moov 在文件头部附近）
        - 如果在找到 mdat 之前找到了 moov → faststart
        - 如果先找到 mdat，再找后面有没有 moov（最多扫描文件末尾 1MB）
        """
        try:
            import os

            # 对于 URL/HTTP 输入，先尝试用 ffprobe 的方式检测
            if filepath.startswith('http://') or filepath.startswith('https://'):
                return VideoDetector._has_faststart_ffprobe(filepath)

            # 本地文件：直接解析 box 结构
            file_size = os.path.getsize(filepath)
            if file_size < 16:
                return False

            moov_offset = -1
            mdat_offset = -1

            with open(filepath, 'rb') as f:
                offset = 0
                # 最多扫描前 10MB（足够找到 moov 和 mdat 了）
                scan_limit = min(file_size, 10 * 1024 * 1024)

                while offset < scan_limit:
                    f.seek(offset)
                    # 读 box size (4 bytes) + box type (4 bytes)
                    header = f.read(8)
                    if len(header) < 8:
                        break

                    size = int.from_bytes(header[:4], 'big')
                    box_type = header[4:8].decode('ascii', errors='ignore')

                    if box_type == 'moov':
                        moov_offset = offset
                    elif box_type == 'mdat':
                        mdat_offset = offset

                    # 两个都找到了，不用继续扫描
                    if moov_offset != -1 and mdat_offset != -1:
                        break

                    # 跳过当前 box
                    if size < 8 or size > file_size:
                        # 异常的 box size，停止扫描
                        break
                    offset += size

            # 情况 1：前 10MB 内两个都找到了
            if moov_offset != -1 and mdat_offset != -1:
                result = moov_offset < mdat_offset
                logger.debug(f"faststart 检测: moov@{moov_offset}, mdat@{mdat_offset}, faststart={result}")
                return result

            # 情况 2：只找到了 moov，没找到 mdat（mdat 在后面）→ 肯定是 faststart
            if moov_offset != -1 and mdat_offset == -1:
                logger.debug(f"faststart 检测: 在前部找到 moov，未找到 mdat → faststart=True")
                return True

            # 情况 3：只找到了 mdat，没找到 moov → moov 很可能在末尾 → 不是 faststart
            if mdat_offset != -1 and moov_offset == -1:
                logger.debug(f"faststart 检测: 先找到 mdat，moov 可能在末尾 → faststart=False")
                return False

            # 情况 4：都没找到（不常见），用 ffprobe 兜底
            return VideoDetector._has_faststart_ffprobe(filepath)

        except Exception as e:
            logger.debug(f"faststart 检测异常: {e}")
            # 出错时用 ffprobe 兜底
            try:
                return VideoDetector._has_faststart_ffprobe(filepath)
            except Exception:
                return False

    @staticmethod
    def _has_faststart_ffprobe(filepath: str) -> bool:
        """
        用 ffprobe 检测 faststart（兜底方案，不那么精确）
        原理：带 faststart 的 MP4，ffprobe 能在短时间内返回元数据
        启发式：能获取到 size 和 duration 就认为元数据在前
        """
        try:
            probe_data = VideoDetector.run_ffprobe(filepath)
            if not probe_data:
                return False
            fmt = probe_data.get('format', {})
            # 有 size 和 duration，说明元数据在前（moov 在头部附近）
            has_size = fmt.get('size') and int(fmt.get('size', 0)) > 0
            has_duration = fmt.get('duration') and float(fmt.get('duration', 0)) > 0
            return has_size and has_duration
        except Exception:
            return False

