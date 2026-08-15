
# 视频库 (Video Library)

一个**按需转码**的视频流媒体平台，支持 HLS 流媒体播放（YouTube/优酷式拖动秒开）。

## 功能特性

- 🎬 支持多种输入格式：AVI, MKV, MOV, WEBM, FLV, WMV, M4V, MP4 等
- ⚡ **按需转码**：上传时不转码，点击播放时才转，节省存储和计算资源
- 📺 **HLS 流媒体播放**：fMP4 (CMAF) 分片，任意拖动秒开，对标 YouTube/优酷体验
- 🖼️ **自动封面生成**：上传后自动提取视频帧作为缩略图
- 📊 **实时转码进度**：转码中显示实时进度条
- 💾 **永久缓存**：转码一次，后续播放直接用缓存
- 🎚️ **两栏布局**：左侧视频列表，右侧播放器
- 🐳 Docker 一键部署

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

### 使用流程

1. 点击「上传视频」按钮，选择本地视频文件
2. 上传后自动生成封面和视频信息（秒级完成）
3. 在左侧列表点击视频，首次播放会触发 HLS 转码
4. 转码完成后自动播放，支持任意拖动进度条
5. 再次播放同一视频直接读取缓存，秒开

---

### 方法 2: 使用启动脚本

```bash
# 克隆或下载项目后
cd vedio-converter

# 首次运行前需要安装依赖
cd backend
pip install -r requirements.txt
cd ../frontend
npm install
cd ..

# 启动服务
chmod +x start.sh
./start.sh
```

### 方法 2: 手动启动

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

## 使用说明

### Docker 部署
1. 打开浏览器访问 `http://localhost:3000`
2. 拖拽视频文件到上传区域，或点击选择文件
3. 等待转码完成（已是 MP4 的文件会自动跳过）
4. 点击下载按钮获取转换后的视频

### 本地开发
1. 打开浏览器访问 `http://localhost:5173`
2. 拖拽视频文件到上传区域，或点击选择文件
3. 等待转码完成（已是 MP4 的文件会自动跳过）
4. 点击下载按钮获取转换后的视频

### Docker 常用命令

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

# 停止并删除数据卷
docker-compose down -v

# 重新构建并启动
docker-compose up -d --build
```

### Docker 数据持久化

上传的文件和转码结果保存在：
- `backend/uploads/` - 上传的原始文件
- `backend/outputs/` - 转码后的文件

这些目录通过 Docker volume 挂载，容器重启后数据不会丢失。

## 项目结构

```
vedio-converter/
├── frontend/              # React + TypeScript 前端
│   ├── src/
│   │   ├── components/
│   │   │   ├── VideoPlayer.tsx   # HLS 播放器 (hls.js)
│   │   │   ├── VideoList.tsx     # 视频列表
│   │   │   └── FileDropzone.tsx  # 文件上传
│   │   ├── services/api.ts       # API 封装
│   │   └── types/index.ts        # 类型定义
│   ├── Dockerfile         # 前端 Docker 镜像
│   ├── nginx.conf         # Nginx 配置 (反代 API)
│   └── package.json
├── backend/               # Python + FastAPI 后端
│   ├── src/
│   │   ├── core/
│   │   │   ├── task_manager.py   # 任务管理 + 按需转码
│   │   │   ├── converter.py      # FFmpeg 封装 (HLS/fMP4)
│   │   │   └── detector.py       # 格式检测 + 封面生成
│   │   └── api/
│   │       ├── routes.py         # API 路由
│   │       └── schemas.py        # Pydantic 模型
│   ├── Dockerfile         # 后端 Docker 镜像 (含 FFmpeg)
│   ├── uploads/          # 原始上传文件
│   ├── hls/              # HLS 分片缓存 (fMP4)
│   └── requirements.txt
├── docker-compose.yml     # Docker 编排文件
└── README.md
```

## API 文档

启动后端后访问 `http://localhost:8000/docs` 查看完整的 API 文档。

## 技术架构

### 核心设计

```
上传时:  存原文件 → 检测元数据 → 生成封面 → 状态: 已上传
播放时:  触发转码 → HLS fMP4 分片 → 状态: 可播放
缓存:    转码结果永久保存，二次播放秒开
```

### 技术栈

**前端:**
- React 18 + TypeScript
- Vite
- Tailwind CSS
- **hls.js** — HLS 流媒体播放
- react-dropzone — 文件拖拽上传
- lucide-react — 图标

**后端:**
- Python 3.9+ / FastAPI
- **FFmpeg** — 视频转码
- **HLS + fMP4 (CMAF)** — 流媒体分片格式，浏览器兼容性最好
- 封面图自动提取（ffmpeg 抽帧）

### HLS 流媒体原理

输出为 **fMP4 (CMAF)** 格式的 HLS，每个分片约 10 秒：

```
hls/{task_id}/
├── playlist.m3u8     # 播放列表 (HLS v7)
├── init.mp4          # 初始化片段 (codec header)
├── segment_000.m4s   # 第1片 (0~10s)
├── segment_001.m4s   # 第2片 (10~20s)
└── ...
```

播放器按需请求分片，跳转到任意位置只需加载对应分片，实现「秒拖」体验。

## 许可证

MIT

