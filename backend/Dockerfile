# ============================================================
# 后端 Dockerfile —— 智能邮件 Agent
# 基础镜像：Python 3.11-slim（兼容阿里百炼 SDK + google-api-python-client）
# ============================================================
FROM python:3.11-slim

# 设置工作目录
WORKDIR /app

# 设置时区（避免日志时间错乱）和 Python 编码
ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    TZ=Asia/Shanghai \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 安装系统依赖（curl 用于健康检查）
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

# 先复制依赖文件，利用 Docker 缓存层加速构建
COPY requirements.txt .
RUN pip install -r requirements.txt

# 复制后端源码、agents、external、scripts 等
COPY backend/ ./backend/
COPY agents/ ./agents/
COPY external/ ./external/
COPY scripts/ ./scripts/

# 创建 data 目录（SQLite 数据库 + 向量存储持久化）
RUN mkdir -p data

# 暴露后端端口
EXPOSE 8000

# 健康检查（每 30 秒查一次 /api/health）
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/api/health || exit 1

# 启动命令
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
