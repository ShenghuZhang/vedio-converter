// ============================================================
// 播放模式
// ============================================================

export type PlaybackMode =
  | 'hls_cached'    // HLS 转码缓存（重编码·落盘·分片秒拖）
  | 'mp4_cached'    // MP4 转码缓存（重编码·落盘·HTTP Range）
  | 'stream';       // 实时流（转封装优先·纯内存·MSE流式）

// ============================================================
// Videos - 用户侧视频类型
// ============================================================

export type VideoStatus =
  | 'uploaded'      // 已上传，待转码
  | 'preparing'     // 准备转码
  | 'transcoding'   // 转码中
  | 'ready'         // 可播放
  | 'error'         // 出错
  | 'cancelled';    // 已取消

export interface VideoInfo {
  format?: string;
  duration?: number;
  size?: number;
  video_codec?: string;
  width?: number;
  height?: number;
  audio_codec?: string;
}

export type VideoSourceType = 'local' | 'url';

export interface Video {
  id: string;
  filename: string;
  source_type: VideoSourceType;
  source_url?: string;
  status: VideoStatus;
  status_message: string;
  progress: number;
  error_message?: string;
  created_at: string;
  updated_at: string;
  cover_url?: string;
  hls_ready: boolean;
  hls_url?: string;
  mp4_ready: boolean;
  mp4_url?: string;
  default_start_time: number;  // 默认播放起始时间（秒）
  duration: number;
  video_info: VideoInfo;
  can_download: boolean;
  can_delete: boolean;
}

export interface VideoListResponse {
  videos: Video[];
}

// ============================================================
// Transcode - 转码侧类型
// ============================================================

export interface TranscodeStatus {
  video_id: string;
  status: VideoStatus;
  progress: number;
  status_message: string;
  output_format: 'hls' | 'mp4';
  hls_ready: boolean;
  mp4_ready: boolean;
  error_message?: string;
}

// ============================================================
// 通用类型
// ============================================================

export interface HealthResponse {
  status: string;
  ffmpeg_available: boolean;
}

export interface MessageResponse {
  message: string;
}
