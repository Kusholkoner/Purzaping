"""Twilio WhatsApp Sandbox client, webhook signature verification, consent & dealer alerts."""
import asyncio
import base64
import hashlib
import hmac
import logging
import time
from xml.sax.saxutils import escape as xml_escape

import httpx

from app.core.config import Settings
from app.core.errors import AppError
from app.core.geo import norm_phone
from app.schemas import PartRequest

log = logging.getLogger("twilio")

STOP_KEYWORDS = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT"}
START_KEYWORDS = {"START", "YES", "UNSTOP"}


def format_twilio_wa(phone: str, default_cc: str = "91") -> str:
    p = (phone or "").strip()
    if p.lower().startswith("whatsapp:"):
        digits = norm_phone(p.split(":", 1)[1], default_cc)
        return f"whatsapp:+{digits}" if digits else p
    digits = norm_phone(p, default_cc)
    if not digits:
        raise AppError("invalid_phone", "Phone number is invalid for Twilio WhatsApp.", 422)
    return f"whatsapp:+{digits}"


def format_e164(phone: str, default_cc: str = "91") -> str:
    digits = norm_phone(phone, default_cc)
    if not digits:
        raise AppError("invalid_phone", "Phone number is invalid.", 422)
    return f"+{digits}"


def strip_twilio_wa(phone: str | None, default_cc: str = "91") -> str | None:
    if not phone:
        return None
    raw = phone.split(":", 1)[1] if phone.lower().startswith("whatsapp:") else phone
    return norm_phone(raw, default_cc)


def verify_twilio_signature(auth_token: str, url: str, params: dict[str, str], signature: str | None) -> bool:
    """Validate X-Twilio-Signature (HMAC-SHA1 over URL + sorted key/value pairs, base64)."""
    if not auth_token or not signature or not url:
        return False
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature.strip())


def build_dealer_inquiry_message(
    req: PartRequest,
    company_name: str,
    contact_phone: str | None,
    ask_courier: bool = True,
    note: str | None = None,
) -> str:
    urgent = {"critical": "URGENT (Line Stopped)", "high": "Urgent", "normal": "Standard"}.get(req.urgency, "Standard")
    lines = [
        f"PartsFinder Buyer Alert ({urgent})",
        f"Company: {company_name}",
        f"Part Needed: {req.part_name or 'Industrial Spare Part'}",
    ]
    if req.manufacturer:
        lines.append(f"Brand: {req.manufacturer}")
    if req.model_number:
        lines.append(f"Model / Part No: {req.model_number}")
    if req.dimensions:
        lines.append(f"Dimensions: {req.dimensions}")
    if req.specifications:
        specs = ", ".join(f"{k}: {v}" for k, v in req.specifications.items())
        lines.append(f"Specs: {specs}")
    if req.quantity:
        lines.append(f"Quantity: {req.quantity} units")
    if note:
        lines.append(f"Note: {note}")
    lines.append("")
    lines.append("Please reply with:")
    lines.append("1. Stock availability & brand/condition")
    lines.append("2. Overall part price (unit price & total)")
    if ask_courier:
        lines.append("3. Courier / delivery charges & estimated delivery days")
    lines.append("4. Warranty & your contact number for deal confirmation")
    if contact_phone:
        lines.append(f"\nBuyer Contact Phone: {contact_phone}")
    lines.append("\nReply STOP to opt out of WhatsApp alerts.")
    return "\n".join(lines)


class TwilioWhatsAppClient:
    """Twilio REST client for WhatsApp Sandbox, SMS alerts, and Voice call alerts."""

    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = asyncio.Lock()
        self._last_sent_ts = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.s.twilio_account_sid and self.s.twilio_auth_token and self.s.twilio_whatsapp_number)

    @property
    def voice_configured(self) -> bool:
        return bool(self.s.twilio_account_sid and self.s.twilio_auth_token and self.s.twilio_sms_number)

    async def _throttle(self):
        interval = max(0.0, float(self.s.twilio_min_interval_s))
        if interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            wait = interval - (now - self._last_sent_ts)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_sent_ts = time.monotonic()

    async def _post_form(self, resource: str, data: dict[str, str]) -> dict:
        if not (self.s.twilio_account_sid and self.s.twilio_auth_token):
            raise AppError("twilio_not_configured", "Twilio credentials are not configured.", 503)
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.s.twilio_account_sid}/{resource}"
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(url, auth=(self.s.twilio_account_sid, self.s.twilio_auth_token), data=data)
            if r.status_code >= 400:
                detail = r.json().get("message") if "application/json" in r.headers.get("content-type", "") else r.text[:200]
                raise AppError("twilio_send_failed", f"Twilio rejected request ({r.status_code}): {detail}", 502)
            return r.json()
        except httpx.TransportError as exc:
            raise AppError("twilio_unreachable", "Twilio API unreachable.", 502) from exc

    async def send_whatsapp(self, to_phone: str, body: str, status_callback: str | None = None) -> dict:
        if not self.configured:
            raise AppError("twilio_not_configured", "Twilio WhatsApp Sandbox is not configured.", 503)
        await self._throttle()
        from_num = self.s.twilio_whatsapp_number
        if not from_num.lower().startswith("whatsapp:"):
            from_num = format_twilio_wa(from_num, self.s.default_country_code)
        to_num = format_twilio_wa(to_phone, self.s.default_country_code)
        payload = {"From": from_num, "To": to_num, "Body": body[:1600]}
        if status_callback:
            payload["StatusCallback"] = status_callback
        elif self.s.public_base_url:
            payload["StatusCallback"] = f"{self.s.public_base_url.rstrip('/')}/api/v1/twilio/webhook/status"
        res = await self._post_form("Messages.json", payload)
        return {"sid": res.get("sid"), "status": res.get("status", "queued")}

    async def send_sms(self, to_phone: str, body: str) -> dict:
        if not self.voice_configured:
            raise AppError("twilio_sms_not_configured", "TWILIO_SMS_NUMBER is not configured.", 503)
        payload = {
            "From": format_e164(self.s.twilio_sms_number, self.s.default_country_code),
            "To": format_e164(to_phone, self.s.default_country_code),
            "Body": body[:1600],
        }
        res = await self._post_form("Messages.json", payload)
        return {"sid": res.get("sid"), "status": res.get("status", "queued")}

    async def place_voice_alert_call(self, to_phone: str, announcement: str) -> dict:
        if not self.voice_configured:
            raise AppError("twilio_voice_not_configured", "Twilio Voice/SMS number is not configured.", 503)
        twiml = f"<Response><Say voice='alice'>{xml_escape(announcement[:400])}</Say></Response>"
        payload = {
            "From": format_e164(self.s.twilio_sms_number, self.s.default_country_code),
            "To": format_e164(to_phone, self.s.default_country_code),
            "Twiml": twiml,
        }
        res = await self._post_form("Calls.json", payload)
        return {"sid": res.get("sid"), "status": res.get("status", "queued")}
