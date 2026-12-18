"""End-to-end tests for multi-item quote requests, dealer routing, conditional responses, and Purzaping branding."""
from app.main import app
from app.schemas import PartRequest
from app.services import whatsapp as wa
from tests.test_audit_workflows import _register_and_login_accounts, _setup_sqlite_app


def test_purzaping_branding_surfaces(tmp_path):
    assert app.title == "Purzaping API"
    msg = wa.build_availability_message(PartRequest(part_name="Clutch Plate", quantity=2), "Acme Fleet", "9890010001")
    assert "Purzaping Availability & Quote Request" in msg
    q_notif = wa.build_quote_notification("Apex Spares", "Clutch Plate", 1200.0)
    assert "Purzaping" in q_notif
    ord_msg = wa.build_order_status_message("PZ-101", "Apex Spares", "Ready for pickup", pickup_code="1234")
    assert "Purzaping Order PZ-101" in ord_msg

    db_file = tmp_path / "pz_brand.db"
    c, _, _, _ = _setup_sqlite_app(db_file)
    try:
        da_hdr, da_shop_id, _, _, b1_hdr, _ = _register_and_login_accounts(c)
        contact = c.get(f"/api/v1/suppliers/{da_shop_id}/contact", headers=b1_hdr)
        assert contact.status_code == 200
        assert "Purzaping" in contact.json()["whatsapp_link"] or "Purzaping" in wa.click_to_chat_link("91", "Purzaping")
        # Decode URL-encoded text to verify Purzaping is in the WhatsApp link
        from urllib.parse import unquote
        assert "Purzaping" in unquote(contact.json()["whatsapp_link"])
    finally:
        app.dependency_overrides.clear()


def test_multi_item_quote_requests_routing_and_conditional_dealer_responses(tmp_path):
    db_file = tmp_path / "pz_multi_quotes.db"
    c, _, _, _ = _setup_sqlite_app(db_file)
    try:
        da_hdr, da_shop_id, db_hdr, db_shop_id, b1_hdr, b2_hdr = _register_and_login_accounts(c)

        # 1. Customer bundles multiple unlisted & listed items for Dealer A and Dealer B in one request
        batch_res = c.post("/api/v1/communication/quote-requests/batch", headers=b1_hdr, json={
            "mode": "click_to_chat",
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "+91 98900 10001",
            "ask_courier": True,
            "note": "Need OEM or reliable aftermarket quote",
            "requests": [
                {
                    "supplier_id": da_shop_id,
                    "items": [
                        {
                            "part_name": "Front Brake Pad Set",
                            "model_number": "BP-F101",
                            "product_details": "Innova Crysta 2.4",
                            "quantity": 2,
                            "source": "unlisted",
                        },
                        {
                            "part_name": "Engine Oil Filter",
                            "model_number": "OF-22",
                            "quantity": 4,
                            "source": "unlisted",
                        },
                    ],
                },
                {
                    "supplier_id": db_shop_id,
                    "items": [
                        {
                            "part_name": "Front Brake Pad Set",
                            "model_number": "BP-F101",
                            "quantity": 2,
                            "source": "unlisted",
                        },
                        {
                            "part_name": "Timing Belt Kit",
                            "quantity": 1,
                            "source": "unlisted",
                        },
                    ],
                },
            ],
        })
        assert batch_res.status_code == 200
        batch_data = batch_res.json()
        assert len(batch_data["requests"]) == 2
        da_alert_id = batch_data["requests"][0]["alert"]["id"]
        db_alert_id = batch_data["requests"][1]["alert"]["id"]
        assert batch_data["requests"][0]["alert"]["is_multi_item"] is True
        assert len(batch_data["requests"][0]["alert"]["items"]) == 2
        assert batch_data["requests"][0]["alert"]["response_status"] == "pending"

        # 2. Separate single-item Ask Availability still works independently
        single_res = c.post("/api/v1/communication/ask-shop", headers=b1_hdr, json={
            "supplier_id": da_shop_id,
            "mode": "click_to_chat",
            "company_name": "Vidarbha Logistics Pvt Ltd",
            "contact_phone": "+91 98900 10001",
            "part_name": "Wiper Blade Pair",
            "quantity": 1,
        })
        assert single_res.status_code == 200
        single_alert_id = single_res.json()["alert"]["id"]
        assert single_alert_id != da_alert_id

        # 3. Verify dealer routing isolation (Dealer A sees only Dealer A's 2 alerts; Dealer B sees only Dealer B's 1 alert)
        da_alerts = c.get(f"/api/v1/dealer/alerts?supplier_id={da_shop_id}", headers=da_hdr).json()["alerts"]
        db_alerts = c.get(f"/api/v1/dealer/alerts?supplier_id={db_shop_id}", headers=db_hdr).json()["alerts"]
        assert {a["id"] for a in da_alerts} == {da_alert_id, single_alert_id}
        assert {a["id"] for a in db_alerts} == {db_alert_id}

        da_multi = next(a for a in da_alerts if a["id"] == da_alert_id)
        assert da_multi["contact_email"] == "customer1@partsfinder.in"
        assert da_multi["is_multi_item"] is True
        assert [it["part_name"] for it in da_multi["items"]] == ["Front Brake Pad Set", "Engine Oil Filter"]

        # 4. Option 1 (Not Available): Dealer B marks request Not Available without extra fields -> closes immediately
        oos_res = c.post(f"/api/v1/dealer/alerts/{db_alert_id}/respond", headers=db_hdr, json={
            "availability": "out_of_stock",
            "response_status": "not_available",
            "status": "closed",
        })
        assert oos_res.status_code == 200
        oos_alert = oos_res.json()["alert"]
        assert oos_alert["status"] == "closed"
        assert oos_alert["response_status"] == "not_available"
        assert all(it["status"] == "not_available" for it in oos_alert["items"])

        # 5. Option 2 (Available / Partial): Dealer A submits per-item partial quote with OEM / Aftermarket condition & brand
        item1_id = da_multi["items"][0]["item_id"]
        item2_id = da_multi["items"][1]["item_id"]
        partial_res = c.post(f"/api/v1/dealer/alerts/{da_alert_id}/respond", headers=da_hdr, json={
            "availability": "partial",
            "response_status": "partial",
            "shipping_cost": 150,
            "pickup_window": "10 AM - 6 PM",
            "notes": "Brake pads OEM in stock; oil filter currently out of stock.",
            "item_quotes": [
                {
                    "item_id": item1_id,
                    "part_name": "Front Brake Pad Set",
                    "status": "available",
                    "unit_price": 2450.0,
                    "stock_quantity": 6,
                    "condition": "oem",
                    "brand": "Toyota Genuine",
                    "delivery_days": 1,
                    "delivery_text": "Tomorrow morning",
                    "warranty_months": 6,
                },
                {
                    "item_id": item2_id,
                    "part_name": "Engine Oil Filter",
                    "status": "not_available",
                    "notes": "Restocking next week",
                },
            ],
        })
        assert partial_res.status_code == 200
        p_alert = partial_res.json()["alert"]
        assert p_alert["status"] == "quoted"
        assert p_alert["response_status"] == "partial"
        assert p_alert["items"][0]["status"] == "available"
        assert p_alert["items"][0]["quote"]["condition"] == "oem"
        assert p_alert["items"][0]["quote"]["brand"] == "Toyota Genuine"
        assert p_alert["items"][0]["quote"]["unit_price"] == 2450.0
        assert p_alert["items"][1]["status"] == "not_available"

        # 6. Single-item request can still be quoted with Aftermarket condition cleanly
        single_q = c.post(f"/api/v1/dealer/alerts/{single_alert_id}/respond", headers=da_hdr, json={
            "availability": "in_stock",
            "condition": "aftermarket",
            "brand": "Bosch",
            "unit_price": 550.0,
            "delivery_days": 0,
            "delivery_text": "Same day",
            "warranty_months": 3,
            "notes": "Ready at counter",
        })
        assert single_q.status_code == 200
        assert single_q.json()["alert"]["response_status"] == "available"
        assert single_q.json()["alert"]["quote"]["condition"] == "aftermarket"

        # 7. Customer inquiries endpoint reflects all 3 inquiries with accurate statuses & isolation
        b1_inquiries = c.get("/api/v1/inquiries/availability/mine", headers=b1_hdr).json()["inquiries"]
        assert len(b1_inquiries) == 3
        b1_by_id = {x["id"]: x for x in b1_inquiries}
        assert b1_by_id[da_alert_id]["response_status"] == "partial"
        assert b1_by_id[db_alert_id]["response_status"] == "not_available"
        assert b1_by_id[single_alert_id]["response_status"] == "available"
        assert c.get("/api/v1/inquiries/availability/mine", headers=b2_hdr).json()["inquiries"] == []
    finally:
        app.dependency_overrides.clear()
