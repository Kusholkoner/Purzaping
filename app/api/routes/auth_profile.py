"""Login, registration, user/company profile management, saved plant locations & history."""
import uuid
import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.core.security import User, create_local_token, get_current_user, hash_password, verify_password
from app.deps import Services, get_services

router = APIRouter(prefix="/api/v1", tags=["auth_profile"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=6, max_length=128)
    full_name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(None, max_length=25)
    role: str = Field("buyer", pattern="^(buyer|supplier)$")
    company_name: str | None = Field(None, max_length=160)
    company_address: str | None = Field(None, max_length=300)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=128)


@router.post("/auth/register", status_code=201)
async def register(b: RegisterIn, svc: Services = Svc):
    s = svc.settings
    access_token = None
    password_hash = None
    if s.auth_mode == "supabase":
        try:
            async with httpx.AsyncClient(timeout=12) as c:
                admin_headers = {
                    "apikey": s.supabase_service_key,
                    "Authorization": f"Bearer {s.supabase_service_key}",
                    "Content-Type": "application/json",
                }
                r = await c.post(
                    f"{s.supabase_url}/auth/v1/admin/users",
                    headers=admin_headers,
                    json={
                        "email": b.email,
                        "password": b.password,
                        "email_confirm": True,
                        "user_metadata": {"full_name": b.full_name, "role": b.role},
                    },
                )
                if r.status_code >= 400:
                    err_j = r.json() if "application/json" in r.headers.get("content-type", "") else {}
                    msg = err_j.get("msg") or err_j.get("message") or err_j.get("error_description") or "Registration failed."
                    raise AppError("auth_register_failed", msg, 400)
                uid = r.json().get("id")
                tok_r = await c.post(
                    f"{s.supabase_url}/auth/v1/token?grant_type=password",
                    headers={"apikey": s.supabase_service_key, "Content-Type": "application/json"},
                    json={"email": b.email, "password": b.password},
                )
                if tok_r.status_code == 200:
                    access_token = tok_r.json().get("access_token")
        except httpx.TransportError as exc:
            raise AppError("auth_unavailable", "Supabase Auth unreachable.", 503) from exc
    else:
        existing = [u for u in await svc.repo.select("users") if (u.get("email") or "").lower() == b.email.lower()]
        if existing:
            raise AppError("email_exists", "An account with this email already exists.", 409)
        uid = str(uuid.uuid4())
        password_hash = hash_password(b.password)
        access_token = create_local_token(uid, b.email, b.role, s) if s.auth_mode == "local" else uid

    company = None
    if b.company_name:
        company = await svc.repo.insert("companies", {"name": b.company_name, "address": b.company_address})

    user_payload = {
        "id": uid,
        "company_id": company["id"] if company else None,
        "full_name": b.full_name,
        "phone": b.phone,
        "role": b.role,
    }
    if s.auth_mode != "supabase":
        user_payload["email"] = b.email.lower()
        user_payload["password_hash"] = password_hash
    user_row = await svc.repo.upsert("users", user_payload, "id")

    if b.lat is not None and b.lng is not None:
        await svc.repo.insert("user_locations", {
            "user_id": uid,
            "label": b.company_name or "Primary Location",
            "lat": b.lat,
            "lng": b.lng,
        })

    if b.role == "supplier" and b.company_name:
        await svc.repo.insert("suppliers", {
            "owner_user_id": uid,
            "name": b.company_name,
            "supplier_type": "dealer",
            "phone": b.phone,
            "email": b.email.lower(),
            "address": b.company_address,
            "lat": b.lat if b.lat is not None else 18.6298,
            "lng": b.lng if b.lng is not None else 73.7997,
            "source": "registered",
            "verified": False,
            "kyc_status": "unverified",
            "active": True,
            "offers_delivery": True,
            "default_delivery_fee": 150.0,
            "pickup_window_text": "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": True,
            "partial_payment_pct": s.default_partial_payment_pct,
            "cancellation_policy": "free_before_dispatch",
            "cancellation_fee_pct": 0.0,
            "refund_window_hours": 48,
        })

    safe_user = {k: v for k, v in user_row.items() if k != "password_hash"}
    return {
        "status": "ok",
        "auth_mode": s.auth_mode,
        "access_token": access_token,
        "dev_user_id": uid if s.auth_mode == "disabled" else None,
        "user": safe_user,
        "company": company,
    }


@router.post("/auth/login")
async def login(b: LoginIn, svc: Services = Svc):
    s = svc.settings
    if s.auth_mode == "supabase":
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(
                    f"{s.supabase_url}/auth/v1/token?grant_type=password",
                    headers={"apikey": s.supabase_service_key, "Content-Type": "application/json"},
                    json={"email": b.email, "password": b.password},
                )
            if r.status_code >= 400:
                raise AppError("invalid_credentials", "Invalid email or password.", 401)
            j = r.json()
            uid = j["user"]["id"]
            token = j["access_token"]
        except httpx.TransportError as exc:
            raise AppError("auth_unavailable", "Supabase Auth unreachable.", 503) from exc
    else:
        matches = [u for u in await svc.repo.select("users") if (u.get("email") or "").lower() == b.email.lower()]
        if not matches:
            raise AppError("invalid_credentials", "Invalid email or password.", 401)
        user_match = matches[0]
        if s.auth_mode == "local" and not verify_password(b.password, user_match.get("password_hash")):
            raise AppError("invalid_credentials", "Invalid email or password.", 401)
        uid = user_match["id"]
        token = create_local_token(uid, user_match.get("email"), user_match.get("role") or "buyer", s) if s.auth_mode == "local" else uid

    user_row = await svc.repo.get("users", uid)
    company = await svc.repo.get("companies", user_row["company_id"]) if (user_row and user_row.get("company_id")) else None
    safe_user = {k: v for k, v in (user_row or {}).items() if k != "password_hash"}
    return {
        "status": "ok",
        "auth_mode": s.auth_mode,
        "access_token": token,
        "dev_user_id": uid if s.auth_mode == "disabled" else None,
        "user": safe_user,
        "company": company,
    }


@router.get("/profile")
async def get_profile(svc: Services = Svc, user: User = Me):
    profile = await svc.repo.get("users", user.id)
    if not profile:
        profile = await svc.repo.insert("users", {
            "id": user.id, "full_name": "Company User", "phone": "", "role": "buyer"
        })
    company = await svc.repo.get("companies", profile["company_id"]) if profile.get("company_id") else None
    locations = await svc.repo.select("user_locations", {"user_id": user.id}, order="created_at", desc=True)
    my_suppliers = await svc.repo.select("suppliers", {"owner_user_id": user.id})
    safe_profile = {k: v for k, v in profile.items() if k != "password_hash"}
    return {
        "status": "ok",
        "user": {**safe_profile, "email": user.email or profile.get("email")},
        "company": company,
        "locations": locations,
        "owned_suppliers": my_suppliers,
    }


class ProfilePatchIn(BaseModel):
    full_name: str | None = Field(None, min_length=2, max_length=120)
    phone: str | None = Field(None, max_length=25)
    company_name: str | None = Field(None, max_length=160)
    company_address: str | None = Field(None, max_length=300)


@router.put("/profile")
async def update_profile(b: ProfilePatchIn, svc: Services = Svc, user: User = Me):
    existing = await svc.repo.get("users", user.id)
    company_id = existing.get("company_id") if existing else None
    if b.company_name:
        if company_id:
            await svc.repo.update("companies", company_id, {
                "name": b.company_name,
                **({"address": b.company_address} if b.company_address is not None else {}),
            })
        else:
            comp = await svc.repo.insert("companies", {"name": b.company_name, "address": b.company_address})
            company_id = comp["id"]

    patch = {k: v for k, v in b.model_dump(exclude={"company_name", "company_address"}).items() if v is not None}
    if company_id:
        patch["company_id"] = company_id
    if existing:
        updated = await svc.repo.update("users", user.id, patch)
    else:
        updated = await svc.repo.insert("users", {"id": user.id, "role": "buyer", **patch})
    company = await svc.repo.get("companies", updated["company_id"]) if updated.get("company_id") else None
    safe_user = {k: v for k, v in updated.items() if k != "password_hash"}
    return {"status": "ok", "user": safe_user, "company": company}


class SaveLocationIn(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


@router.post("/profile/locations", status_code=201)
async def add_location(b: SaveLocationIn, svc: Services = Svc, user: User = Me):
    if not await svc.repo.get("users", user.id):
        await svc.repo.insert("users", {"id": user.id, "role": "buyer"})
    loc = await svc.repo.insert("user_locations", {"user_id": user.id, **b.model_dump()})
    return {"status": "ok", "location": loc}


@router.get("/profile/sessions")
async def my_sessions(svc: Services = Svc, user: User = Me):
    rows = await svc.repo.select("search_sessions", {"user_id": user.id}, order="created_at", desc=True, limit=30)
    return {"status": "ok", "sessions": rows}


@router.get("/profile/orders")
async def my_orders(svc: Services = Svc, user: User = Me):
    sessions = {s["id"]: s for s in await svc.repo.select("search_sessions", {"user_id": user.id})}
    all_orders = await svc.repo.select("orders", order="created_at", desc=True)
    mine = [o for o in all_orders if o["session_id"] in sessions]
    return {"status": "ok", "orders": mine}
