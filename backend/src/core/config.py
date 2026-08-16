"""
配置模块 - 从环境变量读取配置
"""
import os

# 阿里云 OSS 配置（可选，未配置时 OSS 鉴权功能不可用）
OSS_ACCESS_KEY_ID = os.getenv('OSS_ACCESS_KEY_ID', '')
OSS_ACCESS_KEY_SECRET = os.getenv('OSS_ACCESS_KEY_SECRET', '')
OSS_ENDPOINT = os.getenv('OSS_ENDPOINT', '')
OSS_BUCKET = os.getenv('OSS_BUCKET', '')

# OSS 存储开关：开启后视频文件（原始+转码输出+封面）都存到 OSS
OSS_STORAGE_ENABLED = os.getenv('OSS_STORAGE_ENABLED', 'false').lower() in ('true', '1', 'yes')

# OSS key 前缀（可选，用于多环境/多项目隔离）
OSS_KEY_PREFIX = os.getenv('OSS_KEY_PREFIX', '').strip('/')


def is_oss_configured() -> bool:
    """检查 OSS 凭证是否已配置"""
    return all([
        OSS_ACCESS_KEY_ID,
        OSS_ACCESS_KEY_SECRET,
        OSS_ENDPOINT,
        OSS_BUCKET,
    ])


def is_oss_storage_enabled() -> bool:
    """检查 OSS 存储是否启用（需要同时配置了凭证和开关）"""
    return OSS_STORAGE_ENABLED and is_oss_configured()
