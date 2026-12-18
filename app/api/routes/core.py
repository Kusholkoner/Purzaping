"""Input, agent, supplier, communication, quotation, comparison and order endpoints."""
import hmac
import hashlib
import json

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app import deps
from app.api.routes.voice import get_pipeline, read_valid, _loc
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import User, get_current_user, require_admin
from app.deps import Services, get_services
from app.schemas import Location
from app.core.geo import norm_phone
from app.services import inventory as inv
from app.services.discovery.service import resolve_supplier_phone, resolve_supplier_view
from app.services.media import validate_image
from app.services.communication import normalize_alert_record, summarize_alert_parts
from app.services.voice.pipeline import VoicePipeline
from app.services import whatsapp as wa

_MSG_MODE = "^(click_to_chat|cloud_api|twilio_sandbox|in_app|auto)$"

router = APIRouter(prefix="/api/v1")
Svc = Depends(get_services)
Me = Depends(get_current_user)


def _l(loc: Location | None):
    return (loc.lat, loc.lng) if loc else None

async def ensure_user_row(svc: Services, user: User) -> None:
    """Supabase: suppliers.owner_user_id references users(id), so the row must exist first."""
    if not await svc.repo.get("users", user.id):
        await svc.repo.insert("users", {
            "id": user.id,
            "role": user.role or "buyer",
            **({"email": user.email} if user.email else {}),
        })

# ---------------------------------------------------------------- input ----
class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    location: Location | None = None
    language_code: str | None = None


@router.post("/input/text", tags=["input"])
async def input_text(b: TextIn, svc: Services = Svc, user: User = Me):
    r = await svc.agent.handle_text(session_id=b.session_id, text=b.text, language_code=b.language_code,
                                    input_method="text", user_id=user.id, location=_l(b.location))
    return {"status": "ok", **r.model_dump()}


@router.post("/input/audio", tags=["input"])
async def input_audio(file: UploadFile = File(...), session_id: str | None = Form(None), lat: float | None = Form(None),
                      lng: float | None = Form(None), mode: str = Form("transcribe"), language_code: str = Form("unknown"),
                      s: Settings = Depends(get_settings), p: VoicePipeline = Depends(get_pipeline), user: User = Me):
    """Audio -> STT -> agent (text reply). Use /voice/converse if you also want spoken output."""
    data, info = await read_valid(file, s)
    stt = await p.transcribe(data, info, session_id, mode, language_code)
    r = await p.agent.handle_text(session_id=session_id, text=stt.transcript, language_code=stt.language_code,
                                  input_method="voice", user_id=user.id, location=_loc(lat, lng))
    return {"status": "ok", "transcription": stt.model_dump(), **r.model_dump()}


@router.post("/input/image", tags=["input"])
async def input_image(file: UploadFile = File(...), session_id: str | None = Form(None), lat: float | None = Form(None),
                      lng: float | None = Form(None), hint: str | None = Form(None), language_code: str | None = Form(None),
                      svc: Services = Svc, user: User = Me):
    data = await file.read(svc.settings.max_image_bytes + 1)
    fmt, mime = validate_image(data, svc.settings.max_image_bytes)
    sess = await svc.agent._session(session_id, user.id, language_code, _loc(lat, lng), "image")
    path = await svc.media.upload(sess["id"], data, fmt, mime)
    media = await svc.repo.insert("uploaded_media", {"session_id": sess["id"], "kind": "image", "storage_path": path,
                                                     "mime": mime, "size_bytes": len(data)})
    r = await svc.agent.handle_image(user_id=user.id, session_id=sess["id"], image=data, mime=mime, media_id=media["id"],
                                     hint=hint, language_code=language_code, location=_loc(lat, lng))
    return {"status": "ok", "image_url": await svc.media.signed_url(path), **r.model_dump()}


# ---------------------------------------------------------------- agent ----
@router.post("/agent/process", tags=["agent"])
async def agent_process(b: TextIn, svc: Services = Svc, user: User = Me):
    return await input_text(b, svc, user)


class ClarifyIn(BaseModel):
    session_id: str
    answer_text: str | None = Field(None, max_length=4000)
    confirm_identification: bool | None = None
    location: Location | None = None
    language_code: str | None = None


@router.post("/agent/clarify", tags=["agent"])
async def agent_clarify(b: ClarifyIn, svc: Services = Svc, user: User = Me):
    r = await svc.agent.clarify(user_id=user.id, session_id=b.session_id, answer_text=b.answer_text,
                                confirm_identification=b.confirm_identification, language_code=b.language_code,
                                location=_l(b.location))
    return {"status": "ok", **r.model_dump()}


@router.get("/agent/session/{session_id}", tags=["agent"])
async def agent_session(session_id: str, svc: Services = Svc, user: User = Me):
    await svc.sessions.get_owned(session_id, user.id)
    return await svc.sessions.snapshot(session_id)


@router.post("/sessions/{session_id}/complete", tags=["agent"])
async def complete(session_id: str, svc: Services = Svc, user: User = Me):
    from app.services.sessions import State
    await svc.sessions.get_owned(session_id, user.id)
    await svc.sessions.transition(session_id, State.COMPLETED)
    return {"status": "ok", "state": "COMPLETED"}


@router.post("/sessions/{session_id}/cancel", tags=["agent"])
async def cancel(session_id: str, svc: Services = Svc, user: User = Me):
    from app.services.sessions import State
    await svc.sessions.get_owned(session_id, user.id)
    await svc.sessions.transition(session_id, State.CANCELLED)
    return {"status": "ok", "state": "CANCELLED"}


# ------------------------------------------------------------ suppliers ----
class SearchIn(BaseModel):
    session_id: str
    radius_km: float | None = Field(None, gt=0, le=50)


@router.post("/suppliers/search", tags=["suppliers"])
async def suppliers_search(b: SearchIn, svc: Services = Svc, user: User = Me):
    r = await svc.agent.search_again(user_id=user.id, session_id=b.session_id, radius_km=b.radius_km)
    return {"status": "ok", **r.model_dump()}


@router.get("/suppliers/nearby", tags=["suppliers"])
async def suppliers_nearby(lat: float = Query(ge=-90, le=90), lng: float = Query(ge=-180, le=180),
                           radius_km: float = Query(5.0, gt=0, le=10), svc: Services = Svc, user: User = Me):
    cap = min(radius_km, svc.settings.max_radius_km or 10.0)
    rows = await svc.repo.nearby_suppliers(lat, lng, cap * 1000, 100)
    reg_ids = {r.get("id") for r in rows if r.get("source") != "google_maps"}
    inv_by_sup: dict[str, list[dict]] = {}
    if reg_ids:
        all_inv = await svc.repo.select("supplier_inventory", order="created_at", desc=True)
        for item in all_inv:
            sid = item.get("supplier_id")
            if sid in reg_ids and (item.get("quantity") is None or int(item["quantity"]) > 0):
                inv_by_sup.setdefault(sid, []).append({
                    "id": item["id"],
                    "inventory_id": item["id"],
                    "supplier_id": sid,
                    "part_name": item.get("part_name"),
                    "model_number": item.get("model_number"),
                    "manufacturer": item.get("manufacturer"),
                    "category": item.get("category"),
                    "quantity": item.get("quantity"),
                    "unit_price": item.get("unit_price"),
                    "condition": item.get("condition") or "new",
                    "description": item.get("description"),
                    "image_url": item.get("image_url"),
                })
    out = []
    for r in rows:
        if r.get("source") == "google_maps" and r.get("name") == "Google Maps Listing":
            continue
        verified = bool(r.get("verified") or r.get("kyc_status") == "verified")
        badge = r.get("verification_badge") or ("Verified Shop" if verified else None)
        sid = r.get("id")
        sup_items = inv_by_sup.get(sid, [])
        out.append({
            "id": sid,
            "supplier_id": sid,
            "name": r.get("name"),
            "supplier_type": r.get("supplier_type"),
            "phone": r.get("phone"),
            "phone_available": bool(r.get("phone") or r.get("extra_phones")),
            "address": r.get("address"),
            "description": r.get("description"),
            "lat": r.get("lat"),
            "lng": r.get("lng"),
            "rating": r.get("rating"),
            "review_count": r.get("review_count"),
            "verified": verified,
            "verified_supplier": verified,
            "kyc_status": r.get("kyc_status") or ("verified" if verified else "unverified"),
            "verification_badge": badge,
            "gstin": r.get("gstin"),
            "source": r.get("source"),
            "distance_m": round(float(r.get("distance_m") or 0)),
            "inventory_status": "verified_stock_listing" if sup_items else "unconfirmed",
            "stock_status": "registry_listed" if sup_items else "unconfirmed",
            "inventory": sup_items[:12],
            "total_products_count": len(sup_items),
            "offers_delivery": bool(r.get("offers_delivery", True)),
            "default_delivery_fee": r.get("default_delivery_fee"),
            "pickup_window_text": r.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": bool(r.get("accepts_cash_on_pickup", True)),
            "partial_payment_pct": r.get("partial_payment_pct"),
            "cancellation_policy": r.get("cancellation_policy") or "free_before_dispatch",
        })
    return {"status": "ok", "radius_km": cap, "max_radius_km": svc.settings.max_radius_km, "suppliers": out}


@router.get("/suppliers/{supplier_id}/products", tags=["suppliers"])
async def supplier_products(supplier_id: str, q: str | None = Query(None), svc: Services = Svc, user: User = Me):
    sup = await svc.repo.get("suppliers", supplier_id)
    if not sup or not sup.get("active", True):
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    items = await svc.repo.select("supplier_inventory", {"supplier_id": supplier_id}, order="created_at", desc=True)
    qn = (q or "").strip().lower()
    out = []
    for it in items:
        if qn:
            hay = f"{it.get('part_name','')} {it.get('model_number','')} {it.get('manufacturer','')} {it.get('category','')} {it.get('description','')}".lower()
            if qn not in hay:
                continue
        out.append({
            "id": it["id"],
            "inventory_id": it["id"],
            "supplier_id": supplier_id,
            "part_name": it.get("part_name"),
            "model_number": it.get("model_number"),
            "manufacturer": it.get("manufacturer"),
            "category": it.get("category"),
            "quantity": it.get("quantity"),
            "unit_price": it.get("unit_price"),
            "condition": it.get("condition") or "new",
            "description": it.get("description"),
            "image_url": it.get("image_url"),
            "available": it.get("quantity") is None or int(it["quantity"]) > 0,
        })
    verified = bool(sup.get("verified") or sup.get("kyc_status") == "verified")
    return {
        "status": "ok",
        "supplier": {
            "id": sup["id"],
            "supplier_id": sup["id"],
            "name": sup["name"],
            "address": sup.get("address"),
            "phone": sup.get("phone"),
            "verified_supplier": verified,
            "verification_badge": sup.get("verification_badge") or ("Verified Shop" if verified else None),
            "offers_delivery": bool(sup.get("offers_delivery", True)),
            "default_delivery_fee": sup.get("default_delivery_fee"),
            "pickup_window_text": sup.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": bool(sup.get("accepts_cash_on_pickup", True)),
            "partial_payment_pct": sup.get("partial_payment_pct"),
            "cancellation_policy": sup.get("cancellation_policy") or "free_before_dispatch",
        },
        "products": out,
    }


@router.get("/products/{item_id}", tags=["suppliers"])
async def product_detail(item_id: str, svc: Services = Svc, user: User = Me):
    it = await svc.repo.get("supplier_inventory", item_id)
    if not it:
        raise AppError("product_not_found", "Product not found.", 404)
    sup = await svc.repo.get("suppliers", it["supplier_id"])
    if not sup or not sup.get("active", True):
        raise AppError("supplier_not_found", "Dealer not found.", 404)
    verified = bool(sup.get("verified") or sup.get("kyc_status") == "verified")
    qty = it.get("quantity")
    return {
        "status": "ok",
        "product": {
            "id": it["id"],
            "inventory_id": it["id"],
            "supplier_id": sup["id"],
            "part_name": it.get("part_name"),
            "model_number": it.get("model_number"),
            "manufacturer": it.get("manufacturer"),
            "category": it.get("category"),
            "quantity": qty,
            "available_stock": qty,
            "unit_price": it.get("unit_price"),
            "condition": it.get("condition") or "new",
            "description": it.get("description"),
            "image_url": it.get("image_url"),
            "available": qty is None or int(qty) > 0,
            "last_confirmed_at": it.get("last_confirmed_at"),
        },
        "dealer": {
            "id": sup["id"],
            "supplier_id": sup["id"],
            "name": sup["name"],
            "supplier_type": sup.get("supplier_type"),
            "address": sup.get("address"),
            "phone": sup.get("phone"),
            "rating": sup.get("rating"),
            "review_count": sup.get("review_count"),
            "verified_supplier": verified,
            "verification_badge": sup.get("verification_badge") or ("Verified Shop" if verified else None),
            "offers_delivery": bool(sup.get("offers_delivery", True)),
            "default_delivery_fee": sup.get("default_delivery_fee"),
            "pickup_window_text": sup.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": bool(sup.get("accepts_cash_on_pickup", True)),
            "partial_payment_pct": sup.get("partial_payment_pct"),
            "cancellation_policy": sup.get("cancellation_policy") or "free_before_dispatch",
        },
    }


class SupplierIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    supplier_type: str = Field("dealer", pattern="^(factory|dealer|repair_shop)$")
    phone: str | None = None
    address: str | None = None
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


@router.post("/suppliers", tags=["suppliers"], status_code=201)
async def supplier_register(b: SupplierIn, svc: Services = Svc, user: User = Me):
    await ensure_user_row(svc, user)          # NEW
    row = await svc.repo.insert("suppliers", {**b.model_dump(), "owner_user_id": user.id, "source": "registered",
                                              "verified": False, "active": True})
    return {"status": "ok", "supplier": row}


@router.get("/suppliers/{supplier_id}", tags=["suppliers"])
async def supplier_get(supplier_id: str, svc: Services = Svc, user: User = Me):
    s = await svc.repo.get("suppliers", supplier_id)
    if not s or not s.get("active", True):
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    return {"status": "ok", "supplier": s,
            "inventory_items": len(await svc.repo.select("supplier_inventory", {"supplier_id": supplier_id}))}


async def _owner_or_admin(svc: Services, supplier_id: str, user: User, admin_key: str | None):
    s = await svc.repo.get("suppliers", supplier_id)
    if not s:
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    is_admin = bool(admin_key and svc.settings.admin_api_key and hmac.compare_digest(admin_key, svc.settings.admin_api_key))
    if not is_admin and s.get("owner_user_id") != user.id:
        raise AppError("forbidden", "Only the supplier owner can change this.", 403)
    return s


@router.post("/suppliers/{supplier_id}/inventory/import", tags=["suppliers"])
async def inventory_import(supplier_id: str, file: UploadFile = File(...), svc: Services = Svc, user: User = Me,
                           x_admin_key: str | None = Header(None)):
    await _owner_or_admin(svc, supplier_id, user, x_admin_key)
    return {"status": "ok", **await inv.import_csv(svc.repo, supplier_id, await file.read(inv.MAX_BYTES + 1))}


class VerifySupplierIn(BaseModel):
    approved: bool = True
    badge: str = Field("Verified Shop", pattern="^(Verified Shop|Trusted Seller)$")
    note: str | None = Field(None, max_length=300)


@router.post("/suppliers/{supplier_id}/verify", tags=["suppliers"])
async def supplier_verify(supplier_id: str, b: VerifySupplierIn | None = None, svc: Services = Svc, _: str = Depends(require_admin)):
    from app.core.db import now_iso
    approved = b.approved if b else True
    badge = (b.badge if b else "Verified Shop") if approved else None
    return {"status": "ok", "supplier": await svc.repo.update("suppliers", supplier_id, {
        "verified": approved,
        "kyc_status": "verified" if approved else "rejected",
        "verification_badge": badge,
        "kyc_verified_at": now_iso() if approved else None,
        "kyc_note": b.note if b else None,
    })}


@router.get("/suppliers/{supplier_id}/contact", tags=["suppliers"])
async def supplier_contact(supplier_id: str, session_id: str | None = None, svc: Services = Svc, user: User = Me):
    view = await resolve_supplier_view(svc.repo, session_id, supplier_id, getattr(svc.discovery, "places", None))
    if not view or not view.get("active", True):
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    phone, source = await resolve_supplier_phone(view, getattr(svc.discovery, "places", None))
    digits = norm_phone(phone, svc.settings.default_country_code) if phone else None
    wa_text = "Hi, I found your shop on Purzaping. Do you have the part I need in stock?"
    verified = bool(view.get("verified") or view.get("kyc_status") == "verified")
    return {
        "status": "ok",
        "supplier_id": supplier_id,
        "name": view.get("name"),
        "phone": phone,
        "phone_source": source,
        "verified": verified,
        "kyc_status": view.get("kyc_status") or ("verified" if verified else "unverified"),
        "verification_badge": view.get("verification_badge") or ("Verified Shop" if verified else None),
        "tel_url": f"tel:+{digits}" if digits else None,
        "whatsapp_link": wa.click_to_chat_link(digits, wa_text) if digits else None,
    }


# -------------------------------------------------------- communication ----
class SelectIn(BaseModel):
    session_id: str
    supplier_ids: list[str] = Field(min_length=1, max_length=10)


@router.post("/communication/select", tags=["communication"])
async def comm_select(b: SelectIn, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(b.session_id, user.id)
    return {"status": "ok", **await svc.comm.select(s, b.supplier_ids)}


class SendIn(BaseModel):
    session_id: str
    mode: str = Field("click_to_chat", pattern=_MSG_MODE)
    company_name: str = Field(min_length=2, max_length=120)
    contact_phone: str | None = Field(None, max_length=20)
    ask_courier: bool = True
    note: str | None = Field(None, max_length=500)


@router.post("/communication/send", tags=["communication"])
async def comm_send(b: SendIn, bg: BackgroundTasks, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(b.session_id, user.id)
    out = await svc.comm.send_quote_requests(s, b.mode, b.company_name, b.contact_phone,
                                             ask_courier=b.ask_courier, note=b.note)
    for mid in out.pop("_queued"):
        bg.add_task(svc.comm.dispatch, mid)
    return {"status": "ok", **out}


class AskShopIn(BaseModel):
    session_id: str | None = None
    supplier_id: str
    mode: str = Field("auto", pattern=_MSG_MODE)
    company_name: str = Field(min_length=2, max_length=120)
    contact_phone: str | None = Field(None, max_length=20)
    part_name: str | None = Field(None, max_length=200)
    product_details: str | None = Field(None, max_length=1000)
    quantity: int | None = Field(None, ge=1)
    ask_courier: bool = True
    note: str | None = Field(None, max_length=500)


@router.post("/communication/ask-shop", tags=["communication"])
async def comm_ask_shop(b: AskShopIn, bg: BackgroundTasks, svc: Services = Svc, user: User = Me):
    """Store availability inquiry in DB, build prefilled dealer WhatsApp link & alert dealer."""
    if b.session_id:
        s = await svc.sessions.get_owned(b.session_id, user.id)
    else:
        s = await svc.sessions.create(user.id, "en-IN", None, None, "text")
        await svc.repo.update("search_sessions", s["id"], {
            "part_request": {
                "part_name": (b.part_name or "Spare Part").strip(),
                "quantity": b.quantity,
            }
        })
        s = await svc.repo.get("search_sessions", s["id"])
    out = await svc.comm.ask_shop(
        s, b.supplier_id, b.mode, b.company_name, b.contact_phone,
        ask_courier=b.ask_courier, note=b.note,
        part_name=b.part_name, product_details=b.product_details, quantity=b.quantity,
    )
    for mid in out.pop("_queued"):
        bg.add_task(svc.comm.dispatch, mid)
    return {"status": "ok", **out}


class QuoteRequestItemIn(BaseModel):
    inventory_id: str | None = None
    part_name: str = Field(min_length=1, max_length=200)
    model_number: str | None = Field(None, max_length=120)
    manufacturer: str | None = Field(None, max_length=120)
    product_details: str | None = Field(None, max_length=1000)
    quantity: int = Field(1, ge=1, le=10000)
    source: Literal["listed", "unlisted", "search"] = "unlisted"


class ShopQuoteBundleIn(BaseModel):
    supplier_id: str
    items: list[QuoteRequestItemIn] = Field(min_length=1, max_length=50)


class MultiQuoteRequestIn(BaseModel):
    session_id: str | None = None
    mode: str = Field("auto", pattern=_MSG_MODE)
    company_name: str = Field(min_length=2, max_length=120)
    contact_phone: str | None = Field(None, max_length=20)
    ask_courier: bool = True
    note: str | None = Field(None, max_length=500)
    requests: list[ShopQuoteBundleIn] = Field(min_length=1, max_length=20)


@router.post("/communication/quote-requests/batch", tags=["communication"])
async def comm_multi_quote_requests(b: MultiQuoteRequestIn, bg: BackgroundTasks, svc: Services = Svc, user: User = Me):
    """Bundle multiple requested items per shop into combined quote request(s) routed to each dealership."""
    if b.session_id:
        s = await svc.sessions.get_owned(b.session_id, user.id)
    else:
        all_items = [it.model_dump() for req in b.requests for it in req.items]
        summary_name, total_qty = summarize_alert_parts(all_items)
        s = await svc.sessions.create(user.id, "en-IN", None, None, "text")
        await svc.repo.update("search_sessions", s["id"], {
            "part_request": {
                "part_name": summary_name,
                "quantity": total_qty,
            }
        })
        s = await svc.repo.get("search_sessions", s["id"])
    out = await svc.comm.create_multi_quote_requests(
        s,
        [r.model_dump() for r in b.requests],
        b.mode,
        b.company_name,
        b.contact_phone,
        ask_courier=b.ask_courier,
        note=b.note,
    )
    for mid in out.pop("_queued"):
        bg.add_task(svc.comm.dispatch, mid)
    return {"status": "ok", "session_id": s["id"], **out}


@router.get("/inquiries/availability/mine", tags=["communication"])
async def my_availability_inquiries(svc: Services = Svc, user: User = Me):
    """Return authenticated customer's saved Ask Availability and multi-item quote inquiries."""
    all_alerts = await svc.repo.select("dealer_alerts", {"buyer_user_id": user.id}, order="created_at", desc=True)
    sups_cache: dict[str, dict | None] = {}
    out = []
    for raw_a in all_alerts:
        a = normalize_alert_record(raw_a)
        sid = a.get("supplier_id")
        if sid and sid not in sups_cache:
            sups_cache[sid] = await svc.repo.get("suppliers", sid)
        sup = sups_cache.get(sid) or {}
        quot = None
        if a.get("selected_supplier_id"):
            qs = await svc.repo.select("supplier_quotations", {"selected_supplier_id": a["selected_supplier_id"]})
            quot = qs[0] if qs else None
        out.append({
            **a,
            "supplier_name": sup.get("name") or "Shop",
            "supplier_phone": sup.get("phone"),
            "supplier_address": sup.get("address"),
            "quotation": quot,
        })
    return {"status": "ok", "inquiries": out}


class ChatIn(BaseModel):
    session_id: str
    supplier_id: str
    message: str = Field(min_length=1, max_length=1600)
    via_twilio: bool = False


@router.post("/communication/chat", tags=["communication"], status_code=201)
async def comm_chat(b: ChatIn, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(b.session_id, user.id)
    msg = await svc.comm.send_chat_message(s, b.supplier_id, b.message, sender_role="buyer", via_twilio=b.via_twilio)
    return {"status": "ok", "message": msg}


@router.post("/communication/messages/{message_id}/confirm-sent", tags=["communication"])
async def comm_confirm(message_id: str, svc: Services = Svc, user: User = Me):
    m = await svc.repo.get("whatsapp_messages", message_id)
    if not m:
        raise AppError("message_not_found", "Message not found.", 404)
    await svc.sessions.get_owned(m["session_id"], user.id)
    return {"status": "ok", "message": await svc.comm.confirm_sent(m)}


@router.get("/communication/{session_id}/status", tags=["communication"])
async def comm_status(session_id: str, svc: Services = Svc, user: User = Me):
    await svc.sessions.get_owned(session_id, user.id)
    return {"status": "ok", **await svc.comm.status(session_id)}


@router.get("/webhooks/whatsapp", tags=["webhooks"], response_class=PlainTextResponse)
async def wa_verify(request: Request, s: Settings = Depends(get_settings)):
    q = request.query_params
    if s.whatsapp_verify_token and q.get("hub.mode") == "subscribe" and hmac.compare_digest(
            q.get("hub.verify_token", ""), s.whatsapp_verify_token):
        return q.get("hub.challenge", "")
    raise AppError("forbidden", "Verification failed.", 403)


@router.post("/webhooks/whatsapp", tags=["webhooks"])
async def wa_webhook(request: Request, bg: BackgroundTasks, svc: Services = Svc):
    raw = await request.body()
    if not wa.verify_signature(svc.settings.whatsapp_app_secret, raw, request.headers.get("x-hub-signature-256")):
        raise AppError("invalid_signature", "Bad webhook signature.", 403)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError("bad_payload", "Invalid JSON.", 400) from exc
    bg.add_task(svc.comm.handle_webhook, payload)      # ack fast; WhatsApp retries slow endpoints
    return {"status": "accepted"}


@router.get("/webhooks/config", tags=["webhooks"])
async def webhook_config_info(svc: Services = Svc, _: str = Depends(require_admin)):
    """Admin helper showing resolved webhook URLs built from PUBLIC_BASE_URL and active messaging config."""
    base = (svc.settings.public_base_url or "http://127.0.0.1:8000").rstrip("/")
    return {
        "status": "ok",
        "public_base_url_configured": bool(svc.settings.public_base_url),
        "meta_configured": svc.comm.cloud.configured,
        "whatsapp_template_name": svc.settings.whatsapp_template_name or None,
        "twilio_fallback_enabled": svc.settings.enable_twilio_fallback,
        "twilio_configured": svc.comm.twilio.configured,
        "webhooks": {
            "meta_whatsapp": f"{base}/api/v1/webhooks/whatsapp",
            "cashfree": f"{base}/api/v1/webhooks/cashfree",
            "twilio_inbound": f"{base}/api/v1/twilio/webhook/inbound",
            "twilio_status": f"{base}/api/v1/twilio/webhook/status",
        },
    }


# ----------------------------------------------- quotations & comparison ----
class QuotationIn(BaseModel):
    session_id: str
    selected_supplier_id: str
    raw_message: str | None = Field(None, max_length=4000)
    fields: dict | None = None


@router.post("/quotations", tags=["quotations"], status_code=201)
async def quotation_add(b: QuotationIn, svc: Services = Svc, user: User = Me):
    """Manual entry: paste the supplier's reply (parsed + validated) or submit structured fields."""
    s = await svc.sessions.get_owned(b.session_id, user.id)
    q = await svc.quotes.ingest(s, b.selected_supplier_id, b.raw_message, b.fields, "manual")
    await svc.comm._notify_buyer_quote(s, b.selected_supplier_id, q)
    follow = None
    if q["missing"] and q["status"] != "declined":
        sel = await svc.repo.get("selected_suppliers", b.selected_supplier_id)
        follow = await svc.comm.create_followup(s, sel, q["missing"], "click_to_chat", f"m{len(q['evidence'])}")
    return {"status": "ok", "quotation": q, "follow_up": follow}


class FavoriteIn(BaseModel):
    favorite: bool | None = None


@router.post("/quotations/{quotation_id}/favorite", tags=["quotations"])
async def quotation_favorite(quotation_id: str, b: FavoriteIn | None = None, svc: Services = Svc, user: User = Me):
    q = await svc.repo.get("supplier_quotations", quotation_id)
    if not q:
        raise AppError("quotation_not_found", "Quotation not found.", 404)
    await svc.sessions.get_owned(q["session_id"], user.id)
    existing = await svc.repo.select("quote_favorites", {"user_id": user.id, "quotation_id": quotation_id})
    want = (not bool(existing)) if (b is None or b.favorite is None) else b.favorite
    if want and not existing:
        await svc.repo.insert("quote_favorites", {"user_id": user.id, "quotation_id": quotation_id, "session_id": q["session_id"]})
    elif not want and existing:
        await svc.repo.delete("quote_favorites", {"user_id": user.id, "quotation_id": quotation_id})
    return {"status": "ok", "quotation_id": quotation_id, "favorited": want}


@router.get("/quotations/favorites/mine", tags=["quotations"])
async def quotation_favorites_mine(svc: Services = Svc, user: User = Me):
    favs = await svc.repo.select("quote_favorites", {"user_id": user.id}, order="created_at", desc=True)
    out = []
    for f in favs:
        q = await svc.repo.get("supplier_quotations", f["quotation_id"])
        if not q:
            continue
        sess = await svc.repo.get("search_sessions", q["session_id"])
        sel = await svc.repo.get("selected_suppliers", q["selected_supplier_id"])
        sup = await svc.repo.get("suppliers", sel["supplier_id"]) if sel else None
        out.append({
            **q,
            "part_name": ((sess or {}).get("part_request") or {}).get("part_name"),
            "supplier_name": (sup or {}).get("name"),
            "supplier_id": (sup or {}).get("id"),
            "supplier_phone": (sup or {}).get("phone"),
            "verified_supplier": bool(sup and (sup.get("verified") or sup.get("kyc_status") == "verified")),
        })
    return {"status": "ok", "favorites": out}


@router.get("/quotations/{session_id}", tags=["quotations"])
async def quotation_list(session_id: str, svc: Services = Svc, user: User = Me):
    await svc.sessions.get_owned(session_id, user.id)
    qs = await svc.repo.select("supplier_quotations", {"session_id": session_id})
    favs = {f["quotation_id"] for f in await svc.repo.select("quote_favorites", {"user_id": user.id})}
    from app.services.quotations import is_quote_expired
    enriched = [{**q, "favorited": q["id"] in favs, "expired": is_quote_expired(q)} for q in qs]
    return {"status": "ok", "quotations": enriched}


class CompareIn(BaseModel):
    session_id: str
    weights: dict[str, float] | None = None


@router.post("/comparison/generate", tags=["comparison"])
async def comparison_generate(b: CompareIn, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(b.session_id, user.id)
    return {"status": "ok", **await svc.comparison.generate(s, b.weights)}


@router.get("/comparison/{session_id}", tags=["comparison"])
async def comparison_get(session_id: str, svc: Services = Svc, user: User = Me):
    await svc.sessions.get_owned(session_id, user.id)
    rows = await svc.repo.select("comparison_results", {"session_id": session_id}, order="created_at", desc=True, limit=1)
    if not rows:
        raise AppError("no_comparison", "Generate a comparison first.", 404)
    return {"status": "ok", "comparison_id": rows[0]["id"], "weights": rows[0]["weights"], **rows[0]["result"]}


# --------------------------------------------------------- shopping cart ----
class CartItemIn(BaseModel):
    inventory_id: str
    quantity: int = Field(1, ge=1)


class CartItemPatchIn(BaseModel):
    quantity: int = Field(ge=0)


@router.get("/cart", tags=["cart"])
async def cart_get(svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.cart.get_cart(user.id)}


@router.post("/cart/items", tags=["cart"], status_code=201)
async def cart_add(b: CartItemIn, svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.cart.add_item(user.id, b.inventory_id, b.quantity)}


@router.patch("/cart/items/{cart_item_id}", tags=["cart"])
async def cart_update(cart_item_id: str, b: CartItemPatchIn, svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.cart.update_item(user.id, cart_item_id, b.quantity)}


@router.delete("/cart/items/{cart_item_id}", tags=["cart"])
async def cart_remove(cart_item_id: str, svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.cart.remove_item(user.id, cart_item_id)}


@router.delete("/cart", tags=["cart"])
async def cart_clear(svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.cart.clear(user.id)}


# --------------------------------------------------------------- orders ----
class PurchaseItemIn(BaseModel):
    inventory_id: str
    quantity: int = Field(1, ge=1)


class DirectPurchaseIn(BaseModel):
    source: Literal["buy_now", "cart"] = "buy_now"
    items: list[PurchaseItemIn] = Field(default_factory=list)
    fulfilment_type: str = Field("pickup", pattern="^(pickup|delivery|courier)$")
    payment_option: str = Field("full", pattern="^(full|partial|cash_on_pickup)$")
    pickup_window: str | None = Field(None, max_length=120)
    delivery_address: str | None = Field(None, max_length=500)
    customer_name: str | None = Field(None, max_length=120)
    customer_phone: str | None = Field(None, max_length=25)
    idempotency_key: str = Field(min_length=8, max_length=120)


@router.post("/orders/purchase", tags=["purchase"], status_code=201)
async def order_direct_purchase(b: DirectPurchaseIn, svc: Services = Svc, user: User = Me):
    """Create direct product purchase (Buy Now) or shopping cart checkout order(s) with backend pricing & stock checks."""
    out = await svc.orders.create_direct_purchase(
        user_id=user.id,
        source=b.source,
        requested_items=[it.model_dump() for it in b.items],
        fulfilment_type=b.fulfilment_type,
        payment_option=b.payment_option,
        idempotency_key=b.idempotency_key,
        pickup_window=b.pickup_window,
        delivery_address=b.delivery_address,
        customer_name=b.customer_name,
        customer_phone=b.customer_phone,
        default_partial_pct=svc.settings.default_partial_payment_pct,
    )
    return {"status": "ok", **out}


@router.get("/orders", tags=["purchase"])
async def orders_list_mine(svc: Services = Svc, user: User = Me):
    """Authenticated customer's full persisted order history."""
    return {"status": "ok", "orders": await svc.orders.list_for_buyer(user.id)}


class CollectionIn(BaseModel):
    quotation_id: str


@router.post("/sessions/{session_id}/collection", tags=["purchase"])
async def collection(session_id: str, b: CollectionIn, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(session_id, user.id)
    return {"status": "ok", **await svc.orders.choose_collection(s, b.quotation_id)}


class OrderIn(BaseModel):
    session_id: str
    quotation_id: str
    fulfilment_type: str = Field("courier", pattern="^(pickup|delivery|courier)$")
    payment_option: str = Field("full", pattern="^(full|partial|cash_on_pickup)$")
    pickup_window: str | None = Field(None, max_length=120)
    delivery_address: str | None = Field(None, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=100)
    mode: str = Field("click_to_chat", pattern=_MSG_MODE)


@router.post("/orders", tags=["purchase"], status_code=201)
async def order_create(b: OrderIn, bg: BackgroundTasks, svc: Services = Svc, user: User = Me):
    s = await svc.sessions.get_owned(b.session_id, user.id)
    out = await svc.orders.create(
        s, b.quotation_id, b.delivery_address, b.idempotency_key, b.mode,
        fulfilment_type=b.fulfilment_type,
        payment_option=b.payment_option,
        pickup_window=b.pickup_window,
        default_partial_pct=svc.settings.default_partial_payment_pct,
    )
    pm = out.get("payment_request_message")
    if pm and pm.get("status") == "queued":
        bg.add_task(svc.comm.dispatch, pm["message_id"])
    return {"status": "ok", **out}


class DirectOrderIn(BaseModel):
    session_id: str
    supplier_id: str
    fulfilment_type: str = Field("pickup", pattern="^(pickup|delivery|courier)$")
    company_name: str = Field(min_length=2, max_length=120)
    contact_phone: str | None = Field(None, max_length=20)
    delivery_address: str | None = Field(None, max_length=500)
    mode: str = Field("auto", pattern=_MSG_MODE)
    payment_option: str = Field("full", pattern="^(full|partial|cash_on_pickup)$")
    pickup_window: str | None = Field(None, max_length=120)
    create_order: bool = False
    idempotency_key: str | None = Field(None, max_length=100)


@router.post("/orders/direct", tags=["purchase"], status_code=201)
async def order_direct(b: DirectOrderIn, bg: BackgroundTasks, svc: Services = Svc, user: User = Me):
    """Order or book physical pickup directly from a connected warehouse shop (never invents shipping costs)."""
    from app.services.discovery.service import directions_link, maps_link, resolve_supplier_view
    from app.services.sessions import State

    s = await svc.sessions.get_owned(b.session_id, user.id)
    sup = await resolve_supplier_view(svc.repo, s["id"], b.supplier_id)
    if not sup:
        raise AppError("supplier_not_found", "Supplier not found.", 404)

    sels = await svc.repo.select("selected_suppliers", {"session_id": s["id"], "supplier_id": b.supplier_id})
    if not sels:
        await svc.comm.select(s, [b.supplier_id])
        sels = await svc.repo.select("selected_suppliers", {"session_id": s["id"], "supplier_id": b.supplier_id})
    sel = sels[0]

    quotes = await svc.repo.select("supplier_quotations", {"selected_supplier_id": sel["id"]})
    existing_q = quotes[0] if quotes else None

    if b.fulfilment_type == "pickup":
        if not existing_q:
            sr = await svc.repo.select("supplier_search_results", {"session_id": s["id"], "supplier_id": b.supplier_id})
            inv_items = ((sr[0].get("payload") or {}).get("inventory") if sr else None) or []
            first = inv_items[0] if inv_items else {}
            mt = first.get("match_type")
            existing_q = await svc.quotes.ingest(s, sel["id"], fields={
                "availability": "in_stock" if inv_items else "unknown",
                "stock_quantity": first.get("quantity"),
                "unit_price": first.get("unit_price"),
                "brand": first.get("manufacturer"),
                "delivery_days": 0,
                "delivery_text": "Ready for local pickup",
                # shipping_cost is intentionally left out: it was never quoted, so it stays unknown
                "spec_match": "exact" if mt == "exact" else "similar" if mt else "unknown",
            }, source="manual")
        ask_out = await svc.comm.ask_shop(s, b.supplier_id, b.mode, b.company_name, b.contact_phone,
                                          ask_courier=False, note="Buyer requested local physical pickup & map navigation.")
        for mid in ask_out.pop("_queued"):
            bg.add_task(svc.comm.dispatch, mid)
        created_order = None
        if b.create_order and existing_q.get("unit_price") is not None:
            key = b.idempotency_key or f"direct-pickup-{s['id']}-{b.supplier_id}"
            o_res = await svc.orders.create(
                s, existing_q["id"], b.delivery_address, key, b.mode,
                fulfilment_type="pickup", payment_option=b.payment_option,
                pickup_window=b.pickup_window, default_partial_pct=svc.settings.default_partial_payment_pct,
            )
            created_order = o_res.get("order")
        else:
            await svc.sessions.transition(s["id"], State.COLLECTION_SELECTED, fulfilment="collection",
                                           chosen_supplier_id=sup["id"], chosen_quotation_id=existing_q["id"])
        return {
            "status": "ok",
            "fulfilment_type": "pickup",
            "supplier": {"id": sup["id"], "name": sup["name"], "phone": sup.get("phone"),
                         "address": sup.get("address"), "lat": sup["lat"], "lng": sup["lng"]},
            "maps_url": maps_link(sup["lat"], sup["lng"]),
            "navigation_url": directions_link(sup["lat"], sup["lng"]),
            "tel_url": f"tel:{sup['phone']}" if sup.get("phone") else None,
            "quotation": existing_q,
            "order": created_order,
            "alert": ask_out.get("alert"),
        }

    # Delivery/Courier flow: only create a binding order if unit_price AND shipping_cost are already quoted.
    if not b.delivery_address or len(b.delivery_address.strip()) < 5:
        raise AppError("delivery_address_required", "Delivery address is required for delivery orders.", 422)
    if existing_q and existing_q.get("unit_price") is not None and existing_q.get("shipping_cost") is not None:
        key = b.idempotency_key or f"direct-{s['id']}-{b.supplier_id}"
        out = await svc.orders.create(
            s, existing_q["id"], b.delivery_address, key, b.mode,
            fulfilment_type="courier", payment_option=b.payment_option,
            default_partial_pct=svc.settings.default_partial_payment_pct,
        )
        pm = out.get("payment_request_message")
        if pm and pm.get("status") == "queued":
            bg.add_task(svc.comm.dispatch, pm["message_id"])
        return {"status": "ok", "fulfilment_type": b.fulfilment_type, **out}

    ask_out = await svc.comm.ask_shop(
        s, b.supplier_id, b.mode, b.company_name, b.contact_phone,
        ask_courier=True,
        note=f"Courier requested to: {b.delivery_address}. Please reply with courier charge & total price.",
    )
    for mid in ask_out.pop("_queued"):
        bg.add_task(svc.comm.dispatch, mid)
    return {
        "status": "ok",
        "fulfilment_type": "courier",
        "awaiting_courier_quote": True,
        "message": "Courier charge is not listed in warehouse data. Inquiry sent to shop & dealer alert created.",
        **ask_out,
    }


@router.post("/demo/seed", tags=["demo"])
async def seed_demo_data(svc: Services = Svc, user: User = Me):
    """Seeds demo suppliers, warehouse stock, consent opt-ins and company surplus listings in dev mode."""
    if svc.settings.app_env == "prod":
        raise AppError("forbidden", "Demo seeding is disabled in production.", 403)
    await ensure_user_row(svc, user) 
    from app.core.geo import norm_model
    existing = await svc.repo.select("suppliers", {"source": "registered"})
    if existing:
        return {"status": "ok", "already_seeded": True, "suppliers_count": len(existing)}

    demo_shops = [
        ("Shree Bearing & Transmission House", "dealer", "+91 98765 00001", "Plot B-12, Bhosari MIDC, Pune",
         18.6398, 73.8497, True, True, "Same-day bearing dispatch across Pune MIDC",
         "Industrial bearings, V-belts, seals, and transmission parts.",
         [("Ball Bearing 6205-2RS", "6205-2RS", "SKF", "bearing", 40, 150.0),
          ("Ball Bearing 6204 ZZ", "6204-ZZ", "FAG", "bearing", 25, 120.0),
          ("V Belt A-52", "A-52", "Fenner", "belt", 60, 180.0)]),
        ("Apex Auto & Car Spares Center", "dealer", "+91 98765 00005", "Nashik Phata Road, Pimpri, Pune",
         18.6248, 73.8147, True, False, None,
         "Genuine car parts: brake pads, oil filters, clutch kits, spark plugs, car batteries & headlamps.",
         [("Car Front Brake Pad Set", "BP-0986AB1", "Bosch", "auto_parts", 22, 1450.0),
          ("Car Oil Filter Spin-On", "OF-9100", "Mahle", "auto_parts", 35, 320.0),
          ("Iridium Spark Plug Set (4 pcs)", "NGK-CR8E", "NGK", "auto_parts", 18, 960.0),
          ("Car Headlight Bulb H4 12V", "H4-60/55W", "Philips", "auto_parts", 45, 280.0),
          ("Clutch Plate & Pressure Kit", "CK-215MM", "Valeo", "auto_parts", 6, 4850.0)]),
        ("Patil Industrial Traders", "dealer", "+91 98765 00002", "Chikhali Road, Pimpri, Pune",
         18.6298, 73.8097, True, True, "24x7 Breakdown Spares Support",
         "Electrical contactors, bearings, and car alternator / starter spares.",
         [("Contactor 25A 220V", "LC1D25", "Schneider", "electrical", 12, 1450.0),
          ("Deep Groove Bearing 6205", "6205", "NBC", "bearing", 18, 95.0),
          ("Car Alternator 12V 90A", "ALT-12V90", "Denso", "auto_parts", 4, 6200.0)]),
        ("Om Engineering & Motor Works", "repair_shop", "+91 98765 00003", "Sector 10, Chinchwad, Pune",
         18.6448, 73.7897, False, False, None,
         "Motor rewinding, car radiator, suspension & oil seal workshop.",
         [("Induction Motor 3HP", "3HP-1440", "Crompton", "motor", 3, 14500.0),
          ("Oil Seal 25x52x10", "25X52X10", "SKF", "seal", 30, 85.0),
          ("Car Wiper Blade Pair 22/16", "WB-2216", "Bosch", "auto_parts", 20, 540.0)]),
        ("Kalyani Precision Surplus", "factory", "+91 98765 00004", "MIDC Talawade, Pune",
         18.6598, 73.8397, True, False, None,
         "Surplus fasteners, valves, and car battery inventory.",
         [("Hex Bolt M12x60 SS304", "M12X60", "Unbrako", "fastener", 500, 12.0),
          ("Pneumatic Solenoid Valve 5/2", "4V210-08", "SMC", "pneumatic", 10, 890.0),
          ("Car Battery 12V 35Ah DIN", "EX-35DIN", "Exide", "auto_parts", 8, 4100.0)]),
    ]
    created_ids = []
    for name, stype, phone, addr, lat, lng, verified, sponsored, headline, desc, items in demo_shops:
        sup = await svc.repo.insert("suppliers", {
            "owner_user_id": user.id, "name": name, "supplier_type": stype, "phone": phone,
            "address": addr, "lat": lat, "lng": lng, "verified": verified,
            "kyc_status": "verified" if verified else "unverified",
            "verification_badge": "Verified Shop" if verified else None,
            "description": desc, "source": "registered",
            "active": True, "whatsapp_opt_in": True, "rating": 4.6 if verified else 4.1,
            "review_count": 28 if verified else 9,
            "offers_delivery": True, "default_delivery_fee": 120.0,
            "pickup_window_text": "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": True, "partial_payment_pct": 20.0,
            "cancellation_policy": "free_before_dispatch", "cancellation_fee_pct": 0.0,
            "is_sponsored": sponsored, "ad_headline": headline,
        })
        created_ids.append(sup["id"])
        await svc.comm.set_consent(phone, True, sup["id"], source="demo_seed")
        if sponsored and headline:
            await svc.repo.insert("dealer_campaigns", {
                "supplier_id": sup["id"], "headline": headline, "target_categories": ["bearing", "electrical", "auto_parts"],
                "radius_km": 5, "budget_inr": 2500, "active": True,
            })
        for pname, model, mfr, cat, qty, price in items:
            await svc.repo.insert("supplier_inventory", {
                "supplier_id": sup["id"], "part_name": pname, "model_number": model,
                "normalized_model": norm_model(model), "manufacturer": mfr, "category": cat,
                "quantity": qty, "unit_price": price, "condition": "new", "source": "demo_seed",
            })

    await svc.repo.insert("company_listings", {
        "seller_user_id": user.id, "company_name": "Bharat Precision Auto Pvt Ltd",
        "contact_phone": "+91 98220 55443", "part_name": "Siemens 5HP VFD Drive",
        "model_number": "G120C-5HP", "normalized_model": norm_model("G120C-5HP"),
        "manufacturer": "Siemens", "category": "drive", "condition": "used",
        "quantity": 2, "unit_price": 18500.0, "currency": "INR",
        "description": "Pulled from upgraded CNC line, tested working.",
        "lat": 18.634, "lng": 73.818, "address": "Bhosari Sector 7, Pune", "status": "active",
    })
    return {"status": "ok", "suppliers_seeded": len(created_ids), "supplier_ids": created_ids}


@router.get("/orders/{order_id}", tags=["purchase"])
async def order_get(order_id: str, svc: Services = Svc, user: User = Me):
    return {"status": "ok", "order": await svc.orders.get_owned(order_id, user.id)}


class InstructionsIn(BaseModel):
    payee_name: str = Field(min_length=2, max_length=120)
    upi_id: str | None = Field(None, max_length=100)
    bank_account_last4: str | None = Field(None, pattern=r"^\d{4}$")
    qr_storage_path: str | None = None
    note: str | None = Field(None, max_length=300)


@router.post("/orders/{order_id}/payment/instructions", tags=["purchase"])
async def payment_instructions(order_id: str, b: InstructionsIn, svc: Services = Svc, user: User = Me):
    if not (b.upi_id or b.qr_storage_path or b.bank_account_last4):
        raise AppError("invalid_instructions", "Provide a UPI ID, QR reference or bank detail.", 422)
    return {"status": "ok", **await svc.orders.set_instructions(order_id, user.id, b.model_dump(exclude_none=True))}


class ClaimIn(BaseModel):
    reference: str = Field(min_length=4, max_length=100)
    amount: float = Field(gt=0)


@router.post("/orders/{order_id}/payment", tags=["purchase"])
async def payment_claim(order_id: str, b: ClaimIn, svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.orders.claim_payment(order_id, user.id, b.reference, b.amount)}


class VerifyIn(BaseModel):
    reference: str | None = None
    amount: float = Field(gt=0)
    event_id: str | None = None


@router.post("/orders/{order_id}/payment/verify", tags=["purchase"])
async def payment_verify_admin(order_id: str, b: VerifyIn, svc: Services = Svc, who: str = Depends(require_admin)):
    """Operator confirms the money arrived (e.g. supplier/bank statement). Not callable by the buyer."""
    return {"status": "ok", **await svc.orders.verify_payment(order_id, b.reference, b.amount, b.event_id, f"admin")}


@router.post("/webhooks/payment", tags=["webhooks"])
async def payment_webhook(request: Request, svc: Services = Svc):
    """Generic HMAC-signed payment-provider webhook. Adapt the body mapping to your gateway (Razorpay etc.)."""
    raw = await request.body()
    secret = svc.settings.payment_webhook_secret
    sig = request.headers.get("x-signature", "")
    if not secret or not hmac.compare_digest(hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(), sig):
        raise AppError("invalid_signature", "Bad webhook signature.", 403)
    e = json.loads(raw)
    if e.get("status") != "captured":
        return {"status": "ignored"}
    return {"status": "ok", **await svc.orders.verify_payment(e["order_id"], e.get("reference"), float(e["amount"]),
                                                              e["event_id"], "payment_provider")}


class ShipmentIn(BaseModel):
    carrier: str | None = None
    tracking_number: str | None = None
    status: str = Field("dispatched", pattern="^(preparing|dispatched|in_transit|delivered|exception)$")
    note: str | None = Field(None, max_length=300)


@router.post("/orders/{order_id}/shipment", tags=["purchase"])
async def shipment_update(order_id: str, b: ShipmentIn, svc: Services = Svc, _: str = Depends(require_admin)):
    return {"status": "ok", "shipment": await svc.orders.update_shipment(order_id, b.carrier, b.tracking_number, b.status, b.note)}


@router.get("/orders/{order_id}/tracking", tags=["purchase"])
async def tracking(order_id: str, svc: Services = Svc, user: User = Me):
    return {"status": "ok", **await svc.orders.tracking(order_id, user.id)}


class CancelOrderIn(BaseModel):
    reason: str | None = Field(None, max_length=400)


@router.post("/orders/{order_id}/cancel", tags=["purchase"])
async def order_cancel(order_id: str, b: CancelOrderIn | None = None, svc: Services = Svc, user: User = Me):
    from app.services.cashfree import CashfreeClient
    o = await svc.repo.get("orders", order_id)
    if not o:
        raise AppError("order_not_found", "Order not found.", 404)
    sess = await svc.repo.get("search_sessions", o["session_id"]) if o.get("session_id") else None
    sup = await svc.repo.get("suppliers", o["supplier_id"])
    is_buyer = bool(o.get("buyer_user_id") == user.id or (sess and sess.get("user_id") == user.id))
    is_shop = bool(sup and sup.get("owner_user_id") == user.id)
    is_admin = user.role == "admin"
    if not (is_buyer or is_shop or is_admin):
        raise AppError("forbidden", "You do not have permission to cancel this order.", 403)
    cancelled = await svc.orders.cancel_order(
        order_id,
        actor="dealer" if is_shop else "buyer",
        reason=b.reason if b else None,
        cashfree_client=CashfreeClient(svc.settings),
        is_shop_or_admin=bool(is_shop or is_admin),
    )
    return {"status": "ok", "order": cancelled}


@router.get("/notifications", tags=["notifications"])
async def notifications_list(svc: Services = Svc, user: User = Me):
    rows = await svc.repo.select("notifications", {"user_id": user.id}, order="created_at", desc=True, limit=50)
    unread = sum(1 for r in rows if not r.get("read"))
    return {"status": "ok", "unread_count": unread, "notifications": rows}


@router.post("/notifications/{notification_id}/read", tags=["notifications"])
async def notification_mark_read(notification_id: str, svc: Services = Svc, user: User = Me):
    n = await svc.repo.get("notifications", notification_id)
    if not n or n.get("user_id") != user.id:
        raise AppError("notification_not_found", "Notification not found.", 404)
    return {"status": "ok", "notification": await svc.repo.update("notifications", notification_id, {"read": True})}


@router.post("/notifications/read-all", tags=["notifications"])
async def notifications_mark_all_read(svc: Services = Svc, user: User = Me):
    rows = await svc.repo.select("notifications", {"user_id": user.id})
    for r in rows:
        if not r.get("read"):
            await svc.repo.update("notifications", r["id"], {"read": True})
    return {"status": "ok"}
