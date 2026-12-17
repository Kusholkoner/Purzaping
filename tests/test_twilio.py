"""Twilio WhatsApp Sandbox tests: consent/STOP, signature verification, inbound quote parsing,
monotonic status updates, retry, ask-shop dealer alerts, and call alerts."""
import base64
import hashlib
import hmac

from tests.test_flow import ADMIN, LOC, seed

BASE_URL = "https://test.partsfinder.local"
TOKEN = "twilio-test-secret"


def sign_twilio(path: str, params: dict[str, str], token: str = TOKEN) -> str:
    url = f"{BASE_URL}{path}"
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def test_twilio_consent_ask_shop_inbound_status_and_stop(env):
    c, svc, _ = env
    a, _ = seed(svc)

    # Search and find Shree Bearing House
    r = c.post("/api/v1/input/text", json={"text": "10 pieces 6205 bearing", "location": LOC}).json()
    sid = r["session_id"]

    # 1. Twilio mode MUST refuse without opt-in consent
    blocked = c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "twilio_sandbox",
        "company_name": "Alpha Forge Ltd", "contact_phone": "+91 90000 22222",
    })
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "consent_required"

    # 2. Record consent for supplier phone
    cons = c.post("/api/v1/twilio/consent", json={
        "phone": a["phone"], "opted_in": True, "supplier_id": a["id"],
    })
    assert cons.status_code == 200 and cons.json()["consent"]["opted_in"] is True

    # 3. Click-to-ask now succeeds, sends via Twilio, and creates a dealer alert
    asked = c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "twilio_sandbox",
        "company_name": "Alpha Forge Ltd", "contact_phone": "+91 90000 22222",
    })
    assert asked.status_code == 200
    msg_id = asked.json()["message"]["id"]
    row = svc.repo.t["whatsapp_messages"][msg_id]
    assert row["wa_message_id"] == "SM0001"
    assert len(svc.comm.twilio.sent) == 1
    assert "Alpha Forge Ltd" in svc.comm.twilio.sent[0][1]
    assert len(svc.repo.t["dealer_alerts"]) == 1

    # 4. Bad Twilio signature rejected (403)
    bad_hook = c.post("/api/v1/twilio/webhook/status",
                      data={"MessageSid": "SM0001", "MessageStatus": "delivered"},
                      headers={"X-Twilio-Signature": "bad"})
    assert bad_hook.status_code == 403

    # 5. Monotonic status callbacks: delivered -> late sent ignored
    p_del = {"MessageSid": "SM0001", "MessageStatus": "delivered"}
    assert c.post("/api/v1/twilio/webhook/status", data=p_del,
                  headers={"X-Twilio-Signature": sign_twilio("/api/v1/twilio/webhook/status", p_del)}).status_code == 200
    p_late = {"MessageSid": "SM0001", "MessageStatus": "sent"}
    res_late = c.post("/api/v1/twilio/webhook/status", data=p_late,
                      headers={"X-Twilio-Signature": sign_twilio("/api/v1/twilio/webhook/status", p_late)}).json()
    assert res_late["ignored_out_of_order"] is True
    assert svc.repo.t["whatsapp_messages"][msg_id]["status"] == "delivered"

    # 6. Inbound supplier reply -> parses quotation, auto-sends follow-up for missing shipping/delivery, dedupes replay
    in_params = {
        "From": "whatsapp:+919876543210",
        "To": "whatsapp:+14155238886",
        "Body": "Available SKF 6205 new, Rs 150 each",
        "MessageSid": "IN0001",
    }
    in_sig = sign_twilio("/api/v1/twilio/webhook/inbound", in_params)
    r_in = c.post("/api/v1/twilio/webhook/inbound", data=in_params, headers={"X-Twilio-Signature": in_sig})
    assert r_in.status_code == 200 and "<Response>" in r_in.text
    # Replay ignored
    c.post("/api/v1/twilio/webhook/inbound", data=in_params, headers={"X-Twilio-Signature": in_sig})
    inbound_msgs = [m for m in svc.repo.t["whatsapp_messages"].values() if m["direction"] == "in"]
    assert len(inbound_msgs) == 1
    assert len(svc.repo.t["supplier_quotations"]) == 1
    followups = [m for m in svc.repo.t["whatsapp_messages"].values() if m["purpose"] == "follow_up"]
    assert len(followups) == 1

    # 7. Replying STOP revokes consent immediately
    stop_params = {"From": "whatsapp:+919876543210", "Body": "STOP", "MessageSid": "IN0002"}
    c.post("/api/v1/twilio/webhook/inbound", data=stop_params,
           headers={"X-Twilio-Signature": sign_twilio("/api/v1/twilio/webhook/inbound", stop_params)})
    chk = c.get(f"/api/v1/twilio/consent/{a['phone']}").json()
    assert chk["opted_in"] is False


def test_twilio_retry_and_call_alert(env):
    c, svc, _ = env
    a, _ = seed(svc)
    c.post("/api/v1/twilio/consent", json={"phone": a["phone"], "opted_in": True, "supplier_id": a["id"]})

    r = c.post("/api/v1/input/text", json={"text": "5 pcs 6205 bearing", "location": LOC}).json()
    sid = r["session_id"]

    svc.comm.twilio.fail_next = True
    asked = c.post("/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": a["id"], "mode": "twilio_sandbox",
        "company_name": "Beta Gear Works", "contact_phone": "+91 90000 33333",
    }).json()
    mid = asked["message"]["id"]
    assert svc.repo.t["whatsapp_messages"][mid]["status"] == "failed"

    retried = c.post(f"/api/v1/twilio/retry/{mid}")
    assert retried.status_code == 200 and retried.json()["message"]["status"] == "queued"

    call = c.post("/api/v1/twilio/call-alert", json={
        "session_id": sid, "supplier_id": a["id"], "company_name": "Beta Gear Works",
        "part_name": "6205 Bearing", "buyer_phone": "+919000033333", "via_twilio_call": True,
    })
    assert call.status_code == 200
    assert call.json()["tel_url"] == "tel:+919876543210"
    assert call.json()["twilio_call"]["sid"] == "CA0001"
    assert c.post("/api/v1/twilio/test-send", headers=ADMIN, json={"to_phone": a["phone"], "body": "Ping"}).status_code == 200
