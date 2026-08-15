import type {
  Video,
  VideoListResponse,
  TranscodeStatus,
  HealthResponse,
  MessageResponse,
} from '../types';


// 使用相对路径，通过同源 Nginx 反代到后端
// 无论本地开发还是 Docker 部署，都走当前域名的 /api
const API_BASE = '/api';


class ApiClient {
  private baseUrl: string;

  constructor(baseUrl: string) {
    this.baseUrl = baseUrl;
  }

  // ============================================================
  // 通用
  // ============================================================

  async healthCheck(): Promise<HealthResponse> {
    const response = await fetch(`${this.baseUrl}/health`);
    if (!response.ok) throw new Error('Health check failed');
    return response.json();
  }

  // ============================================================
  // Videos API - 用户侧视频接口
  // ============================================================

  /** 上传视频 */
  async uploadVideo(file: File): Promise<Video> {
    const formData = new FormData();
    formData.append('file', file);

    const response = await fetch(`${this.baseUrl}/videos`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      throw new Error('Upload failed');
    }

    return response.json();
  }

  /** 从 URL 导入视频（流式读取，不下载到本地） */
  async importVideoUrl(url: string): Promise<Video> {
    const response = await fetch(`${this.baseUrl}/videos/import-url`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || 'Import failed');
    }

    return response.json();
  }

  /** 设置视频默认播放起始时间 */
  async setDefaultStartTime(videoId: string, startTime: number): Promise<Video> {
    const response = await fetch(`${this.baseUrl}/videos/${videoId}/default-start-time`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start_time: startTime }),
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || 'Failed to update start time');
    }

    return response.json();
  }

  /** 获取视频列表 */
  async getVideos(): Promise<VideoListResponse> {
    const response = await fetch(`${this.baseUrl}/videos`);
    if (!response.ok) throw new Error('Failed to fetch videos');
    return response.json();
  }

  /** 获取单个视频详情 */
  async getVideo(videoId: string): Promise<Video> {
    const response = await fetch(`${this.baseUrl}/videos/${videoId}`);
    if (!response.ok) throw new Error('Failed to fetch video');
    return response.json();
  }

  /** 删除视频 */
  async deleteVideo(videoId: string): Promise<MessageResponse> {
    const response = await fetch(`${this.baseUrl}/videos/${videoId}`, {
      method: 'DELETE',
    });
    if (!response.ok) throw new Error('Failed to delete video');
    return response.json();
  }

  /** 封面图 URL */
  getCoverUrl(videoId: string): string {
    return `${this.baseUrl}/videos/${videoId}/cover`;
  }

  /** HLS 播放地址 URL */
  getHlsUrl(videoId: string): string {
    return `${this.baseUrl}/videos/${videoId}/hls/playlist.m3u8`;
  }

  /** 下载原始文件 URL */
  getDownloadUrl(videoId: string): string {
    return `${this.baseUrl}/videos/${videoId}/download`;
  }

  /** MP4 转码缓存 URL */
  getMp4Url(videoId: string): string {
    return `${this.baseUrl}/videos/${videoId}/mp4`;
  }

  /** 实时流 URL（fMP4 流式 · 纯内存不落盘） */
  getStreamUrl(videoId: string, start = 0): string {
    return `${this.baseUrl}/videos/${videoId}/stream?start=${start}`;
  }

  // ============================================================
  // Transcode API - 转码侧接口
  // ============================================================

  /** 触发转码（按需转码）
   * @param outputFormat 'hls' | 'mp4'，默认 'hls'
   */
  async startTranscode(videoId: string, outputFormat: 'hls' | 'mp4' = 'hls'): Promise<TranscodeStatus> {
    const response = await fetch(`${this.baseUrl}/transcode/${videoId}/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ output_format: outputFormat }),
    });
    if (!response.ok) throw new Error('Failed to start transcode');
    return response.json();
  }

  /** 查询转码进度 */
  async getTranscodeStatus(videoId: string): Promise<TranscodeStatus> {
    const response = await fetch(`${this.baseUrl}/transcode/${videoId}/status`);
    if (!response.ok) throw new Error('Failed to get transcode status');
    return response.json();
  }

  /** 取消转码 */
  async cancelTranscode(videoId: string): Promise<MessageResponse> {
    const response = await fetch(`${this.baseUrl}/transcode/${videoId}/cancel`, {
      method: 'POST',
    });
    if (!response.ok) throw new Error('Failed to cancel transcode');
    return response.json();
  }
}

export const api = new ApiClient(API_BASE);
