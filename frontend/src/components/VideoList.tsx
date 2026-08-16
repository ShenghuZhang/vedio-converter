import { Play, Trash2, Clock, AlertCircle, CheckCircle, Loader2, Zap } from 'lucide-react';
import type { Video, PlaybackMode } from '../types';


interface VideoListProps {
  videos: Video[];
  selectedId: string | null;
  playbackMode: PlaybackMode;
  onSelect: (video: Video) => void;
  onDelete: (videoId: string) => void;
}

// 根据播放模式判断这个视频是否"已就绪"
function isModeReady(video: Video, mode: PlaybackMode): boolean {
  if (mode === 'mp4_cached') {
    return video.mp4_ready;
  }
  return true; // 实时流永远就绪
}

// 根据播放模式获取状态文本
function getModeStatusLabel(video: Video, mode: PlaybackMode): string {
  // 正在转码中
  if (
    video.status === 'transcoding' ||
    video.status === 'preparing' ||
    video.status === 'queued'
  ) {
    return '转码中';
  }
  if (video.status === 'error') {
    return '失败';
  }
  // 实时流模式
  if (mode === 'stream') {
    return '可播放';
  }
  // 缓存模式：看是否就绪
  if (isModeReady(video, mode)) {
    return '可播放';
  }
  return '待转码';
}

// 根据播放模式获取状态图标
function getModeStatusIcon(video: Video, mode: PlaybackMode) {
  if (
    video.status === 'transcoding' ||
    video.status === 'preparing' ||
    video.status === 'queued'
  ) {
    return <Loader2 className="w-4 h-4 text-blue-500 animate-spin" />;
  }
  if (video.status === 'error') {
    return <AlertCircle className="w-4 h-4 text-red-500" />;
  }
  if (mode === 'stream') {
    return <Zap className="w-4 h-4 text-yellow-500" />;
  }
  if (isModeReady(video, mode)) {
    return <CheckCircle className="w-4 h-4 text-green-500" />;
  }
  return <Clock className="w-4 h-4 text-gray-400" />;
}


function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return '--:--';
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}


function truncateFilename(name: string, maxLen: number = 30): string {
  if (name.length <= maxLen) return name;
  const ext = name.lastIndexOf('.');
  if (ext === -1) return name.slice(0, maxLen) + '...';
  const base = name.slice(0, ext);
  const suffix = name.slice(ext);
  const keep = maxLen - suffix.length - 3;
  if (keep <= 0) return name.slice(0, maxLen) + '...';
  return base.slice(0, keep) + '...' + suffix;
}


export function VideoList({ videos, selectedId, playbackMode, onSelect, onDelete }: VideoListProps) {
  if (videos.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-64 text-gray-400">
        <Play className="w-12 h-12 mb-3 opacity-30" />
        <p className="text-sm">还没有视频</p>
        <p className="text-xs mt-1 text-gray-500">上传视频开始使用</p>
      </div>
    );
  }

  return (
    <div className="space-y-2 overflow-y-auto">
      {videos.map((video) => {
        const isActive = video.id === selectedId;
        const isTranscoding =
          video.status === 'transcoding' ||
          video.status === 'preparing' ||
          video.status === 'queued';
        const modeReady = isModeReady(video, playbackMode);

        return (
          <div
            key={video.id}
            onClick={() => onSelect(video)}
            className={`
              group flex items-center gap-3 p-2 rounded-lg cursor-pointer transition-all
              ${isActive
                ? 'bg-blue-50 border border-blue-200'
                : 'hover:bg-gray-50 border border-transparent'
              }
            `}
          >
            {/* 缩略图 */}
            <div className="relative w-24 h-14 bg-gray-200 rounded-md overflow-hidden flex-shrink-0">
              {video.cover_url ? (
                <img
                  src={video.cover_url}
                  alt={video.filename}
                  className="w-full h-full object-cover"
                  loading="lazy"
                />
              ) : (
                <div className="w-full h-full flex items-center justify-center">
                  <Play className="w-6 h-6 text-gray-400" />
                </div>
              )}
              {/* 播放时长 */}
              {video.duration > 0 && (
                <span className="absolute bottom-1 right-1 bg-black/70 text-white text-xs px-1 rounded">
                  {formatDuration(video.duration)}
                </span>
              )}
              {/* 播放按钮遮罩 */}
              <div className="absolute inset-0 bg-black/30 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center">
                <Play className="w-8 h-8 text-white fill-white" />
              </div>
              {/* 转码进度条（仅转码中时显示） */}
              {isTranscoding && (
                <div className="absolute bottom-0 left-0 right-0 h-1 bg-gray-300">
                  <div
                    className="h-full bg-blue-500 transition-all"
                    style={{ width: `${video.progress * 100}%` }}
                  />
                </div>
              )}
              {/* 就绪角标（已就绪时在缩略图角落显示绿色小圆点） */}
              {modeReady && !isTranscoding && (
                <div className="absolute top-1 left-1 w-2.5 h-2.5 bg-green-500 rounded-full border border-white shadow-sm" />
              )}
            </div>

            {/* 信息 */}
            <div className="flex-1 min-w-0">
              <p className="text-sm font-medium text-gray-800 truncate" title={video.filename}>
                {truncateFilename(video.filename)}
              </p>
              <div className="flex items-center gap-2 mt-1">
                {getModeStatusIcon(video, playbackMode)}
                <span className="text-xs text-gray-500">
                  {getModeStatusLabel(video, playbackMode)}
                </span>
                {video.video_info?.width && video.video_info?.height && (
                  <span className="text-xs text-gray-400">
                    {video.video_info.width}x{video.video_info.height}
                  </span>
                )}
              </div>
            </div>

            {/* 删除按钮 */}
            <button
              onClick={(e) => {
                e.stopPropagation();
                onDelete(video.id);
              }}
              className="opacity-0 group-hover:opacity-100 p-1.5 text-gray-400 hover:text-red-500 hover:bg-red-50 rounded transition-all"
              title="删除"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
