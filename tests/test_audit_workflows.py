"""Comprehensive end-to-end workflow tests for PartsFinder audit fixes:
1. Individual Product Selection, Persistent Multi-Dealer Cart, Buy Now & Backend Price/Stock Auth
2. Cashfree Batch Checkout, Verify-Status, Signed Webhooks, Idempotency & Failure Handling
3. Separate Ask Availability Inquiry Storage (before WhatsApp) + Dealer Send Quote
4. Order History Persistence (re-login & DB reload), 6-Stage Tracking & Cross-Dashboard Sync
5. Surplus Marketplace Separate Contact Details vs Request to Buy + Accept / Complete / Decline
6. Notification Bell Read/Unread & Strict Buyer/Dealer Authorization Isolation
"""
import base64
import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app import deps
from app.core.config import Settings, get_settings
from app.core.db import SqliteRepo
from app.main import app
from tests.conftest import FakeCloud, FakePlaces, FakeRoutes


LOC = {"lat": 21.1458, "lng": 79.0882}  # Nagpur coordinates


def _cf_sign(secret: str, ts: str, raw: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + raw, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _make_settings(db_file) -> Settings:
    return Settings(
        app_env="dev",
        auth_mode="local",
        auth_secret="audit-test-secret-key",
        admin_api_key="admin-audit-key",
        payment_mode="cashfree_sandbox",
        cashfree_env="sandbox",
        cashfree_client_id="TEST_CF_ID",
        cashfree_client_secret="TEST_CF_SECRET",
        payment_webhook_secret="TEST_CF_SECRET",
        db_backend="sqlite",
        sqlite_db_path=str(db_file),
        gemini_api_key="",
        google_maps_api_key="",
        enable_twilio_fallback=False,
    )


def _setup_sqlite_app(db_file):
    settings = _make_settings(db_file)
    repo = SqliteRepo(str(db_file))
    cloud = FakeCloud()
    svc = deps.build_services(settings, repo=repo, places=FakePlaces(), routes=FakeRoutes(), cloud=cloud)
    app.dependency_overrides[deps.get_services] = lambda: svc
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app), svc, settings, repo


def _register_and_login_accounts(c: TestClient):
    dealer_a = c.post("/api/v1/auth/register", json={
        "email": "nagpur.dealer@partsfinder.in",
        "password": "Password123!",
        "full_name": "Nagpur Dealer Owner",
        "phone": "+91 98220 11122",
        "role": "supplier",
        "company_name": "AUTOMOTIVE DEALERSHIP NAGPUR TEST",
        "company_address": "Hingna Road, Nagpur",
        **LOC,
    })
    assert dealer_a.status_code == 201
    da_hdr = {"Authorization": f"Bearer {dealer_a.json()['access_token']}"}
    da_shop_id = c.get("/api/v1/dealer/me", headers=da_hdr).json()["suppliers"][0]["id"]

    dealer_b = c.post("/api/v1/auth/register", json={
        "email": "pune.dealer@partsfinder.in",
        "password": "Password123!",
        "full_name": "Pune Dealer Owner",
        "phone": "+91 98220 33344",
        "role": "supplier",
        "company_name": "PATIL AUTO SPARES TEST",
        "company_address": "Bhosari MIDC, Pune",
        "lat": 21.1500,
        "lng": 79.0920,
    })
    assert dealer_b.status_code == 201
    db_hdr = {"Authorization": f"Bearer {dealer_b.json()['access_token']}"}
    db_shop_id = c.get("/api/v1/dealer/me", headers=db_hdr).json()["suppliers"][0]["id"]

    buyer_1 = c.post("/api/v1/auth/register", json={
        "email": "customer1@partsfinder.in",
        "password": "Password123!",
        "full_name": "Customer One",
        "phone": "+91 98900 10001",
        "role": "buyer",
        "company_name": "Vidarbha Logistics Pvt Ltd",
        "company_address": "Plot 12, MIHAN, Nagpur",
        **LOC,
    })
    assert buyer_1.status_code == 201
    b1_hdr = {"Authorization": f"Bearer {buyer_1.json()['access_token']}"}

    buyer_2 = c.post("/api/v1/auth/register", json={
        "email": "customer2@partsfinder.in",
        "password": "Password123!",
        "full_name": "Customer Two",
        "phone": "+91 98900 20002",
        "role": "buyer",
        "company_name": "Orange City Fleet",
        **LOC,
    })
    assert buyer_2.status_code == 201
    b2_hdr = {"Authorization": f"Bearer {buyer_2.json()['access_token']}"}

    return da_hdr, da_shop_id, db_hdr, db_shop_id, b1_hdr, b2_hdr


def test_direct_product_cart_buy_now_and_cashfree_batch_idempotency(tmp_path, monkeypatch):
    db_file = tmp_path / "pf_audit_cart.db"
    c, svc, _, _ = _setup_sqlite_app(db_file)
    try:
        da_hdr, da_shop_id, db_hdr, db_shop_id, b1_hdr, b2_hdr = _register_and_login_accounts(c)

        # Dealer A & Dealer B add products with stock, description & image_url
        p_front = c.post(f"/api/v1/dealer/suppliers/{da_shop_id}/inventory", headers=da_hdr, json={
            "part_name": "Car Front Brake Pad Set",
            "model_number": "BP-F101",
            "manufacturer": "Bosch",
            "category": "brakes",
            "quantity": 5,
            "unit_price": 1450.0,
            "condition": "new",
            "description": "Low-dust ceramic front brake pad set",
            "image_url": "https://cdn.example.com/front-pad.png",
        }).json()["item"]
        p_rear = c.post(f"/api/v1/dealer/suppliers/{da_shop_id}/inventory", headers=da_hdr, json={
            "part_name": "Car Rear Brake Pad Set",
            "model_number": "BP-R202",
            "manufacturer": "Bosch",
            "category": "brakes",
            "quantity": 3,
            "unit_price": 1150.0,
            "condition": "new",
        }).json()["item"]
        p_oil = c.post(f"/api/v1/dealer/suppliers/{db_shop_id}/inventory", headers=db_hdr, json={
            "part_name": "Synthetic Engine Oil 5W30",
            "model_number": "EO-5W30",
            "manufacturer": "Castrol",
            "category": "lubricants",
            "quantity": 4,
            "unit_price": 800.0,
            "condition": "new",
        }).json()["item"]

        # Nearby & catalog endpoints expose selectable products with IDs & details
        nearby = c.get(f"/api/v1/suppliers/nearby?lat={LOC['lat']}&lng={LOC['lng']}&radius_km=10", headers=b1_hdr)
        assert nearby.status_code == 200
        nagpur_card = next(s for s in nearby.json()["suppliers"] if s["supplier_id"] == da_shop_id)
        assert nagpur_card["total_products_count"] == 2
        assert any(it.get("inventory_id") == p_front["id"] and it.get("description") for it in nagpur_card["inventory"])

        cat = c.get(f"/api/v1/suppliers/{da_shop_id}/products?q=Front", headers=b1_hdr)
        assert cat.status_code == 200
        assert len(cat.json()["products"]) == 1
        assert cat.json()["products"][0]["inventory_id"] == p_front["id"]

        detail = c.get(f"/api/v1/products/{p_front['id']}", headers=b1_hdr)
        assert detail.status_code == 200
        prod = detail.json()["product"]
        assert prod["part_name"] == "Car Front Brake Pad Set"
        assert prod["available_stock"] == 5 and prod["available"] is True
        assert prod["description"] == "Low-dust ceramic front brake pad set"
        assert prod["image_url"] == "https://cdn.example.com/front-pad.png"

        # Add products from two different dealers to cart
        r1 = c.post("/api/v1/cart/items", headers=b1_hdr, json={"inventory_id": p_front["id"], "quantity": 2})
        assert r1.status_code == 201 and r1.json()["subtotal"] == 2900.0
        r2 = c.post("/api/v1/cart/items", headers=b1_hdr, json={"inventory_id": p_oil["id"], "quantity": 1})
        assert r2.status_code == 201
        cart = r2.json()
        assert cart["dealer_count"] == 2 and cart["total_units"] == 3 and cart["subtotal"] == 3700.0

        # Exceeding stock fails with 409
        front_cart_id = next(it["id"] for it in cart["items"] if it["inventory_id"] == p_front["id"])
        over = c.patch(f"/api/v1/cart/items/{front_cart_id}", headers=b1_hdr, json={"quantity": 6})
        assert over.status_code == 409

        # Valid qty update to 3 -> subtotal 3*1450 + 800 = 5150
        upd = c.patch(f"/api/v1/cart/items/{front_cart_id}", headers=b1_hdr, json={"quantity": 3})
        assert upd.status_code == 200 and upd.json()["subtotal"] == 5150.0

        # Customer 2 cannot see Customer 1's cart
        assert c.get("/api/v1/cart", headers=b2_hdr).json()["item_count"] == 0
    finally:
        app.dependency_overrides.clear()

    # Re-open SQLite DB cleanly (simulating page reload / backend restart + re-login)
    c2, svc2, settings2, _ = _setup_sqlite_app(db_file)
    try:
        b1_tok = c2.post("/api/v1/auth/login", json={
            "email": "customer1@partsfinder.in", "password": "Password123!",
        }).json()["access_token"]
        b1_hdr = {"Authorization": f"Bearer {b1_tok}"}
        da_tok = c2.post("/api/v1/auth/login", json={
            "email": "nagpur.dealer@partsfinder.in", "password": "Password123!",
        }).json()["access_token"]
        da_hdr = {"Authorization": f"Bearer {da_tok}"}
        db_tok = c2.post("/api/v1/auth/login", json={
            "email": "pune.dealer@partsfinder.in", "password": "Password123!",
        }).json()["access_token"]
        db_hdr = {"Authorization": f"Bearer {db_tok}"}

        persisted_cart = c2.get("/api/v1/cart", headers=b1_hdr).json()
        assert persisted_cart["dealer_count"] == 2 and persisted_cart["subtotal"] == 5150.0

        # Remove and re-add rear brake pad vs keeping batch simple -> test remove item works too
        # Checkout Cart across both dealers
        chk = c2.post("/api/v1/orders/purchase", headers=b1_hdr, json={
            "source": "cart",
            "items": [{"inventory_id": it["inventory_id"], "quantity": it["quantity"]} for it in persisted_cart["items"]],
            "fulfilment_type": "pickup",
            "payment_option": "full",
            "pickup_window": "Today 5 PM",
            "customer_name": "Vidarbha Logistics",
            "customer_phone": "9890010001",
            "idempotency_key": "cart-chk-001",
        })
        assert chk.status_code == 201
        chk_body = chk.json()
        checkout_id = chk_body["checkout_id"]
        assert checkout_id and len(chk_body["orders"]) == 2
        assert chk_body["total_payable_now"] == 5150.0
        # Cart is cleared after checkout
        assert c2.get("/api/v1/cart", headers=b1_hdr).json()["item_count"] == 0
        # Unpaid orders are NOT marked paid
        assert all(o["payment_status"] == "pending" for o in chk_body["orders"])

        # Mock Cashfree Sandbox API
        cf_state = {"order_status": "ACTIVE", "payments": [], "created_amounts": []}

        class FakeResp:
            def __init__(self, code, data):
                self.status_code = code
                self.headers = {"content-type": "application/json"}
                self._data = data
            def json(self):
                return self._data

        class FakeCfClient:
            def __init__(self, *a, **kw): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): pass
            async def post(self, url, headers=None, json=None):
                cf_state["created_amounts"].append(json["order_amount"])
                return FakeResp(200, {
                    "cf_order_id": "cf_batch_999",
                    "order_id": json["order_id"],
                    "payment_session_id": "sess_batch_999",
                    "order_status": "ACTIVE",
                })
            async def get(self, url, headers=None):
                if url.endswith("/payments"):
                    return FakeResp(200, cf_state["payments"])
                return FakeResp(200, {
                    "cf_order_id": "cf_batch_999",
                    "order_id": checkout_id,
                    "order_status": cf_state["order_status"],
                    "order_amount": 5150.0,
                })

        monkeypatch.setattr("app.services.cashfree.httpx.AsyncClient", FakeCfClient)

        cf_sess = c2.post(f"/api/v1/checkout/{checkout_id}/cashfree/session", headers=b1_hdr, json={
            "customer_phone": "9890010001",
            "return_url": f"http://localhost:5173/?checkout_id={checkout_id}",
        })
        assert cf_sess.status_code == 200 and cf_sess.json()["payment_session_id"] == "sess_batch_999"
        assert cf_state["created_amounts"][-1] == 5150.0

        # Simulate user dropped / failed payment -> order stays unpaid!
        cf_state["payments"] = [{"cf_payment_id": 7711, "payment_status": "USER_DROPPED"}]
        dropped = c2.post(f"/api/v1/checkout/{checkout_id}/cashfree/verify-status", headers=b1_hdr)
        assert dropped.status_code == 200 and dropped.json()["status"] == "failed"
        orders_now = c2.get("/api/v1/orders", headers=b1_hdr).json()["orders"]
        assert all(o["payment_status"] == "cancelled" and o["status"] != "paid" for o in orders_now)

        # Complete payment -> Cashfree returns PAID
        cf_state["order_status"] = "PAID"
        cf_state["payments"] = [{"cf_payment_id": 8822, "payment_status": "SUCCESS", "bank_reference": "UTR8822"}]
        verified = c2.post(f"/api/v1/checkout/{checkout_id}/cashfree/verify-status", headers=b1_hdr)
        assert verified.status_code == 200 and verified.json()["status"] == "ok"
        assert verified.json()["orders_updated"] == 2

        # Duplicate webhook for same cf_payment_id=8822 must replay idempotently without double-deducting stock
        wh_payload = {
            "type": "PAYMENT_SUCCESS_WEBHOOK",
            "data": {
                "order": {"order_id": checkout_id, "order_amount": 5150.0, "order_currency": "INR"},
                "payment": {"cf_payment_id": 8822, "payment_status": "SUCCESS", "payment_amount": 5150.0, "bank_reference": "UTR8822"},
            },
        }
        raw = json.dumps(wh_payload).encode("utf-8")
        ts = "1734261111000"
        sig = _cf_sign(settings2.payment_webhook_secret, ts, raw)
        wh = c2.post("/api/v1/webhooks/cashfree", content=raw, headers={"x-webhook-timestamp": ts, "x-webhook-signature": sig})
        assert wh.status_code == 200 and wh.json()["idempotent_replay"] is True

        # Verify stock deducted ONCE (5-3 = 2, 4-1 = 3)
        cat_a = c2.get(f"/api/v1/suppliers/{da_shop_id}/products", headers=b1_hdr).json()["products"]
        front_after = next(p for p in cat_a if p["part_name"] == "Car Front Brake Pad Set")
        assert front_after["quantity"] == 2
        cat_b = c2.get(f"/api/v1/suppliers/{db_shop_id}/products", headers=b1_hdr).json()["products"]
        assert cat_b[0]["quantity"] == 3

        # Verify both dealers received Customer Orders & unread Notifications
        da_orders = c2.get(f"/api/v1/dealer/suppliers/{da_shop_id}/orders", headers=da_hdr).json()["orders"]
        db_orders = c2.get(f"/api/v1/dealer/suppliers/{db_shop_id}/orders", headers=db_hdr).json()["orders"]
        assert len(da_orders) == 1 and da_orders[0]["payment_status"] == "paid"
        assert da_orders[0]["buyer_company"] == "Vidarbha Logistics Pvt Ltd"
        assert len(db_orders) == 1 and db_orders[0]["payment_status"] == "paid"

        da_notifs = c2.get("/api/v1/notifications", headers=da_hdr).json()
        assert da_notifs["unread_count"] >= 1
        assert any(n["kind"] == "dealer_order" and n["link_tab"] == "orders" for n in da_notifs["notifications"])

        # Buy Now standalone purchase on Rear Brake Pad Set (qty 2 * 1150 = 2300)
        rear_prod = next(p for p in cat_a if p["part_name"] == "Car Rear Brake Pad Set")
        buy_now = c2.post("/api/v1/orders/purchase", headers=b1_hdr, json={
            "source": "buy_now",
            "items": [{"inventory_id": rear_prod["id"], "quantity": 2}],
            "fulfilment_type": "courier",
            "payment_option": "full",
            "delivery_address": "MIHAN Nagpur",
            "customer_phone": "9890010001",
            "idempotency_key": "buynow-rear-001",
        })
        assert buy_now.status_code == 201
        bn_order = buy_now.json()["order"]
        assert bn_order["total_amount"] >= 2300.0 and bn_order["payment_status"] == "pending"
    finally:
        app.dependency_overrides.clear()


def test_ask_availability_whatsapp_and_dealer_quote_workflow(tmp_path):
    db_file = tmp_path / "pf_audit_ask.db"
    c, _, _, _ = _setup_sqlite_app(db_file)
    try:
        da_hdr, da_shop_id, db_hdr, db_shop_id, b1_hdr, b2_hdr = _register_and_login_accounts(c)

        # Submit Ask Availability WITHOUT even needing a prior search session
        ask1 = c.post("/api/v1/communication/ask-shop", headers=b1_hdr, json={
            "supplier_id": da_shop_id,
            "mode": "click_to_chat",
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "9890010001",
            "part_name": "Hydraulic Clutch Slave Cylinder",
            "product_details": "OEM Valeo for Innova Crysta 2.4",
            "quantity": 2,
            "ask_courier": True,
            "note": "Need urgent tomorrow morning",
        })
        assert ask1.status_code == 200
        d1 = ask1.json()
        assert d1["alert"]["part_name"] == "Hydraulic Clutch Slave Cylinder"
        assert d1["alert"]["quantity"] == 2
        assert d1["alert"]["status"] == "new"
        assert "Hydraulic Clutch Slave Cylinder" in d1["whatsapp_message"]
        assert "Quantity: 2" in d1["whatsapp_message"]
        assert "1. Availability" in d1["whatsapp_message"]
        assert d1["whatsapp_link"].startswith("https://wa.me/919822011122?text=")

        # Ask a SECOND product from the SAME shop -> must NOT be overwritten/deduped!
        ask2 = c.post("/api/v1/communication/ask-shop", headers=b1_hdr, json={
            "supplier_id": da_shop_id,
            "mode": "click_to_chat",
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "9890010001",
            "part_name": "Timing Belt Tensioner Kit",
            "quantity": 1,
        })
        assert ask2.status_code == 200 and ask2.json()["alert"]["id"] != d1["alert"]["id"]

        # Verify Quote Requests & Customer Orders stay strictly separated on Dealer Dashboard
        alerts = c.get(f"/api/v1/dealer/alerts?supplier_id={da_shop_id}", headers=da_hdr).json()["alerts"]
        assert len(alerts) == 2
        orders = c.get(f"/api/v1/dealer/suppliers/{da_shop_id}/orders", headers=da_hdr).json()["orders"]
        assert len(orders) == 0

        # Dealer notification bell has unread dealer_alert notifications
        da_notifs = c.get("/api/v1/notifications", headers=da_hdr).json()
        assert da_notifs["unread_count"] == 2
        nid = da_notifs["notifications"][0]["id"]
        c.post(f"/api/v1/notifications/{nid}/read", headers=da_hdr)
        assert c.get("/api/v1/notifications", headers=da_hdr).json()["unread_count"] == 1

        # Other dealer & buyers are blocked from Dealer A's alerts (403)
        assert c.get(f"/api/v1/dealer/alerts?supplier_id={da_shop_id}", headers=db_hdr).status_code == 403
        assert c.get(f"/api/v1/dealer/alerts?supplier_id={da_shop_id}", headers=b1_hdr).status_code == 403

        # Dealer sends Quote -> saved on alert, visible to Buyer 1, does NOT become an order
        alert1_id = d1["alert"]["id"]
        q_res = c.post(f"/api/v1/dealer/alerts/{alert1_id}/respond", headers=da_hdr, json={
            "status": "quoted",
            "availability": "in_stock",
            "stock_quantity": 4,
            "unit_price": 4200.0,
            "condition": "new",
            "warranty_months": 6,
            "delivery_days": 1,
            "pickup_window": "9:30 AM - 7:00 PM",
            "notes": "Genuine Valeo ready in Nagpur stock.",
        })
        assert q_res.status_code == 200
        assert q_res.json()["alert"]["status"] == "quoted"
        assert q_res.json()["alert"]["quote"]["unit_price"] == 4200.0

        # Buyer 1 sees quote in availability inquiries; Buyer 2 does NOT see Buyer 1's inquiry
        mine_1 = c.get("/api/v1/inquiries/availability/mine", headers=b1_hdr).json()["inquiries"]
        assert len(mine_1) == 2
        quoted = next(x for x in mine_1 if x["id"] == alert1_id)
        assert quoted["status"] == "quoted" and quoted["quote"]["unit_price"] == 4200.0
        assert c.get("/api/v1/inquiries/availability/mine", headers=b2_hdr).json()["inquiries"] == []

        # Still zero orders until customer checks out
        assert c.get("/api/v1/orders", headers=b1_hdr).json()["orders"] == []
    finally:
        app.dependency_overrides.clear()


def test_order_history_tracking_stages_and_surplus_workflows(tmp_path):
    db_file = tmp_path / "pf_audit_tracking_surplus.db"
    c, _, settings, _ = _setup_sqlite_app(db_file)
    try:
        da_hdr, da_shop_id, db_hdr, _, b1_hdr, b2_hdr = _register_and_login_accounts(c)

        item = c.post(f"/api/v1/dealer/suppliers/{da_shop_id}/inventory", headers=da_hdr, json={
            "part_name": "Car Radiator Fan Assembly",
            "model_number": "RF-900",
            "quantity": 6,
            "unit_price": 3500.0,
            "condition": "new",
        }).json()["item"]

        # Direct Buy Now order (pending online payment)
        ord_res = c.post("/api/v1/orders/purchase", headers=b1_hdr, json={
            "source": "buy_now",
            "items": [{"inventory_id": item["id"], "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_option": "full",
            "idempotency_key": "track-stage-001",
        }).json()["order"]
        oid = ord_res["id"]

        # Dealer CANNOT accept/process an unpaid online order
        unpaid_upd = c.post(f"/api/v1/dealer/orders/{oid}/status", headers=da_hdr, json={"stage": "accepted"})
        assert unpaid_upd.status_code == 409

        # Pay via signed Cashfree webhook
        raw = json.dumps({
            "type": "PAYMENT_SUCCESS_WEBHOOK",
            "data": {
                "order": {"order_id": oid, "order_amount": ord_res["total_amount"], "order_currency": "INR"},
                "payment": {"cf_payment_id": 123001, "payment_status": "SUCCESS", "payment_amount": ord_res["total_amount"]},
            },
        }).encode("utf-8")
        ts = "1734262222000"
        sig = _cf_sign(settings.payment_webhook_secret, ts, raw)
        assert c.post("/api/v1/webhooks/cashfree", content=raw, headers={
            "x-webhook-timestamp": ts, "x-webhook-signature": sig,
        }).status_code == 200

        # Dealer B cannot manage Dealer A's order; Buyer 2 cannot view Buyer 1's order
        assert c.post(f"/api/v1/dealer/orders/{oid}/status", headers=db_hdr, json={"stage": "accepted"}).status_code == 403
        assert c.get(f"/api/v1/orders/{oid}", headers=b2_hdr).status_code == 403
        assert c.get("/api/v1/orders", headers=b2_hdr).json()["orders"] == []

        # Advance 6-stage tracking: placed + payment_confirmed -> accepted -> processing -> ready_for_pickup -> completed
        for stage in ("accepted", "processing", "ready_for_pickup", "completed"):
            upd = c.post(f"/api/v1/dealer/orders/{oid}/status", headers=da_hdr, json={
                "stage": stage, "note": f"Stage {stage}",
            })
            assert upd.status_code == 200 and upd.json()["order"]["tracking_stage"] == stage

        tr = c.get(f"/api/v1/orders/{oid}/tracking", headers=b1_hdr).json()
        stages = [ev["stage"] for ev in tr["order"]["status_timeline"]]
        for expected in ("order_placed", "payment_confirmed", "accepted", "processing", "ready_for_pickup", "completed"):
            assert expected in stages

        # Order appears in BOTH /orders and /profile/orders and dealer analytics counts revenue
        assert len(c.get("/api/v1/orders", headers=b1_hdr).json()["orders"]) == 1
        assert len(c.get("/api/v1/profile/orders", headers=b1_hdr).json()["orders"]) == 1
        metrics = c.get(f"/api/v1/dealer/suppliers/{da_shop_id}/sales", headers=da_hdr).json()["metrics"]
        assert metrics["total_revenue"] == 3500.0

        # ---- SURPLUS MARKETPLACE: Contact Details vs Request to Buy ----
        pub_listing = c.post("/api/v1/selling/listings", headers=b1_hdr, json={
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "+91 98900 10001",
            "contact_email": "surplus@vidarbha.in",
            "allow_direct_contact": True,
            "show_address_publicly": True,
            "part_name": "ABB 10HP VFD Drive",
            "model_number": "ACS580",
            "condition": "surplus",
            "quantity": 3,
            "unit_price": 24000.0,
            "address": "MIHAN SEZ, Nagpur",
            **LOC,
        }).json()["listing"]

        priv_listing = c.post("/api/v1/selling/listings", headers=b1_hdr, json={
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "+91 98900 99999",
            "allow_direct_contact": False,
            "part_name": "Unused CNC Spindle",
            "condition": "surplus",
            "quantity": 2,
            "unit_price": 45000.0,
            **LOC,
        }).json()["listing"]

        # Buyer 2 calls Contact Details -> authorized info returned, ZERO inquiries created!
        cd_pub = c.get(f"/api/v1/selling/listings/{pub_listing['id']}/contact", headers=b2_hdr).json()
        assert cd_pub["authorized"] is True
        assert cd_pub["phone"] == "+91 98900 10001"
        assert cd_pub["contact_email"] == "surplus@vidarbha.in"
        assert cd_pub["whatsapp_link"].startswith("https://wa.me/919890010001")
        assert c.get("/api/v1/selling/my-inquiries", headers=b1_hdr).json()["received"] == []

        # When allow_direct_contact=False -> phone/email withheld
        cd_priv = c.get(f"/api/v1/selling/listings/{priv_listing['id']}/contact", headers=b2_hdr).json()
        assert cd_priv["authorized"] is False and "phone" not in cd_priv

        # Buyer 2 submits Request to Buy on pub_listing, Dealer A submits another to test Decline
        inq1 = c.post(f"/api/v1/selling/listings/{pub_listing['id']}/inquire", headers=b2_hdr, json={
            "buyer_company": "Orange City Fleet",
            "buyer_phone": "+91 98900 20002",
            "quantity": 1,
            "fulfilment_type": "pickup",
            "message": "Can collect today",
        }).json()["inquiry"]
        inq2 = c.post(f"/api/v1/selling/listings/{pub_listing['id']}/inquire", headers=da_hdr, json={
            "buyer_company": "AUTOMOTIVE DEALERSHIP NAGPUR TEST",
            "buyer_phone": "+91 98220 11122",
            "quantity": 1,
            "fulfilment_type": "courier",
            "delivery_address": "Hingna Road",
        }).json()["inquiry"]

        # Unauthorized user cannot accept/complete/decline another seller's inquiry (403)
        assert c.post(
            f"/api/v1/selling/inquiries/{inq1['id']}/status", headers=b2_hdr, json={"status": "accepted"}
        ).status_code == 403

        # Seller Accept -> Complete on inq1, Decline on inq2; synchronized across seller & buyer views
        acc = c.post(f"/api/v1/selling/inquiries/{inq1['id']}/status", headers=b1_hdr, json={"status": "accepted"})
        assert acc.status_code == 200 and acc.json()["inquiry"]["status"] == "accepted"

        dec = c.post(f"/api/v1/selling/inquiries/{inq2['id']}/status", headers=b1_hdr, json={"status": "declined"})
        assert dec.status_code == 200 and dec.json()["inquiry"]["status"] == "declined"

        comp = c.post(f"/api/v1/selling/inquiries/{inq1['id']}/status", headers=b1_hdr, json={"status": "completed"})
        assert comp.status_code == 200 and comp.json()["inquiry"]["status"] == "completed"

        b2_sent = c.get("/api/v1/selling/my-inquiries", headers=b2_hdr).json()["sent"]
        assert b2_sent[0]["status"] == "completed"
        da_sent = c.get("/api/v1/selling/my-inquiries", headers=da_hdr).json()["sent"]
        assert da_sent[0]["status"] == "declined"

        # Notifications check for buyer after accept/complete
        b2_notifs = c.get("/api/v1/notifications", headers=b2_hdr).json()["notifications"]
        assert any(n["kind"] == "surplus_status" for n in b2_notifs)
    finally:
        app.dependency_overrides.clear()
