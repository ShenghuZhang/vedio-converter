import { useState, useEffect, useCallback } from 'react';
import { Video, Upload, RefreshCw, AlertCircle, CheckCircle2, Link, FileUp } from 'lucide-react';
import { VideoList } from './components/VideoList';
import { VideoPlayer } from './components/VideoPlayer';
import { FileDropzone } from './components/FileDropzone';
import { api } from './services/api';
import type { Video as VideoType, HealthResponse, PlaybackMode } from './types';

type UploadTab = 'file' | 'url';

function App() {
  const [videos, setVideos] = useState<VideoType[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [selectedVideo, setSelectedVideo] = useState<VideoType | null>(null);
  const [playbackMode, setPlaybackMode] = useState<PlaybackMode>('hls_cached');
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showDropzone, setShowDropzone] = useState(false);
  const [uploadTab, setUploadTab] = useState<UploadTab>('file');
  const [urlInput, setUrlInput] = useState('');
  const [urlError, setUrlError] = useState<string | null>(null);

  const fetchHealth = useCallback(async () => {
    try {
      const data = await api.healthCheck();
      setHealth(data);
      if (!data.ffmpeg_available) {
        setError('FFmpeg 未安装，转码功能不可用');
      } else {
        setError(null);
      }
    } catch (err) {
      setHealth(null);
      setError('无法连接到后端服务');
    }
  }, []);

  const fetchVideos = useCallback(async () => {
    try {
      const data = await api.getVideos();
      setVideos(data.videos);
      // 同步选中视频的最新状态
      setSelectedVideo((prev) => {
        if (!prev) return prev;
        const updated = data.videos.find((v) => v.id === prev.id);
        return updated || prev;
      });
    } catch (err) {
      console.error('Failed to fetch videos:', err);
    }
  }, []);

  // 初始化：只执行一次
  useEffect(() => {
    fetchHealth();
    fetchVideos();
  }, [fetchHealth, fetchVideos]);

  // 轮询：缓存模式下，针对选中的转码中视频查询进度
  useEffect(() => {
    if (!selectedVideo) return;
    // 实时流模式不需要轮询转码进度
    if (playbackMode === 'stream') return;

    // 判断当前播放模式对应的格式是否在转码中（排队中也算）
    const currentFormat = playbackMode === 'mp4_cached' ? 'mp4' : 'hls';
    const fmtState = (selectedVideo as any)[currentFormat];
    let isCurrentFormatTranscoding = false;

    if (fmtState && fmtState.status) {
      // 有详细状态字段，精确判断
      isCurrentFormatTranscoding =
        fmtState.status === 'transcoding' ||
        fmtState.status === 'preparing' ||
        fmtState.status === 'queued';
    } else {
      // 没有详细状态字段，用整体 status 兜底判断
      // 注意：整体 status 可能反映的是另一种格式的转码状态，
      // 但作为兜底仍然启动轮询，第一次轮询后就能拿到准确的详细状态
      isCurrentFormatTranscoding =
        selectedVideo.status === 'transcoding' ||
        selectedVideo.status === 'preparing' ||
        selectedVideo.status === 'queued';
    }

    if (!isCurrentFormatTranscoding) return;

    const interval = setInterval(async () => {
      try {
        const status = await api.getTranscodeStatus(selectedVideo.id);
        const updated = {
          ...selectedVideo,
          status: status.status,
          status_message: status.status_message,
          progress: status.progress,
          hls_ready: status.hls_ready,
          hls_url: status.hls_ready ? api.getHlsUrl(selectedVideo.id) : selectedVideo.hls_url,
          mp4_ready: status.mp4_ready,
          mp4_url: status.mp4_ready ? api.getMp4Url(selectedVideo.id) : selectedVideo.mp4_url,
          error_message: status.error_message,
          // 各自独立的详细状态
          hls: status.hls,
          mp4: status.mp4,
        } as any;
        // 同步更新选中视频和列表
        setSelectedVideo(updated);
        setVideos((prev) =>
          prev.map((v) => (v.id === selectedVideo.id ? updated : v))
        );
      } catch (err) {
        console.error('Failed to poll transcode status:', err);
      }
    }, 1000);

    return () => clearInterval(interval);
  }, [
    selectedVideo?.id,
    selectedVideo?.status,
    playbackMode,
    (selectedVideo as any)?.hls?.status,
    (selectedVideo as any)?.mp4?.status,
  ]);

  // 手动触发转码（用户点击开始转码按钮时调用）
  const handleStartTranscode = useCallback(async () => {
    if (!selectedVideo) return;
    const format = playbackMode === 'mp4_cached' ? 'mp4' : 'hls';
    try {
      const status = await api.startTranscode(selectedVideo.id, format);
      // 立即用返回的转码状态更新 selectedVideo，确保轮询能正确启动
      const updated = {
        ...selectedVideo,
        status: status.status,
        status_message: status.status_message,
        progress: status.progress,
        hls_ready: status.hls_ready,
        hls_url: status.hls_ready ? api.getHlsUrl(selectedVideo.id) : selectedVideo.hls_url,
        mp4_ready: status.mp4_ready,
        mp4_url: status.mp4_ready ? api.getMp4Url(selectedVideo.id) : selectedVideo.mp4_url,
        error_message: status.error_message,
        // 各自独立的详细状态
        hls: status.hls,
        mp4: status.mp4,
      } as any;
      setSelectedVideo(updated);
      setVideos((prev) =>
        prev.map((v) => (v.id === selectedVideo.id ? updated : v))
      );
      // 同时刷新列表（保持一致性）
      fetchVideos();
    } catch (err) {
      console.error('Failed to start transcode:', err);
    }
  }, [selectedVideo, playbackMode, fetchVideos]);

  const handleFileSelected = async (file: File) => {
    setUploading(true);
    setError(null);

    try {
      const newVideo = await api.uploadVideo(file);
      await fetchVideos();
      // 自动选中新上传的视频
      setTimeout(() => {
        setVideos((prev) => {
          const v = prev.find((x) => x.id === newVideo.id);
          if (v) setSelectedVideo(v);
          return prev;
        });
      }, 100);
      setShowDropzone(false);
    } catch (err) {
      setError('上传失败，请重试');
    } finally {
      setUploading(false);
    }
  };

  const handleUrlImport = async () => {
    const url = urlInput.trim();
    setUrlError(null);

    if (!url) {
      setUrlError('请输入视频 URL');
      return;
    }
    if (!url.startsWith('http://') && !url.startsWith('https://') && !url.startsWith('oss://')) {
      setUrlError('URL 必须以 http://、https:// 或 oss:// 开头');
      return;
    }

    setUploading(true);
    setError(null);

    try {
      const newVideo = await api.importVideoUrl(url);
      await fetchVideos();
      // 自动选中新导入的视频
      setTimeout(() => {
        setVideos((prev) => {
          const v = prev.find((x) => x.id === newVideo.id);
          if (v) setSelectedVideo(v);
          return prev;
        });
      }, 100);
      setShowDropzone(false);
      setUrlInput('');
    } catch (err: any) {
      setUrlError(err.message || '导入失败，请检查 URL 是否正确');
    } finally {
      setUploading(false);
    }
  };

  const handleSelectVideo = (video: VideoType) => {
    setSelectedVideo(video);
  };

  const handleDelete = async (videoId: string) => {
    if (!confirm('确定要删除这个视频吗？')) return;

    try {
      await api.deleteVideo(videoId);
      if (selectedVideo?.id === videoId) {
        setSelectedVideo(null);
      }
      fetchVideos();
    } catch (err) {
      console.error('Delete failed:', err);
    }
  };

  const handleRetry = () => {
    // 重试 = 重新开始转码
    handleStartTranscode();
  };

  const handleSetDefaultStartTime = async (time: number) => {
    if (!selectedVideo) return;
    try {
      const updated = await api.setDefaultStartTime(selectedVideo.id, time);
      // 更新列表和当前选中的视频
      setSelectedVideo(updated);
      setVideos((prev) =>
        prev.map((v) => (v.id === updated.id ? updated : v))
      );
    } catch (err) {
      setError('设置默认起始时间失败');
    }
  };

  const handleRefresh = () => {
    fetchHealth();
    fetchVideos();
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-gray-50 to-gray-100 flex flex-col">
      {/* 顶部导航 */}
      <header className="bg-white border-b border-gray-200 px-6 py-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="p-2.5 bg-blue-600 rounded-xl">
              <Video className="w-6 h-6 text-white" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-gray-900">视频库</h1>
              <p className="text-xs text-gray-500">按需转码 · HLS 流媒体播放</p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={() => setShowDropzone(true)}
              className="flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors text-sm font-medium"
            >
              <Upload className="w-4 h-4" />
              上传视频
            </button>
            <button
              onClick={handleRefresh}
              className="flex items-center gap-2 px-3 py-2 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 transition-colors"
              title="刷新"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* 状态提示 */}
        {error && (
          <div className="mt-3 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-red-600 flex-shrink-0" />
            <span className="text-sm text-red-700">{error}</span>
          </div>
        )}
        {health?.ffmpeg_available && !error && (
          <div className="mt-3 p-3 bg-green-50 border border-green-200 rounded-lg flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-green-600 flex-shrink-0" />
            <span className="text-sm text-green-700">FFmpeg 已就绪</span>
          </div>
        )}
      </header>

      {/* 主体：两栏布局 */}
      <div className="flex-1 flex overflow-hidden">
        {/* 左侧：视频列表 */}
        <aside className="w-80 bg-white border-r border-gray-200 flex flex-col">
          <div className="px-4 py-3 border-b border-gray-100">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold text-gray-800">视频列表</h2>
              <span className="text-xs text-gray-400">{videos.length} 个</span>
            </div>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            <VideoList
              videos={videos}
              selectedId={selectedVideo?.id || null}
              playbackMode={playbackMode}
              onSelect={handleSelectVideo}
              onDelete={handleDelete}
            />
          </div>
        </aside>

        {/* 右侧：播放器 */}
        <main className="flex-1 p-6 overflow-hidden">
          <div className="w-full h-full">
            <VideoPlayer
              video={selectedVideo}
              playbackMode={playbackMode}
              onModeChange={setPlaybackMode}
              onStartTranscode={handleStartTranscode}
              onRetry={handleRetry}
              onSetDefaultStartTime={handleSetDefaultStartTime}
            />
            {/* 当前播放信息 */}
            {selectedVideo && (
              <div className="mt-4">
                <h2 className="text-lg font-semibold text-gray-800">
                  {selectedVideo.filename}
                </h2>
                <div className="flex items-center gap-4 mt-2 text-sm text-gray-500">
                  {selectedVideo.video_info?.width && selectedVideo.video_info?.height && (
                    <span>分辨率: {selectedVideo.video_info.width} × {selectedVideo.video_info.height}</span>
                  )}
                  {selectedVideo.video_info?.format && (
                    <span>格式: {selectedVideo.video_info.format}</span>
                  )}
                  {selectedVideo.video_info?.video_codec && (
                    <span>编码: {selectedVideo.video_info.video_codec}</span>
                  )}
                </div>
              </div>
            )}
          </div>
        </main>
      </div>

      {/* 上传弹窗 */}
      {showDropzone && (
        <div
          className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
          onClick={() => !uploading && setShowDropzone(false)}
        >
          <div
            className="bg-white rounded-2xl w-full max-w-lg p-6"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-lg font-semibold mb-4">添加视频</h3>

            {/* Tab 切换 */}
            <div className="flex gap-1 mb-5 bg-gray-100 rounded-lg p-1">
              <button
                onClick={() => { setUploadTab('file'); setUrlError(null); }}
                className={`flex-1 flex items-center justify-center gap-1.5 py-2 rounded-md text-sm font-medium transition-colors ${
                  uploadTab === 'file'
                    ? 'bg-white text-blue-600 shadow-sm'
                    : 'text-gray-600 hover:text-gray-900'
                }`}
              >
                <FileUp className="w-4 h-4" />
                本地上传
              </button>
              <button
                onClick={() => { setUploadTab('url'); setError(null); }}
                className={`flex-1 flex items-center justify-center gap-1.5 py-2 rounded-md text-sm font-medium transition-colors ${
                  uploadTab === 'url'
                    ? 'bg-white text-blue-600 shadow-sm'
                    : 'text-gray-600 hover:text-gray-900'
                }`}
              >
                <Link className="w-4 h-4" />
                URL 导入
              </button>
            </div>

            {/* Tab 内容：本地上传 */}
            {uploadTab === 'file' && (
              <div>
                <FileDropzone
                  onFileSelected={handleFileSelected}
                  disabled={uploading || !health?.ffmpeg_available}
                />
                {uploading && (
                  <p className="text-center text-gray-500 mt-4 text-sm">上传中...</p>
                )}
              </div>
            )}

            {/* Tab 内容：URL 导入 */}
            {uploadTab === 'url' && (
              <div>
                <p className="text-sm text-gray-500 mb-3">
                支持 HTTP/HTTPS 直链和阿里云 OSS 地址，流式读取不占本地空间
                </p>
                <div className="space-y-3">
                  <div>
                    <input
                      type="text"
                      value={urlInput}
                      onChange={(e) => { setUrlInput(e.target.value); setUrlError(null); }}
                      onKeyDown={(e) => { if (e.key === 'Enter') handleUrlImport(); }}
                      placeholder="https://example.com/video.mp4"
                      disabled={uploading}
                      className="w-full px-3 py-2.5 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent disabled:bg-gray-50 disabled:text-gray-400"
                    />
                    {urlError && (
                      <p className="text-xs text-red-500 mt-1.5">{urlError}</p>
                    )}
                  </div>
                  <button
                    onClick={handleUrlImport}
                    disabled={uploading || !health?.ffmpeg_available || !urlInput.trim()}
                    className="w-full py-2.5 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 disabled:cursor-not-allowed text-white rounded-lg transition-colors text-sm font-medium"
                  >
                    {uploading ? '导入中...' : '开始导入'}
                  </button>
                </div>
              </div>
            )}

            <div className="mt-5 flex justify-end">
              <button
                onClick={() => { setShowDropzone(false); setUrlError(null); setUrlInput(''); }}
                disabled={uploading}
                className="px-4 py-2 text-gray-500 hover:text-gray-700 text-sm"
              >
                取消
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
