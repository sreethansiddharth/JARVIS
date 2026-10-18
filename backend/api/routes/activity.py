from fastapi import APIRouter, Query, Request

router = APIRouter()


@router.get("/activity")
def get_activity(request: Request, limit: int = Query(100, ge=1, le=1000), type: str | None = None):
    return {"entries": request.app.state.logger.recent(limit=limit, type=type)}
