"""Real-API & real-data verification script for PartsFinder MVP.
Tests configured external providers (Supabase, Gemini, Sarvam, Google Maps Demo, Twilio Sandbox)
and runs an end-to-end API flow using live Gemini + Sarvam + local or running backend.

Usage:
  python -m scripts.verify_real_apis
  python -m scripts.verify_real_apis --base-url http://127.0.0.1:8000
  python -m scripts.verify_real_apis --twilio-to +9198XXXXXXXX
"""
import argparse
import asyncio
import base64
import os
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.services.llm import GeminiLLM
from app.services.twilio_whatsapp import TwilioWhatsAppClient
from app.services.voice.audio_utils import validate_audio
from app.services.voice.stt_service import SarvamSTTService
from app.services.voice.tts_service import SarvamTTSService


def _section(title: str):
    print(f"\n=== {title} ===")


async def check_supabase(s):
    _section("1. Supabase")
    if not (s.supabase_url and s.supabase_service_key):
        print("SKIP: SUPABASE_URL / SUPABASE_SERVICE_KEY blank -> using DB_BACKEND=memory")
        return False
    host = urlparse(s.supabase_url).hostname or ""
    try:
        ip = socket.gethostbyname(host)
        print(f"DNS OK: {host} -> {ip}")
    except Exception as exc:
        print(f"FAIL: Cannot resolve {host} ({exc}). Check your active Supabase URL or set DB_BACKEND=memory.")
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            for tbl in ("suppliers", "supplier_inventory", "dealer_alerts", "supplier_consents", "company_listings"):
                r = await c.get(f"{s.supabase_url.rstrip('/')}/rest/v1/{tbl}?select=id&limit=1",
                                headers={"apikey": s.supabase_service_key, "Authorization": f"Bearer {s.supabase_service_key}"})
                print(f"  table {tbl}: HTTP {r.status_code}")
                if r.status_code == 404:
                    print("  HINT: Run supabase_setup.sql in Supabase SQL Editor.")
                    return False
        return True
    except Exception as exc:
        print(f"FAIL: Supabase REST error: {exc}")
        return False


async def check_gemini(s):
    _section("2. Gemini LLM")
    if not s.gemini_api_key:
        print("SKIP: GEMINI_API_KEY not set")
        return False
    from app.services.part_parser import parse_part_request
    llm = GeminiLLM(s)
    res = await parse_part_request(llm, "Need 10 pcs SKF 6205-2RS bearing urgent", None, "text")
    print(f"OK ({llm.model}): {res.model_dump()}")
    return True


async def check_sarvam(s):
    _section("3. Sarvam AI (TTS + STT)")
    if not s.sarvam_api_key or s.sarvam_api_key == "your_api_key":
        print("SKIP: SARVAM_API_KEY not set")
        return False
    tts = await SarvamTTSService(s).synthesize("Need 10 pieces of 6205 bearing urgently.", "en-IN")
    wav = base64.b64decode(tts.audio_b64)
    info = validate_audio(wav, s.voice_max_audio_bytes, s.voice_sync_max_seconds)
    stt = await SarvamSTTService(s).transcribe(wav, info, mode="transcribe", language_code="en-IN")
    print(f"OK TTS={tts.model}/{tts.speaker} ({tts.processing_ms}ms) -> STT={stt.model} -> {stt.transcript!r}")
    return True


async def check_maps(s):
    _section("4. Google Maps Demo")
    key = s.google_maps_demo_key or s.google_maps_api_key
    if not key:
        print("INFO: No GOOGLE_MAPS_DEMO_KEY set -> Demo Radar fallback active.")
        return False
    from app.services.discovery.google import GooglePlacesClient
    client = GooglePlacesClient(s, api_key=key)
    items = await client.search_text(18.6298, 73.7997, 10000, "bearing dealer")
    print(f"OK Google Places Demo: returned {len(items)} places")
    return True


async def check_twilio(s, twilio_to: str | None):
    _section("5. Twilio WhatsApp Sandbox")
    tw = TwilioWhatsAppClient(s)
    if not tw.configured:
        print("INFO: TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WHATSAPP_NUMBER not set.")
        return False
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}.json",
                        auth=(s.twilio_account_sid, s.twilio_auth_token))
        print(f"Twilio account status: HTTP {r.status_code}")
        if r.status_code != 200:
            print(f"  Detail: {r.text[:200]}")
            return False
    if twilio_to:
        out = await tw.send_whatsapp(twilio_to, "PartsFinder real-API test: Twilio WhatsApp Sandbox is live!")
        print(f"Sent real WhatsApp message to {twilio_to}: {out}")
    else:
        print("TIP: Pass --twilio-to +91XXXXXXXXXX (after joining sandbox) to send a live WhatsApp test message.")
    return True


def run_e2e_flow(base_url: str, admin_key: str):
    _section("6. End-to-End Real-Data API Flow")
    h_admin = {"X-Admin-Key": admin_key} if admin_key else {}

    print("a) /health")
    r = httpx.get(f"{base_url}/health", timeout=5)
    r.raise_for_status()
    print("  ", r.json())

    print("b) /api/v1/demo/seed")
    seed = httpx.post(f"{base_url}/api/v1/demo/seed", timeout=10)
    seed.raise_for_status()
    print("  ", seed.json())

    print("c) Live AI text search (/api/v1/input/text)")
    sr = httpx.post(f"{base_url}/api/v1/input/text", json={
        "text": "Need 5 pieces SKF 6205-2RS ball bearing urgent",
        "location": {"lat": 18.6298, "lng": 73.7997},
    }, timeout=30)
    sr.raise_for_status()
    sj = sr.json()
    sid = sj["session_id"]
    top = sj["data"]["suppliers"][0]
    print(f"  State={sj['data']['state']}, Top match={top['name']} ({top['inventory_status']}), markers={len(sj['data']['map']['markers'])}")

    print("d) Google Maps Demo search (/api/v1/maps/places/search)")
    mp = httpx.get(f"{base_url}/api/v1/maps/places/search?query=bearing&lat=18.6298&lng=73.7997&radius_km=10", timeout=10)
    mp.raise_for_status()
    print(f"  Markers returned={len(mp.json()['map']['markers'])}, demo_mode={mp.json()['demo_mode']}")

    print("e) Click-to-ask connected shop + Dealer alert (/api/v1/communication/ask-shop)")
    ask = httpx.post(f"{base_url}/api/v1/communication/ask-shop", json={
        "session_id": sid, "supplier_id": top["supplier_id"], "mode": "in_app",
        "company_name": "Real Test Forgings Pvt Ltd", "contact_phone": "+91 98220 11111",
    }, timeout=10)
    ask.raise_for_status()
    alert = ask.json()["alert"]
    print(f"  Alert created: id={alert['id']}, status={alert['status']}")

    print("f) Dealer responds with price & courier charge (/api/v1/dealer/alerts/{id}/respond)")
    rep = httpx.post(f"{base_url}/api/v1/dealer/alerts/{alert['id']}/respond", headers=h_admin, json={
        "availability": "in_stock", "stock_quantity": 40, "unit_price": 150,
        "shipping_cost": 120, "delivery_days": 1, "brand": "SKF", "warranty_months": 12,
        "notes": "In stock, courier via DTDC", "status": "quoted",
    }, timeout=10)
    rep.raise_for_status()
    q_id = rep.json()["quotation"]["id"]
    print(f"  Quotation status={rep.json()['quotation']['status']}")

    print("g) Comparison (/api/v1/comparison/generate)")
    cmp_ = httpx.post(f"{base_url}/api/v1/comparison/generate", json={"session_id": sid}, timeout=10)
    cmp_.raise_for_status()
    print(f"  Best overall={cmp_.json()['best_overall']['name']}")

    print("h) Direct Courier Order -> Payment Claim -> Verify -> Dispatch -> Review")
    ord_ = httpx.post(f"{base_url}/api/v1/orders/direct", json={
        "session_id": sid, "supplier_id": top["supplier_id"], "fulfilment_type": "courier",
        "company_name": "Real Test Forgings Pvt Ltd", "contact_phone": "+91 98220 11111",
        "delivery_address": "Plot 12, Bhosari MIDC, Pune", "mode": "in_app",
        "idempotency_key": f"verify-{int(time.time())}",
    }, timeout=10)
    ord_.raise_for_status()
    oid = ord_.json()["order"]["id"]
    tot = ord_.json()["order"]["total_amount"]
    httpx.post(f"{base_url}/api/v1/orders/{oid}/payment/instructions",
               json={"payee_name": top["name"], "upi_id": "dealer@upi"}, timeout=10).raise_for_status()
    httpx.post(f"{base_url}/api/v1/orders/{oid}/payment",
               json={"reference": "UTR99887766", "amount": tot}, timeout=10).raise_for_status()
    if admin_key:
        httpx.post(f"{base_url}/api/v1/orders/{oid}/payment/verify", headers=h_admin,
                   json={"reference": "UTR99887766", "amount": tot}, timeout=10).raise_for_status()
        httpx.post(f"{base_url}/api/v1/orders/{oid}/shipment", headers=h_admin,
                   json={"carrier": "DTDC", "tracking_number": "DTDC-9988", "status": "dispatched"}, timeout=10).raise_for_status()
    rev = httpx.post(f"{base_url}/api/v1/reviews", json={
        "supplier_id": top["supplier_id"], "order_id": oid, "session_id": sid,
        "rating": 5, "stock_accuracy": 5, "comment": "Fast dispatch & exact SKF bearing",
    }, timeout=10)
    rev.raise_for_status()
    print(f"  Order={oid} (total INR {tot}), verified_purchase review={rev.json()['review']['verified_purchase']}")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None, help="Existing running API base URL (e.g. http://127.0.0.1:8000)")
    parser.add_argument("--twilio-to", default=None, help="Opted-in WhatsApp phone to send a real Twilio Sandbox ping")
    parser.add_argument("--skip-e2e", action="store_true", help="Only run provider health checks")
    args = parser.parse_args()

    s = get_settings()
    sb_ok = await check_supabase(s)
    await check_gemini(s)
    await check_sarvam(s)
    await check_maps(s)
    await check_twilio(s, args.twilio_to)

    if args.skip_e2e:
        return

    if args.base_url:
        run_e2e_flow(args.base_url.rstrip("/"), s.admin_api_key)
        return

    env = {**os.environ}
    if not sb_ok:
        env["DB_BACKEND"] = "memory"
    port = 8019
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(30):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).status_code == 200:
                    break
            except Exception:
                time.sleep(0.3)
        run_e2e_flow(f"http://127.0.0.1:{port}", s.admin_api_key)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
