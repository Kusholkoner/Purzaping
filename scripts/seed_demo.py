"""Seeds initial car-parts & spare-parts shops, warehouse inventory, consents & surplus listings.
Run:  python -m scripts.seed_demo
Uses Supabase when configured, otherwise persistent local SQLite (partsfinder.db) or memory."""
import asyncio

from app.core.config import get_settings
from app.core.db import InMemoryRepo, SqliteRepo, SupabaseRepo
from app.core.geo import norm_model, norm_phone
from app.core.security import hash_password

SUPPLIERS = [
    ("Apex Auto & Car Spares Center", "dealer", "+91 98765 00005", "Nashik Phata Road, Pimpri, Pune",
     18.6248, 73.8147, True, False, None,
     "Genuine car parts: brake pads, oil filters, spark plugs, clutch kits, headlights & batteries.",
     [("Car Front Brake Pad Set", "BP-0986AB1", "Bosch", "auto_parts", 22, 1450.0),
      ("Car Oil Filter Spin-On", "OF-9100", "Mahle", "auto_parts", 35, 320.0),
      ("Iridium Spark Plug Set (4 pcs)", "NGK-CR8E", "NGK", "auto_parts", 18, 960.0),
      ("Car Headlight Bulb H4 12V", "H4-60/55W", "Philips", "auto_parts", 45, 280.0),
      ("Clutch Plate & Pressure Kit", "CK-215MM", "Valeo", "auto_parts", 6, 4850.0)]),
    ("Shree Bearing & Transmission House", "dealer", "+91 98765 00001", "Plot B-12, Bhosari MIDC, Pune",
     18.6398, 73.8497, True, True, "Same-day bearing dispatch across Pune MIDC",
     "Industrial bearings, wheel hub bearings, V-belts, and oil seals.",
     [("Ball Bearing 6205-2RS", "6205-2RS", "SKF", "bearing", 40, 150.0),
      ("Ball Bearing 6204 ZZ", "6204-ZZ", "FAG", "bearing", 25, 120.0),
      ("V Belt A-52", "A-52", "Fenner", "belt", 60, 180.0)]),
    ("Patil Industrial & Auto Traders", "dealer", "+91 98765 00002", "Chikhali Road, Pimpri, Pune",
     18.6298, 73.8097, True, True, "24x7 Breakdown Spares Support",
     "Electrical contactors, bearings, and car alternator / starter motors.",
     [("Contactor 25A 220V", "LC1D25", "Schneider", "electrical", 12, 1450.0),
      ("Deep Groove Bearing 6205", "6205", "NBC", "bearing", 18, 95.0),
      ("Car Alternator 12V 90A", "ALT-12V90", "Denso", "auto_parts", 4, 6200.0)]),
    ("Om Engineering & Auto Garage", "repair_shop", "+91 98765 00003", "Sector 10, Chinchwad, Pune",
     18.6448, 73.7897, False, False, None,
     "Car wipers, oil seals, radiators, and induction motors.",
     [("Induction Motor 3HP", "3HP-1440", "Crompton", "motor", 3, 14500.0),
      ("Oil Seal 25x52x10", "25X52X10", "SKF", "seal", 30, 85.0),
      ("Car Wiper Blade Pair 22/16", "WB-2216", "Bosch", "auto_parts", 20, 540.0)]),
    ("Kalyani Precision Surplus", "factory", "+91 98765 00004", "MIDC Talawade, Pune",
     18.6598, 73.8397, True, False, None,
     "Surplus car batteries, fasteners, and pneumatic valves.",
     [("Hex Bolt M12x60 SS304", "M12X60", "Unbrako", "fastener", 500, 12.0),
      ("Pneumatic Solenoid Valve 5/2", "4V210-08", "SMC", "pneumatic", 10, 890.0),
      ("Car Battery 12V 35Ah DIN", "EX-35DIN", "Exide", "auto_parts", 8, 4100.0)]),
]


async def main():
    s = get_settings()
    backend = (s.db_backend or "auto").lower()
    if backend == "memory":
        repo = InMemoryRepo(s.local_state_file or None)
    elif backend in ("supabase", "auto") and s.supabase_url and s.supabase_service_key and backend != "sqlite":
        repo = SupabaseRepo(s.supabase_url, s.supabase_service_key)
    else:
        repo = SqliteRepo(s.sqlite_db_path or "partsfinder.db")

    # Seed starter accounts (Company User & Dealership) for quick sign-in in local auth mode
    dealer_user = None
    for email, pwd, name, role, phone in [
        ("buyer@company.in", "buyer123", "Rajesh Kulkarni", "buyer", "+91 90000 11111"),
        ("dealer@apexauto.in", "dealer123", "Suresh Patil", "supplier", "+91 98765 00005"),
    ]:
        existing_u = [u for u in await repo.select("users") if (u.get("email") or "").lower() == email]
        if existing_u:
            if role == "supplier":
                dealer_user = existing_u[0]
            continue
        comp = await repo.insert("companies", {
            "name": "Apex Auto & Car Spares Center" if role == "supplier" else "Bharat Precision Mfg Pvt Ltd",
            "address": "Bhosari MIDC, Pune",
        })
        u = await repo.insert("users", {
            "email": email,
            "password_hash": hash_password(pwd),
            "full_name": name,
            "phone": phone,
            "role": role,
            "company_id": comp["id"],
        })
        if role == "supplier":
            dealer_user = u

    existing_sups = await repo.select("suppliers", {"source": "registered"})
    if existing_sups:
        print(f"Database already has {len(existing_sups)} registered shops; skipping duplicate shop seed.")
        return

    for idx, (name, typ, phone, addr, lat, lng, verified, sponsored, headline, desc, items) in enumerate(SUPPLIERS):
        sup = await repo.insert("suppliers", {
            "owner_user_id": dealer_user["id"] if (dealer_user and idx < 2) else None,
            "name": name, "supplier_type": typ, "phone": phone, "address": addr,
            "lat": lat, "lng": lng, "verified": verified,
            "kyc_status": "verified" if verified else "unverified",
            "verification_badge": "Verified Shop" if verified else None,
            "description": desc, "source": "registered", "active": True,
            "whatsapp_opt_in": True, "is_sponsored": sponsored, "ad_headline": headline,
            "rating": 4.7 if verified else 4.1, "review_count": 32 if verified else 9,
            "offers_delivery": True, "default_delivery_fee": 120.0,
            "pickup_window_text": "Mon–Sat, 9:30 AM – 7:00 PM",
            "accepts_cash_on_pickup": True, "partial_payment_pct": 20.0,
            "cancellation_policy": "free_before_dispatch", "cancellation_fee_pct": 0.0,
            "refund_window_hours": 48,
        })
        p_norm = norm_phone(phone, s.default_country_code)
        if p_norm:
            await repo.upsert("supplier_consents", {
                "phone": p_norm, "supplier_id": sup["id"], "opted_in": True, "source": "seed",
            }, "phone")
        if sponsored and headline:
            await repo.insert("dealer_campaigns", {
                "supplier_id": sup["id"], "headline": headline, "target_categories": ["bearing", "electrical", "auto_parts"],
                "radius_km": 5, "budget_inr": 2500, "active": True,
            })
        for part, model, brand, cat, qty, price in items:
            await repo.insert("supplier_inventory", {
                "supplier_id": sup["id"], "part_name": part, "model_number": model or None,
                "normalized_model": norm_model(model), "manufacturer": brand, "category": cat,
                "quantity": qty, "unit_price": price, "condition": "new", "source": "seed",
            })
        print(f"seeded {name}: {len(items)} items")

    await repo.insert("company_listings", {
        "seller_user_id": dealer_user["id"] if dealer_user else "00000000-0000-0000-0000-000000000001",
        "company_name": "Bharat Precision Auto Pvt Ltd",
        "contact_phone": "+91 98220 55443", "part_name": "Car Turbocharger Assembly 1.5D",
        "model_number": "TB-15D-OEM", "normalized_model": norm_model("TB-15D-OEM"),
        "manufacturer": "Garrett", "category": "auto_parts", "condition": "used",
        "quantity": 2, "unit_price": 12500.0, "currency": "INR",
        "description": "Surplus tested OEM assembly from fleet overhaul.",
        "lat": 18.634, "lng": 73.818, "address": "Bhosari Sector 7, Pune", "status": "active",
    })

    if isinstance(repo, SqliteRepo):
        print(f"done (persisted to SQLite {s.sqlite_db_path})")
    elif isinstance(repo, InMemoryRepo):
        print("done (local memory repo)")
    else:
        print("done (persisted to Supabase)")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        print(f"Seed failed: {type(exc).__name__}: {exc}")
        raise SystemExit(1)
