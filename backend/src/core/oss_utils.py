"""
阿里云 OSS 工具
- 判断 URL 是否为 OSS 地址
- 生成私有文件的签名 URL
- 上传 / 删除 / 检查存在 / 批量删除
"""
import os
from pathlib import Path
from urllib.parse import urlparse
from typing import Optional, List

from .config import (
    is_oss_configured,
    is_oss_storage_enabled,
    OSS_ACCESS_KEY_ID,
    OSS_ACCESS_KEY_SECRET,
    OSS_ENDPOINT,
    OSS_BUCKET,
    OSS_KEY_PREFIX,
)
from .logger import get_logger

logger = get_logger('oss_utils')

# 全局 Bucket 单例
_bucket = None


def get_bucket():
    """
    获取 OSS Bucket 实例（单例）
    未配置 OSS 时返回 None
    """
    global _bucket
    if _bucket is not None:
        return _bucket
    if not is_oss_configured():
        return None
    try:
        import oss2
        auth = oss2.Auth(OSS_ACCESS_KEY_ID, OSS_ACCESS_KEY_SECRET)
        _bucket = oss2.Bucket(auth, OSS_ENDPOINT, OSS_BUCKET)
        return _bucket
    except ImportError:
        logger.warning("oss2 未安装，OSS 功能不可用")
        return None
    except Exception as e:
        logger.error(f"初始化 OSS Bucket 失败: {e}")
        return None


def _full_key(key: str) -> str:
    """给 key 加上配置的前缀"""
    key = key.lstrip('/')
    if OSS_KEY_PREFIX:
        return f"{OSS_KEY_PREFIX}/{key}"
    return key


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


def generate_signed_url(source: str, expires: int = 3600) -> str:
    """
    生成 OSS 签名 URL
    - 如果配置了 OSS 凭证，生成签名 URL
    - 否则返回原 URL

    参数 source 可以是：
    - OSS URL（https://... 或 oss://...）
    - OSS key（直接传 key，自动加前缀）
    - 本地路径（原样返回）
    """
    if not is_oss_configured():
        return source

    bucket = get_bucket()
    if not bucket:
        return source

    # 判断是 URL 还是 key
    if source.startswith(('http://', 'https://', 'oss://')):
        # URL 形式
        if not is_oss_url(source):
            return source
        parsed = _parse_oss_url(source)
        if not parsed:
            return source
        bucket_name, key = parsed
        # 如果是当前配置的 bucket，用我们的 bucket 对象签名
        if bucket_name == OSS_BUCKET:
            try:
                return bucket.sign_url('GET', key, expires)
            except Exception as e:
                logger.error(f"生成签名 URL 失败: {e}")
                return source
        # 不是当前 bucket 的 URL，原样返回
        return source
    else:
        # key 形式
        try:
            full_key = _full_key(source)
            return bucket.sign_url('GET', full_key, expires)
        except Exception as e:
            logger.error(f"生成签名 URL 失败: {e}")
            return source


def upload_file(local_path: str, oss_key: str) -> bool:
    """
    上传本地文件到 OSS
    :param local_path: 本地文件路径
    :param oss_key: OSS 目标 key（自动加前缀）
    :return: 是否成功
    """
    bucket = get_bucket()
    if not bucket:
        logger.warning("OSS 未配置，跳过上传")
        return False

    try:
        full_key = _full_key(oss_key)
        logger.info(f"上传文件到 OSS: {local_path} → {full_key}")
        bucket.put_object_from_file(full_key, local_path)
        logger.info(f"上传完成: {full_key}")
        return True
    except Exception as e:
        logger.error(f"上传 OSS 失败: {local_path} → {oss_key}, {e}")
        return False


def upload_dir(local_dir: str, oss_prefix: str) -> bool:
    """
    上传整个目录到 OSS（递归）
    :param local_dir: 本地目录路径
    :param oss_prefix: OSS 目标前缀（自动加全局前缀）
    :return: 是否全部成功
    """
    local_path = Path(local_dir)
    if not local_path.is_dir():
        logger.error(f"上传目录失败：不是目录 {local_dir}")
        return False

    all_success = True
    for f in local_path.rglob('*'):
        if f.is_file():
            rel_path = f.relative_to(local_dir)
            oss_key = f"{oss_prefix.rstrip('/')}/{rel_path}"
            if not upload_file(str(f), oss_key):
                all_success = False

    return all_success


def object_exists(oss_key: str) -> bool:
    """检查 OSS 对象是否存在"""
    bucket = get_bucket()
    if not bucket:
        return False

    try:
        full_key = _full_key(oss_key)
        return bucket.object_exists(full_key)
    except Exception as e:
        logger.error(f"检查 OSS 对象存在失败: {oss_key}, {e}")
        return False


def delete_object(oss_key: str) -> bool:
    """删除单个 OSS 对象"""
    bucket = get_bucket()
    if not bucket:
        return False

    try:
        full_key = _full_key(oss_key)
        logger.info(f"删除 OSS 对象: {full_key}")
        bucket.delete_object(full_key)
        return True
    except Exception as e:
        logger.error(f"删除 OSS 对象失败: {oss_key}, {e}")
        return False


def delete_prefix(oss_prefix: str) -> bool:
    """
    批量删除指定前缀下的所有对象
    :param oss_prefix: OSS key 前缀（自动加全局前缀）
    :return: 是否成功
    """
    bucket = get_bucket()
    if not bucket:
        return False

    try:
        full_prefix = _full_key(oss_prefix)
        logger.info(f"批量删除 OSS 前缀: {full_prefix}")

        # 列举并批量删除（每次最多 1000 个）
        import oss2
        objects = []
        for obj in oss2.ObjectIteratorV2(bucket, prefix=full_prefix):
            objects.append(obj.key)
            if len(objects) >= 1000:
                bucket.batch_delete_objects(objects)
                objects = []

        if objects:
            bucket.batch_delete_objects(objects)

        logger.info(f"批量删除完成: {full_prefix}")
        return True
    except Exception as e:
        logger.error(f"批量删除 OSS 失败: {oss_prefix}, {e}")
        return False


def list_objects(oss_prefix: str = '', max_keys: int = 1000) -> List[str]:
    """列举指定前缀下的所有对象 key（去掉前缀部分）"""
    bucket = get_bucket()
    if not bucket:
        return []

    try:
        import oss2
        full_prefix = _full_key(oss_prefix)
        keys = []
        for obj in oss2.ObjectIteratorV2(bucket, prefix=full_prefix, max_keys=max_keys):
            # 去掉全局前缀，返回相对 key
            key = obj.key
            if OSS_KEY_PREFIX and key.startswith(OSS_KEY_PREFIX + '/'):
                key = key[len(OSS_KEY_PREFIX) + 1:]
            keys.append(key)
        return keys
    except Exception as e:
        logger.error(f"列举 OSS 对象失败: {oss_prefix}, {e}")
        return []
