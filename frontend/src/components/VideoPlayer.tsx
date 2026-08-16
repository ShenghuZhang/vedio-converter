
import { useEffect, useRef, useState, useCallback } from 'react';
import Hls from 'hls.js';
import { Loader2, AlertCircle, Film, Zap, HardDrive, SkipForward, Timer } from 'lucide-react';
import type { Video, PlaybackMode } from '../types';
import { api } from '../services/api';
import { ProgressBar } from './ProgressBar';


interface VideoPlayerProps {
  video: Video | null;
  playbackMode: PlaybackMode;
  onModeChange: (mode: PlaybackMode) => void;
  onStartTranscode?: () => void;
  onRetry?: () => void;
  onSetDefaultStartTime?: (time: number) => Promise<void> | void;
}

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
}

function parseTimeInput(str: string): number {
  // 支持 "1:30"、"90"、"01:02:03" 等格式
  if (!str.trim()) return 0;
  const parts = str.split(':').map(Number);
  if (parts.some(isNaN)) return 0;
  if (parts.length === 1) return parts[0];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return 0;
}


const MODE_OPTIONS: { value: PlaybackMode; label: string; icon: 'cache' | 'bolt'; desc: string }[] = [
  { value: 'hls_cached', label: 'HLS 缓存', icon: 'cache', desc: '重编码·落盘·分片秒拖' },
  { value: 'mp4_cached', label: 'MP4 缓存', icon: 'cache', desc: '重编码·落盘·可下载' },
  { value: 'stream',     label: '实时流',   icon: 'bolt',  desc: '转封装·秒开·不落盘' },
];


export function VideoPlayer({ video, playbackMode, onModeChange, onStartTranscode, onRetry, onSetDefaultStartTime }: VideoPlayerProps) {
  const videoElRef = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<Hls | null>(null);
  const mseAbortRef = useRef<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [seekInput, setSeekInput] = useState('');
  const [playStart, setPlayStart] = useState(0);  // 当前播放起始时间（秒）
  const [savingDefault, setSavingDefault] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);  // 转码已用时间（秒）

  // 切换视频时，用 default_start_time 作为初始起始时间
  useEffect(() => {
    if (video) {
      setPlayStart(video.default_start_time || 0);
      if (video.default_start_time > 0) {
        setSeekInput(formatTime(video.default_start_time));
      } else {
        setSeekInput('');
      }
    }
  }, [video?.id]);

  // 从指定时间开始播放
  const handleSeekTo = useCallback(() => {
    const seconds = parseTimeInput(seekInput);
    if (seconds < 0 || !video) return;
    // 设置 playStart，由 useEffect 响应变化并重新加载视频
    setPlayStart(seconds);
  }, [seekInput, video]);

  // 设为默认起始时间
  const handleSetDefault = useCallback(async () => {
    if (!video || !onSetDefaultStartTime) return;
    const seconds = parseTimeInput(seekInput);
    if (seconds < 0) return;
    setSavingDefault(true);
    try {
      await onSetDefaultStartTime(seconds);
    } finally {
      setSavingDefault(false);
    }
  }, [seekInput, video, onSetDefaultStartTime]);

  // ============================================================
  // 模式 ①: HLS 转码缓存 (hls.js)
  // ============================================================
  const loadHlsCached = useCallback((url: string) => {
    const videoEl = videoElRef.current;
    if (!videoEl) return;

    if (videoEl.canPlayType('application/vnd.apple.mpegurl')) {
      videoEl.src = url;
      return;
    }

    if (Hls.isSupported()) {
      const hls = new Hls({ enableWorker: true, lowLatencyMode: false });
      hls.loadSource(url);
      hls.attachMedia(videoEl);
      hls.on(Hls.Events.ERROR, (_, data) => {
        console.error('[HLS Error]', data.type, data.details, data);
        if (data.fatal) {
          const errMsg = data.error ? data.error.message : data.details;
          setLoadError(`播放错误: ${errMsg}`);
        }
      });
      hlsRef.current = hls;
    } else {
      setLoadError('您的浏览器不支持 HLS 播放');
    }
  }, []);

  // ============================================================
  // MSE 流播放（用于实时流模式）
  // getSeekUrl(time) => string: 根据跳转时间生成新的流 URL
  // 返回 cleanup 函数
  // ============================================================
  const loadMseStream = useCallback((initialUrl: string, getSeekUrl: (time: number) => string) => {
    const videoEl = videoElRef.current;
    if (!videoEl) return () => {};

    // 检查 MSE 支持
    const MediaSourceCtor = (window as any).MediaSource || (window as any).WebKitMediaSource;
    if (!MediaSourceCtor) {
      setLoadError('您的浏览器不支持 MSE 实时流播放');
      return () => {};
    }

    let abortController: AbortController | null = null;
    let sourceBuffer: SourceBuffer | null = null;
    let mediaSource: MediaSource | null = null;
    let objectUrl: string | null = null;
    let isSeeking = false;   // 正在 seek 中，防止重入
    let isPumping = false;   // 正在 pump 数据中
    mseAbortRef.current = false;

    // 等待 sourceBuffer 不处于 updating 状态
    const waitForUpdateEnd = (): Promise<void> => {
      return new Promise((resolve) => {
        if (!sourceBuffer || !sourceBuffer.updating) {
          resolve();
          return;
        }
        const onUpdateEnd = () => {
          sourceBuffer?.removeEventListener('updateend', onUpdateEnd);
          resolve();
        };
        sourceBuffer.addEventListener('updateend', onUpdateEnd);
      });
    };

    // 启动/重启流（初始加载 or seek 后）
    const startStream = async (url: string) => {
      if (mseAbortRef.current) return;
      if (isSeeking) return;  // 防止快速连续 seek 导致重入

      // 关闭已有连接
      if (abortController) abortController.abort();
      abortController = new AbortController();

      try {
        const response = await fetch(url, { signal: abortController.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        if (!response.body) throw new Error('ReadableStream not supported');
        const reader = response.body.getReader();

        // === 首次加载：创建 MediaSource ===
        if (!mediaSource) {
          const ms = new MediaSourceCtor() as MediaSource;
          mediaSource = ms;
          objectUrl = URL.createObjectURL(ms);
          videoEl.src = objectUrl;

          ms.addEventListener('sourceopen', () => {
            const mime = 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"';
            try {
              sourceBuffer = ms.addSourceBuffer(mime);
            } catch (e) {
              try {
                sourceBuffer = ms.addSourceBuffer('video/mp4');
              } catch (e2) {
                setLoadError('浏览器不支持该视频编码');
                return;
              }
            }
            sourceBuffer.mode = 'sequence';
            pump(reader, true);
          });
          return;
        }

        // === Seek：重置 SourceBuffer ===
        if (sourceBuffer && mediaSource.readyState === 'open') {
          isSeeking = true;
          try {
            // 等当前更新完成
            if (sourceBuffer.updating) await waitForUpdateEnd();
            // abort 清空 buffer 并重置时间戳偏移
            sourceBuffer.abort();
            if (sourceBuffer.updating) await waitForUpdateEnd();
          } catch (e) {
            console.warn('[MSE Seek] abort buffer error:', e);
          }
          isSeeking = false;

          if (mseAbortRef.current) return;
          pump(reader, false);
        }
      } catch (err: any) {
        if (err.name !== 'AbortError' && !mseAbortRef.current) {
          setLoadError(`流加载失败: ${err.message}`);
        }
      }
    };

    // 持续将 fetch 的数据灌入 SourceBuffer
    async function pump(reader: ReadableStreamDefaultReader<Uint8Array>, isFirst: boolean) {
      if (isPumping) return;
      isPumping = true;

      try {
        while (true) {
          if (mseAbortRef.current) {
            reader.cancel();
            return;
          }
          const { done, value } = await reader.read();
          if (done) break;

          if (value && sourceBuffer && mediaSource?.readyState === 'open') {
            if (sourceBuffer.updating) await waitForUpdateEnd();
            if (mseAbortRef.current) return;

            sourceBuffer.appendBuffer(value);
            await waitForUpdateEnd();

            // 首次加载时，第一块数据写入后尝试自动播放
            if (isFirst) {
              isFirst = false;
              videoEl.play().catch(() => {
                console.log('[MSE Stream] 自动播放被阻止，等待用户手动播放');
              });
            }
          }
        }
      } catch (err: any) {
        if (err.name !== 'AbortError' && !mseAbortRef.current) {
          console.error('[MSE Stream Error]', err);
          setLoadError(`播放错误: ${err.message}`);
        }
      } finally {
        isPumping = false;
      }
    }

    // 初始加载
    startStream(initialUrl);

    // 处理 seek：用户拖动进度条时重新建立流
    const handleSeeking = () => {
      if (!videoEl || mseAbortRef.current || isSeeking) return;
      // 清除之前的错误
      setLoadError(null);
      const targetTime = videoEl.currentTime;
      startStream(getSeekUrl(targetTime));
    };
    videoEl.addEventListener('seeking', handleSeeking);

    // SourceBuffer 错误监听
    const handleSourceBufferError = () => {
      console.error('[MSE SourceBuffer Error]', sourceBuffer?.error);
      setLoadError('视频解码错误，无法播放该格式');
    };

    // 清理函数
    const cleanup = () => {
      mseAbortRef.current = true;
      if (abortController) abortController.abort();
      videoEl.removeEventListener('seeking', handleSeeking);

      if (sourceBuffer) {
        sourceBuffer.removeEventListener('error', handleSourceBufferError);
        if (mediaSource?.readyState === 'open') {
          try {
            if (sourceBuffer.updating) {
              // 正在更新时不能直接 remove，先 abort
              try { sourceBuffer.abort(); } catch (e) { /* ignore */ }
            }
            mediaSource.removeSourceBuffer(sourceBuffer);
          } catch (e) { /* ignore */ }
        }
        sourceBuffer = null;
      }

      mediaSource = null;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
      }
    };

    return cleanup;
  }, []);

  // ============================================================
  // 统一的视频加载/清理逻辑
  // ============================================================
  useEffect(() => {
    const videoEl = videoElRef.current;
    if (!videoEl || !video) return;

    setLoadError(null);

    // 清理之前的实例
    mseAbortRef.current = true;
    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }
    if (videoEl.src) {
      videoEl.removeAttribute('src');
      videoEl.load();
    }

    let mseCleanup: (() => void) | null = null;

    // 根据模式加载
    switch (playbackMode) {
      case 'hls_cached':
        if (video.hls_ready && video.hls_url) {
          loadHlsCached(video.hls_url);
          // 如果指定了起始时间，加载后跳转
          if (playStart > 0) {
            const trySeek = () => {
              if (videoEl.readyState >= 1) {
                videoEl.currentTime = playStart;
              } else {
                videoEl.addEventListener('loadedmetadata', trySeek, { once: true });
              }
            };
            trySeek();
          }
        }
        break;

      case 'mp4_cached':
        if (video.mp4_ready && video.mp4_url) {
          // 直接加载完整 MP4 文件（faststart + HTTP Range 支持原生拖动）
          videoEl.src = video.mp4_url;
          // 如果指定了起始时间，加载后跳转
          if (playStart > 0) {
            const trySeek = () => {
              if (videoEl.readyState >= 1) {
                videoEl.currentTime = playStart;
              } else {
                videoEl.addEventListener('loadedmetadata', trySeek, { once: true });
              }
            };
            trySeek();
          }
        }
        break;

      case 'stream':
        // 实时流：MSE + fMP4 碎片化流，纯内存不落盘
        mseCleanup = loadMseStream(
          api.getStreamUrl(video.id, playStart),
          (t) => api.getStreamUrl(video.id, t)
        );
    }

    return () => {
      mseAbortRef.current = true;
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
      if (mseCleanup) {
        mseCleanup();
        mseCleanup = null;
      }
    };
  }, [video?.id, playbackMode, video?.hls_ready, video?.hls_url, video?.mp4_ready, video?.mp4_url,
      playStart, loadHlsCached, loadMseStream]);

  // ============================================================
  // 渲染辅助
  // ============================================================

  // 当前模式是否为缓存模式（需要等转码）
  const isCachedMode = playbackMode === 'hls_cached' || playbackMode === 'mp4_cached';

  // 当前模式对应的格式
  const currentFormat = playbackMode === 'mp4_cached' ? 'mp4' : 'hls';

  // 获取当前格式的详细转码状态（如果有）
  const currentFormatState = video
    ? (video as any)[currentFormat] as { status: string; progress: number; status_message: string; ready: boolean; error_message?: string } | undefined
    : undefined;

  // 缓存模式下是否已就绪；实时流模式直接就绪
  const isReady = (() => {
    if (!isCachedMode) return true;
    // 优先用详细状态字段
    if (currentFormatState) return currentFormatState.ready;
    // 回退到旧字段
    if (playbackMode === 'hls_cached') return video?.hls_ready ?? false;
    if (playbackMode === 'mp4_cached') return video?.mp4_ready ?? false;
    return false;
  })();

  // 当前格式是否正在转码中（排队中、准备中、转码中都算）
  const isTranscoding = (() => {
    if (!isCachedMode || !video) return false;
    if (currentFormatState) {
      return currentFormatState.status === 'transcoding'
        || currentFormatState.status === 'preparing'
        || currentFormatState.status === 'queued';
    }
    // 回退到整体状态判断（注意：整体状态可能是另一种格式的转码状态，这里作为兜底）
    return video.status === 'transcoding'
      || video.status === 'preparing'
      || video.status === 'queued';
  })();

  // 当前格式的进度
  const currentProgress = (() => {
    if (currentFormatState) return currentFormatState.progress;
    return video?.progress ?? 0;
  })();

  // 当前格式的状态消息
  const currentStatusMessage = (() => {
    if (currentFormatState) return currentFormatState.status_message;
    return video?.status_message ?? '';
  })();

  // 当前格式是否错误
  const isError = (() => {
    if (!isCachedMode || !video) return false;
    if (currentFormatState) return currentFormatState.status === 'error';
    return video.status === 'error';
  })();

  // 当前格式的错误消息
  const currentErrorMessage = (() => {
    if (currentFormatState && currentFormatState.error_message) return currentFormatState.error_message;
    return video?.error_message;
  })();

  // 转码秒表：转码进行中时计时
  useEffect(() => {
    if (!isTranscoding) {
      // 不在转码中，重置计时
      setElapsedSeconds(0);
      return;
    }

    // 进入转码状态时开始计时
    setElapsedSeconds(0);
    const interval = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);

    return () => clearInterval(interval);
  }, [isTranscoding]);

  // 格式化秒表时间：MM:SS 或 HH:MM:SS
  const formatElapsed = (seconds: number): string => {
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = seconds % 60;
    const pad = (n: number) => n.toString().padStart(2, '0');
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  };

  // 估算剩余时间
  const estimatedRemaining = (() => {
    if (currentProgress <= 0 || elapsedSeconds <= 0) return null;
    const totalEstimated = elapsedSeconds / currentProgress;
    const remaining = Math.max(0, Math.round(totalEstimated - elapsedSeconds));
    return remaining;
  })();

  // ============================================================
  // 渲染
  // ============================================================

  const modeSelector = (
    <div className="bg-gray-800 border-b border-gray-700 px-4 py-2 flex-shrink-0">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        {/* 模式选择 */}
        <div className="flex items-center gap-1 flex-wrap">
          {MODE_OPTIONS.map((opt) => {
            const active = playbackMode === opt.value;
            return (
              <button
                key={opt.value}
                onClick={() => onModeChange(opt.value)}
                className={`
                  flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-all
                  ${active
                    ? 'bg-blue-600 text-white'
                    : 'text-gray-300 hover:bg-gray-700 hover:text-white'
                  }
                `}
                title={opt.desc}
              >
                {opt.icon === 'bolt'
                  ? <Zap className="w-3.5 h-3.5" />
                  : <HardDrive className="w-3.5 h-3.5" />
                }
                <span>{opt.label}</span>
              </button>
            );
          })}
        </div>

        {/* 跳转播放 */}
        <div className="flex items-center gap-2 flex-wrap">
          <div className="flex items-center gap-1 bg-gray-900 rounded-md px-2 py-1 border border-gray-600">
            <SkipForward className="w-3.5 h-3.5 text-gray-400" />
            <input
              type="text"
              value={seekInput}
              onChange={(e) => setSeekInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') handleSeekTo(); }}
              placeholder="1:30 或 90"
              className="bg-transparent text-gray-200 text-xs w-20 outline-none placeholder:text-gray-500"
              disabled={!video}
            />
          </div>
          <button
            onClick={handleSeekTo}
            disabled={!video}
            className="px-2.5 py-1 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-600 disabled:cursor-not-allowed text-white text-xs rounded-md transition-colors"
          >
            跳转
          </button>
          {onSetDefaultStartTime && (
            <button
              onClick={handleSetDefault}
              disabled={!video || savingDefault}
              className="px-2.5 py-1 bg-gray-700 hover:bg-gray-600 disabled:bg-gray-800 disabled:cursor-not-allowed text-white text-xs rounded-md transition-colors"
              title="将当前输入的时间设为默认起始时间，下次打开自动从这里开始"
            >
              {savingDefault ? '保存中...' : '设为默认起始'}
            </button>
          )}
          {playStart > 0 && (
            <span className="text-xs text-gray-400">
              从 {formatTime(playStart)} 开始
            </span>
          )}
          {video?.default_start_time > 0 && video.default_start_time === playStart && playStart > 0 && (
            <span className="text-xs text-green-400">（默认）</span>
          )}
        </div>
      </div>
    </div>
  );

  if (!video) {
    return (
      <div className="w-full h-full flex flex-col bg-gray-900 rounded-xl overflow-hidden">
        {modeSelector}
        <div className="flex-1 flex items-center justify-center">
          <div className="text-center text-gray-400">
            <Film className="w-16 h-16 mx-auto mb-4 opacity-50" />
            <p className="text-lg">选择一个视频开始播放</p>
            <p className="text-sm mt-2 text-gray-500">从左侧列表选择视频</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="w-full h-full flex flex-col bg-gray-900 rounded-xl overflow-hidden">
      {modeSelector}

      {/* 播放区域 */}
      <div className="flex-1 flex items-center justify-center relative">
        {/* 缓存模式：转码中状态 */}
        {isCachedMode && !isReady && !isError && isTranscoding && (
          <div className="absolute inset-0 flex items-center justify-center z-10 bg-black/60">
            <div className="text-center text-white px-8 max-w-md">
              {/* 呼吸灯效果的图标 */}
              <div className="relative w-16 h-16 mx-auto mb-5">
                <div className="absolute inset-0 bg-blue-500 rounded-full animate-ping opacity-20" />
                <div className="absolute inset-0 flex items-center justify-center">
                  <Loader2 className="w-10 h-10 animate-spin text-blue-400" />
                </div>
              </div>
              <p className="text-xl font-medium mb-2">
                {playbackMode === 'hls_cached' ? '正在转 HLS' : '正在转 MP4'}
              </p>
              <p className="text-sm text-gray-300 mb-5">
                {playbackMode === 'hls_cached'
                  ? '转码完成后可秒拖播放，可随时切换到其他模式'
                  : '转码完成后可播放和下载，可随时切换到其他模式'}
              </p>
              <div className="w-full">
                <ProgressBar progress={currentProgress} status={currentFormatState?.status || video?.status || ''} />
              </div>
              <div className="flex items-center justify-center gap-4 mt-3">
                <p className="text-sm text-gray-400">
                  {Math.round(currentProgress * 100)}%
                </p>
                <div className="flex items-center gap-1.5 text-sm text-gray-400 font-mono">
                  <Timer className="w-4 h-4" />
                  <span>{formatElapsed(elapsedSeconds)}</span>
                </div>
                {estimatedRemaining !== null && estimatedRemaining > 0 && (
                  <p className="text-sm text-gray-500">
                    剩余约 {formatElapsed(estimatedRemaining)}
                  </p>
                )}
              </div>
              <p className="text-xs text-gray-500 mt-2">
                {currentStatusMessage}
              </p>
            </div>
          </div>
        )}

        {/* 缓存模式：待转码状态（用户手动点击开始） */}
        {isCachedMode && !isReady && !isError && !isTranscoding && (
          <div className="absolute inset-0 flex items-center justify-center z-10 bg-black/60">
            <div className="text-center text-white px-8 max-w-md">
              <div className="w-16 h-16 mx-auto mb-4 flex items-center justify-center bg-gray-700/50 rounded-full">
                <Film className="w-8 h-8 text-gray-400" />
              </div>
              <p className="text-xl font-medium mb-2">
                {playbackMode === 'hls_cached' ? 'HLS 尚未转码' : 'MP4 尚未转码'}
              </p>
              <p className="text-sm text-gray-300 mb-4">
                {playbackMode === 'hls_cached'
                  ? '转码完成后可秒拖播放'
                  : '转码完成后可播放和下载'}
              </p>
              {/* 如果另一种格式已就绪，提示可以切换 */}
              {(playbackMode === 'hls_cached' && video?.mp4_ready) && (
                <p className="text-sm text-green-400 mb-5">
                  （MP4 已转好，可切换到 MP4 缓存直接播放）
                </p>
              )}
              {(playbackMode === 'mp4_cached' && video?.hls_ready) && (
                <p className="text-sm text-green-400 mb-5">
                  （HLS 已转好，可切换到 HLS 缓存直接播放）
                </p>
              )}
              {onStartTranscode && (
                <button
                  onClick={onStartTranscode}
                  className="px-6 py-2.5 bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors text-white font-medium"
                >
                  开始转码
                </button>
              )}
            </div>
          </div>
        )}

        {/* 错误状态 */}
        {isError && (
          <div className="absolute inset-0 flex items-center justify-center z-10">
            <div className="text-center text-white px-8">
              <AlertCircle className="w-12 h-12 mx-auto mb-4 text-red-500" />
              <p className="text-xl font-medium mb-2">转码失败</p>
              <p className="text-sm text-gray-400 mb-6">
                {currentErrorMessage || '未知错误'}
              </p>
              {onRetry && (
                <button
                  onClick={onRetry}
                  className="px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors"
                >
                  重试
                </button>
              )}
            </div>
          </div>
        )}

        {/* 加载错误 */}
        {loadError && !isError && (
          <div className="absolute inset-0 flex items-center justify-center z-10">
            <div className="text-center text-white px-8">
              <AlertCircle className="w-12 h-12 mx-auto mb-4 text-red-500" />
              <p className="text-xl font-medium mb-2">播放失败</p>
              <p className="text-sm text-gray-400">{loadError}</p>
            </div>
          </div>
        )}

        {/* 视频元素 */}
        <video
          ref={videoElRef}
          controls
          playsInline
          className="w-full h-full object-contain bg-black"
        >
          您的浏览器不支持视频播放
        </video>
      </div>
    </div>
  );
}
