"""Cashfree Sandbox payment gateway & signed webhook tests."""
import base64
import hashlib
import hmac
import json

from tests.test_flow import ADMIN, LOC, seed


def _cf_sign(secret: str, ts: str, raw: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + raw, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _create_order(c, svc):
    a, _ = seed(svc)
    s = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = s["session_id"]
    sel = c.post("/api/v1/communication/select", json={"session_id": sid, "supplier_ids": [a["id"]]}).json()
    sel_id = sel["selected"][0]["id"]
    q = c.post("/api/v1/quotations", json={
        "session_id": sid, "selected_supplier_id": sel_id,
        "raw_message": "In stock. SKF 6205 new, Rs 150 each, shipping Rs 200, delivery 2 days",
    }).json()["quotation"]
    order = c.post("/api/v1/orders", json={
        "session_id": sid, "quotation_id": q["id"],
        "delivery_address": "Plot 5, MIDC Bhosari, Pune",
        "idempotency_key": "cf-test-order-001",
    }).json()["order"]
    return order


def test_cashfree_webhook_signature_and_idempotency(env):
    c, svc, _ = env
    order = _create_order(c, svc)
    oid = order["id"]
    total = order["total_amount"]

    payload = {
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {
            "order": {"order_id": oid, "order_amount": total, "order_currency": "INR"},
            "payment": {"cf_payment_id": 987654321, "payment_status": "SUCCESS", "payment_amount": total, "bank_reference": "CFUTR001"},
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    ts = "1734260000000"

    # Bad signature -> 403
    bad = c.post("/api/v1/webhooks/cashfree", content=raw,
                 headers={"x-webhook-timestamp": ts, "x-webhook-signature": "invalid"})
    assert bad.status_code == 403

    # Non-success webhook -> ignored
    fail_raw = json.dumps({"type": "PAYMENT_FAILED_WEBHOOK", "data": {}}).encode("utf-8")
    fail_sig = _cf_sign("pay-secret", ts, fail_raw)
    ign = c.post("/api/v1/webhooks/cashfree", content=fail_raw,
                 headers={"x-webhook-timestamp": ts, "x-webhook-signature": fail_sig})
    assert ign.status_code == 200 and ign.json()["status"] == "ignored"
    assert svc.repo.t["orders"][oid]["status"] != "paid"

    # Valid Cashfree webhook -> marks order paid
    sig = _cf_sign("pay-secret", ts, raw)
    ok = c.post("/api/v1/webhooks/cashfree", content=raw,
                headers={"x-webhook-timestamp": ts, "x-webhook-signature": sig})
    assert ok.status_code == 200 and ok.json()["order_status"] == "paid"
    assert svc.repo.t["orders"][oid]["status"] == "paid"

    # Idempotent replay
    rep = c.post("/api/v1/webhooks/cashfree", content=raw,
                 headers={"x-webhook-timestamp": ts, "x-webhook-signature": sig})
    assert rep.status_code == 200 and rep.json()["idempotent_replay"] is True


def test_cashfree_session_and_dev_simulator(env, monkeypatch):
    c, svc, _ = env
    order = _create_order(c, svc)
    oid = order["id"]

    # Without Cashfree keys -> 503
    missing = c.post(f"/api/v1/orders/{oid}/cashfree/session", json={"customer_phone": "9876543210"})
    assert missing.status_code == 503

    # With mocked Cashfree Sandbox API
    svc.settings.cashfree_client_id = "TEST_CF_ID"
    svc.settings.cashfree_client_secret = "TEST_CF_SECRET"

    class FakeResp:
        status_code = 200
        headers = {"content-type": "application/json"}
        def json(self):
            return {"cf_order_id": "cf_123", "order_id": oid, "payment_session_id": "session_abc", "order_status": "ACTIVE"}

    class FakeClient:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, *a, **kw): return FakeResp()

    monkeypatch.setattr("app.services.cashfree.httpx.AsyncClient", FakeClient)
    sess = c.post(f"/api/v1/orders/{oid}/cashfree/session", json={"customer_phone": "9876543210"})
    assert sess.status_code == 200 and sess.json()["payment_session_id"] == "session_abc" and sess.json()["sandbox"] is True

    # Dev simulator requires admin key
    assert c.post(f"/api/v1/orders/{oid}/cashfree/simulate-test").status_code == 403
    sim = c.post(f"/api/v1/orders/{oid}/cashfree/simulate-test", headers=ADMIN)
    assert sim.status_code == 200 and sim.json()["order_status"] == "paid"


def test_cashfree_409_reuse_and_verify_status_states(env, monkeypatch):
    c, svc, _ = env
    a, _ = seed(svc)
    s = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = s["session_id"]
    sel = c.post("/api/v1/communication/select", json={"session_id": sid, "supplier_ids": [a["id"]]}).json()
    sel_id = sel["selected"][0]["id"]
    q = c.post("/api/v1/quotations", json={
        "session_id": sid, "selected_supplier_id": sel_id,
        "raw_message": "In stock. SKF 6205 new, Rs 150 each, shipping Rs 200, delivery 2 days",
    }).json()["quotation"]
    order = c.post("/api/v1/orders", json={
        "session_id": sid, "quotation_id": q["id"],
        "fulfilment_type": "pickup",
        "payment_option": "partial",
        "delivery_address": "Plot 5, MIDC Bhosari, Pune",
        "idempotency_key": "cf-test-order-partial-002",
    }).json()["order"]
    oid = order["id"]
    payable_now = order["payable_now_amount"]

    svc.settings.cashfree_client_id = "TEST_CF_ID"
    svc.settings.cashfree_client_secret = "TEST_CF_SECRET"

    state = {"post_status": 409, "cf_status": "ACTIVE", "cf_session": "session_reused_409"}

    class FakeResp:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.headers = {"content-type": "application/json"}
            self.text = json.dumps(body)

        def json(self):
            return self._body

    class FakeClient:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

        async def post(self, *a, **kw):
            return FakeResp(state["post_status"], {"message": "order with same id is already present"})

        async def get(self, *a, **kw):
            return FakeResp(200, {
                "cf_order_id": "cf_409",
                "order_id": oid,
                "payment_session_id": state["cf_session"],
                "order_status": state["cf_status"],
                "order_amount": payable_now,
            })

    monkeypatch.setattr("app.services.cashfree.httpx.AsyncClient", FakeClient)

    # 409 from Cashfree on duplicate session call reuses existing ACTIVE session
    reused = c.post(f"/api/v1/orders/{oid}/cashfree/session", json={"customer_phone": "9876543210"})
    assert reused.status_code == 200 and reused.json()["payment_session_id"] == "session_reused_409"

    # Pending Cashfree verification returns pending
    v_pending = c.post(f"/api/v1/orders/{oid}/cashfree/verify-status")
    assert v_pending.status_code == 200 and v_pending.json()["status"] == "pending"

    # Expired Cashfree order returns failed
    state["cf_status"] = "EXPIRED"
    v_failed = c.post(f"/api/v1/orders/{oid}/cashfree/verify-status")
    assert v_failed.status_code == 200 and v_failed.json()["status"] == "failed"

    # Paid Cashfree order marks advance partial_paid and subsequent checks replay cleanly
    state["cf_status"] = "PAID"
    v_paid = c.post(f"/api/v1/orders/{oid}/cashfree/verify-status")
    assert v_paid.status_code == 200
    assert v_paid.json()["status"] == "ok" and v_paid.json()["order_status"] == "partial_paid"

    v_replay = c.post(f"/api/v1/orders/{oid}/cashfree/verify-status")
    assert v_replay.status_code == 200 and v_replay.json()["idempotent_replay"] is True

    # Already partial_paid order refuses duplicate online payment session
    dup_sess = c.post(f"/api/v1/orders/{oid}/cashfree/session", json={"customer_phone": "9876543210"})
    assert dup_sess.status_code == 409

