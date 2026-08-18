"""
依赖注入（FastAPI Depends）。

把各 Service 的全局单例包装为 Depends，供路由层使用。
路由层通过 `from backend.api.dependencies import Depends(get_xxx_service)` 注入。
"""

from typing import Generator

from backend.services.gmail_service import GmailService
from backend.services.orchestrator_service import (
    OrchestratorService,
    get_orchestrator_service,
)
from backend.services.draft_service import DraftService


# ----------------------------------------------------------------------------
# GmailService（进程单例）
# ----------------------------------------------------------------------------
_gmail_service: GmailService | None = None


def get_gmail_service() -> GmailService:
    """返回 GmailService 单例。"""
    global _gmail_service
    if _gmail_service is None:
        _gmail_service = GmailService()
    return _gmail_service


# ----------------------------------------------------------------------------
# OrchestratorService（进程单例）
# ----------------------------------------------------------------------------
def get_orch_service() -> OrchestratorService:
    return get_orchestrator_service()


# ----------------------------------------------------------------------------
# DraftService（进程单例）
# ----------------------------------------------------------------------------
_draft_service: DraftService | None = None


def get_draft_service() -> DraftService:
    global _draft_service
    if _draft_service is None:
        _draft_service = DraftService()
    return _draft_service
