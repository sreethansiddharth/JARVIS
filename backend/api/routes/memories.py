from fastapi import APIRouter, HTTPException, Query, Request

from ...memory.store import MemoryRejected

router = APIRouter()


@router.get("/memories")
def list_memories(request: Request, q: str | None = Query(None, max_length=200), limit: int = Query(200, ge=1, le=500)):
    store = request.app.state.memory
    return {"memories": store.search(q, limit=limit) if q and q.strip() else store.list(limit=limit)}


@router.delete("/memories/{memory_id}")
def forget_memory(memory_id: int, request: Request):
    """Soft delete, done by the signed-in user directly from the dashboard (their click is the approval)."""
    try:
        return {"memory": request.app.state.memory.forget(memory_id)}
    except MemoryRejected as e:
        raise HTTPException(404, str(e)) from None
