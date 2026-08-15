
# 视频库 (Video Library)

一个**按需转码**的视频流媒体平台，支持三种播放模式：HLS 缓存、MP4 缓存、实时流。

## 功能特性

- 🎬 支持多种输入格式：AVI, MKV, MOV, WEBM, FLV, WMV, M4V, MP4 等
- ⚡ **按需转码**：上传时不转码，点击播放时才转，节省存储和计算资源
- 📺 **HLS 流媒体播放**：fMP4 (CMAF) 分片，任意拖动秒开，对标 YouTube/优酷体验
- 💾 **MP4 缓存模式**：转码为标准 MP4 (faststart)，支持 HTTP Range 拖动，可下载
- 🚀 **实时流模式**：纯内存管道，不落盘，秒开播放（源为 H.264/AAC 时直接转封装）
- 🖼️ **自动封面生成**：上传后自动提取视频帧作为缩略图
- 📊 **实时转码进度**：转码中显示实时进度条
- 💿 **永久缓存**：转码一次，后续播放直接用缓存
- 🎚️ **三种模式一键切换**：播放中随时切换模式
- 🔢 **跳转播放**：支持输入时间直接从指定位置开始播放
- 🐳 Docker 一键部署（命名卷存储，无权限问题）

## 系统要求

- Python 3.9+
- FFmpeg 和 FFprobe (必须安装)
- Node.js 16+ (用于前端开发)

### 安装 FFmpeg

**macOS (使用 Homebrew):**
```bash
brew install ffmpeg
```

**Ubuntu/Debian:**
```bash
sudo apt update
sudo apt install ffmpeg
```

**Windows:**
从 [FFmpeg 官网](https://ffmpeg.org/download.html) 下载并添加到 PATH。

## 快速开始

### 方法 1: 使用 Docker (推荐) 🐳

最简单的方式，无需安装 Python、Node.js 或 FFmpeg！

```bash
# 克隆或下载项目后
cd vedio-converter

# 构建并启动服务
docker-compose up -d --build

# 查看日志
docker-compose logs -f

# 停止服务
docker-compose down
```

启动后访问: **http://localhost:8099**

> 💡 Docker 数据使用命名卷存储（uploads / outputs / hls），容器重启数据不丢失。
> 清除所有数据：`docker-compose down -v`

### 使用流程

1. 点击「上传视频」按钮，选择本地视频文件
2. 上传后自动生成封面和视频信息（秒级完成）
3. 在左侧列表点击视频，选择播放模式：
   - **HLS 缓存** — 首次播放触发转码，转完后可任意拖动
   - **MP4 缓存** — 转码为 MP4 文件，支持下载和拖动
   - **实时流** — 秒开播放，无需等待转码（纯内存）
4. 输入时间后点「跳转」可从指定位置开始播放
5. 已转码的视频再次播放直接读取缓存，秒开

---

### 方法 2: 本地开发启动

**启动后端:**
```bash
cd backend
pip install -r requirements.txt
python -m uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```

**启动前端 (新终端):**
```bash
cd frontend
npm install
npm run dev
```

访问: **http://localhost:5173**

## 三种播放模式对比

| 模式 | 转码方式 | 存储 | 拖动 | 启动速度 | 适用场景 |
|------|---------|------|------|---------|----------|
| HLS 缓存 | libx264 → fMP4 分片 | 磁盘 | ✅ 秒拖（分片级） | 慢（需等转码） | 反复观看、精确拖动 |
| MP4 缓存 | libx264 → faststart MP4 | 磁盘 | ✅ 快（HTTP Range） | 慢（需等转码） | 下载、分享 |
| 实时流 | 转封装 or 实时重编码 | 无（纯内存） | ✅ 重新拉流 | ✅ 秒开 | 快速预览、大文件试看 |

## Docker 常用命令

```bash
# 启动服务
docker-compose up -d

# 查看日志
docker-compose logs -f

# 查看特定服务日志
docker-compose logs -f backend
docker-compose logs -f frontend

# 停止服务
docker-compose down

# 停止并删除数据卷（清除所有上传/转码数据）
docker-compose down -v

# 重新构建并启动
docker-compose up -d --build
```

## 项目结构

```
vedio-converter/
├── frontend/              # React + TypeScript 前端
│   ├── src/
│   │   ├── components/
│   │   │   ├── VideoPlayer.tsx   # 多模式播放器 (hls.js / native / MSE)
│   │   │   ├── VideoList.tsx     # 视频列表
│   │   │   ├── ProgressBar.tsx   # 转码进度条
│   │   │   └── FileDropzone.tsx  # 文件上传
│   │   ├── services/api.ts       # API 封装
│   │   └── types/index.ts        # 类型定义
│   ├── Dockerfile         # 前端 Docker 镜像
│   ├── nginx.conf         # Nginx 配置 (反代 API)
│   └── package.json
├── backend/               # Python + FastAPI 后端
│   ├── src/
│   │   ├── core/
│   │   │   ├── task_manager.py   # 任务管理 + 按需转码队列
│   │   │   ├── converter.py      # FFmpeg 封装 (HLS/MP4/实时流)
│   │   │   └── detector.py       # 格式检测 + 封面生成
│   │   └── api/
│   │       ├── videos.py         # 用户侧视频接口
│   │       ├── transcode.py      # 转码操作接口
│   │       ├── stream.py         # 实时流接口
│   │       └── schemas.py        # Pydantic 模型
│   ├── Dockerfile         # 后端 Docker 镜像 (含 FFmpeg)
│   └── requirements.txt
├── docker-compose.yml     # Docker 编排文件
├── CLAUDE.md              # Claude Code 项目指引
└── README.md
```

## API 文档

启动后端后访问 `http://localhost:8000/docs` 查看完整的 API 文档。

主要接口（前缀 `/api`）：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 健康检查 |
| POST | `/videos` | 上传视频 |
| GET | `/videos` | 视频列表 |
| GET | `/videos/{id}` | 视频详情 |
| DELETE | `/videos/{id}` | 删除视频 |
| GET | `/videos/{id}/cover` | 封面图 |
| GET | `/videos/{id}/hls/{file}` | HLS 分片文件 |
| GET | `/videos/{id}/mp4` | MP4 缓存文件（支持 Range） |
| GET | `/videos/{id}/stream` | 实时流（fMP4 管道） |
| GET | `/videos/{id}/download` | 下载原文件 |
| POST | `/transcode/{id}/start` | 开始转码 (hls/mp4) |
| GET | `/transcode/{id}/status` | 转码进度 |
| POST | `/transcode/{id}/cancel` | 取消转码 |

## 技术架构

### 核心设计

```
上传时:  存原文件 → 检测元数据 → 生成封面 → 状态: 已上传
播放时:  用户选择模式
         ├─ HLS缓存 → 触发转码 → fMP4 分片 → 缓存 → 可播放
         ├─ MP4缓存 → 触发转码 → faststart MP4 → 缓存 → 可播放
         └─ 实时流  → FFmpeg 管道 → fMP4 → MSE → 即时播放
缓存:    HLS/MP4 转码结果永久保存，二次播放秒开
```

### 技术栈

**前端:**
- React 18 + TypeScript
- Vite
- Tailwind CSS
- **hls.js** — HLS 流媒体播放
- **MSE (MediaSource Extensions)** — 实时流播放
- lucide-react — 图标

**后端:**
- Python 3.9+ / FastAPI
- **FFmpeg** — 视频转码/转封装
- **HLS + fMP4 (CMAF)** — 缓存流媒体格式
- **fMP4 管道流** — 实时流模式（纯内存）

### 实时流原理

```
浏览器 MSE  ←── fMP4 碎片流 ──  FFmpeg stdout  ←──  源视频文件
```

- 源编码为 H.264/AAC 时：使用 `-c copy` 转封装，**零 CPU，秒开**
- 源编码不兼容时：实时 libx264 重编码输出 fMP4
- 拖动进度条：重新请求 `?start=N`，后端用 `-ss` 快速跳转
- 纯内存管道，不落盘，关闭页面即释放

### HLS 缓存格式

输出为 **fMP4 (CMAF)** 格式的 HLS，每个分片约 10 秒：

```
hls/{task_id}/
├── playlist.m3u8     # 播放列表 (HLS v7)
├── init.mp4          # 初始化片段 (codec header)
├── segment_000.m4s   # 第1片 (0~10s)
├── segment_001.m4s   # 第2片 (10~20s)
└── ...
```

## 许可证

MIT
