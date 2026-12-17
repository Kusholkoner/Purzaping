"""Unified MessagingProvider abstraction: Meta WhatsApp Business API primary, Twilio optional fallback."""
import logging
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.core.db import Repo, now_iso
from app.core.errors import AppError
from app.core.geo import norm_phone
from app.services import twilio_whatsapp as tw
from app.services import whatsapp as wa

log = logging.getLogger("messaging")


@dataclass
class MessagingResult:
    provider: str                    # "meta" | "twilio" | "click_to_chat" | "none"
    status: str                      # "sent" | "queued" | "link_generated" | "failed" | "unconfigured"
    message_id: str | None = None
    whatsapp_link: str | None = None
    error: str | None = None


class MessagingProvider(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def send_text(self, to_phone: str, body: str) -> MessagingResult: ...

    async def send_template(self, to_phone: str, template_name: str, lang: str, params: list[str]) -> MessagingResult: ...


class MetaWhatsAppProvider:
    """Default & primary WhatsApp provider via Meta Cloud API."""
    name = "meta"

    def __init__(self, client: wa.WhatsAppCloudClient):
        self.client = client

    @property
    def configured(self) -> bool:
        return bool(getattr(self.client, "configured", False))

    async def send_text(self, to_phone: str, body: str) -> MessagingResult:
        wid = await self.client.send_text(to_phone, body)
        return MessagingResult(provider=self.name, status="sent", message_id=wid)

    async def send_template(self, to_phone: str, template_name: str, lang: str, params: list[str]) -> MessagingResult:
        wid = await self.client.send_template(to_phone, template_name, lang, params)
        return MessagingResult(provider=self.name, status="sent", message_id=wid)


class TwilioFallbackProvider:
    """Optional secondary WhatsApp provider; active only when ENABLE_TWILIO_FALLBACK=true."""
    name = "twilio"

    def __init__(self, client: tw.TwilioWhatsAppClient, enabled: bool):
        self.client = client
        self.enabled = enabled

    @property
    def configured(self) -> bool:
        return bool(self.enabled and getattr(self.client, "configured", False))

    async def send_text(self, to_phone: str, body: str) -> MessagingResult:
        res = await self.client.send_whatsapp(to_phone, body)
        return MessagingResult(
            provider=self.name,
            status=res.get("status", "sent"),
            message_id=res.get("sid"),
        )

    async def send_template(self, to_phone: str, template_name: str, lang: str, params: list[str]) -> MessagingResult:
        body = " ".join(params)
        return await self.send_text(to_phone, body)


class MessagingService:
    """Routes outbound WhatsApp messages (Meta primary, Twilio optional fallback) and stores in-app notifications."""

    def __init__(self, repo: Repo, settings: Settings, cloud: wa.WhatsAppCloudClient,
                 twilio: tw.TwilioWhatsAppClient | None = None):
        self.repo = repo
        self.s = settings
        self.meta = MetaWhatsAppProvider(cloud)
        self.twilio_client = twilio or tw.TwilioWhatsAppClient(settings)
        self.fallback = TwilioFallbackProvider(self.twilio_client, settings.enable_twilio_fallback)

    def active_provider(self) -> MessagingProvider | None:
        if self.meta.configured:
            return self.meta
        if self.fallback.configured:
            return self.fallback
        return None

    async def send_whatsapp(
        self,
        to_phone: str | None,
        body: str,
        *,
        prefer_template: bool = False,
    ) -> MessagingResult:
        norm = norm_phone(to_phone, self.s.default_country_code) if to_phone else None
        if not norm:
            return MessagingResult(provider="none", status="unconfigured", error="No valid phone number")

        if self.meta.configured:
            try:
                if prefer_template and self.s.whatsapp_template_name:
                    return await self.meta.send_template(
                        norm,
                        self.s.whatsapp_template_name,
                        self.s.whatsapp_template_lang,
                        [wa.single_line(body)],
                    )
                return await self.meta.send_text(norm, body)
            except AppError as exc:
                log.warning("Meta WhatsApp send failed (%s); checking fallback", exc.code)
                if not self.fallback.configured:
                    return MessagingResult(
                        provider="meta",
                        status="failed",
                        whatsapp_link=wa.click_to_chat_link(norm, body),
                        error=exc.message,
                    )

        if self.fallback.configured:
            try:
                return await self.fallback.send_text(norm, body)
            except AppError as exc:
                log.warning("Fallback WhatsApp send failed (%s)", exc.code)
                return MessagingResult(
                    provider="twilio",
                    status="failed",
                    whatsapp_link=wa.click_to_chat_link(norm, body),
                    error=exc.message,
                )

        return MessagingResult(
            provider="click_to_chat",
            status="link_generated",
            whatsapp_link=wa.click_to_chat_link(norm, body),
        )

    async def notify(
        self,
        *,
        user_id: str | None,
        title: str,
        body: str,
        kind: str = "info",
        ref_id: str | None = None,
        supplier_id: str | None = None,
        link_tab: str | None = None,
        phone: str | None = None,
        send_whatsapp: bool = True,
    ) -> dict | None:
        """Create an in-app notification and optionally send a WhatsApp notification via MessagingProvider."""
        notif = None
        if user_id:
            payload = {
                "user_id": user_id,
                "kind": kind,
                "title": title,
                "body": body,
                "ref_id": ref_id,
                "read": False,
                "created_at": now_iso(),
            }
            if supplier_id:
                payload["supplier_id"] = supplier_id
            if link_tab:
                payload["link_tab"] = link_tab
            notif = await self.repo.insert("notifications", payload)
        if send_whatsapp and phone and self.active_provider() is not None:
            try:
                await self.send_whatsapp(phone, f"{title}\n\n{body}")
            except Exception as exc:  # noqa: BLE001
                log.warning("WhatsApp notification skipped: %s", type(exc).__name__)
        return notif
