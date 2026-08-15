
"""
视频元数据检测模块
- ffprobe 提取视频信息
- 封面缩略图生成
"""
import subprocess
from pathlib import Path
from typing import Optional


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

