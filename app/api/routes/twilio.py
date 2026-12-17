"""Twilio WhatsApp Sandbox webhooks, consent management, retry, test-send and call alerts."""
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.errors import AppError
from app.core.geo import norm_phone
from app.core.security import User, get_current_user, require_admin
from app.deps import Services, get_services
from app.services import twilio_whatsapp as tw

router = APIRouter(prefix="/api/v1/twilio", tags=["twilio"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


def _webhook_url(request: Request, s: Settings) -> str:
    if s.public_base_url:
        base = s.public_base_url.rstrip("/")
        q = f"?{request.url.query}" if request.url.query else ""
        return f"{base}{request.url.path}{q}"
    return str(request.url)


async def _verified_form(request: Request, svc: Services) -> dict[str, str]:
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    sig = request.headers.get("x-twilio-signature")
    url = _webhook_url(request, svc.settings)
    if not tw.verify_twilio_signature(svc.settings.twilio_auth_token, url, params, sig):
        raise AppError("invalid_signature", "Bad Twilio webhook signature.", 403)
    return params


class ConsentIn(BaseModel):
    phone: str = Field(min_length=7, max_length=30)
    opted_in: bool = True
    supplier_id: str | None = None


@router.post("/consent")
async def set_consent(b: ConsentIn, svc: Services = Svc, user: User = Me):
    row = await svc.comm.set_consent(b.phone, b.opted_in, b.supplier_id, source="api")
    return {"status": "ok", "consent": row}


@router.get("/consent/{phone}")
async def get_consent(phone: str, svc: Services = Svc, user: User = Me):
    norm = norm_phone(phone, svc.settings.default_country_code)
    if not norm:
        raise AppError("invalid_phone", "Invalid phone number.", 422)
    rows = await svc.repo.select("supplier_consents", {"phone": norm})
    return {"status": "ok", "phone": norm, "opted_in": bool(rows and rows[0].get("opted_in")),
            "record": rows[0] if rows else None}


@router.post("/webhook/inbound")
async def twilio_inbound(request: Request, svc: Services = Svc):
    params = await _verified_form(request, svc)
    await svc.comm.handle_twilio_inbound(params)
    return Response(content="<Response></Response>", media_type="application/xml")


@router.post("/webhook/status")
async def twilio_status(request: Request, svc: Services = Svc):
    params = await _verified_form(request, svc)
    res = await svc.comm.handle_twilio_status(params)
    return {"status": "ok", **res}


@router.post("/retry/{message_id}")
async def twilio_retry(message_id: str, svc: Services = Svc, user: User = Me):
    msg = await svc.repo.get("whatsapp_messages", message_id)
    if not msg:
        raise AppError("message_not_found", "Message not found.", 404)
    await svc.sessions.get_owned(msg["session_id"], user.id)
    updated = await svc.comm.retry_message(message_id)
    return {"status": "ok", "message": updated}


class TestSendIn(BaseModel):
    to_phone: str = Field(min_length=7, max_length=30)
    body: str = Field(min_length=1, max_length=1600)


@router.post("/test-send")
async def twilio_test_send(b: TestSendIn, svc: Services = Svc, _: str = Depends(require_admin)):
    norm = norm_phone(b.to_phone, svc.settings.default_country_code)
    if not norm:
        raise AppError("invalid_phone", "Invalid phone number.", 422)
    if not await svc.comm.has_consent(norm):
        raise AppError("consent_required", "Recipient has not opted in to Twilio WhatsApp.", 409)
    res = await svc.comm.twilio.send_whatsapp(norm, b.body)
    return {"status": "ok", **res}


class CallAlertIn(BaseModel):
    session_id: str | None = None
    supplier_id: str
    company_name: str = Field(min_length=2, max_length=120)
    part_name: str = Field(min_length=1, max_length=200)
    buyer_phone: str | None = None
    via_twilio_call: bool = False


@router.post("/call-alert")
async def twilio_call_alert(b: CallAlertIn, svc: Services = Svc, user: User = Me):
    sup = await svc.repo.get("suppliers", b.supplier_id)
    if not sup:
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    phone = sup.get("phone")
    if b.session_id:
        from app.services.discovery.service import resolve_supplier_view
        view = await resolve_supplier_view(svc.repo, b.session_id, b.supplier_id)
        if view:
            phone = view.get("phone") or phone
    if not phone:
        raise AppError("no_phone", "Supplier has no phone number on record.", 409)
    e164 = tw.format_e164(phone, svc.settings.default_country_code)
    tel_url = f"tel:{e164}"
    call_result = None
    if b.via_twilio_call:
        announcement = (
            f"Hello, this is a PartsFinder buyer alert. {b.company_name} urgently needs {b.part_name}. "
            + (f"Please call them back at {b.buyer_phone}." if b.buyer_phone else "Check your PartsFinder dashboard.")
        )
        call_result = await svc.comm.twilio.place_voice_alert_call(e164, announcement)
    return {"status": "ok", "supplier_name": sup["name"], "tel_url": tel_url, "phone": e164, "twilio_call": call_result}
