"""
FastAPI 主入口。

启动方式：
    cd smart_email_agent
    $env:PYTHONPATH="."
    python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

或者直接：
    python backend/main.py
"""

import logging
import sys
from pathlib import Path

# 确保导入时 smart_email_agent 根目录在 sys.path 上
_root = Path(__file__).resolve().parents[1]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.config import settings
from backend.api.routes import (
    health_router,
    email_router,
    process_router,
    stats_router,
    drafts_router,
    search_router,
    tasks_router,
)
from backend.models.common import fail, ApiResponse


# ----------------------------------------------------------------------------
# 日志初始化
# ----------------------------------------------------------------------------
_LOG_FMT = "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s"
logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format=_LOG_FMT,
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("smart_email_agent.backend")


# ----------------------------------------------------------------------------
# FastAPI 应用
# ----------------------------------------------------------------------------
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    description="邮件智能代理后端 API（编排器 + Gmail 客户端 + 草稿箱）",
)

# CORS 中间件（前端跨域调用）
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ----------------------------------------------------------------------------
# 全局异常处理：返回统一响应结构
# ----------------------------------------------------------------------------
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("未捕获异常：%s %s", request.method, request.url)
    return JSONResponse(
        status_code=500,
        content=fail(code=5000, message=f"服务器内部错误：{exc}").model_dump(),
    )


# ----------------------------------------------------------------------------
# 路由挂载
# ----------------------------------------------------------------------------
app.include_router(health_router, prefix="/api")
app.include_router(email_router, prefix="/api")
app.include_router(process_router, prefix="/api")
app.include_router(stats_router, prefix="/api")
app.include_router(drafts_router, prefix="/api")
app.include_router(search_router, prefix="/api")
app.include_router(tasks_router, prefix="/api")


# ----------------------------------------------------------------------------
# 启动事件（预热编排器 / Gmail，避免首次调用慢）
# ----------------------------------------------------------------------------
@app.on_event("startup")
async def on_startup():
    logger.info(
        "服务启动：%s v%s (DEBUG=%s)",
        settings.APP_NAME, settings.APP_VERSION, settings.DEBUG,
    )
    logger.info("CORS origins: %s", settings.CORS_ORIGINS)


@app.on_event("shutdown")
async def on_shutdown():
    logger.info("服务关闭")


# ----------------------------------------------------------------------------
# 直接运行 python backend/main.py
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.log_level.lower(),
    )
