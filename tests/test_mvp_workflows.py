"""End-to-end MVP workflows: auth/profile, dealer dashboard (Excel/SQL/alerts/sales),
company selling marketplace, direct pickup/courier orders, and verified reviews."""
import io
from openpyxl import Workbook

from tests.test_flow import ADMIN, LOC, seed


def _make_xlsx_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["Item", "Model", "Brand", "Qty", "Price"])
    ws.append(["Cylindrical Roller Bearing", "NU205", "SKF", 14, 420])
    ws.append(["Oil Seal 30x52x10", "30X52X10", "NOK", 50, 75])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_auth_register_login_and_profile(env):
    c, svc, _ = env
    reg = c.post("/api/v1/auth/register", json={
        "email": "plant@acme.in", "password": "secret123", "full_name": "Vikram Joshi",
        "phone": "+91 98220 77889", "role": "buyer", "company_name": "Acme Gears Pvt Ltd",
        "company_address": "Bhosari MIDC", "lat": 18.63, "lng": 73.80,
    })
    assert reg.status_code == 201
    uid = reg.json()["dev_user_id"]

    login = c.post("/api/v1/auth/login", json={"email": "plant@acme.in", "password": "secret123"})
    assert login.status_code == 200 and login.json()["company"]["name"] == "Acme Gears Pvt Ltd"

    prof = c.get("/api/v1/profile", headers={"X-Dev-User": uid}).json()
    assert prof["user"]["full_name"] == "Vikram Joshi" and len(prof["locations"]) == 1

    upd = c.put("/api/v1/profile", headers={"X-Dev-User": uid}, json={"company_name": "Acme Precision Ltd"})
    assert upd.status_code == 200 and upd.json()["company"]["name"] == "Acme Precision Ltd"


def test_dealer_dashboard_excel_sql_alerts_and_sales(env):
    c, svc, _ = env
    a, _ = seed(svc)

    # Update profile with extra phones & Twilio opt-in
    upd = c.patch(f"/api/v1/dealer/suppliers/{a['id']}", headers=ADMIN, json={
        "extra_phones": ["+91 20 27120099"], "whatsapp_opt_in": True, "city": "Pune",
    })
    assert upd.status_code == 200 and upd.json()["supplier"]["whatsapp_opt_in"] is True

    # Excel import (.xlsx)
    ex = c.post(
        f"/api/v1/dealer/suppliers/{a['id']}/inventory/import-excel",
        headers=ADMIN,
        files={"file": ("stock.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert ex.status_code == 200 and ex.json()["imported"] == 2

    # SQL connector sync
    sql = c.post(f"/api/v1/dealer/suppliers/{a['id']}/connectors/sync", headers=ADMIN, json={
        "label": "MySQL Daily Export",
        "connector_type": "sql_script",
        "sql_text": "INSERT INTO stock (item, model, brand, qty, price) VALUES ('Proximity Sensor', 'E2E-X5', 'Omron', 9, 850);",
    })
    assert sql.status_code == 200 and sql.json()["imported"] == 1

    inv = c.get(f"/api/v1/dealer/suppliers/{a['id']}/inventory", headers=ADMIN).json()
    assert len(inv["items"]) == 4

    # Buyer searches & clicks shop -> creates dealer alert -> dealer responds with quote
    search = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = search["session_id"]
    c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "in_app",
        "company_name": "Tata Subassembly", "contact_phone": "+91 98888 77777",
    })
    alerts = c.get(f"/api/v1/dealer/alerts?supplier_id={a['id']}", headers=ADMIN).json()["alerts"]
    assert len(alerts) == 1 and alerts[0]["company_name"] == "Tata Subassembly"

    resp = c.post(f"/api/v1/dealer/alerts/{alerts[0]['id']}/respond", headers=ADMIN, json={
        "availability": "in_stock", "stock_quantity": 40, "unit_price": 145,
        "shipping_cost": 150, "delivery_days": 1, "brand": "SKF", "warranty_months": 12,
        "notes": "Ready today", "status": "quoted",
    })
    assert resp.status_code == 200 and resp.json()["quotation"]["status"] == "complete"

    # Sales metrics
    sales = c.get(f"/api/v1/dealer/suppliers/{a['id']}/sales", headers=ADMIN).json()
    assert sales["metrics"]["quoted_alerts"] == 1 and sales["metrics"]["inventory_count"] == 4


def test_company_selling_marketplace_and_direct_orders_and_reviews(env):
    c, svc, _ = env
    a, _ = seed(svc)

    # Seller factory posts surplus item
    listed = c.post("/api/v1/selling/listings", headers={"X-Dev-User": "seller-1"}, json={
        "company_name": "Bharat CNC Pvt Ltd", "contact_phone": "+91 98220 55000",
        "part_name": "Siemens 5HP VFD Drive", "model_number": "G120C-5HP",
        "manufacturer": "Siemens", "condition": "used", "quantity": 2,
        "unit_price": 18500, "lat": 18.63, "lng": 73.81, "address": "Bhosari Sector 7",
    })
    assert listed.status_code == 201
    lid = listed.json()["listing"]["id"]

    found = c.get("/api/v1/selling/listings?q=G120C&lat=18.6298&lng=73.7997").json()
    assert len(found["listings"]) == 1

    # Another factory buys 2 units via courier
    inq = c.post(f"/api/v1/selling/listings/{lid}/inquire", headers={"X-Dev-User": "buyer-2"}, json={
        "buyer_company": "Kiran Robotics", "buyer_phone": "+91 91111 22222",
        "quantity": 2, "fulfilment_type": "courier", "delivery_address": "Chakan MIDC Phase 2",
    })
    assert inq.status_code == 201
    iid = inq.json()["inquiry"]["id"]
    c.post(f"/api/v1/selling/inquiries/{iid}/status", headers={"X-Dev-User": "seller-1"}, json={"status": "accepted"})
    done = c.post(f"/api/v1/selling/inquiries/{iid}/status", headers={"X-Dev-User": "seller-1"}, json={"status": "completed"})
    assert done.status_code == 200
    assert svc.repo.t["company_listings"][lid]["status"] == "sold"

    # Direct pickup order from connected warehouse shop + verified review
    s = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = s["session_id"]
    pickup = c.post("/api/v1/orders/direct", json={
        "session_id": sid, "supplier_id": a["id"], "fulfilment_type": "pickup",
        "company_name": "Kiran Robotics", "contact_phone": "+91 91111 22222",
    })
    assert pickup.status_code == 201 and "navigation_url" in pickup.json()

    rev = c.post("/api/v1/reviews", json={
        "supplier_id": a["id"], "session_id": sid, "rating": 5, "stock_accuracy": 5, "comment": "Exact stock available!",
    })
    assert rev.status_code == 201
    revs = c.get(f"/api/v1/suppliers/{a['id']}/reviews").json()
    assert len(revs["reviews"]) == 1 and revs["reviews"][0]["rating"] == 5
