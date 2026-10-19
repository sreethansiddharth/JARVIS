"""WhatsApp linking (opt-in, JARVIS_WHATSAPP_SEND=true): status, show the QR code to link, unlink."""
from fastapi import APIRouter, HTTPException, Request

from ...tools.whatsapp_web import WhatsAppError

router = APIRouter()


def _service(request: Request):
    svc = request.app.state.whatsapp
    if svc is None:
        raise HTTPException(404, "WhatsApp sending is off. Set JARVIS_WHATSAPP_SEND=true in .env and restart.")
    return svc


@router.get("/whatsapp")
def status(request: Request):
    svc = request.app.state.whatsapp
    if svc is None:
        return {"enabled": False}
    return {"enabled": True, **svc.status()}


@router.post("/whatsapp/link")
def link(request: Request):
    try:
        return {"enabled": True, **_service(request).start_link()}
    except WhatsAppError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/whatsapp/link/cancel")
def cancel_link(request: Request):
    _service(request).cancel_link()
    return {"ok": True}


@router.post("/whatsapp/unlink")
def unlink(request: Request):
    _service(request).unlink()
    return {"enabled": True, **_service(request).status()}
