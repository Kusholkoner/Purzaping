"""Tests for surplus marketplace privacy masking, gated contact endpoint, own-listing inquiry rejection, and demo-pay rules."""
import asyncio

from tests.test_cashfree import _create_order
from tests.test_flow import LOC

BUYER_HDR = {"X-Dev-User": "buyer-2"}
SELLER_HDR = {"X-Dev-User": "seller-1"}
OTHER_HDR = {"X-Dev-User": "third-party-3"}


def test_surplus_masked_public_view_and_owner_mine_view(env):
    c, svc, _ = env

    # Seller creates listings at distances corresponding to all four bands + one private listing
    specs = [
        ("Near Under 1km Bearing", 18.6330, 73.7997, "public", "Under 1 km"),
        ("Mid 1-5km Seal", 18.6520, 73.7997, "public", "1–5 km"),
        ("Outer 5-25km Valve", 18.7380, 73.7997, "public", "5–25 km"),
        ("Far 25+km Motor", 18.9450, 73.7997, "public", "25+ km"),
        ("Private Hidden Spindle", 18.6330, 73.7997, "private", None),
    ]
    created_ids = {}
    for pname, lat, lng, vis, _ in specs:
        res = c.post(
            "/api/v1/selling/listings",
            headers=SELLER_HDR,
            json={
                "company_name": "Seller Precision Ltd",
                "contact_phone": "+91 98220 11223",
                "supplier_id": "sup-secret-id",
                "part_name": pname,
                "model_number": "M-100",
                "manufacturer": "SKF",
                "condition": "used",
                "quantity": 5,
                "unit_price": 2500,
                "lat": lat,
                "lng": lng,
                "address": "Plot 42, Secret Industrial Estate",
                "visibility": vis,
            },
        )
        assert res.status_code == 201
        created_ids[pname] = res.json()["listing"]["id"]

    # Insert a legacy listing row without a `visibility` key (should default to public)
    legacy = asyncio.run(
        svc.repo.insert(
            "company_listings",
            {
                "seller_user_id": "seller-1",
                "company_name": "Legacy Mfg Co",
                "contact_phone": "+91 99999 88888",
                "part_name": "Legacy Gearbox",
                "model_number": "LG-1",
                "normalized_model": "LG1",
                "manufacturer": "Elecon",
                "condition": "used",
                "quantity": 1,
                "unit_price": 9000,
                "currency": "INR",
                "lat": 18.6320,
                "lng": 73.7997,
                "address": "Legacy Shed 3",
                "status": "active",
            },
        )
    )

    # 1. Public marketplace feed for buyer: masked, excludes private, includes legacy, shows distance_band
    pub = c.get(f"/api/v1/selling/listings?lat={LOC['lat']}&lng={LOC['lng']}&radius_km=60", headers=BUYER_HDR)
    assert pub.status_code == 200
    items = pub.json()["listings"]
    by_name = {it["part_name"]: it for it in items}

    assert "Private Hidden Spindle" not in by_name
    assert "Legacy Gearbox" in by_name
    assert by_name["Legacy Gearbox"]["visibility"] == "public"

    for pname, _, _, vis, expected_band in specs:
        if vis == "private":
            continue
        item = by_name[pname]
        assert item["distance_band"] == expected_band
        for forbidden_key in ("contact_phone", "address", "lat", "lng", "seller_user_id", "supplier_id", "distance_m"):
            assert forbidden_key not in item

    # 2. Marketplace feed excludes seller's own listings
    seller_feed = c.get(f"/api/v1/selling/listings?lat={LOC['lat']}&lng={LOC['lng']}&radius_km=60", headers=SELLER_HDR)
    assert seller_feed.status_code == 200
    assert seller_feed.json()["listings"] == []

    # 3. Owner view (mine=true) returns full rows including private & legacy listings
    mine = c.get(f"/api/v1/selling/listings?mine=true&lat={LOC['lat']}&lng={LOC['lng']}", headers=SELLER_HDR)
    assert mine.status_code == 200
    mine_by_name = {it["part_name"]: it for it in mine.json()["listings"]}
    assert len(mine_by_name) == 6
    priv = mine_by_name["Private Hidden Spindle"]
    assert priv["visibility"] == "private"
    assert priv["contact_phone"] == "+91 98220 11223"
    assert priv["address"] == "Plot 42, Secret Industrial Estate"
    assert priv["lat"] == 18.6330 and priv["lng"] == 73.7997
    assert priv["seller_user_id"] == "seller-1"
    assert priv["supplier_id"] == "sup-secret-id"
    assert "distance_m" in priv

    # 4. Visibility & pause controls update public visibility
    priv_id = created_ids["Private Hidden Spindle"]
    patch_pub = c.patch(f"/api/v1/selling/listings/{priv_id}", headers=SELLER_HDR, json={"visibility": "public"})
    assert patch_pub.status_code == 200 and patch_pub.json()["listing"]["visibility"] == "public"

    pub_after = c.get(f"/api/v1/selling/listings?lat={LOC['lat']}&lng={LOC['lng']}&radius_km=60", headers=BUYER_HDR).json()["listings"]
    assert any(it["id"] == priv_id for it in pub_after)

    patch_pause = c.patch(f"/api/v1/selling/listings/{legacy['id']}", headers=SELLER_HDR, json={"status": "paused"})
    assert patch_pause.status_code == 200 and patch_pause.json()["listing"]["status"] == "paused"
    pub_after_pause = c.get(f"/api/v1/selling/listings?lat={LOC['lat']}&lng={LOC['lng']}&radius_km=60", headers=BUYER_HDR).json()["listings"]
    assert all(it["id"] != legacy["id"] for it in pub_after_pause)


def test_own_listing_inquiry_rejected_and_gated_contact(env):
    c, _, _ = env

    pub_res = c.post(
        "/api/v1/selling/listings",
        headers=SELLER_HDR,
        json={
            "company_name": "Seller Precision Ltd",
            "contact_phone": "+91 98220 55000",
            "part_name": "CNC Spindle Bearing",
            "condition": "new",
            "quantity": 4,
            "unit_price": 3200,
            "lat": 18.63,
            "lng": 73.81,
            "address": "Plot 99, Bhosari MIDC",
            "visibility": "public",
        },
    )
    assert pub_res.status_code == 201
    pub_id = pub_res.json()["listing"]["id"]

    priv_res = c.post(
        "/api/v1/selling/listings",
        headers=SELLER_HDR,
        json={
            "company_name": "Seller Precision Ltd",
            "contact_phone": "+91 98220 55000",
            "part_name": "Internal Reserve Part",
            "condition": "used",
            "quantity": 2,
            "unit_price": 1200,
            "visibility": "private",
        },
    )
    priv_id = priv_res.json()["listing"]["id"]

    # Seller cannot inquire on their own listing
    own_inq = c.post(
        f"/api/v1/selling/listings/{pub_id}/inquire",
        headers=SELLER_HDR,
        json={"buyer_company": "Self Corp", "quantity": 1, "fulfilment_type": "pickup"},
    )
    assert own_inq.status_code == 403

    # Non-owner cannot inquire on private listing
    priv_inq = c.post(
        f"/api/v1/selling/listings/{priv_id}/inquire",
        headers=BUYER_HDR,
        json={"buyer_company": "Buyer Robotics", "quantity": 1, "fulfilment_type": "pickup"},
    )
    assert priv_inq.status_code == 404

    # Buyer creates inquiry -> response omits seller_contact
    inq = c.post(
        f"/api/v1/selling/listings/{pub_id}/inquire",
        headers=BUYER_HDR,
        json={
            "buyer_company": "Buyer Robotics",
            "buyer_phone": "+91 91111 22222",
            "quantity": 2,
            "fulfilment_type": "courier",
            "delivery_address": "Chakan MIDC",
        },
    )
    assert inq.status_code == 201
    inq_body = inq.json()
    assert "seller_contact" not in inq_body
    iid = inq_body["inquiry"]["id"]

    # Buyer's sent inquiries must not leak seller contact info
    my_inq = c.get("/api/v1/selling/my-inquiries", headers=BUYER_HDR).json()
    assert len(my_inq["sent"]) == 1
    for forbidden_key in ("contact_phone", "address", "lat", "lng", "seller_user_id", "supplier_id"):
        assert forbidden_key not in my_inq["sent"][0]["listing"]

    # Contact endpoint blocked while status is pending
    assert c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=BUYER_HDR).status_code == 403
    assert c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=OTHER_HDR).status_code == 403

    # Blocked when rejected
    c.post(f"/api/v1/selling/inquiries/{iid}/status", headers=SELLER_HDR, json={"status": "rejected"})
    assert c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=BUYER_HDR).status_code == 403

    # Accepted -> buyer gets seller phone and address; non-buyers and seller remain 403
    c.post(f"/api/v1/selling/inquiries/{iid}/status", headers=SELLER_HDR, json={"status": "accepted"})
    assert c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=OTHER_HDR).status_code == 403
    assert c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=SELLER_HDR).status_code == 403

    ok_contact = c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=BUYER_HDR)
    assert ok_contact.status_code == 200
    contact_json = ok_contact.json()
    assert contact_json["phone"] == "+91 98220 55000"
    assert contact_json["address"] == "Plot 99, Bhosari MIDC"
    assert contact_json["company_name"] == "Seller Precision Ltd"

    # Completed -> buyer still retains access
    c.post(f"/api/v1/selling/inquiries/{iid}/status", headers=SELLER_HDR, json={"status": "completed"})
    ok_completed = c.get(f"/api/v1/selling/inquiries/{iid}/contact", headers=BUYER_HDR)
    assert ok_completed.status_code == 200 and ok_completed.json()["phone"] == "+91 98220 55000"


def test_demo_pay_verified_and_forbidden_in_production_or_cashfree_mode(env, monkeypatch):
    c, svc, _ = env
    order = _create_order(c, svc)
    oid = order["id"]

    # Health exposes default cashfree_sandbox payment mode
    h = c.get("/health")
    assert h.status_code == 200 and h.json()["payment_mode"] == "cashfree_sandbox"

    # Non-owner cannot pay someone else's order
    monkeypatch.setattr(svc.settings, "payment_mode", "demo")
    assert c.post(f"/api/v1/orders/{oid}/demo-pay", headers=OTHER_HDR).status_code == 403

    # Demo payment forbidden when CASHFREE_ENV=production
    monkeypatch.setattr(svc.settings, "cashfree_env", "production")
    monkeypatch.setattr(svc.settings, "payment_mode", "demo")
    prod_res = c.post(f"/api/v1/orders/{oid}/demo-pay")
    assert prod_res.status_code == 403
    assert svc.repo.t["orders"][oid]["status"] != "paid"

    # Demo payment forbidden when PAYMENT_MODE=cashfree_sandbox
    monkeypatch.setattr(svc.settings, "cashfree_env", "sandbox")
    monkeypatch.setattr(svc.settings, "payment_mode", "cashfree_sandbox")
    cf_mode_res = c.post(f"/api/v1/orders/{oid}/demo-pay")
    assert cf_mode_res.status_code == 403
    assert svc.repo.t["orders"][oid]["status"] != "paid"

    # Allowed when PAYMENT_MODE=demo and CASHFREE_ENV != production
    monkeypatch.setattr(svc.settings, "payment_mode", "demo")
    monkeypatch.setattr(svc.settings, "cashfree_env", "sandbox")
    ok = c.post(f"/api/v1/orders/{oid}/demo-pay")
    assert ok.status_code == 200
    body = ok.json()
    assert body["order_status"] == "paid"
    assert body["payment"]["verified_by"] == "demo_gateway"
    assert svc.repo.t["orders"][oid]["status"] == "paid"

    tr = c.get(f"/api/v1/orders/{oid}/tracking").json()
    assert tr["verified_by"] == "demo_gateway"
    assert any(ev.get("actor") == "demo_gateway" for ev in tr["status_timeline"])

    # Idempotent replay on already-paid order
    rep = c.post(f"/api/v1/orders/{oid}/demo-pay")
    assert rep.status_code == 200 and rep.json()["idempotent_replay"] is True
