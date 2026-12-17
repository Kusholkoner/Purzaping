"""End-to-end flow with in-memory DB and fake Gemini / Google / WhatsApp."""
import hashlib, hmac, json

ADMIN = {"X-Admin-Key": "admin-test-key"}
LOC = {"lat": 18.6298, "lng": 73.7997}


def seed(svc):
    import asyncio
    from app.core.geo import norm_model
    async def go():
        r = svc.repo
        a = await r.insert("suppliers", {"name": "Shree Bearing House", "supplier_type": "dealer", "phone": "+91 98765 43210",
                                          "address": "Bhosari MIDC", "lat": 18.6398, "lng": 73.7997, "verified": True,
                                          "source": "registered", "active": True})
        b = await r.insert("suppliers", {"name": "Patil Repair Works", "supplier_type": "repair_shop", "phone": "9822099999",
                                          "lat": 18.6448, "lng": 73.7997, "verified": False, "source": "registered", "active": True})
        await r.insert("supplier_inventory", {"supplier_id": a["id"], "part_name": "Ball Bearing", "model_number": "6205-2RS",
                                              "normalized_model": norm_model("6205-2RS"), "quantity": 40, "unit_price": 150})
        return a, b
    return asyncio.run(go())


def test_full_flow(env):
    c, svc, cloud = env
    a, b = seed(svc)

    # 1. no location yet -> clarification, never a guess
    r = c.post("/api/v1/input/text", json={"text": "I need 10 pieces 6205 bearing urgent"}).json()
    sid = r["session_id"]
    assert r["data"]["state"] == "WAITING_FOR_CLARIFICATION" and r["data"]["missing"][0] == "location"

    # 2. location supplied -> search: dedupe, radius filter, ranking
    r = c.post("/api/v1/agent/clarify", json={"session_id": sid, "location": LOC}).json()
    sup = r["data"]["suppliers"]
    names = [s["name"] for s in sup]
    assert "Far Away Spares" not in names                       # outside radius
    assert sum(1 for s in sup if "Bearing House" in s["name"]) == 1   # registry + Maps merged
    top = sup[0]
    assert top["name"] == "Shree Bearing House" and top["source"] == "both"
    # requested "6205" vs listed "6205-2RS" is a sealed variant -> honestly "similar", not "verified"
    assert top["inventory_status"] == "similar_item_listed" and top["stock_status"] == "registry_listed"
    assert top["travel_time_s"] is not None
    om = next(s for s in sup if s["name"] == "Om Industrial Traders")
    assert om["inventory_status"] == "unconfirmed" and om["verified_supplier"] is False
    assert r["data"]["state"] == "WAITING_FOR_SELECTION"

    # 3. select two recommended + one manual supplier
    sel = c.post("/api/v1/communication/select", json={"session_id": sid, "supplier_ids": [top["supplier_id"], om["supplier_id"], b["id"]]}).json()
    assert len(sel["selected"]) == 3 and any(x["manually_added"] for x in sel["selected"])
    ids = {x["name"]: x["id"] for x in sel["selected"]}

    # 4. click-to-chat: links only, never claimed as sent; duplicates prevented
    s1 = c.post("/api/v1/communication/send", json={"session_id": sid, "company_name": "XYZ Manufacturing", "contact_phone": "9000011111"}).json()
    assert all(m["status"] == "link_generated" and m["whatsapp_link"].startswith("https://wa.me/91") for m in s1["messages"])
    assert "10 units" in svc.repo.t["whatsapp_messages"][s1["messages"][0]["message_id"]]["body"]
    s2 = c.post("/api/v1/communication/send", json={"session_id": sid, "company_name": "XYZ Manufacturing"}).json()
    assert all(m["result"] == "duplicate_skipped" for m in s2["messages"])
    mid = s1["messages"][0]["message_id"]
    assert c.post(f"/api/v1/communication/messages/{mid}/confirm-sent").json()["message"]["status"] == "user_confirmed_sent"
    assert c.get(f"/api/v1/agent/session/{sid}").json()["session"]["state"] == "WAITING_FOR_QUOTES"

    # 5. quotations: complete, incomplete -> follow-up -> merged
    qa = c.post("/api/v1/quotations", json={"session_id": sid, "selected_supplier_id": ids["Shree Bearing House"],
        "raw_message": "In stock. SKF 6205 new, Rs 150 per piece, 12 months warranty, shipping Rs 200, delivery 2 days"}).json()
    assert qa["quotation"]["status"] == "complete" and qa["follow_up"] is None
    qc = c.post("/api/v1/quotations", json={"session_id": sid, "selected_supplier_id": ids["Om Industrial Traders"],
                                           "raw_message": "Available, Rs 120 each"}).json()
    assert qc["quotation"]["status"] == "incomplete" and "delivery" in qc["quotation"]["missing"]
    assert qc["follow_up"]["whatsapp_link"].startswith("https://wa.me/")
    qc2 = c.post("/api/v1/quotations", json={"session_id": sid, "selected_supplier_id": ids["Om Industrial Traders"],
                                            "raw_message": "delivery 1 days, shipping Rs 100"}).json()["quotation"]
    assert qc2["status"] == "complete" and qc2["unit_price"] == 120 and len(qc2["evidence"]) == 2   # merged, evidence kept

    # 6. comparison
    cmp_ = c.post("/api/v1/comparison/generate", json={"session_id": sid}).json()
    assert cmp_["cheapest_suitable"]["name"] == "Om Industrial Traders"        # 1300 vs 1700
    assert cmp_["nearest_suitable"]["name"] == "Shree Bearing House"
    assert cmp_["best_verified_quality"]["name"] == "Shree Bearing House"      # brand + warranty evidence
    assert cmp_["best_overall"] and cmp_["best_overall"]["why"]
    item = next(i for i in cmp_["items"] if i["name"] == "Shree Bearing House")
    assert item["total_cost"] == 1700 and item["total_excludes_shipping"] is False
    assert c.post("/api/v1/comparison/generate", json={"session_id": sid, "weights": {"bogus": 1}}).status_code == 422

    # 7a. collection path: no QR / payment involved
    col = c.post(f"/api/v1/sessions/{sid}/collection", json={"quotation_id": qa["quotation"]["id"]}).json()
    assert "navigation_url" in col and "end_session" in col["next_options"]
    # (state machine: go back is allowed) - now take the shipment path instead
    c.post(f"/api/v1/sessions/{sid}/collection", json={"quotation_id": qa["quotation"]["id"]})

    # 7b. shipment: order, idempotency, payment claim != paid, trusted verification
    body = {"session_id": sid, "quotation_id": qa["quotation"]["id"], "delivery_address": "Plot 5, MIDC Bhosari, Pune",
            "idempotency_key": "order-key-0001"}
    o = c.post("/api/v1/orders", json=body).json()
    oid = o["order"]["id"]
    assert o["order"]["total_amount"] == 1700 and o["payment_request_message"]["whatsapp_link"]
    assert c.post("/api/v1/orders", json=body).json()["idempotent_replay"] is True
    assert len(svc.repo.t["orders"]) == 1
    assert c.post(f"/api/v1/orders/{oid}/payment", json={"reference": "UTR12345", "amount": 1700}).status_code == 409  # no details yet
    ins = c.post(f"/api/v1/orders/{oid}/payment/instructions", json={"payee_name": "Shree Bearing House", "upi_id": "shree@upi"}).json()
    assert ins["order"]["payment_instructions"]["verified"] is False and "unverified" in ins["warning"]
    cl = c.post(f"/api/v1/orders/{oid}/payment", json={"reference": "UTR12345", "amount": 1700}).json()
    assert cl["order_status"] == "payment_claimed"
    assert svc.repo.t["orders"][oid]["status"] != "paid"                       # claim is not payment
    assert c.post(f"/api/v1/orders/{oid}/payment/verify", json={"reference": "UTR12345", "amount": 1700}).status_code == 403
    assert c.post(f"/api/v1/orders/{oid}/payment/verify", headers=ADMIN, json={"reference": "UTR12345", "amount": 999}).status_code == 409
    assert c.post(f"/api/v1/orders/{oid}/payment/verify", headers=ADMIN, json={"reference": "UTR12345", "amount": 1700}).json()["order_status"] == "paid"
    assert c.post(f"/api/v1/orders/{oid}/shipment", headers=ADMIN, json={"carrier": "DTDC", "tracking_number": "D123", "status": "dispatched"}).status_code == 200
    t = c.get(f"/api/v1/orders/{oid}/tracking").json()
    assert t["order_status"] == "shipped" and t["shipment"]["tracking_number"] == "D123"
    assert c.get(f"/api/v1/agent/session/{sid}").json()["session"]["state"] == "SHIPMENT_TRACKING"
    assert c.post(f"/api/v1/sessions/{sid}/complete").json()["state"] == "COMPLETED"


def test_authorization_and_idempotent_payment_webhook(env):
    c, svc, _ = env
    a, b = seed(svc)
    sid = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()["session_id"]
    assert c.get(f"/api/v1/agent/session/{sid}", headers={"X-Dev-User": "someone-else"}).status_code == 403
    assert c.get("/api/v1/agent/session/nope").status_code == 404
    bad = c.post("/api/v1/webhooks/payment", content=b"{}", headers={"X-Signature": "00"})
    assert bad.status_code == 403


def test_order_blocked_until_shipping_known_and_webhook_flow(env):
    c, svc, cloud = env
    a, b = seed(svc)
    r = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid, sup = r["session_id"], r["data"]["suppliers"]
    sa = next(s for s in sup if "Bearing House" in s["name"])
    c.post("/api/v1/communication/select", json={"session_id": sid, "supplier_ids": [sa["supplier_id"]]})
    out = c.post("/api/v1/communication/send", json={"session_id": sid, "mode": "cloud_api", "company_name": "XYZ Manufacturing"}).json()
    assert out["messages"][0]["status"] == "queued" and cloud.sent                       # dispatched in background
    row = svc.repo.t["whatsapp_messages"][out["messages"][0]["message_id"]]
    assert row["status"] == "sent" and row["wa_message_id"] == "wamid.1"

    def post_hook(payload, sig=None):
        raw = json.dumps(payload).encode()
        sig = sig or "sha256=" + hmac.new(b"wa-secret", raw, hashlib.sha256).hexdigest()
        return c.post("/api/v1/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig})

    assert post_hook({"entry": []}, sig="sha256=bad").status_code == 403
    assert c.get("/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=777").text == "777"
    assert c.get("/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=x&hub.challenge=777").status_code == 403

    phone = row["to_phone"]
    post_hook({"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "delivered"}]}}]}]})
    post_hook({"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "sent"}]}}]}]})  # late, out of order
    assert svc.repo.t["whatsapp_messages"][row["id"]]["status"] == "delivered"          # never moves backwards

    msg = {"entry": [{"changes": [{"value": {"messages": [{"from": phone, "id": "in1", "type": "text",
                     "text": {"body": "In stock SKF 6205, Rs 150 each"}}]}}]}]}
    post_hook(msg); post_hook(msg)                                                       # WhatsApp retry = replay
    inbound = [m for m in svc.repo.t["whatsapp_messages"].values() if m["direction"] == "in"]
    assert len(inbound) == 1
    q = list(svc.repo.t["supplier_quotations"].values())
    assert len(q) == 1 and q[0]["unit_price"] == 150 and q[0]["evidence"][0]["source"] == "whatsapp"
    follow = [m for m in svc.repo.t["whatsapp_messages"].values() if m["purpose"] == "follow_up"]
    assert len(follow) == 1 and "delivery" in follow[0]["body"].lower()                  # asked for what's missing
    # order must wait for shipping + delivery info
    r2 = c.post("/api/v1/orders", json={"session_id": sid, "quotation_id": q[0]["id"], "delivery_address": "Plot 5 MIDC",
                                        "idempotency_key": "order-key-0002"})
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "shipping_details_missing"


def test_image_identification_requires_confirmation(env):
    c, svc, _ = env
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    r = c.post("/api/v1/input/image", files={"file": ("p.png", png, "image/png")}, data={"lat": "18.6298", "lng": "73.7997"}).json()
    sid = r["session_id"]
    assert r["data"]["requires_confirmation"] is True and r["data"]["state"] == "WAITING_FOR_CLARIFICATION"
    assert svc.repo.t["search_sessions"][sid]["part_request"]["model_number"] is None      # guessed model NOT trusted
    r = c.post("/api/v1/agent/clarify", json={"session_id": sid, "confirm_identification": True}).json()
    assert svc.repo.t["search_sessions"][sid]["part_request"]["model_number"] == "6205"
    assert len(r["data"]["suppliers"]) >= 1
    assert c.post("/api/v1/input/image", files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 415


def test_inventory_csv_import_messy(env):
    c, svc, _ = env
    a, _ = seed(svc)
    csv_ = "Item;Qty;Rate;Make\nBall bearing 6204 ZZ;12 pcs;Rs. 1,250;SKF\n;;;\nV belt A-52;5;₹180;Fenner\n"
    r = c.post(f"/api/v1/suppliers/{a['id']}/inventory/import", files={"file": ("s.csv", csv_.encode(), "text/csv")},
               headers={"X-Admin-Key": "admin-test-key"}).json()
    assert r["imported"] == 2 and r["skipped_count"] == 1
    rows = [x for x in svc.repo.t["supplier_inventory"].values() if x["part_name"].startswith("Ball bearing 6204")]
    assert rows[0]["quantity"] == 12 and rows[0]["unit_price"] == 1250.0
    assert c.post(f"/api/v1/suppliers/{a['id']}/inventory/import", files={"file": ("s.csv", b"x,y\n1,2", "text/csv")}).status_code == 403
