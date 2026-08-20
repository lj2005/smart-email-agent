# ============================================================
# 前端 Dockerfile —— 智能邮件 Agent
# 多阶段构建：
#   阶段 1（builder）：Node 20 构建 React 静态文件
#   阶段 2（runner）：nginx 托管静态文件 + 反向代理 API
# ============================================================

# ---------- 阶段 1：构建 ----------
FROM node:20-alpine AS builder

WORKDIR /build

# 先复制依赖文件，利用缓存层
COPY frontend/package*.json ./
RUN npm ci

# 复制源码并构建
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：运行 ----------
FROM nginx:alpine

# 复制 nginx 配置
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf

# 复制构建产物
COPY --from=builder /build/dist /usr/share/nginx/html

# 暴露 80 端口
EXPOSE 80

# nginx 默认 CMD 即可
CMD ["nginx", "-g", "daemon off;"]
