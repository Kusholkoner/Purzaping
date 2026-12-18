"""Dealer / Shop Dashboard routes: profile & KYC, customer directory & packages,
CSV stock management, incoming quote requests, and order lifecycle updates."""
from datetime import datetime, timedelta, timezone
import re
from typing import Literal
from fastapi import APIRouter, Depends, File, Header, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.core.db import now_iso
from app.core.errors import AppError, DuplicateError
from app.core.geo import norm_model, norm_phone
from app.core.security import User, get_current_user, require_roles
from app.deps import Services, get_services
from app.services import inventory as inv
from app.services.communication import normalize_alert_record
from app.services.orders import compute_payment_status

router = APIRouter(prefix="/api/v1/dealer", tags=["dealer"])
Svc = Depends(get_services)
Me = Depends(get_current_user)
DealerUser = Depends(require_roles("supplier", "admin"))


async def _owned_supplier(svc: Services, supplier_id: str, user: User, admin_key: str | None = None) -> dict:
    from app.api.routes.core import _owner_or_admin
    return await _owner_or_admin(svc, supplier_id, user, admin_key)


@router.get("/me")
async def dealer_overview(svc: Services = Svc, user: User = DealerUser):
    shops = [s for s in await svc.repo.select("suppliers", {"owner_user_id": user.id}) if s.get("active", True)]
    return {"status": "ok", "suppliers": shops}


@router.post("/claim-demo")
async def dealer_claim_demo(svc: Services = Svc, user: User = DealerUser):
    """In dev mode, assigns unowned seeded registered shops to the current user for quick dealership testing."""
    if svc.settings.app_env == "prod":
        raise AppError("forbidden", "Demo shop claiming is disabled in production.", 403)
    from app.api.routes.core import ensure_user_row
    await ensure_user_row(svc, user)
    all_sups = await svc.repo.select("suppliers", {"source": "registered"})
    claimed = []
    for s in all_sups:
        if not s.get("owner_user_id") and s.get("active", True):
            claimed.append(await svc.repo.update("suppliers", s["id"], {"owner_user_id": user.id}))
    return {"status": "ok", "claimed_count": len(claimed), "suppliers": claimed}


class DealerProfilePatchIn(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=200)
    supplier_type: str | None = Field(None, pattern="^(factory|dealer|repair_shop)$")
    phone: str | None = Field(None, max_length=30)
    extra_phones: list[str] | None = None
    email: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=300)
    city: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=800)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    whatsapp_opt_in: bool | None = None
    offers_delivery: bool | None = None
    default_delivery_fee: float | None = Field(None, ge=0)
    pickup_window_text: str | None = Field(None, max_length=120)
    accepts_cash_on_pickup: bool | None = None
    partial_payment_pct: float | None = Field(None, ge=5, le=95)
    cancellation_policy: str | None = Field(None, pattern="^(free_before_dispatch|no_cancel_after_ready|fee_10_pct)$")
    cancellation_fee_pct: float | None = Field(None, ge=0, le=50)
    refund_window_hours: int | None = Field(None, ge=1, le=720)


@router.patch("/suppliers/{supplier_id}")
async def dealer_update_profile(
    supplier_id: str, b: DealerProfilePatchIn, svc: Services = Svc, user: User = DealerUser,
    x_admin_key: str | None = Header(None),
):
    sup = await _owned_supplier(svc, supplier_id, user, x_admin_key)
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    updated = await svc.repo.update("suppliers", supplier_id, patch)
    if b.whatsapp_opt_in is not None:
        target_phone = updated.get("phone") or sup.get("phone")
        if target_phone and norm_phone(target_phone, svc.settings.default_country_code):
            await svc.comm.set_consent(target_phone, b.whatsapp_opt_in, supplier_id, source="dealer_profile")
    return {"status": "ok", "supplier": updated}


class KycSubmitIn(BaseModel):
    gstin: str = Field(min_length=5, max_length=30)
    shop_license_no: str = Field(min_length=3, max_length=60)
    phone_verified: bool = True
    email_verified: bool = True
    business_doc_ref: str | None = Field(None, max_length=200)
    preferred_badge: str = Field("Verified Shop", pattern="^(Verified Shop|Trusted Seller)$")


@router.post("/suppliers/{supplier_id}/kyc")
async def dealer_submit_kyc(
    supplier_id: str, b: KycSubmitIn, svc: Services = Svc, user: User = DealerUser,
    x_admin_key: str | None = Header(None),
):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    gst_clean = re.sub(r"\s+", "", b.gstin).upper()
    valid_gst = bool(re.fullmatch(r"[0-9A-Z]{10,15}", gst_clean))
    auto_approve = svc.settings.app_env != "prod" and valid_gst and b.phone_verified and b.email_verified and len(b.shop_license_no.strip()) >= 4
    status = "verified" if auto_approve else "pending"
    updated = await svc.repo.update("suppliers", supplier_id, {
        "gstin": gst_clean,
        "shop_license_no": b.shop_license_no.strip(),
        "kyc_phone_verified": b.phone_verified,
        "kyc_email_verified": b.email_verified,
        "business_doc_ref": b.business_doc_ref,
        "kyc_status": status,
        "verified": auto_approve,
        "verification_badge": b.preferred_badge if auto_approve else None,
        "kyc_submitted_at": now_iso(),
        "kyc_verified_at": now_iso() if auto_approve else None,
    })
    return {"status": "ok", "kyc_status": status, "supplier": updated}


# --------------------------------------------------- Warehouse Stock CRUD ----
@router.get("/suppliers/{supplier_id}/inventory")
async def dealer_list_inventory(supplier_id: str, svc: Services = Svc, user: User = Me,
                                x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    items = await svc.repo.select("supplier_inventory", {"supplier_id": supplier_id}, order="created_at", desc=True)
    return {"status": "ok", "items": items}


class InventoryItemIn(BaseModel):
    part_name: str = Field(min_length=1, max_length=200)
    model_number: str | None = Field(None, max_length=120)
    manufacturer: str | None = Field(None, max_length=120)
    category: str | None = Field(None, max_length=120)
    quantity: int | None = Field(None, ge=0)
    unit_price: float | None = Field(None, ge=0)
    condition: str = Field("new", pattern="^(new|used|surplus|refurbished)$")
    description: str | None = Field(None, max_length=1000)
    image_url: str | None = Field(None, max_length=500)


@router.post("/suppliers/{supplier_id}/inventory", status_code=201)
async def dealer_add_inventory(supplier_id: str, b: InventoryItemIn, svc: Services = Svc, user: User = DealerUser,
                               x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    item = await svc.repo.insert("supplier_inventory", {
        "supplier_id": supplier_id,
        "part_name": b.part_name,
        "model_number": b.model_number,
        "normalized_model": norm_model(b.model_number or ""),
        "manufacturer": b.manufacturer,
        "category": b.category,
        "quantity": b.quantity,
        "unit_price": b.unit_price,
        "condition": b.condition,
        "description": b.description,
        "image_url": b.image_url,
        "source": "manual",
        "last_confirmed_at": now_iso(),
    })
    return {"status": "ok", "item": item}


class InventoryPatchIn(BaseModel):
    part_name: str | None = Field(None, min_length=1, max_length=200)
    model_number: str | None = None
    manufacturer: str | None = None
    category: str | None = None
    quantity: int | None = Field(None, ge=0)
    unit_price: float | None = Field(None, ge=0)
    condition: str | None = Field(None, pattern="^(new|used|surplus|refurbished)$")
    description: str | None = Field(None, max_length=1000)
    image_url: str | None = Field(None, max_length=500)


@router.patch("/inventory/{item_id}")
async def dealer_update_inventory(item_id: str, b: InventoryPatchIn, svc: Services = Svc, user: User = Me,
                                  x_admin_key: str | None = Header(None)):
    item = await svc.repo.get("supplier_inventory", item_id)
    if not item:
        raise AppError("item_not_found", "Inventory item not found.", 404)
    await _owned_supplier(svc, item["supplier_id"], user, x_admin_key)
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    if "model_number" in patch:
        patch["normalized_model"] = norm_model(patch["model_number"])
    patch["last_confirmed_at"] = now_iso()
    updated = await svc.repo.update("supplier_inventory", item_id, patch)
    return {"status": "ok", "item": updated}


@router.delete("/inventory/{item_id}")
async def dealer_delete_inventory(item_id: str, svc: Services = Svc, user: User = Me,
                                  x_admin_key: str | None = Header(None)):
    item = await svc.repo.get("supplier_inventory", item_id)
    if not item:
        raise AppError("item_not_found", "Inventory item not found.", 404)
    await _owned_supplier(svc, item["supplier_id"], user, x_admin_key)
    await svc.repo.delete("supplier_inventory", {"id": item_id})
    return {"status": "ok", "deleted": item_id}


@router.post("/suppliers/{supplier_id}/inventory/import-csv")
async def dealer_import_csv(
    supplier_id: str,
    file: UploadFile = File(...),
    mode: str = Query("add", pattern="^(add|replace|remove)$"),
    svc: Services = Svc,
    user: User = DealerUser,
    x_admin_key: str | None = Header(None),
):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    raw = await file.read(inv.MAX_BYTES + 1)
    res = await inv.import_csv(svc.repo, supplier_id, raw, mode=mode)
    return {"status": "ok", **res}


@router.get("/suppliers/{supplier_id}/inventory/export-csv", response_class=PlainTextResponse)
async def dealer_export_csv(
    supplier_id: str,
    svc: Services = Svc,
    user: User = DealerUser,
    x_admin_key: str | None = Header(None),
):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    items = await svc.repo.select("supplier_inventory", {"supplier_id": supplier_id}, order="created_at", desc=True)
    return inv.export_csv(items)


# ------------------------------------ Excel / SQL / DB Connector Sync ----
@router.post("/suppliers/{supplier_id}/inventory/import-excel")
async def dealer_import_excel(supplier_id: str, file: UploadFile = File(...), svc: Services = Svc, user: User = Me,
                              x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    raw = await file.read(inv.MAX_BYTES * 2 + 1)
    res = await inv.import_excel(svc.repo, supplier_id, raw)
    await svc.repo.insert("dealer_db_connections", {
        "supplier_id": supplier_id, "connector_type": "excel",
        "label": file.filename or "Excel Upload", "last_synced_at": now_iso(),
        "items_synced": res["imported"], "status": "connected",
    })
    return {"status": "ok", **res}


class SqlImportIn(BaseModel):
    label: str = Field("SQL Stock Sync", min_length=2, max_length=120)
    sql_text: str | None = None
    rows: list[InventoryItemIn] | None = None
    connector_type: str = Field("sql_script", pattern="^(postgres|mysql|sql_script|webhook)$")
    connection_hint: str | None = Field(None, max_length=250)


@router.post("/suppliers/{supplier_id}/connectors/sync")
async def dealer_sync_connector(supplier_id: str, b: SqlImportIn, svc: Services = Svc, user: User = Me,
                                x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    imported = 0
    details: dict = {}
    if b.sql_text:
        details = await inv.import_sql(svc.repo, supplier_id, b.sql_text)
        imported = details["imported"]
    elif b.rows:
        for r in b.rows:
            await svc.repo.insert("supplier_inventory", {
                "supplier_id": supplier_id, "part_name": r.part_name, "model_number": r.model_number,
                "normalized_model": norm_model(r.model_number or ""), "manufacturer": r.manufacturer,
                "quantity": r.quantity, "unit_price": r.unit_price, "condition": r.condition,
                "source": b.connector_type, "last_confirmed_at": now_iso(),
            })
            imported += 1
    conn = await svc.repo.insert("dealer_db_connections", {
        "supplier_id": supplier_id, "connector_type": b.connector_type, "label": b.label,
        "connection_hint": b.connection_hint, "last_synced_at": now_iso(),
        "items_synced": imported, "status": "connected",
    })
    return {"status": "ok", "connector": conn, "imported": imported, **details}


@router.get("/suppliers/{supplier_id}/connectors")
async def dealer_list_connectors(supplier_id: str, svc: Services = Svc, user: User = Me,
                                 x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    conns = await svc.repo.select("dealer_db_connections", {"supplier_id": supplier_id}, order="created_at", desc=True)
    return {"status": "ok", "connectors": conns}


# -------------------------------------------- Buyer Alerts & Responses ----
async def _enrich_alerts(svc: Services, alerts: list[dict]) -> list[dict]:
    out = []
    user_cache: dict[str, dict | None] = {}
    for raw in alerts:
        item = normalize_alert_record(raw)
        uid = item.get("buyer_user_id")
        if uid and uid not in user_cache:
            user_cache[uid] = await svc.repo.get("users", uid)
        u = user_cache.get(uid) or {}
        if not item.get("contact_phone") and u.get("phone"):
            item["contact_phone"] = u["phone"]
        if not item.get("contact_email") and u.get("email"):
            item["contact_email"] = u["email"]
        if not item.get("company_name") and u.get("full_name"):
            item["company_name"] = u["full_name"]
        out.append(item)
    return out


@router.get("/alerts")
async def dealer_alerts(supplier_id: str | None = None, svc: Services = Svc, user: User = Me,
                        x_admin_key: str | None = Header(None)):
    if supplier_id:
        await _owned_supplier(svc, supplier_id, user, x_admin_key)
        alerts = await svc.repo.select("dealer_alerts", {"supplier_id": supplier_id}, order="created_at", desc=True)
        return {"status": "ok", "alerts": await _enrich_alerts(svc, alerts)}
    owned = await svc.repo.select("suppliers", {"owner_user_id": user.id})
    owned_ids = {s["id"] for s in owned}
    all_alerts = await svc.repo.select("dealer_alerts", order="created_at", desc=True)
    return {"status": "ok", "alerts": await _enrich_alerts(svc, [a for a in all_alerts if a["supplier_id"] in owned_ids])}


def _canonical_availability(val: str | None) -> str:
    raw = (val or "in_stock").strip().lower()
    if raw in ("available", "in_stock"):
        return "in_stock"
    if raw in ("not_available", "out_of_stock"):
        return "out_of_stock"
    if raw == "partial":
        return "partial"
    return "in_stock"


def _canonical_item_status(val: str | None) -> str:
    raw = (val or "available").strip().lower()
    if raw in ("in_stock", "available"):
        return "available"
    if raw in ("out_of_stock", "not_available"):
        return "not_available"
    if raw == "partial":
        return "partial"
    return "pending"


class AlertItemQuoteIn(BaseModel):
    item_id: str | None = None
    part_name: str | None = Field(None, max_length=200)
    status: str = Field("available", pattern="^(pending|available|not_available|partial|in_stock|out_of_stock)$")
    unit_price: float | None = Field(None, ge=0)
    stock_quantity: int | None = Field(None, ge=0)
    condition: str | None = Field(None, max_length=60)
    brand: str | None = Field(None, max_length=120)
    delivery_days: float | None = Field(None, ge=0)
    delivery_text: str | None = Field(None, max_length=120)
    shipping_cost: float | None = Field(None, ge=0)
    warranty_months: float | None = Field(None, ge=0)
    warranty_text: str | None = Field(None, max_length=120)
    notes: str | None = Field(None, max_length=500)


class AlertRespondIn(BaseModel):
    availability: str = Field("in_stock", pattern="^(in_stock|available|partial|out_of_stock|not_available)$")
    response_status: Literal["pending", "available", "not_available", "partial"] | None = None
    stock_quantity: int | None = Field(None, ge=0)
    unit_price: float | None = Field(None, ge=0)
    shipping_cost: float | None = Field(None, ge=0)
    delivery_days: float | None = Field(None, ge=0)
    delivery_text: str | None = Field(None, max_length=120)
    pickup_window: str | None = Field(None, max_length=120)
    condition: str | None = Field("new", max_length=60)
    ttl_hours: int = Field(24, ge=1, le=72)
    brand: str | None = Field(None, max_length=120)
    warranty_months: float | None = Field(None, ge=0)
    warranty_text: str | None = Field(None, max_length=120)
    notes: str | None = Field(None, max_length=500)
    status: str | None = Field(None, pattern="^(viewed|quoted|contacted|closed)$")
    item_quotes: list[AlertItemQuoteIn] | None = None


@router.post("/alerts/{alert_id}/respond")
async def dealer_respond_alert(alert_id: str, b: AlertRespondIn, svc: Services = Svc, user: User = DealerUser,
                               x_admin_key: str | None = Header(None)):
    raw_alert = await svc.repo.get("dealer_alerts", alert_id)
    if not raw_alert:
        raise AppError("alert_not_found", "Alert not found.", 404)
    alert = normalize_alert_record(raw_alert)
    sup = await _owned_supplier(svc, alert["supplier_id"], user, x_admin_key)

    canon_avail = _canonical_availability(b.availability)
    is_not_available = (
        canon_avail == "out_of_stock"
        or b.response_status == "not_available"
        or (b.status == "closed" and not b.item_quotes)
    )
    quoted_at = now_iso()

    if is_not_available and not b.item_quotes:
        updated_items = [{**it, "status": "not_available", "quote": None} for it in alert["items"]]
        quote_record = {
            "availability": "out_of_stock",
            "response_status": "not_available",
            "notes": b.notes,
            "quoted_at": quoted_at,
            "supplier_name": sup.get("name"),
            "supplier_phone": sup.get("phone"),
        }
        patch = {
            "status": "closed",
            "response_status": "not_available",
            "items": updated_items,
            "quote": quote_record,
            "quoted_at": quoted_at,
        }
        updated_alert = normalize_alert_record(await svc.repo.update("dealer_alerts", alert_id, patch))
        quotation = None
        notified_buyer = False
        if alert.get("session_id") and alert.get("selected_supplier_id") and not alert.get("is_multi_item"):
            session = await svc.repo.get("search_sessions", alert["session_id"])
            if session:
                quotation = await svc.quotes.ingest(
                    session,
                    alert["selected_supplier_id"],
                    fields={"availability": "out_of_stock", "declined": True, "notes": b.notes},
                    source="manual",
                )
                notified_buyer = True
        if alert.get("buyer_user_id") and svc.messaging:
            await svc.messaging.notify(
                user_id=alert["buyer_user_id"],
                title=f"Unavailable from {sup['name']}: {alert['part_name']}",
                body=f"{sup['name']} marked your quote request for {alert['part_name']} as Not Available.",
                kind="quote_received",
                ref_id=alert_id,
                link_tab="orders",
                phone=alert.get("contact_phone") if not notified_buyer else None,
                send_whatsapp=not notified_buyer,
            )
        return {"status": "ok", "alert": updated_alert, "quotation": quotation}

    # Option 2: Available or Partial (overall or per-item breakdown)
    updated_items = [dict(it) for it in alert["items"]]
    if b.item_quotes:
        by_id = {iq.item_id: iq for iq in b.item_quotes if iq.item_id}
        by_name = {(iq.part_name or "").strip().lower(): iq for iq in b.item_quotes if iq.part_name}
        for idx, it in enumerate(updated_items):
            match = by_id.get(it.get("item_id")) or by_name.get((it.get("part_name") or "").strip().lower())
            if not match and idx < len(b.item_quotes) and not b.item_quotes[idx].item_id:
                match = b.item_quotes[idx]
            if not match:
                continue
            item_st = _canonical_item_status(match.status)
            it["status"] = item_st
            if item_st == "not_available":
                it["quote"] = {"availability": "out_of_stock", "notes": match.notes} if match.notes else None
            else:
                it["quote"] = {
                    "availability": "partial" if item_st == "partial" else "in_stock",
                    "unit_price": match.unit_price,
                    "stock_quantity": match.stock_quantity,
                    "condition": match.condition or b.condition,
                    "brand": match.brand or b.brand,
                    "delivery_days": match.delivery_days if match.delivery_days is not None else b.delivery_days,
                    "delivery_text": match.delivery_text or b.delivery_text,
                    "shipping_cost": match.shipping_cost if match.shipping_cost is not None else b.shipping_cost,
                    "warranty_months": match.warranty_months if match.warranty_months is not None else b.warranty_months,
                    "warranty_text": match.warranty_text or b.warranty_text,
                    "notes": match.notes,
                }
        statuses = {it.get("status", "pending") for it in updated_items}
        if statuses == {"not_available"}:
            derived_resp_status = "not_available"
            canon_avail = "out_of_stock"
            target_status = "closed"
        elif "partial" in statuses or ("available" in statuses and ("not_available" in statuses or "pending" in statuses)):
            derived_resp_status = "partial"
            canon_avail = "partial"
            target_status = b.status or "quoted"
        elif "available" in statuses:
            derived_resp_status = "available"
            canon_avail = "in_stock"
            target_status = b.status or "quoted"
        else:
            derived_resp_status = b.response_status or ("partial" if canon_avail == "partial" else "available")
            target_status = b.status or "quoted"
    else:
        derived_resp_status = b.response_status or ("partial" if canon_avail == "partial" else "available")
        target_status = b.status or "quoted"
        single_item_quote = {
            "availability": canon_avail,
            "unit_price": b.unit_price,
            "stock_quantity": b.stock_quantity,
            "condition": b.condition,
            "brand": b.brand,
            "delivery_days": b.delivery_days,
            "delivery_text": b.delivery_text,
            "shipping_cost": b.shipping_cost,
            "warranty_months": b.warranty_months,
            "warranty_text": b.warranty_text,
            "notes": b.notes,
        }
        for it in updated_items:
            it["status"] = derived_resp_status
            it["quote"] = single_item_quote

    priced_items = [
        it["quote"]["unit_price"]
        for it in updated_items
        if it.get("status") != "not_available" and (it.get("quote") or {}).get("unit_price") is not None
    ]
    eff_unit_price = b.unit_price if b.unit_price is not None else (priced_items[0] if len(priced_items) == 1 else None)
    eff_brand = b.brand or next(((it.get("quote") or {}).get("brand") for it in updated_items if (it.get("quote") or {}).get("brand")), None)
    eff_condition = b.condition or next(((it.get("quote") or {}).get("condition") for it in updated_items if (it.get("quote") or {}).get("condition")), "new")
    eff_delivery_days = b.delivery_days if b.delivery_days is not None else next(
        ((it.get("quote") or {}).get("delivery_days") for it in updated_items if (it.get("quote") or {}).get("delivery_days") is not None),
        None,
    )
    eff_delivery_text = b.delivery_text or next(
        ((it.get("quote") or {}).get("delivery_text") for it in updated_items if (it.get("quote") or {}).get("delivery_text")),
        None,
    )
    eff_warranty_months = b.warranty_months if b.warranty_months is not None else next(
        ((it.get("quote") or {}).get("warranty_months") for it in updated_items if (it.get("quote") or {}).get("warranty_months") is not None),
        None,
    )
    eff_warranty_text = b.warranty_text or next(
        ((it.get("quote") or {}).get("warranty_text") for it in updated_items if (it.get("quote") or {}).get("warranty_text")),
        None,
    )

    quote_record = {
        "availability": canon_avail,
        "response_status": derived_resp_status,
        "stock_quantity": b.stock_quantity,
        "unit_price": eff_unit_price,
        "shipping_cost": b.shipping_cost,
        "delivery_days": eff_delivery_days,
        "delivery_text": eff_delivery_text,
        "pickup_window": b.pickup_window,
        "condition": eff_condition,
        "ttl_hours": b.ttl_hours,
        "brand": eff_brand,
        "warranty_months": eff_warranty_months,
        "warranty_text": eff_warranty_text,
        "notes": b.notes,
        "item_quotes": updated_items if alert.get("is_multi_item") or b.item_quotes else None,
        "quoted_at": quoted_at,
        "supplier_name": sup.get("name"),
        "supplier_phone": sup.get("phone"),
    }
    patch: dict = {
        "status": target_status,
        "response_status": derived_resp_status,
        "items": updated_items,
    }
    if target_status in ("quoted", "closed"):
        patch["quote"] = quote_record
        patch["quoted_at"] = quoted_at
    updated_alert = normalize_alert_record(await svc.repo.update("dealer_alerts", alert_id, patch))

    quotation = None
    notified_buyer = False
    if alert.get("session_id") and alert.get("selected_supplier_id") and target_status == "quoted" and not alert.get("is_multi_item"):
        session = await svc.repo.get("search_sessions", alert["session_id"])
        if session:
            fields = {
                "availability": canon_avail,
                "stock_quantity": b.stock_quantity,
                "unit_price": eff_unit_price,
                "shipping_cost": b.shipping_cost,
                "delivery_days": eff_delivery_days,
                "delivery_text": eff_delivery_text,
                "pickup_window": b.pickup_window,
                "condition": eff_condition,
                "ttl_hours": b.ttl_hours,
                "brand": eff_brand,
                "warranty_months": eff_warranty_months,
                "warranty_text": eff_warranty_text,
                "notes": b.notes,
                "spec_match": "exact",
                "declined": canon_avail == "out_of_stock",
            }
            quotation = await svc.quotes.ingest(session, alert["selected_supplier_id"],
                                                fields={k: v for k, v in fields.items() if v is not None},
                                                source="manual")
            await svc.comm._notify_buyer_quote(session, alert["selected_supplier_id"], quotation)
            notified_buyer = True
            if b.notes:
                await svc.comm.send_chat_message(session, alert["supplier_id"], b.notes, sender_role="dealer")

    if target_status in ("quoted", "closed") and not notified_buyer and alert.get("buyer_user_id") and svc.messaging:
        if derived_resp_status == "not_available":
            summary_line = "marked as Not Available"
        elif eff_unit_price is not None:
            summary_line = f"INR {eff_unit_price:,.2f}/unit ({eff_condition})"
        else:
            avail_count = sum(1 for it in updated_items if it.get("status") in ("available", "partial"))
            summary_line = f"{derived_resp_status.replace('_', ' ')} ({avail_count}/{len(updated_items)} items quoted)"
        await svc.messaging.notify(
            user_id=alert["buyer_user_id"],
            title=f"Quote from {sup['name']}: {alert['part_name']}",
            body=f"{sup['name']} responded for {alert['part_name']}: {summary_line}. {b.notes or ''}".strip(),
            kind="quote_received",
            ref_id=alert_id,
            link_tab="orders",
            phone=alert.get("contact_phone"),
            send_whatsapp=True,
        )

    return {"status": "ok", "alert": updated_alert, "quotation": quotation}


# ------------------------------------ Dealership Orders & Stage Updates ----
@router.get("/suppliers/{supplier_id}/orders")
async def dealer_list_orders(supplier_id: str, svc: Services = Svc, user: User = DealerUser,
                             x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    raw_orders = await svc.repo.select("orders", {"supplier_id": supplier_id}, order="created_at", desc=True)
    user_cache: dict[str, dict | None] = {}
    comp_cache: dict[str, dict | None] = {}
    sess_cache: dict[str, dict | None] = {}
    out = []
    for o in raw_orders:
        uid = o.get("buyer_user_id")
        if not uid and o.get("session_id"):
            sid = o["session_id"]
            if sid not in sess_cache:
                sess_cache[sid] = await svc.repo.get("search_sessions", sid)
            uid = (sess_cache.get(sid) or {}).get("user_id")
        if uid and uid not in user_cache:
            user_cache[uid] = await svc.repo.get("users", uid)
        u = user_cache.get(uid) or {}
        cid = u.get("company_id")
        if cid and cid not in comp_cache:
            comp_cache[cid] = await svc.repo.get("companies", cid)
        comp = comp_cache.get(cid) or {}

        enriched = svc.orders.enrich_order(o)
        if not enriched.get("buyer_name"):
            enriched["buyer_name"] = u.get("full_name") or comp.get("name") or u.get("email") or "Customer"
        if not enriched.get("buyer_phone"):
            enriched["buyer_phone"] = u.get("phone")
        if not enriched.get("buyer_email"):
            enriched["buyer_email"] = u.get("email")
        if comp.get("name") and not enriched.get("buyer_company"):
            enriched["buyer_company"] = comp["name"]
        out.append(enriched)
    return {"status": "ok", "orders": out}


class DealerOrderStageIn(BaseModel):
    stage: str = Field(pattern="^(accepted|processing|ready_for_pickup|out_for_delivery|completed)$")
    note: str | None = Field(None, max_length=300)
    carrier: str | None = Field(None, max_length=100)
    tracking_number: str | None = Field(None, max_length=100)
    mark_balance_paid: bool = False


@router.post("/orders/{order_id}/status")
async def dealer_update_order_stage(order_id: str, b: DealerOrderStageIn, svc: Services = Svc, user: User = DealerUser,
                                    x_admin_key: str | None = Header(None)):
    o = await svc.repo.get("orders", order_id)
    if not o:
        raise AppError("order_not_found", "Order not found.", 404)
    await _owned_supplier(svc, o["supplier_id"], user, x_admin_key)
    updated = await svc.orders.update_stage(
        order_id, b.stage, actor="dealer", note=b.note, carrier=b.carrier,
        tracking_number=b.tracking_number, mark_balance_paid=b.mark_balance_paid,
    )
    return {"status": "ok", "order": updated}


@router.post("/orders/{order_id}/verify-cash")
async def dealer_verify_cash_payment(order_id: str, svc: Services = Svc, user: User = DealerUser,
                                     x_admin_key: str | None = Header(None)):
    o = await svc.repo.get("orders", order_id)
    if not o:
        raise AppError("order_not_found", "Order not found.", 404)
    await _owned_supplier(svc, o["supplier_id"], user, x_admin_key)
    amt = float(o.get("balance_due") if o.get("balance_due") is not None else o["total_amount"])
    if amt <= 0:
        return {"status": "ok", "order_status": o["status"], "already_settled": True}
    res = await svc.orders.verify_payment(order_id, reference=f"CASH-{order_id[:6].upper()}",
                                          amount=amt, event_id=f"cash:{order_id}:{now_iso()}", verified_by="dealer_cash")
    return {"status": "ok", **res}


# ------------------------------------ Customer Directory & Packages ----
class CustomerIn(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    phone: str = Field(min_length=7, max_length=30)
    email: str | None = Field(None, max_length=200)
    vehicle_or_machine: str | None = Field(None, max_length=200)
    notes: str | None = Field(None, max_length=400)


class CustomerPatchIn(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=140)
    phone: str | None = Field(None, min_length=7, max_length=30)
    email: str | None = Field(None, max_length=200)
    vehicle_or_machine: str | None = Field(None, max_length=200)
    notes: str | None = Field(None, max_length=400)


@router.get("/suppliers/{supplier_id}/customers")
async def dealer_list_customers(supplier_id: str, svc: Services = Svc, user: User = DealerUser,
                                x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    custs = await svc.repo.select("dealer_customers", {"supplier_id": supplier_id}, order="created_at", desc=True)
    assigns = await svc.repo.select("customer_packages", {"supplier_id": supplier_id}, order="created_at", desc=True)
    pkgs = {p["id"]: p for p in await svc.repo.select("dealer_packages", {"supplier_id": supplier_id})}
    out = []
    for c in custs:
        c_assigns = []
        for a in assigns:
            if a.get("customer_id") == c["id"]:
                pkg = pkgs.get(a["package_id"]) or {}
                c_assigns.append({**a, "package_name": pkg.get("name"), "package_type": pkg.get("package_type"),
                                  "discount_pct": pkg.get("discount_pct")})
        out.append({**c, "packages": c_assigns})
    return {"status": "ok", "customers": out}


@router.post("/suppliers/{supplier_id}/customers", status_code=201)
async def dealer_add_customer(supplier_id: str, b: CustomerIn, svc: Services = Svc, user: User = DealerUser,
                              x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    norm = norm_phone(b.phone, svc.settings.default_country_code)
    if not norm:
        raise AppError("invalid_phone", "Provide a valid 10+ digit phone number.", 422)
    try:
        cust = await svc.repo.insert("dealer_customers", {
            "supplier_id": supplier_id,
            "name": b.name.strip(),
            "phone": f"+{norm}",
            "normalized_phone": norm,
            "email": b.email,
            "vehicle_or_machine": b.vehicle_or_machine,
            "notes": b.notes,
        })
    except DuplicateError:
        existing = await svc.repo.select("dealer_customers", {"supplier_id": supplier_id, "phone": f"+{norm}"})
        if existing:
            cust = await svc.repo.update("dealer_customers", existing[0]["id"], {
                "name": b.name.strip(),
                "email": b.email,
                "vehicle_or_machine": b.vehicle_or_machine,
                "notes": b.notes,
            })
        else:
            raise AppError("duplicate_customer", "Customer with this phone already exists.", 409)
    return {"status": "ok", "customer": cust}


@router.patch("/customers/{customer_id}")
async def dealer_update_customer(customer_id: str, b: CustomerPatchIn, svc: Services = Svc, user: User = DealerUser,
                                 x_admin_key: str | None = Header(None)):
    c = await svc.repo.get("dealer_customers", customer_id)
    if not c:
        raise AppError("customer_not_found", "Customer not found.", 404)
    await _owned_supplier(svc, c["supplier_id"], user, x_admin_key)
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    if "phone" in patch:
        norm = norm_phone(patch["phone"], svc.settings.default_country_code)
        if not norm:
            raise AppError("invalid_phone", "Invalid phone number.", 422)
        patch["phone"] = f"+{norm}"
        patch["normalized_phone"] = norm
    return {"status": "ok", "customer": await svc.repo.update("dealer_customers", customer_id, patch)}


@router.delete("/customers/{customer_id}")
async def dealer_delete_customer(customer_id: str, svc: Services = Svc, user: User = DealerUser,
                                 x_admin_key: str | None = Header(None)):
    c = await svc.repo.get("dealer_customers", customer_id)
    if not c:
        raise AppError("customer_not_found", "Customer not found.", 404)
    await _owned_supplier(svc, c["supplier_id"], user, x_admin_key)
    await svc.repo.delete("customer_packages", {"customer_id": customer_id})
    await svc.repo.delete("dealer_customers", {"id": customer_id})
    return {"status": "ok", "deleted": customer_id}


class PackageIn(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    package_type: str = Field("service", pattern="^(service|bulk_discount|fleet_tier)$")
    description: str | None = Field(None, max_length=400)
    price: float = Field(0.0, ge=0)
    discount_pct: float = Field(0.0, ge=0, le=90)
    credits_total: int = Field(1, ge=1, le=500)
    validity_days: int = Field(365, ge=7, le=3650)


@router.get("/suppliers/{supplier_id}/packages")
async def dealer_list_packages(supplier_id: str, svc: Services = Svc, user: User = DealerUser,
                               x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    pkgs = await svc.repo.select("dealer_packages", {"supplier_id": supplier_id}, order="created_at", desc=True)
    return {"status": "ok", "packages": pkgs}


@router.post("/suppliers/{supplier_id}/packages", status_code=201)
async def dealer_create_package(supplier_id: str, b: PackageIn, svc: Services = Svc, user: User = DealerUser,
                                x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    pkg = await svc.repo.insert("dealer_packages", {"supplier_id": supplier_id, "active": True, **b.model_dump()})
    return {"status": "ok", "package": pkg}


@router.delete("/packages/{package_id}")
async def dealer_delete_package(package_id: str, svc: Services = Svc, user: User = DealerUser,
                                x_admin_key: str | None = Header(None)):
    p = await svc.repo.get("dealer_packages", package_id)
    if not p:
        raise AppError("package_not_found", "Package not found.", 404)
    await _owned_supplier(svc, p["supplier_id"], user, x_admin_key)
    await svc.repo.delete("customer_packages", {"package_id": package_id})
    await svc.repo.delete("dealer_packages", {"id": package_id})
    return {"status": "ok", "deleted": package_id}


class AssignPackageIn(BaseModel):
    package_id: str
    notes: str | None = Field(None, max_length=300)


@router.post("/customers/{customer_id}/packages", status_code=201)
async def dealer_assign_package(customer_id: str, b: AssignPackageIn, svc: Services = Svc, user: User = DealerUser,
                                x_admin_key: str | None = Header(None)):
    c = await svc.repo.get("dealer_customers", customer_id)
    if not c:
        raise AppError("customer_not_found", "Customer not found.", 404)
    await _owned_supplier(svc, c["supplier_id"], user, x_admin_key)
    p = await svc.repo.get("dealer_packages", b.package_id)
    if not p or p["supplier_id"] != c["supplier_id"]:
        raise AppError("package_not_found", "Package not found for this shop.", 404)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=int(p.get("validity_days") or 365))).isoformat()
    rec = await svc.repo.insert("customer_packages", {
        "supplier_id": c["supplier_id"],
        "customer_id": customer_id,
        "package_id": p["id"],
        "credits_remaining": int(p.get("credits_total") or 1),
        "credits_total": int(p.get("credits_total") or 1),
        "expires_at": expires_at,
        "status": "active",
        "notes": b.notes,
    })
    return {"status": "ok", "assignment": rec}


@router.post("/customer-packages/{assignment_id}/redeem")
async def dealer_redeem_package(assignment_id: str, svc: Services = Svc, user: User = DealerUser,
                                x_admin_key: str | None = Header(None)):
    a = await svc.repo.get("customer_packages", assignment_id)
    if not a:
        raise AppError("assignment_not_found", "Package assignment not found.", 404)
    await _owned_supplier(svc, a["supplier_id"], user, x_admin_key)
    rem = int(a.get("credits_remaining") or 0)
    if rem <= 0:
        raise AppError("no_credits_left", "No credits remaining in this package.", 409)
    new_rem = rem - 1
    updated = await svc.repo.update("customer_packages", assignment_id, {
        "credits_remaining": new_rem,
        "status": "completed" if new_rem == 0 else "active",
    })
    return {"status": "ok", "assignment": updated}


@router.delete("/customer-packages/{assignment_id}")
async def dealer_remove_customer_package(assignment_id: str, svc: Services = Svc, user: User = DealerUser,
                                         x_admin_key: str | None = Header(None)):
    a = await svc.repo.get("customer_packages", assignment_id)
    if not a:
        raise AppError("assignment_not_found", "Package assignment not found.", 404)
    await _owned_supplier(svc, a["supplier_id"], user, x_admin_key)
    await svc.repo.delete("customer_packages", {"id": assignment_id})
    return {"status": "ok", "deleted": assignment_id}


# -------------------------------------------- Sales Analytics & Orders ----
@router.get("/suppliers/{supplier_id}/sales")
async def dealer_sales_analytics(supplier_id: str, svc: Services = Svc, user: User = Me,
                                 x_admin_key: str | None = Header(None)):
    sup = await _owned_supplier(svc, supplier_id, user, x_admin_key)
    orders = await svc.repo.select("orders", {"supplier_id": supplier_id}, order="created_at", desc=True)
    alerts = await svc.repo.select("dealer_alerts", {"supplier_id": supplier_id})
    inventory = await svc.repo.select("supplier_inventory", {"supplier_id": supplier_id})
    reviews = await svc.repo.select("supplier_reviews", {"supplier_id": supplier_id})

    paid_statuses = {"paid", "partial_paid", "ready_for_pickup", "shipped", "delivered", "completed"}
    total_revenue = round(sum(
        float(o.get("paid_amount") or 0) if float(o.get("paid_amount") or 0) > 0
        else (float(o.get("total_amount") or 0) if o["status"] in {"paid", "shipped", "delivered", "completed"} else 0.0)
        for o in orders if o["status"] != "cancelled"
    ), 2)
    pending_revenue = round(sum(
        float(o.get("balance_due") if o.get("balance_due") is not None else o.get("total_amount") or 0)
        for o in orders if o["status"] != "cancelled"
    ), 2)
    paid_orders_count = sum(1 for o in orders if compute_payment_status(o) in ("paid", "partial_paid"))
    low_stock = [i for i in inventory if i.get("quantity") is not None and i["quantity"] <= 5]
    avg_rating = round(sum(r["rating"] for r in reviews) / len(reviews), 2) if reviews else None

    return {
        "status": "ok",
        "supplier": {"id": sup["id"], "name": sup["name"], "verified": sup.get("verified", False)},
        "metrics": {
            "total_orders": len(orders),
            "paid_orders": paid_orders_count,
            "total_revenue": total_revenue,
            "pending_revenue": pending_revenue,
            "total_alerts": len(alerts),
            "new_alerts": sum(1 for a in alerts if a["status"] == "new"),
            "quoted_alerts": sum(1 for a in alerts if a["status"] == "quoted"),
            "closed_alerts": sum(1 for a in alerts if a["status"] == "closed"),
            "inventory_count": len(inventory),
            "low_stock_count": len(low_stock),
            "review_count": len(reviews),
            "avg_rating": avg_rating,
        },
        "orders": orders,
        "low_stock_items": low_stock,
    }


# ------------------------------------ Sponsorship / Advertisement Ads ----
class CampaignIn(BaseModel):
    headline: str = Field(min_length=4, max_length=160)
    target_categories: list[str] = []
    radius_km: float = Field(10.0, gt=0, le=50)
    budget_inr: float = Field(0.0, ge=0)
    active: bool = True


@router.post("/suppliers/{supplier_id}/ads", status_code=201)
async def dealer_create_ad(supplier_id: str, b: CampaignIn, svc: Services = Svc, user: User = Me,
                           x_admin_key: str | None = Header(None)):
    await _owned_supplier(svc, supplier_id, user, x_admin_key)
    camp = await svc.repo.insert("dealer_campaigns", {"supplier_id": supplier_id, **b.model_dump()})
    await svc.repo.update("suppliers", supplier_id, {
        "is_sponsored": b.active, "ad_budget": b.budget_inr, "ad_headline": b.headline,
    })
    return {"status": "ok", "campaign": camp,
            "note": "Sponsored ads appear in the dedicated Sponsored Showcase and never alter organic stock/price ranking."}


@router.get("/ads/sponsored")
async def list_sponsored_ads(svc: Services = Svc):
    camps = await svc.repo.select("dealer_campaigns", {"active": True}, order="created_at", desc=True)
    out = []
    for c in camps:
        sup = await svc.repo.get("suppliers", c["supplier_id"])
        if sup and sup.get("active", True):
            out.append({
                **c,
                "supplier_name": sup["name"],
                "address": sup.get("address"),
                "phone": sup.get("phone"),
                "lat": sup["lat"],
                "lng": sup["lng"],
                "verified": sup.get("verified", False),
                "sponsored": True,
            })
    return {"status": "ok", "sponsored_dealers": out}
