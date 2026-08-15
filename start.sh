
#!/bin/bash

# 视频转码器 - 一键启动脚本

cd "$(dirname "$0")"

echo "🎬 视频转码器启动中..."
echo ""

# 检查 FFmpeg
if ! command -v ffmpeg &amp;&gt; /dev/null; then
    echo "❌ 错误: 未找到 FFmpeg"
    echo ""
    echo "请先安装 FFmpeg:"
    echo "  macOS:   brew install ffmpeg"
    echo "  Ubuntu:  sudo apt install ffmpeg"
    echo "  Windows: 从 https://ffmpeg.org/download.html 下载"
    echo ""
    exit 1
fi

echo "✅ FFmpeg 已就绪"

# 检查 Python
if ! command -v python3 &amp;&gt; /dev/null; then
    echo "❌ 错误: 未找到 Python 3"
    exit 1
fi

echo "✅ Python 已就绪"

# 检查 Node.js
if ! command -v node &amp;&gt; /dev/null; then
    echo "❌ 错误: 未找到 Node.js"
    exit 1
fi

echo "✅ Node.js 已就绪"
echo ""

# 安装后端依赖
echo "📦 检查后端依赖..."
cd backend
if [ ! -d "venv" ]; then
    echo "创建虚拟环境..."
    python3 -m venv venv
fi
source venv/bin/activate
pip install -q -r requirements.txt
cd ..

# 安装前端依赖
echo "📦 检查前端依赖..."
cd frontend
if [ ! -d "node_modules" ]; then
    echo "安装 npm 依赖..."
    npm install
fi
cd ..

echo ""
echo "🚀 启动服务..."
echo ""
echo "后端地址: http://localhost:8000"
echo "前端地址: http://localhost:5173"
echo "API 文档: http://localhost:8000/docs"
echo ""
echo "按 Ctrl+C 停止服务"
echo ""

# 创建临时目录
mkdir -p backend/uploads
mkdir -p backend/outputs

# 启动后端 (后台)
cd backend
source venv/bin/activate
python -m uvicorn src.main:app --host 0.0.0.0 --port 8000 &amp;
BACKEND_PID=$!
cd ..

# 等待后端启动
sleep 3

# 启动前端
cd frontend
npm run dev &amp;
FRONTEND_PID=$!
cd ..

# 等待用户中断
wait $BACKEND_PID $FRONTEND_PID

