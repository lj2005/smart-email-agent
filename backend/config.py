"""
后端配置：端口、CORS、日志等。
优先从环境变量读取，方便部署时覆盖。
"""

import os
from typing import List, Optional


class Settings:
    # 基本
    APP_NAME: str = "Smart Email Agent"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = os.getenv("DEBUG", "true").lower() in ("1", "true", "yes")

    # HTTP 服务
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    # CORS
    CORS_ORIGINS: List[str] = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")

    # 邮件处理上限
    MAX_BATCH_SIZE: int = int(os.getenv("MAX_BATCH_SIZE", "20"))
    DEFAULT_BATCH_SIZE: int = int(os.getenv("DEFAULT_BATCH_SIZE", "5"))

    # 异步任务
    TASK_TTL_SECONDS: int = int(os.getenv("TASK_TTL_SECONDS", "3600"))  # 任务结果保留1小时
    TASK_POLL_INTERVAL_SECONDS: float = float(os.getenv("TASK_POLL_INTERVAL_SECONDS", "1.0"))

    # 草稿
    MAX_DRAFTS: int = int(os.getenv("MAX_DRAFTS", "200"))

    @property
    def log_level(self) -> str:
        return "DEBUG" if self.DEBUG else "INFO"


settings = Settings()
