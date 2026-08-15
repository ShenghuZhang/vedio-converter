"""
配置模块 - 从环境变量读取配置
"""
import os

# 阿里云 OSS 配置（可选，未配置时 OSS 鉴权功能不可用）
OSS_ACCESS_KEY_ID = os.getenv('OSS_ACCESS_KEY_ID', '')
OSS_ACCESS_KEY_SECRET = os.getenv('OSS_ACCESS_KEY_SECRET', '')
OSS_ENDPOINT = os.getenv('OSS_ENDPOINT', '')
OSS_BUCKET = os.getenv('OSS_BUCKET', '')


def is_oss_configured() -> bool:
    """检查 OSS 凭证是否已配置"""
    return all([
        OSS_ACCESS_KEY_ID,
        OSS_ACCESS_KEY_SECRET,
        OSS_ENDPOINT,
    ])
