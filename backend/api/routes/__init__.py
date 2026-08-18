from backend.api.routes.health import router as health_router
from backend.api.routes.email import router as email_router
from backend.api.routes.process import router as process_router
from backend.api.routes.stats import router as stats_router
from backend.api.routes.drafts import router as drafts_router
from backend.api.routes.search import router as search_router
from backend.api.routes.tasks import router as tasks_router

__all__ = [
    "health_router",
    "email_router",
    "process_router",
    "stats_router",
    "drafts_router",
    "search_router",
    "tasks_router",
]
