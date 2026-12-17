import os, re

for k, v in {"APP_ENV": "dev", "AUTH_MODE": "disabled",
             "ADMIN_API_KEY": "admin-test-key", "WHATSAPP_APP_SECRET": "wa-secret", "WHATSAPP_VERIFY_TOKEN": "verify-me",
             "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "123", "PAYMENT_WEBHOOK_SECRET": "pay-secret",
             "CASHFREE_CLIENT_ID": "", "CASHFREE_CLIENT_SECRET": "",
             "TWILIO_ACCOUNT_SID": "ACtest123", "TWILIO_AUTH_TOKEN": "twilio-test-secret",
             "TWILIO_WHATSAPP_NUMBER": "whatsapp:+14155238886", "TWILIO_SMS_NUMBER": "+14155238886",
             "PUBLIC_BASE_URL": "https://test.partsfinder.local", "TWILIO_MIN_INTERVAL_S": "0",
             "RATE_LIMIT_PER_MIN": "100000", "SUPABASE_URL": "", "DB_BACKEND": "memory"}.items():
    os.environ[k] = v
if not os.getenv("LIVE"):
    os.environ["SARVAM_API_KEY"] = "test"

import pytest
from fastapi.testclient import TestClient

from app import deps
from app.core.config import get_settings
from app.core.db import InMemoryRepo
from app.main import app


class FakeLLM:
    image_result = {"component_name": "Ball bearing", "category": "bearing", "visible_markings": [],
                    "possible_model": "6205", "model_visible_in_image": False,
                    "specifications": {"type": "deep groove"}, "confidence": 0.7}

    async def json(self, prompt, image=None):
        if image is not None:
            return dict(self.image_result)
        if "supplier's quotation" in prompt:
            t = prompt.split("REPLY:", 1)[1].lower()
            g = lambda p: (m.group(1) if (m := re.search(p, t)) else None)
            num = lambda x: float(x) if x else None
            return {"availability": "out_of_stock" if "no stock" in t else ("in_stock" if ("stock" in t or "available" in t) else "unknown"),
                    "unit_price": num(g(r"(?<!shipping )rs\.?\s*(\d+)")), "brand": "SKF" if "skf" in t else None,
                    "warranty_months": num(g(r"(\d+)\s*months?")), "shipping_cost": num(g(r"shipping\s*(?:rs\.?)?\s*(\d+)")),
                    "delivery_days": num(g(r"(\d+)\s*days?")), "spec_match": "exact" if "6205" in t else "unknown",
                    "condition": "new" if "new" in t else None}
        t = prompt.split("MESSAGE:", 1)[1].lower()
        g = lambda p: (m.group(1) if (m := re.search(p, t)) else None)
        return {"part_name": g(r"(bearing|motor|belt|contactor)"), "model_number": g(r"\b(\d{4}(?:-?[a-z0-9]+)?)\b"),
                "quantity": int(g(r"(\d+)\s*(?:pieces|pcs|units)") or 0) or None,
                "urgency": "high" if "urgent" in t else "normal"}

    async def text(self, prompt):
        return "[translated] " + prompt.split("\n\n", 1)[-1]


class FakePlaces:
    def __init__(self):
        self.items = [
            {"place_id": "pA", "name": "Shree Bearing House", "address": "Bhosari MIDC", "lat": 18.6398, "lng": 73.7997,
             "phone": "098765 43210", "rating": 4.4, "review_count": 120, "maps_url": "https://maps/pA"},
            {"place_id": "pC", "name": "Om Industrial Traders", "address": "Pimpri", "lat": 18.6498, "lng": 73.7997,
             "phone": "9822012345", "rating": 4.0, "review_count": 8, "maps_url": "https://maps/pC"},
            {"place_id": "pD", "name": "Far Away Spares", "address": "Pune", "lat": 18.8298, "lng": 73.7997,
             "phone": "9000000000", "rating": 5.0, "review_count": 2, "maps_url": "https://maps/pD"}]

    async def search_text(self, lat, lng, radius_m, query):
        return list(self.items)


class FakeRoutes:
    async def matrix(self, lat, lng, dests):
        return {i: {"duration_s": 600 + i * 300, "distance_m": 1500 + i * 1000} for i in range(len(dests))}


class FakeCloud:
    configured = True
    def __init__(self): self.sent = []
    async def send_text(self, to, body): self.sent.append((to, body)); return f"wamid.{len(self.sent)}"
    async def send_template(self, to, name, lang, params): self.sent.append((to, params)); return f"wamid.{len(self.sent)}"


class FakeTwilio:
    configured = True
    voice_configured = True

    def __init__(self):
        self.sent = []
        self.calls = []
        self.fail_next = False

    async def send_whatsapp(self, to_phone, body, status_callback=None):
        if self.fail_next:
            self.fail_next = False
            from app.core.errors import AppError
            raise AppError("twilio_send_failed", "Simulated Twilio failure", 502)
        self.sent.append((to_phone, body))
        return {"sid": f"SM{len(self.sent):04d}", "status": "queued"}

    async def place_voice_alert_call(self, to_phone, announcement):
        self.calls.append((to_phone, announcement))
        return {"sid": f"CA{len(self.calls):04d}", "status": "queued"}


@pytest.fixture
def env(monkeypatch):
    repo, cloud, twilio = InMemoryRepo(), FakeCloud(), FakeTwilio()
    svc = deps.build_services(get_settings(), repo=repo, llm=FakeLLM(), places=FakePlaces(),
                              routes=FakeRoutes(), cloud=cloud, twilio=twilio)
    app.dependency_overrides[deps.get_services] = lambda: svc
    monkeypatch.setattr(deps, "get_services", lambda: svc)
    yield TestClient(app), svc, cloud
    app.dependency_overrides.clear()
