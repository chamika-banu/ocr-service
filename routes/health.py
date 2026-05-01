from fastapi import APIRouter, Request, HTTPException
from schemas import HealthResponse

router = APIRouter(tags=["Health"])

@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health check",
)
def health(request: Request):
    service = getattr(request.app.state, "service", None)
    coordinator = getattr(request.app.state, "coordinator", None)
    return {
        "status": "ok",
        "paddle_model": getattr(service, "model_name", "unknown") if service else "not_loaded",
        "paddle_version": getattr(service, "version", "unknown") if service else "not_loaded",
        "florence_service_url": coordinator._florence_url if coordinator else None,
    }
