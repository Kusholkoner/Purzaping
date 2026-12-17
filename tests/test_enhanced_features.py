"""Tests for enhanced features: SQLite repo, local auth & role-gating, car parts search fallback,
Meta-first MessagingProvider, quote expiry & favorites, Cashfree partial/cash-on-pickup & refunds,
5-stage tracking, customer packages, CSV add/remove, and KYC verification."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import deps
from app.core.config import Settings, get_settings
from app.core.db import SqliteRepo
from app.core.geo import match_type, norm_model
from app.core.security import hash_password
from app.main import app
from tests.conftest import FakeCloud, FakeLLM, FakePlaces, FakeRoutes, FakeTwilio
from tests.test_flow import ADMIN, LOC, seed


def test_sqlite_repo_persistence_and_car_part_search(tmp_path):
    db_file = tmp_path / "test_pf.db"
    settings = Settings(
        app_env="dev",
        auth_mode="local",
        auth_secret="test-secret-12345",
        admin_api_key="admin-key",
        db_backend="sqlite",
        sqlite_db_path=str(db_file),
        gemini_api_key="",  # verify deterministic fallback works with NO Gemini key!
        google_maps_api_key="",
        enable_twilio_fallback=False,
    )
    repo1 = SqliteRepo(str(db_file))
    svc1 = deps.build_services(settings, repo=repo1, places=FakePlaces(), routes=FakeRoutes(), cloud=FakeCloud())
    app.dependency_overrides[deps.get_services] = lambda: svc1
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        c = TestClient(app)
        # Register dealership & company user
        reg_dealer = c.post("/api/v1/auth/register", json={
            "email": "dealer@auto.in", "password": "secret123", "full_name": "Dealer One",
            "phone": "+91 98765 11111", "role": "supplier",
            "company_name": "Apex Car Spares", "company_address": "Pimpri, Pune", **LOC,
        })
        assert reg_dealer.status_code == 201
        dealer_tok = reg_dealer.json()["access_token"]
        dealer_hdr = {"Authorization": f"Bearer {dealer_tok}"}

        reg_buyer = c.post("/api/v1/auth/register", json={
            "email": "buyer@corp.in", "password": "secret123", "full_name": "Buyer One",
            "phone": "+91 98765 22222", "role": "buyer",
            "company_name": "Corp Fleet Ltd", **LOC,
        })
        assert reg_buyer.status_code == 201
        buyer_tok = reg_buyer.json()["access_token"]
        buyer_hdr = {"Authorization": f"Bearer {buyer_tok}"}

        # Wrong password rejected
        bad_login = c.post("/api/v1/auth/login", json={"email": "buyer@corp.in", "password": "wrong"})
        assert bad_login.status_code == 401

        # Buyer is strictly blocked from Dealership endpoints (403)
        assert c.get("/api/v1/dealer/me", headers=buyer_hdr).status_code == 403

        # Dealership adds car brake pads & submits KYC
        shops = c.get("/api/v1/dealer/me", headers=dealer_hdr).json()["suppliers"]
        assert len(shops) == 1
        sid = shops[0]["id"]

        add_item = c.post(f"/api/v1/dealer/suppliers/{sid}/inventory", headers=dealer_hdr, json={
            "part_name": "Car Front Brake Pad Set", "model_number": "BP-101",
            "manufacturer": "Bosch", "category": "auto_parts", "quantity": 15, "unit_price": 1450, "condition": "new",
        })
        assert add_item.status_code == 201

        kyc = c.post(f"/api/v1/dealer/suppliers/{sid}/kyc", headers=dealer_hdr, json={
            "gstin": "27ABCDE1234F1Z5", "shop_license_no": "MH-2026-001",
            "phone_verified": True, "email_verified": True, "preferred_badge": "Verified Shop",
        })
        assert kyc.status_code == 200 and kyc.json()["kyc_status"] == "verified"
    finally:
        app.dependency_overrides.clear()

    # Simulate process restart with a brand new SqliteRepo instance pointing to the same DB file
    repo2 = SqliteRepo(str(db_file))
    svc2 = deps.build_services(settings, repo=repo2, places=FakePlaces(), routes=FakeRoutes(), cloud=FakeCloud())
    app.dependency_overrides[deps.get_services] = lambda: svc2
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        c2 = TestClient(app)
        login = c2.post("/api/v1/auth/login", json={"email": "buyer@corp.in", "password": "secret123"})
        assert login.status_code == 200
        buyer_hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # Car parts search with plural query ("car brake pads") without Gemini key!
        search = c2.post("/api/v1/input/text", headers=buyer_hdr, json={
            "text": "car brake pads", "location": LOC,
        })
        assert search.status_code == 200
        sups = search.json()["data"]["suppliers"]
        apex = next(x for x in sups if x["name"] == "Apex Car Spares")
        assert apex["verified_supplier"] is True
        assert apex["verification_badge"] == "Verified Shop"
        assert apex["inventory_status"] in ("verified_stock_listing", "similar_item_listed")
        assert search.json()["data"]["radius_km"] == 5.0
        assert search.json()["data"]["can_expand_radius"] is True

        # Optional expansion to 10 km works
        exp = c2.post("/api/v1/suppliers/search", headers=buyer_hdr, json={
            "session_id": search.json()["session_id"], "radius_km": 10,
        })
        assert exp.status_code == 200 and exp.json()["data"]["radius_km"] == 10.0
    finally:
        app.dependency_overrides.clear()


def test_match_type_handles_plurals_and_car_parts():
    assert match_type("", "car brake pads", norm_model("BP-101"), "Car Front Brake Pad Set", "Bosch", "auto_parts") == "similar"
    assert match_type("", "car parts", norm_model("OF-9100"), "Oil Filter Spin-On", "Mahle", "auto_parts") == "similar"
    assert match_type(norm_model("6205"), "bearing", norm_model("6205-2RS"), "Ball Bearing") == "similar"


def test_messaging_provider_meta_primary_and_twilio_optional_flag(env):
    c, svc, cloud = env
    a, _ = seed(svc)
    c.post("/api/v1/twilio/consent", json={"phone": a["phone"], "opted_in": True, "supplier_id": a["id"]})

    # Default: Meta is primary; Twilio disabled unless ENABLE_TWILIO_FALLBACK=true
    r = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = r["session_id"]

    ask = c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "auto",
        "company_name": "Fleet Corp", "contact_phone": "+91 90000 11111",
    })
    assert ask.status_code == 200
    assert ask.json()["message"]["mode"] == "cloud_api"
    assert len(cloud.sent) >= 1
    assert len(svc.comm.twilio.sent) == 0

    # If Meta unconfigured and enable_twilio_fallback=False -> falls back to click_to_chat (NEVER Twilio)
    cloud.configured = False
    r2 = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    ask2 = c.post("/api/v1/communication/ask-shop", json={
        "session_id": r2["session_id"], "supplier_id": a["id"], "mode": "auto",
        "company_name": "Fleet Corp", "contact_phone": "+91 90000 11111",
    })
    assert ask2.status_code == 200
    assert ask2.json()["message"]["mode"] == "click_to_chat"
    assert len(svc.comm.twilio.sent) == 0

    # If Meta unconfigured AND enable_twilio_fallback=True -> uses Twilio fallback
    svc.settings.enable_twilio_fallback = True
    r3 = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    ask3 = c.post("/api/v1/communication/ask-shop", json={
        "session_id": r3["session_id"], "supplier_id": a["id"], "mode": "auto",
        "company_name": "Fleet Corp", "contact_phone": "+91 90000 11111",
    })
    assert ask3.status_code == 200
    assert ask3.json()["message"]["mode"] == "twilio_sandbox"
    assert len(svc.comm.twilio.sent) == 1


def test_quotes_favorites_expiry_cash_on_pickup_tracking_and_cancel(env):
    c, svc, _ = env
    a, _ = seed(svc)

    # Search, ask shop, dealer responds -> buyer gets notification
    s = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = s["session_id"]
    c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "in_app",
        "company_name": "Auto Fleet", "contact_phone": "+91 90000 11111",
    })
    alerts = c.get(f"/api/v1/dealer/alerts?supplier_id={a['id']}", headers=ADMIN).json()["alerts"]
    resp = c.post(f"/api/v1/dealer/alerts/{alerts[0]['id']}/respond", headers=ADMIN, json={
        "availability": "in_stock", "stock_quantity": 25, "unit_price": 200,
        "shipping_cost": 100, "delivery_days": 1, "condition": "surplus",
        "ttl_hours": 36, "pickup_window": "Today 2 PM - 6 PM", "status": "quoted",
    })
    assert resp.status_code == 200
    qid = resp.json()["quotation"]["id"]

    # Buyer receives notification
    notifs = c.get("/api/v1/notifications").json()
    assert notifs["unread_count"] >= 1

    # Shortlist / favorite toggle
    fav = c.post(f"/api/v1/quotations/{qid}/favorite", json={"favorite": True}).json()
    assert fav["favorited"] is True
    assert len(c.get("/api/v1/quotations/favorites/mine").json()["favorites"]) == 1

    # Place pickup order with Cash on Pickup -> immediate confirmed order + QR pickup code + timeline
    ord_res = c.post("/api/v1/orders", json={
        "session_id": sid, "quotation_id": qid,
        "fulfilment_type": "pickup", "payment_option": "cash_on_pickup",
        "idempotency_key": "pickup-cop-001",
    })
    assert ord_res.status_code == 201
    order = ord_res.json()["order"]
    assert order["status"] == "confirmed"
    assert order["balance_due"] == 2000.0
    assert order["pickup_code"] and order["order_code"].startswith("PF-")

    # Dealer moves order to Ready for Pickup -> Completed (collects cash balance)
    st1 = c.post(f"/api/v1/dealer/orders/{order['id']}/status", headers=ADMIN, json={"stage": "ready_for_pickup"})
    assert st1.status_code == 200 and st1.json()["order"]["tracking_stage"] == "ready_for_pickup"

    tr = c.get(f"/api/v1/orders/{order['id']}/tracking").json()
    assert len(tr["status_timeline"]) >= 4
    assert tr["supplier"]["tel_url"].startswith("tel:+")

    st2 = c.post(f"/api/v1/dealer/orders/{order['id']}/status", headers=ADMIN, json={
        "stage": "completed", "mark_balance_paid": True,
    })
    assert st2.status_code == 200 and st2.json()["order"]["balance_due"] == 0.0

    # Expired quote cannot be ordered
    svc.repo.t["supplier_quotations"][qid]["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    exp_ord = c.post("/api/v1/orders", json={
        "session_id": sid, "quotation_id": qid,
        "fulfilment_type": "pickup", "payment_option": "cash_on_pickup",
        "idempotency_key": "pickup-cop-expired",
    })
    assert exp_ord.status_code == 409 and exp_ord.json()["error"]["code"] == "quote_expired"


def test_partial_payment_cancellation_and_dealer_customers_csv_remove(env):
    c, svc, _ = env
    a, _ = seed(svc)

    # Customer directory + packages + CSV add/remove
    cust = c.post(f"/api/v1/dealer/suppliers/{a['id']}/customers", headers=ADMIN, json={
        "name": "Ravi Motors", "phone": "9822011223", "vehicle_or_machine": "Tata Nexon",
    }).json()["customer"]
    pkg = c.post(f"/api/v1/dealer/suppliers/{a['id']}/packages", headers=ADMIN, json={
        "name": "Annual Service Pack", "package_type": "service", "price": 2499, "discount_pct": 15, "credits_total": 3,
    }).json()["package"]
    assign = c.post(f"/api/v1/dealer/customers/{cust['id']}/packages", headers=ADMIN, json={"package_id": pkg["id"]}).json()["assignment"]
    redeem = c.post(f"/api/v1/dealer/customer-packages/{assign['id']}/redeem", headers=ADMIN).json()["assignment"]
    assert redeem["credits_remaining"] == 2

    # CSV add & CSV remove
    csv_add = "part_name,model_number,manufacturer,quantity,unit_price\nBrake Pad,BP-99,Bosch,10,1200\n"
    r_add = c.post(f"/api/v1/dealer/suppliers/{a['id']}/inventory/import-csv?mode=add",
                   headers=ADMIN, files={"file": ("add.csv", csv_add.encode(), "text/csv")})
    assert r_add.status_code == 200 and r_add.json()["imported"] == 1

    csv_rem = "model_number\nBP-99\n"
    r_rem = c.post(f"/api/v1/dealer/suppliers/{a['id']}/inventory/import-csv?mode=remove",
                   headers=ADMIN, files={"file": ("rem.csv", csv_rem.encode(), "text/csv")})
    assert r_rem.status_code == 200 and r_rem.json()["removed"] == 1

    # Partial payment order + Cashfree webhook + cancellation refund
    s = c.post("/api/v1/input/text", json={"text": "2 pieces 6205 bearing", "location": LOC}).json()
    sid = s["session_id"]
    sel = c.post("/api/v1/communication/select", json={"session_id": sid, "supplier_ids": [a["id"]]}).json()["selected"][0]
    q = c.post("/api/v1/quotations", json={
        "session_id": sid, "selected_supplier_id": sel["id"],
        "raw_message": "In stock. SKF 6205 new, Rs 500 each, shipping Rs 100, delivery 1 days",
    }).json()["quotation"]
    ord_res = c.post("/api/v1/orders", json={
        "session_id": sid, "quotation_id": q["id"],
        "fulfilment_type": "delivery", "payment_option": "partial",
        "delivery_address": "Sector 5, Bhosari, Pune", "idempotency_key": "partial-ord-001",
    }).json()["order"]
    assert ord_res["total_amount"] == 1100.0
    assert ord_res["payable_now_amount"] == 220.0  # 20% deposit
    assert ord_res["balance_due"] == 880.0

    # Verify deposit paid
    ver = c.post(f"/api/v1/orders/{ord_res['id']}/payment/verify", headers=ADMIN, json={"amount": 220.0})
    assert ver.status_code == 200 and ver.json()["order_status"] == "partial_paid"

    # Cancel order -> free before dispatch -> full 220 refund recorded
    can = c.post(f"/api/v1/orders/{ord_res['id']}/cancel", json={"reason": "No longer needed"})
    assert can.status_code == 200
    assert can.json()["order"]["status"] == "cancelled"
    assert can.json()["order"]["refund_amount"] == 220.0


def test_meta_template_hello_world_and_dispatch_failover_and_webhook_config(env, monkeypatch):
    import asyncio
    from app.core.errors import AppError
    from app.services.whatsapp import WhatsAppCloudClient

    c, svc, cloud = env
    a, _ = seed(svc)
    c.post("/api/v1/twilio/consent", json={"phone": a["phone"], "opted_in": True, "supplier_id": a["id"]})

    # 1. hello_world template omits components and maps "en" -> "en_US"
    captured = {}

    async def fake_post(self, payload):
        captured["payload"] = payload
        return "wamid.tpl"

    monkeypatch.setattr(WhatsAppCloudClient, "_post", fake_post)
    client = WhatsAppCloudClient(Settings(whatsapp_token="tok", whatsapp_phone_number_id="123"))
    asyncio.run(client.send_template("919876543210", "hello_world", "en", ["ignored"]))
    assert captured["payload"]["template"] == {"name": "hello_world", "language": {"code": "en_US"}}

    asyncio.run(client.send_template("919876543210", "partsfinder_inquiry", "en", ["Body text"]))
    assert "components" in captured["payload"]["template"]

    # 2. Meta -> Twilio dispatch failover when Meta raises AppError and enable_twilio_fallback=True
    async def failing_send_text(to, body):
        raise AppError("whatsapp_send_failed", "WhatsApp API rejected (401) [190] Session has expired", 502)

    cloud.send_text = failing_send_text
    svc.settings.enable_twilio_fallback = True
    r = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    ask = c.post("/api/v1/communication/ask-shop", json={
        "session_id": r["session_id"], "supplier_id": a["id"], "mode": "auto",
        "company_name": "Failover Corp", "contact_phone": "+91 90000 11111",
    })
    assert ask.status_code == 200
    msg_row = svc.repo.t["whatsapp_messages"][ask.json()["message"]["id"]]
    assert msg_row["mode"] == "twilio_sandbox"
    assert len(svc.comm.twilio.sent) == 1

    # 3. Webhook config helper endpoint (admin-only)
    assert c.get("/api/v1/webhooks/config").status_code == 403
    cfg = c.get("/api/v1/webhooks/config", headers=ADMIN).json()
    assert cfg["webhooks"]["meta_whatsapp"].endswith("/api/v1/webhooks/whatsapp")
    assert cfg["webhooks"]["cashfree"].endswith("/api/v1/webhooks/cashfree")

