"""Company Selling Section: allow factories/companies to sell surplus spare parts to other factories."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.core.geo import haversine_m, norm_model, norm_phone
from app.core.security import User, get_current_user
from app.deps import Services, get_services
from app.services import whatsapp as wa

router = APIRouter(prefix="/api/v1/selling", tags=["company_selling"])
Svc = Depends(get_services)
Me = Depends(get_current_user)

_PUBLIC_LISTING_FIELDS = (
    "id",
    "company_name",
    "part_name",
    "model_number",
    "normalized_model",
    "manufacturer",
    "category",
    "condition",
    "quantity",
    "unit_price",
    "currency",
    "description",
    "status",
    "created_at",
    "updated_at",
)


def _distance_band(distance_m: float) -> str:
    if distance_m < 1000:
        return "Under 1 km"
    if distance_m < 5000:
        return "1–5 km"
    if distance_m < 25000:
        return "5–25 km"
    return "25+ km"


def _public_listing_view(row: dict, distance_band: str | None = None) -> dict:
    """Return a privacy-masked listing view for non-owners (omits phone, address, coordinates, IDs)."""
    item = {k: row.get(k) for k in _PUBLIC_LISTING_FIELDS if k in row}
    item["visibility"] = row.get("visibility") or "public"
    item["contact_available"] = bool(
        row.get("allow_direct_contact", True) and (row.get("contact_phone") or row.get("contact_email"))
    )
    if distance_band is not None:
        item["distance_band"] = distance_band
    return item


class ListingIn(BaseModel):
    company_name: str = Field(min_length=2, max_length=160)
    contact_phone: str | None = Field(None, max_length=30)
    contact_email: str | None = Field(None, max_length=200)
    allow_direct_contact: bool = True
    show_address_publicly: bool = False
    supplier_id: str | None = None
    part_name: str = Field(min_length=2, max_length=200)
    model_number: str | None = Field(None, max_length=120)
    manufacturer: str | None = Field(None, max_length=120)
    category: str | None = Field(None, max_length=120)
    condition: str = Field("used", pattern="^(new|used|surplus|refurbished)$")
    quantity: int = Field(ge=1)
    unit_price: float = Field(ge=0)
    description: str | None = Field(None, max_length=1000)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    address: str | None = Field(None, max_length=300)
    visibility: str = Field("public", pattern="^(public|private)$")


@router.post("/listings", status_code=201)
async def create_listing(b: ListingIn, svc: Services = Svc, user: User = Me):
    row = await svc.repo.insert("company_listings", {
        "seller_user_id": user.id,
        **b.model_dump(),
        "normalized_model": norm_model(b.model_number or ""),
        "currency": "INR",
        "status": "active",
    })
    return {"status": "ok", "listing": row}


@router.get("/listings")
async def list_listings(
    q: str | None = Query(None),
    lat: float | None = Query(None, ge=-90, le=90),
    lng: float | None = Query(None, ge=-180, le=180),
    radius_km: float = Query(25.0, gt=0, le=200),
    mine: bool = Query(False),
    svc: Services = Svc,
    user: User = Me,
):
    rows = await svc.repo.select("company_listings", order="created_at", desc=True)
    qn = (q or "").strip().lower()
    qm = norm_model(q or "")
    out = []
    for r in rows:
        is_owner = r.get("seller_user_id") == user.id
        vis = r.get("visibility") or "public"
        if mine:
            if not is_owner:
                continue
        else:
            if is_owner:
                continue
            if r.get("status") != "active" or vis != "public":
                continue
        if qn:
            hay = f"{r.get('part_name','')} {r.get('model_number','')} {r.get('manufacturer','')} {r.get('category','')}".lower()
            if qn not in hay and not (qm and qm in (r.get("normalized_model") or "")):
                continue
        exact_d: int | None = None
        band: str | None = None
        if lat is not None and lng is not None and r.get("lat") is not None and r.get("lng") is not None:
            exact_d = round(haversine_m(lat, lng, r["lat"], r["lng"]))
            if not mine and exact_d > radius_km * 1000:
                continue
            band = _distance_band(exact_d)
        if mine:
            item = dict(r)
            item["visibility"] = vis
            if exact_d is not None:
                item["distance_m"] = exact_d
                item["distance_band"] = band
            out.append(item)
        else:
            out.append(_public_listing_view(r, band))
    return {"status": "ok", "listings": out}


class ListingPatchIn(BaseModel):
    quantity: int | None = Field(None, ge=0)
    unit_price: float | None = Field(None, ge=0)
    status: str | None = Field(None, pattern="^(active|sold|paused)$")
    visibility: str | None = Field(None, pattern="^(public|private)$")
    allow_direct_contact: bool | None = None
    show_address_publicly: bool | None = None
    description: str | None = None


@router.patch("/listings/{listing_id}")
async def update_listing(listing_id: str, b: ListingPatchIn, svc: Services = Svc, user: User = Me):
    row = await svc.repo.get("company_listings", listing_id)
    if not row:
        raise AppError("listing_not_found", "Listing not found.", 404)
    if row["seller_user_id"] != user.id:
        raise AppError("forbidden", "Only the seller can update this listing.", 403)
    patch = {k: v for k, v in b.model_dump().items() if v is not None}
    return {"status": "ok", "listing": await svc.repo.update("company_listings", listing_id, patch)}


class ListingInquiryIn(BaseModel):
    buyer_company: str = Field(min_length=2, max_length=160)
    buyer_phone: str | None = Field(None, max_length=30)
    quantity: int = Field(1, ge=1)
    fulfilment_type: str = Field("courier", pattern="^(courier|pickup)$")
    delivery_address: str | None = Field(None, max_length=400)
    message: str | None = Field(None, max_length=500)


@router.get("/listings/{listing_id}/contact")
async def get_listing_seller_contact(listing_id: str, svc: Services = Svc, user: User = Me):
    """Authorized business contact details for negotiating a surplus product (never creates an inquiry)."""
    row = await svc.repo.get("company_listings", listing_id)
    if not row or (row.get("status") != "active" and row.get("seller_user_id") != user.id):
        raise AppError("listing_not_found", "Listing not found or unavailable.", 404)
    if (row.get("visibility") or "public") != "public" and row.get("seller_user_id") != user.id:
        raise AppError("listing_not_found", "Listing not found or unavailable.", 404)

    if not row.get("allow_direct_contact", True) and row.get("seller_user_id") != user.id:
        return {
            "status": "ok",
            "listing_id": listing_id,
            "authorized": False,
            "company_name": row.get("company_name"),
            "part_name": row.get("part_name"),
            "message": "Seller has chosen not to display direct contact info publicly. Please submit a Request to Buy.",
        }

    phone = row.get("contact_phone")
    digits = norm_phone(phone, svc.settings.default_country_code) if phone else None
    neg_msg = (
        f"Hello {row.get('company_name', '')}, I saw your PartsFinder surplus listing for "
        f"{row.get('part_name')} ({row.get('condition', 'surplus')}, ₹{row.get('unit_price')}/unit, "
        f"{row.get('quantity')} available). I would like to discuss price, quantity, and product condition."
    ).strip()
    return {
        "status": "ok",
        "listing_id": listing_id,
        "authorized": True,
        "company_name": row.get("company_name"),
        "part_name": row.get("part_name"),
        "phone": phone,
        "contact_email": row.get("contact_email"),
        "business_location": row.get("address") if row.get("show_address_publicly") else None,
        "tel_url": f"tel:+{digits}" if digits else None,
        "whatsapp_link": wa.click_to_chat_link(digits, neg_msg) if digits else None,
    }


@router.post("/listings/{listing_id}/inquire", status_code=201)
async def inquire_listing(listing_id: str, b: ListingInquiryIn, svc: Services = Svc, user: User = Me):
    row = await svc.repo.get("company_listings", listing_id)
    if not row or row.get("status") != "active":
        raise AppError("listing_not_found", "Listing not found or unavailable.", 404)
    if row.get("seller_user_id") == user.id:
        raise AppError("own_listing_forbidden", "You cannot send an inquiry on your own listing.", 403)
    if (row.get("visibility") or "public") != "public":
        raise AppError("listing_not_found", "Listing not found or unavailable.", 404)
    if b.quantity > row["quantity"]:
        raise AppError("insufficient_quantity", f"Only {row['quantity']} units available.", 409)
    inq = await svc.repo.insert("listing_inquiries", {
        "listing_id": listing_id,
        "buyer_user_id": user.id,
        "seller_user_id": row.get("seller_user_id"),
        **b.model_dump(),
        "status": "pending",
    })
    if row.get("seller_user_id") and svc.messaging:
        await svc.messaging.notify(
            user_id=row["seller_user_id"],
            title=f"New Surplus Request: {row['part_name']}",
            body=f"{b.buyer_company} sent a Request to Buy {b.quantity}x {row['part_name']}.",
            kind="surplus_inquiry",
            ref_id=inq["id"],
            link_tab="sell",
            phone=row.get("contact_phone"),
            send_whatsapp=False,
        )
    return {"status": "ok", "inquiry": inq}


@router.get("/my-inquiries")
async def my_listing_inquiries(svc: Services = Svc, user: User = Me):
    my_listings = {l["id"]: l for l in await svc.repo.select("company_listings", {"seller_user_id": user.id})}
    all_inq = await svc.repo.select("listing_inquiries", order="created_at", desc=True)
    received = [{**i, "listing": my_listings[i["listing_id"]]} for i in all_inq if i["listing_id"] in my_listings]
    sent = []
    for i in all_inq:
        if i["buyer_user_id"] == user.id:
            listing = await svc.repo.get("company_listings", i["listing_id"])
            item = dict(i)
            if listing:
                item["listing"] = _public_listing_view(listing)
            sent.append(item)
    return {"status": "ok", "received": received, "sent": sent}


@router.get("/inquiries/{inquiry_id}/contact")
async def get_inquiry_seller_contact(inquiry_id: str, svc: Services = Svc, user: User = Me):
    inq = await svc.repo.get("listing_inquiries", inquiry_id)
    if not inq:
        raise AppError("inquiry_not_found", "Inquiry not found.", 404)
    if inq.get("buyer_user_id") != user.id:
        raise AppError("forbidden", "Only the buyer of this inquiry can access seller contact details.", 403)
    if inq.get("status") not in ("accepted", "completed"):
        raise AppError("contact_locked", "Seller contact details are available only after the inquiry is accepted.", 403)
    listing = await svc.repo.get("company_listings", inq["listing_id"])
    if not listing:
        raise AppError("listing_not_found", "Listing not found.", 404)
    return {
        "status": "ok",
        "inquiry_id": inquiry_id,
        "company_name": listing.get("company_name"),
        "phone": listing.get("contact_phone"),
        "address": listing.get("address"),
    }


class InquiryStatusIn(BaseModel):
    status: str = Field(pattern="^(accepted|rejected|declined|completed)$")


@router.post("/inquiries/{inquiry_id}/status")
async def update_inquiry_status(inquiry_id: str, b: InquiryStatusIn, svc: Services = Svc, user: User = Me):
    inq = await svc.repo.get("listing_inquiries", inquiry_id)
    if not inq:
        raise AppError("inquiry_not_found", "Inquiry not found.", 404)
    listing = await svc.repo.get("company_listings", inq["listing_id"])
    if not listing or listing["seller_user_id"] != user.id:
        raise AppError("forbidden", "Only the listing seller can update inquiry status.", 403)
    patch: dict = {"status": b.status}
    if b.status == "completed" and not inq.get("stock_deducted"):
        rem = max(0, listing["quantity"] - inq["quantity"])
        await svc.repo.update("company_listings", listing["id"], {
            "quantity": rem,
            "status": "sold" if rem == 0 else listing["status"],
        })
        patch["stock_deducted"] = True
    updated = await svc.repo.update("listing_inquiries", inquiry_id, patch)
    if inq.get("buyer_user_id") and svc.messaging:
        lbl = "Declined" if b.status in ("rejected", "declined") else b.status.capitalize()
        await svc.messaging.notify(
            user_id=inq["buyer_user_id"],
            title=f"Surplus Request {lbl}: {listing['part_name']}",
            body=f"{listing['company_name']} marked your request for {inq['quantity']}x {listing['part_name']} as {lbl}.",
            kind="surplus_status",
            ref_id=inquiry_id,
            link_tab="sell",
            phone=inq.get("buyer_phone"),
            send_whatsapp=False,
        )
    return {"status": "ok", "inquiry": updated}
