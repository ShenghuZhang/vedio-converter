"""
阿里云 OSS 工具
- 判断 URL 是否为 OSS 地址
- 生成私有文件的签名 URL
"""
from urllib.parse import urlparse
from typing import Optional

from .config import is_oss_configured, OSS_ACCESS_KEY_ID, OSS_ACCESS_KEY_SECRET, OSS_ENDPOINT, OSS_BUCKET


def is_oss_url(url: str) -> bool:
    """
    判断 URL 是否为阿里云 OSS 地址
    支持的格式：
    - https://bucket.oss-cn-hangzhou.aliyuncs.com/key
    - https://oss-cn-hangzhou.aliyuncs.com/bucket/key
    - oss://bucket/key
    """
    if not url:
        return False

    # OSS 协议前缀
    if url.startswith('oss://'):
        return True

    try:
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            return False
        hostname = parsed.hostname or ''
        # aliyuncs.com 是 OSS 的官方域名
        return 'aliyuncs.com' in hostname
    except Exception:
        return False


def _parse_oss_url(url: str) -> Optional[tuple]:
    """
    从 URL 解析 bucket 和 key
    返回 (bucket, key) 或 None
    """
    if url.startswith('oss://'):
        # oss://bucket/key
        rest = url[6:]  # 去掉 oss://
        parts = rest.split('/', 1)
        if len(parts) == 2:
            return parts[0], parts[1]
        return None

    try:
        parsed = urlparse(url)
        hostname = parsed.hostname or ''
        path = parsed.path.lstrip('/')

        # 虚拟主机风格: bucket.oss-cn-hangzhou.aliyuncs.com/key
        if '.aliyuncs.com' in hostname:
            parts = hostname.split('.', 1)
            if len(parts) == 2 and 'aliyuncs.com' in parts[1]:
                bucket = parts[0]
                if bucket and path:
                    return bucket, path

        # 路径风格: oss-cn-hangzhou.aliyuncs.com/bucket/key
        if 'aliyuncs.com' in hostname:
            path_parts = path.split('/', 1)
            if len(path_parts) == 2:
                return path_parts[0], path_parts[1]
    except Exception:
        pass

    return None


def generate_signed_url(url: str, expires: int = 3600) -> str:
    """
    生成 OSS 签名 URL
    - 如果配置了 OSS 凭证且 URL 是 OSS 的，生成签名 URL
    - 否则返回原 URL
    """
    if not is_oss_configured():
        return url

    if not is_oss_url(url):
        return url

    parsed = _parse_oss_url(url)
    if not parsed:
        return url

    bucket_name, key = parsed

    try:
        import oss2
        auth = oss2.Auth(OSS_ACCESS_KEY_ID, OSS_ACCESS_KEY_SECRET)
        bucket = oss2.Bucket(auth, OSS_ENDPOINT, bucket_name)
        # 生成签名 URL
        signed_url = bucket.sign_url('GET', key, expires)
        return signed_url
    except ImportError:
        # oss2 未安装，返回原 URL
        return url
    except Exception:
        # 签名失败，返回原 URL
        return url
