"""
健康检查路由。
GET /api/health
"""

import logging
import threading
import time
from typing import Any, Dict

from fastapi import APIRouter, Depends

from backend.api.dependencies import get_gmail_service, get_orch_service
from backend.models.common import ok, ApiResponse
from backend.services.gmail_service import GmailService
from backend.services.orchestrator_service import OrchestratorService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=ApiResponse)
def health(
    gmail: GmailService = Depends(get_gmail_service),
    orch: OrchestratorService = Depends(get_orch_service),
):
    """
    健康检查。
    返回各组件连通状态（不做 heavy check，避免接口超时）。
    """
    components: Dict[str, Any] = {
        "api": True,
        "orchestrator": orch is not None,
        "gmail": None,
    }

    # Gmail 的连通检查可能阻塞 OAuth 弹窗 → 放在线程池里限时判断
    gmail_ok = _try_check_gmail_fast(gmail)
    components["gmail"] = gmail_ok

    all_ok = all(v for v in components.values() if v is not None)

    return ok(
        data={
            "status": "ok" if all_ok else "degraded",
            "components": components,
            "timestamp": time.time(),
        }
    )


def _try_check_gmail_fast(gmail: GmailService, timeout: float = 1.5) -> bool:
    """快速 Gmail 连通检查，超时返回 False。"""
    result: Dict[str, Any] = {"ok": None}

    def run():
        try:
            result["ok"] = gmail.check_connectivity()
        except Exception as e:
            logger.warning("Gmail 健康检查异常：%s", e)
            result["ok"] = False

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        return False
    return bool(result["ok"])
