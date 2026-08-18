"""
统计路由。
GET  /api/stats
POST /api/stats/reset
POST /api/stats/clear   （目前等价于 reset，保留语义区分）
"""

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends

from backend.api.dependencies import get_orch_service
from backend.models.common import ok, fail, ApiResponse
from backend.models.email import StatsResponse, AgentStats
from backend.services.orchestrator_service import OrchestratorService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stats", tags=["Stats"])


@router.get("", response_model=ApiResponse)
def get_stats(orch: OrchestratorService = Depends(get_orch_service)):
    """获取当前 4 个 Agent 的运行统计。"""
    raw = orch.get_stats()

    def _to_agent_stats(s: Dict[str, Any]) -> AgentStats:
        return AgentStats(
            total_calls=s.get("total_calls", 0),
            total_tokens=s.get("total_tokens", 0),
            total_errors=s.get("total_errors", 0),
            mode_usage=s.get("mode_usage", {}),
        )

    resp = StatsResponse(
        classifier=_to_agent_stats(raw.get("classifier", {})),
        summarizer=_to_agent_stats(raw.get("summarizer", {})),
        action_extractor=_to_agent_stats(raw.get("action_extractor", {})),
        drafter=_to_agent_stats(raw.get("drafter", {})),
        total_tokens=raw.get("total_tokens", 0),
    )
    return ok(data=resp.model_dump())


@router.post("/reset", response_model=ApiResponse)
def reset_stats(orch: OrchestratorService = Depends(get_orch_service)):
    """重置所有 Agent 统计。"""
    orch.reset_stats()
    return ok(data={"reset": True})


@router.post("/clear", response_model=ApiResponse)
def clear_stats(orch: OrchestratorService = Depends(get_orch_service)):
    """清理统计（目前等价于 reset，保留语义便于后续扩展缓存清理）。"""
    orch.reset_stats()
    return ok(data={"cleared": True})
