# 构建阶段
FROM node:20-alpine AS builder

WORKDIR /app

# 使用国内 npm 源加速
RUN npm config set registry https://registry.npmmirror.com

# 先复制 package.json，利用缓存
COPY package*.json ./
RUN npm install

# 复制源码并构建
COPY . .
RUN npm run build

# 生产阶段 - 使用 Nginx
FROM nginx:alpine

# 复制构建产物
COPY --from=builder /app/dist /usr/share/nginx/html

# 复制 Nginx 配置
COPY nginx.conf /etc/nginx/conf.d/default.conf

# 暴露端口
EXPOSE 80

# 启动 Nginx
CMD ["nginx", "-g", "daemon off;"]
