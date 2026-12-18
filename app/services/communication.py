"""Supplier selection, WhatsApp & Twilio dispatch tracking, consent, dealer alerts & webhook ingestion."""
import hashlib
import logging
import uuid

from app.core.config import Settings
from app.core.db import Repo, now_iso
from app.core.errors import AppError, DuplicateError
from app.core.geo import norm_phone
from app.schemas import PartRequest
from app.services import twilio_whatsapp as tw
from app.services import whatsapp as wa
from app.services.discovery.service import resolve_supplier_view
from app.services.quotations import FOLLOWUP_LIMIT, QuotationService
from app.services.sessions import SessionService, State

log = logging.getLogger("comm")
_RANK = {"created": 0, "link_generated": 1, "queued": 1, "user_confirmed_sent": 2, "sent": 2,
         "delivered": 3, "read": 4, "failed": 9, "received": 5}
_TWILIO_STATUS_MAP = {
    "accepted": "queued", "queued": "queued", "scheduled": "queued",
    "sending": "sent", "sent": "sent",
    "delivered": "delivered", "read": "read",
    "failed": "failed", "undelivered": "failed", "canceled": "failed",
}
MAX_SELECT = 10
_VALID_MODES = {"click_to_chat", "cloud_api", "twilio_sandbox", "in_app", "auto"}


def resolve_send_mode(mode: str | None, cloud, twilio, enable_twilio_fallback: bool = False) -> str:
    """Meta Cloud API is primary; Twilio only when fallback flag is enabled or explicitly chosen; else click-to-chat."""
    requested = (mode or "auto").strip()
    if requested not in _VALID_MODES:
        requested = "auto"
    if requested == "twilio_sandbox":
        if getattr(twilio, "configured", False):
            return "twilio_sandbox"
        requested = "auto"
    if requested == "auto":
        if getattr(cloud, "configured", False):
            return "cloud_api"
        if enable_twilio_fallback and getattr(twilio, "configured", False):
            return "twilio_sandbox"
        return "click_to_chat"
    if requested == "cloud_api" and not getattr(cloud, "configured", False):
        if enable_twilio_fallback and getattr(twilio, "configured", False):
            return "twilio_sandbox"
        return "click_to_chat"
    return requested


def _dedupe(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:40]


VALID_RESPONSE_STATUSES = {"pending", "available", "not_available", "partial"}


def derive_alert_response_status(alert: dict) -> str:
    rs = (alert.get("response_status") or "").strip().lower()
    if rs in VALID_RESPONSE_STATUSES:
        return rs
    q = alert.get("quote") or {}
    avail = (q.get("availability") or "").strip().lower()
    if alert.get("status") == "closed" or avail in ("out_of_stock", "not_available"):
        return "not_available"
    if avail == "partial":
        return "partial"
    if alert.get("status") == "quoted" or q:
        return "available"
    return "pending"


def normalize_alert_record(alert: dict) -> dict:
    """Return a shallow-normalized alert dict with response_status and items always populated."""
    out = dict(alert)
    resp_status = derive_alert_response_status(out)
    out["response_status"] = resp_status
    raw_items = out.get("items")
    if isinstance(raw_items, list) and len(raw_items) > 0:
        norm_items = []
        for idx, it in enumerate(raw_items):
            item = dict(it or {})
            item.setdefault("item_id", f"item-{idx + 1}")
            item["quantity"] = int(item.get("quantity") or 1)
            st = (item.get("status") or "").strip().lower()
            item["status"] = st if st in VALID_RESPONSE_STATUSES else resp_status
            item.setdefault("quote", None)
            norm_items.append(item)
    else:
        norm_items = [{
            "item_id": "item-1",
            "inventory_id": None,
            "part_name": out.get("part_name") or "Spare Part",
            "model_number": out.get("model_number"),
            "manufacturer": None,
            "product_details": out.get("product_details"),
            "quantity": int(out.get("quantity") or 1),
            "source": "unlisted",
            "status": resp_status,
            "quote": out.get("quote"),
        }]
    out["items"] = norm_items
    out["is_multi_item"] = bool(out.get("is_multi_item") or len(norm_items) > 1)
    return out


def build_alert_items(items: list[dict]) -> list[dict]:
    built = []
    for it in items:
        built.append({
            "item_id": it.get("item_id") or str(uuid.uuid4()),
            "inventory_id": it.get("inventory_id"),
            "part_name": (it.get("part_name") or "Spare Part").strip(),
            "model_number": it.get("model_number"),
            "manufacturer": it.get("manufacturer"),
            "product_details": it.get("product_details"),
            "quantity": max(1, int(it.get("quantity") or 1)),
            "source": it.get("source") or "unlisted",
            "status": "pending",
            "quote": None,
        })
    return built


def summarize_alert_parts(items: list[dict]) -> tuple[str, int]:
    if not items:
        return "Spare Part", 1
    total_qty = sum(max(1, int(it.get("quantity") or 1)) for it in items)
    first = items[0]["part_name"]
    if len(items) == 1:
        return first, total_qty
    return f"{first} (+{len(items) - 1} more)", total_qty


class CommunicationService:
    def __init__(self, repo: Repo, sessions: SessionService, cloud: wa.WhatsAppCloudClient,
                 quotes: QuotationService, settings: Settings, twilio: tw.TwilioWhatsAppClient | None = None,
                 messaging=None):
        self.repo, self.sessions, self.cloud, self.quotes, self.s = repo, sessions, cloud, quotes, settings
        self.twilio = twilio or tw.TwilioWhatsAppClient(settings)
        self.messaging = messaging

    async def has_consent(self, phone: str) -> bool:
        norm = norm_phone(phone, self.s.default_country_code)
        if not norm:
            return False
        rows = await self.repo.select("supplier_consents", {"phone": norm})
        if rows:
            return bool(rows[0].get("opted_in"))
        return False

    async def set_consent(self, phone: str, opted_in: bool, supplier_id: str | None = None,
                          source: str = "manual") -> dict:
        norm = norm_phone(phone, self.s.default_country_code)
        if not norm:
            raise AppError("invalid_phone", "Valid phone number required for WhatsApp consent.", 422)
        rows = await self.repo.select("supplier_consents", {"phone": norm})
        patch = {
            "phone": norm,
            "supplier_id": supplier_id or (rows[0].get("supplier_id") if rows else None),
            "opted_in": opted_in,
            "source": source,
            "opted_in_at": now_iso() if opted_in else (rows[0].get("opted_in_at") if rows else None),
            "opted_out_at": None if opted_in else now_iso(),
        }
        if rows:
            row = await self.repo.update("supplier_consents", rows[0]["id"], patch)
        else:
            row = await self.repo.insert("supplier_consents", patch)
        if row.get("supplier_id"):
            sup = await self.repo.get("suppliers", row["supplier_id"])
            if sup:
                await self.repo.update("suppliers", sup["id"], {"whatsapp_opt_in": opted_in})
        return row

    async def _create_dealer_alert(self, session: dict, sel: dict, sup: dict, company: str,
                                   contact_phone: str | None, body: str, twilio_sid: str | None = None,
                                   *, part_name: str | None = None, product_details: str | None = None,
                                   quantity: int | None = None, whatsapp_link: str | None = None,
                                   allow_new: bool = False, items: list[dict] | None = None,
                                   inquiry_type: str = "availability") -> dict | None:
        req = PartRequest(**(session.get("part_request") or {}))
        if items:
            norm_items = build_alert_items(items)
            resolved_part, resolved_qty = summarize_alert_parts(norm_items)
            is_multi = len(norm_items) > 1 or inquiry_type == "multi_quote"
        else:
            resolved_part = (part_name or "").strip() or req.part_name or "Spare Part"
            resolved_qty = quantity if quantity is not None else req.quantity
            norm_items = build_alert_items([{
                "part_name": resolved_part,
                "model_number": req.model_number,
                "manufacturer": req.manufacturer,
                "product_details": product_details,
                "quantity": resolved_qty or 1,
                "source": "unlisted",
            }])
            is_multi = False
        if not allow_new:
            existing = await self.repo.select("dealer_alerts", {
                "session_id": session["id"], "supplier_id": sup["id"]
            })
            if existing:
                return existing[0]
        alert = await self.repo.insert("dealer_alerts", {
            "supplier_id": sup["id"],
            "session_id": session["id"],
            "selected_supplier_id": sel["id"],
            "buyer_user_id": session.get("user_id"),
            "company_name": company,
            "contact_phone": contact_phone,
            "part_name": resolved_part,
            "model_number": req.model_number if not is_multi else None,
            "product_details": product_details,
            "quantity": resolved_qty,
            "items": norm_items,
            "is_multi_item": is_multi,
            "response_status": "pending",
            "message_body": body,
            "whatsapp_link": whatsapp_link,
            "inquiry_type": inquiry_type,
            "fulfilment_preference": session.get("fulfilment") or "undecided",
            "status": "new",
            "twilio_sid": twilio_sid,
        })
        if sup.get("owner_user_id") and self.messaging:
            qty_lbl = f"{resolved_qty}x " if (resolved_qty and not is_multi) else ""
            title = (
                f"New Multi-Part Quote Request ({len(norm_items)} items)"
                if is_multi
                else f"New Availability Inquiry: {resolved_part}"
            )
            body_text = (
                f"{company} requested quotes for {len(norm_items)} items: {', '.join(i['part_name'] for i in norm_items[:3])}"
                if is_multi
                else f"{company} asked about {qty_lbl}{resolved_part}."
            )
            await self.messaging.notify(
                user_id=sup["owner_user_id"],
                title=title,
                body=body_text,
                kind="dealer_alert",
                ref_id=alert["id"],
                supplier_id=sup["id"],
                link_tab="quotes",
                phone=sup.get("phone"),
                send_whatsapp=False,
            )
        return alert

    async def select(self, session: dict, supplier_ids: list[str]) -> dict:
        ids = list(dict.fromkeys(supplier_ids))
        existing = await self.repo.select("selected_suppliers", {"session_id": session["id"]})
        if len(existing) + len(ids) > MAX_SELECT:
            raise AppError("too_many_suppliers", f"At most {MAX_SELECT} suppliers per session.", 422)
        results = {r["supplier_id"]: r for r in await self.repo.select("supplier_search_results", {"session_id": session["id"]})}
        out = []
        for sid in ids:
            sup = await resolve_supplier_view(self.repo, session["id"], sid)
            if not sup or not sup.get("active", True):
                raise AppError("supplier_not_found", f"Supplier {sid} not found.", 404)
            status = "selected" if norm_phone(sup.get("phone"), self.s.default_country_code) else "contact_unavailable"
            try:
                row = await self.repo.insert("selected_suppliers", {
                    "session_id": session["id"], "supplier_id": sid,
                    "result_id": (results.get(sid) or {}).get("id"), "status": status})
            except DuplicateError:
                row = next(x for x in existing if x["supplier_id"] == sid)
            out.append({**row, "name": sup["name"], "phone": sup.get("phone"),
                        "manually_added": sid not in results})
        await self.sessions.transition(session["id"], State.MESSAGES_PENDING)
        total = existing + [o for o in out if o["id"] not in {e["id"] for e in existing}]
        contactable = [t for t in total if t["status"] != "contact_unavailable"]
        warnings = []
        if len(contactable) < 3:
            warnings.append("Fewer than 3 contactable suppliers selected; 3-5 gives a better price comparison.")
        if len(contactable) > 5:
            warnings.append("More than 5 suppliers selected; replies may be hard to manage.")
        for o in out:
            if o["status"] == "contact_unavailable":
                warnings.append(f"{o['name']} has no usable phone number and cannot be messaged.")
        return {"selected": out, "recommended_range": [3, 5], "warnings": warnings}

    async def _create_outbound(self, session_id: str, sel: dict, purpose: str, body: str, mode: str,
                               key_extra: str = "") -> tuple[dict | None, str | None, bool]:
        sup = await resolve_supplier_view(self.repo, session_id, sel["supplier_id"])
        phone = norm_phone((sup or {}).get("phone"), self.s.default_country_code)
        if not phone and mode != "in_app":
            return None, None, False
        status = ("link_generated" if mode == "click_to_chat"
                  else "sent" if mode == "in_app" else "queued")
        try:
            msg = await self.repo.insert("whatsapp_messages", {
                "session_id": session_id, "selected_supplier_id": sel["id"], "direction": "out",
                "purpose": purpose, "mode": mode, "to_phone": phone or "in_app", "body": body, "status": status,
                "dedupe_key": _dedupe(session_id, sel["supplier_id"], purpose, mode, key_extra)})
        except DuplicateError:
            return None, None, True        # already created - never send the same request twice
        link = wa.click_to_chat_link(phone, body) if (mode == "click_to_chat" and phone) else None
        return msg, link, False

    async def send_quote_requests(self, session: dict, mode: str, company: str, contact_phone: str | None,
                                  ask_courier: bool = True, note: str | None = None) -> dict:
        mode = resolve_send_mode(mode, self.cloud, self.twilio, self.s.enable_twilio_fallback)
        if mode == "cloud_api" and not self.cloud.configured:
            raise AppError("whatsapp_not_configured", "Meta WhatsApp Business API is not configured.", 503)
        if mode == "twilio_sandbox" and not self.twilio.configured:
            raise AppError("messaging_fallback_unavailable", "Fallback WhatsApp provider is not configured.", 503)
        sels = [s for s in await self.repo.select("selected_suppliers", {"session_id": session["id"]})]
        if not sels:
            raise AppError("no_suppliers_selected", "Select suppliers first.", 409)
        req = PartRequest(**session["part_request"])
        body = (wa.build_availability_message(req, company, contact_phone, ask_courier=ask_courier, note=note)
                if mode in ("in_app", "twilio_sandbox")
                else wa.build_quote_request(req, company, contact_phone))
        out, queued = [], []
        consented_any = False
        for sel in sels:
            sup = await resolve_supplier_view(self.repo, session["id"], sel["supplier_id"])
            if sel["status"] == "contact_unavailable" and mode != "in_app":
                out.append({"selected_supplier_id": sel["id"], "result": "no_phone"}); continue
            if mode == "twilio_sandbox":
                phone = norm_phone((sup or {}).get("phone"), self.s.default_country_code)
                if not phone or not await self.has_consent(phone):
                    out.append({"selected_supplier_id": sel["id"], "supplier_id": sel["supplier_id"],
                                "result": "consent_required",
                                "reason": "Supplier has not opted into Twilio WhatsApp Sandbox."})
                    continue
            consented_any = True
            msg, link, dup = await self._create_outbound(session["id"], sel, "quote_request", body, mode)
            if dup:
                out.append({"selected_supplier_id": sel["id"], "result": "duplicate_skipped"}); continue
            if sup:
                await self._create_dealer_alert(session, sel, sup, company, contact_phone, body)
            if mode == "in_app":
                await self._mark_contacted(msg)
            out.append({"selected_supplier_id": sel["id"], "supplier_id": sel["supplier_id"],
                        "message_id": msg["id"], "status": msg["status"],
                        "whatsapp_link": link, "result": "created"})
            if mode in ("cloud_api", "twilio_sandbox"):
                queued.append(msg["id"])
        if mode == "twilio_sandbox" and not consented_any:
            raise AppError("consent_required",
                           "None of the selected suppliers have recorded Twilio WhatsApp opt-in consent.", 409,
                           {"messages": out})
        note_msg = (
            "Click-to-chat links only OPEN WhatsApp with a prefilled message; nothing is sent until the user "
            "presses send. Call /communication/messages/{id}/confirm-sent afterwards." if mode == "click_to_chat"
            else "In-app alerts delivered to dealer dashboard." if mode == "in_app"
            else "Messages are queued for dispatch; check /communication/{session_id}/status."
        )
        return {"messages": out, "note": note_msg, "_queued": queued}

    async def ask_shop(self, session: dict, supplier_id: str, mode: str, company: str,
                       contact_phone: str | None, ask_courier: bool = True, note: str | None = None,
                       part_name: str | None = None, product_details: str | None = None,
                       quantity: int | None = None) -> dict:
        """Click-to-ask a shop about availability: stores inquiry in DB, builds WhatsApp link, alerts dealer."""
        existing = await self.repo.select("selected_suppliers", {
            "session_id": session["id"], "supplier_id": supplier_id
        })
        if not existing:
            await self.select(session, [supplier_id])
            existing = await self.repo.select("selected_suppliers", {
                "session_id": session["id"], "supplier_id": supplier_id
            })
        sel = existing[0]
        sup = await resolve_supplier_view(self.repo, session["id"], supplier_id)
        if not sup:
            raise AppError("supplier_not_found", "Supplier not found.", 404)
        mode = resolve_send_mode(mode, self.cloud, self.twilio, self.s.enable_twilio_fallback)
        if mode == "twilio_sandbox":
            if not self.twilio.configured:
                raise AppError("messaging_fallback_unavailable", "Fallback WhatsApp provider is not configured.", 503)
            phone = norm_phone(sup.get("phone"), self.s.default_country_code)
            if not phone or not await self.has_consent(phone):
                raise AppError("consent_required", f"{sup['name']} has not opted in to receive messages.", 409)
        elif mode == "cloud_api" and not self.cloud.configured:
            mode = "click_to_chat"

        req = PartRequest(**(session.get("part_request") or {}))
        resolved_part = (part_name or "").strip() or req.part_name or "Spare Part"
        resolved_qty = quantity if quantity is not None else req.quantity
        has_custom_form = bool((part_name or "").strip() or (product_details or "").strip() or quantity is not None or (note or "").strip())

        if has_custom_form and mode == "click_to_chat":
            body = wa.build_ask_availability_message(
                part_name=resolved_part,
                product_details=product_details,
                quantity=resolved_qty,
                company=company,
                contact_phone=contact_phone,
                customer_message=note,
            )
        elif mode in ("in_app", "twilio_sandbox"):
            eff_req = req.model_copy(update={
                "part_name": resolved_part,
                "quantity": resolved_qty,
            })
            body = wa.build_availability_message(eff_req, company, contact_phone, ask_courier=ask_courier, note=note)
        else:
            body = wa.build_ask_availability_message(
                part_name=resolved_part,
                product_details=product_details,
                quantity=resolved_qty,
                company=company,
                contact_phone=contact_phone,
                customer_message=note,
            )

        norm_dealer_phone = norm_phone(sup.get("phone"), self.s.default_country_code)
        direct_wa_link = wa.click_to_chat_link(norm_dealer_phone, body) if norm_dealer_phone else None
        key_extra = f"ask:{resolved_part}:{resolved_qty}:{now_iso()}" if has_custom_form else "ask"
        msg, link, dup = await self._create_outbound(session["id"], sel, "quote_request", body, mode, key_extra=key_extra)
        final_wa_link = link or direct_wa_link
        alert = await self._create_dealer_alert(
            session, sel, sup, company, contact_phone, body,
            part_name=resolved_part, product_details=product_details,
            quantity=resolved_qty, whatsapp_link=final_wa_link,
            allow_new=has_custom_form,
        )
        queued = []
        if msg and mode == "in_app":
            await self._mark_contacted(msg)
        elif msg and mode in ("cloud_api", "twilio_sandbox"):
            queued.append(msg["id"])
        return {
            "supplier": {"id": sup["id"], "name": sup["name"], "phone": sup.get("phone")},
            "selected_supplier_id": sel["id"],
            "alert": alert,
            "message": msg,
            "whatsapp_message": body,
            "whatsapp_link": final_wa_link,
            "dealer_phone": sup.get("phone"),
            "duplicate_skipped": dup,
            "_queued": queued,
        }

    async def _ensure_selected_supplier(self, session: dict, supplier_id: str) -> tuple[dict, dict]:
        existing = await self.repo.select("selected_suppliers", {
            "session_id": session["id"], "supplier_id": supplier_id,
        })
        sup = await resolve_supplier_view(self.repo, session["id"], supplier_id)
        if not sup or not sup.get("active", True):
            raise AppError("supplier_not_found", f"Supplier {supplier_id} not found.", 404)
        if existing:
            return existing[0], sup
        results = {r["supplier_id"]: r for r in await self.repo.select("supplier_search_results", {"session_id": session["id"]})}
        status = "selected" if norm_phone(sup.get("phone"), self.s.default_country_code) else "contact_unavailable"
        try:
            sel = await self.repo.insert("selected_suppliers", {
                "session_id": session["id"],
                "supplier_id": supplier_id,
                "result_id": (results.get(supplier_id) or {}).get("id"),
                "status": status,
            })
        except DuplicateError:
            sel = (await self.repo.select("selected_suppliers", {
                "session_id": session["id"], "supplier_id": supplier_id,
            }))[0]
        return sel, sup

    async def create_multi_quote_requests(
        self,
        session: dict,
        requests: list[dict],
        mode: str,
        company: str,
        contact_phone: str | None,
        ask_courier: bool = True,
        note: str | None = None,
    ) -> dict:
        """Bundle multiple parts per shop into one combined quote request routed to each dealer."""
        eff_mode = resolve_send_mode(mode, self.cloud, self.twilio, self.s.enable_twilio_fallback)
        if eff_mode == "twilio_sandbox" and not self.twilio.configured:
            eff_mode = "click_to_chat"
        elif eff_mode == "cloud_api" and not self.cloud.configured:
            eff_mode = "click_to_chat"

        bundled: list[dict] = []
        alerts: list[dict] = []
        queued: list[str] = []

        for bundle in requests:
            supplier_id = bundle["supplier_id"]
            raw_items = bundle.get("items") or []
            if not raw_items:
                continue
            sel, sup = await self._ensure_selected_supplier(session, supplier_id)
            norm_items = build_alert_items(raw_items)
            body = wa.build_multi_quote_request_message(
                norm_items,
                company=company,
                contact_phone=contact_phone,
                ask_courier=ask_courier,
                note=note,
            )
            norm_dealer_phone = norm_phone(sup.get("phone"), self.s.default_country_code)
            direct_wa_link = wa.click_to_chat_link(norm_dealer_phone, body) if norm_dealer_phone else None

            send_mode = eff_mode
            if send_mode == "twilio_sandbox":
                if not norm_dealer_phone or not await self.has_consent(norm_dealer_phone):
                    send_mode = "click_to_chat"

            key_extra = f"multi:{len(norm_items)}:{now_iso()}:{uuid.uuid4().hex[:6]}"
            msg, link, _ = await self._create_outbound(
                session["id"], sel, "quote_request", body, send_mode, key_extra=key_extra,
            )
            final_wa_link = link or direct_wa_link
            details_summary = "; ".join(
                f"{it['quantity']}x {it['part_name']}" + (f" ({it['model_number']})" if it.get("model_number") else "")
                for it in norm_items
            )
            alert = await self._create_dealer_alert(
                session, sel, sup, company, contact_phone, body,
                product_details=details_summary[:950],
                whatsapp_link=final_wa_link,
                allow_new=True,
                items=norm_items,
                inquiry_type="multi_quote",
            )
            if msg and send_mode == "in_app":
                await self._mark_contacted(msg)
            elif msg and send_mode in ("cloud_api", "twilio_sandbox"):
                queued.append(msg["id"])
            if alert:
                alerts.append(alert)
            bundled.append({
                "supplier": {"id": sup["id"], "name": sup["name"], "phone": sup.get("phone")},
                "selected_supplier_id": sel["id"],
                "alert": alert,
                "message": msg,
                "whatsapp_message": body,
                "whatsapp_link": final_wa_link,
                "item_count": len(norm_items),
            })

        return {"requests": bundled, "alerts": alerts, "_queued": queued}

    async def dispatch(self, message_id: str) -> None:
        msg = await self.repo.get("whatsapp_messages", message_id)
        if not msg or msg["status"] != "queued":
            return
        try:
            if msg["mode"] == "twilio_sandbox":
                if not await self.has_consent(msg["to_phone"]):
                    await self.repo.update("whatsapp_messages", message_id, {
                        "status": "failed", "error": "Supplier consent missing or opted out (STOP)."})
                    return
                res = await self.twilio.send_whatsapp(msg["to_phone"], msg["body"])
                wid = res.get("sid")
                status = _TWILIO_STATUS_MAP.get(res.get("status", "sent"), "sent")
                await self.repo.update("whatsapp_messages", message_id, {"status": status, "wa_message_id": wid})
                if msg.get("selected_supplier_id"):
                    alerts = await self.repo.select("dealer_alerts", {"selected_supplier_id": msg["selected_supplier_id"]})
                    if alerts:
                        await self.repo.update("dealer_alerts", alerts[0]["id"], {"twilio_sid": wid})
                await self._mark_contacted(msg)
                return

            if self.s.whatsapp_template_name and msg["purpose"] == "quote_request":
                try:
                    wid = await self.cloud.send_template(msg["to_phone"], self.s.whatsapp_template_name,
                                                         self.s.whatsapp_template_lang, [wa.single_line(msg["body"])])
                except AppError as tpl_exc:
                    # If custom template param count mismatches (#132000), retry without body parameters
                    if "132000" in tpl_exc.message:
                        wid = await self.cloud.send_template(msg["to_phone"], self.s.whatsapp_template_name,
                                                             self.s.whatsapp_template_lang, [])
                    else:
                        raise
            else:
                try:
                    wid = await self.cloud.send_text(msg["to_phone"], msg["body"])
                except AppError as txt_exc:
                    # Outside 24h window (#131047): retry with approved template if configured
                    if self.s.whatsapp_template_name and "131047" in txt_exc.message:
                        wid = await self.cloud.send_template(msg["to_phone"], self.s.whatsapp_template_name,
                                                             self.s.whatsapp_template_lang, [wa.single_line(msg["body"])])
                    else:
                        raise
            await self.repo.update("whatsapp_messages", message_id, {"status": "sent", "wa_message_id": wid})
            await self._mark_contacted(msg)
        except AppError as exc:
            log.warning("dispatch failed: %s", exc.code)
            if (
                msg["mode"] == "cloud_api"
                and self.s.enable_twilio_fallback
                and getattr(self.twilio, "configured", False)
                and await self.has_consent(msg["to_phone"])
            ):
                try:
                    res = await self.twilio.send_whatsapp(msg["to_phone"], msg["body"])
                    wid = res.get("sid")
                    status = _TWILIO_STATUS_MAP.get(res.get("status", "sent"), "sent")
                    await self.repo.update("whatsapp_messages", message_id, {
                        "mode": "twilio_sandbox", "status": status, "wa_message_id": wid, "error": None
                    })
                    await self._mark_contacted(msg)
                    return
                except AppError as tw_exc:
                    await self.repo.update("whatsapp_messages", message_id, {
                        "status": "failed", "error": f"Meta: {exc.message} | Fallback: {tw_exc.message}"
                    })
                    return
            await self.repo.update("whatsapp_messages", message_id, {"status": "failed", "error": exc.message})
        except DuplicateError:
            await self.repo.update("whatsapp_messages", message_id, {"status": "failed", "error": "duplicate wa id"})
        except Exception as exc:  # noqa: BLE001  (background task: never leave the message 'queued')
            log.exception("dispatch crashed")
            await self.repo.update("whatsapp_messages", message_id, {"status": "failed", "error": type(exc).__name__})

    async def retry_message(self, message_id: str) -> dict:
        msg = await self.repo.get("whatsapp_messages", message_id)
        if not msg:
            raise AppError("message_not_found", "Message not found.", 404)
        if msg["status"] != "failed":
            raise AppError("invalid_state", "Only failed messages can be retried.", 409)
        if msg["mode"] == "twilio_sandbox" and not await self.has_consent(msg["to_phone"]):
            raise AppError("consent_required", "Supplier has not opted into Twilio WhatsApp.", 409)
        msg = await self.repo.update("whatsapp_messages", message_id, {"status": "queued", "error": None})
        await self.dispatch(message_id)
        return await self.repo.get("whatsapp_messages", message_id)

    async def _mark_contacted(self, msg: dict):
        if msg.get("selected_supplier_id"):
            sel = await self.repo.get("selected_suppliers", msg["selected_supplier_id"])
            if sel and sel["status"] == "selected":
                await self.repo.update("selected_suppliers", sel["id"], {"status": "contacted"})
        await self.sessions.transition(msg["session_id"], State.WAITING_FOR_QUOTES)

    async def confirm_sent(self, msg: dict) -> dict:
        if msg["mode"] != "click_to_chat" or msg["status"] not in ("link_generated", "user_confirmed_sent"):
            raise AppError("invalid_state", "Only click-to-chat links awaiting confirmation can be confirmed.", 409)
        msg = await self.repo.update("whatsapp_messages", msg["id"], {"status": "user_confirmed_sent"})
        await self._mark_contacted(msg)
        return msg

    async def create_followup(self, session: dict, sel: dict, missing: list[str], mode: str, key_extra: str) -> dict | None:
        body = wa.build_followup(missing)
        msg, link, dup = await self._create_outbound(session["id"], sel, "follow_up", body, mode, key_extra)
        if not msg:
            return None
        return {"message_id": msg["id"], "status": msg["status"], "whatsapp_link": link, "body": body}

    async def create_payment_request(self, session: dict, sel: dict, total: float, currency: str, mode: str) -> dict | None:
        body = wa.build_payment_request(total, currency)
        msg, link, dup = await self._create_outbound(session["id"], sel, "payment_request", body, mode, f"{total}")
        return None if not msg else {"message_id": msg["id"], "status": msg["status"], "whatsapp_link": link, "body": body}

    async def send_chat_message(self, session: dict, supplier_id: str, text: str, sender_role: str = "buyer",
                                via_twilio: bool = False) -> dict:
        """Two-way chat message between buyer and dealer (persisted in whatsapp_messages, optional Twilio send)."""
        sels = await self.repo.select("selected_suppliers", {"session_id": session["id"], "supplier_id": supplier_id})
        if not sels:
            await self.select(session, [supplier_id])
            sels = await self.repo.select("selected_suppliers", {"session_id": session["id"], "supplier_id": supplier_id})
        sel = sels[0]
        sup = await resolve_supplier_view(self.repo, session["id"], supplier_id)
        phone = norm_phone((sup or {}).get("phone"), self.s.default_country_code) or "in_app"
        direction = "out" if sender_role == "buyer" else "in"
        mode = "twilio_sandbox" if (via_twilio and sender_role == "buyer") else "in_app"
        status = "queued" if mode == "twilio_sandbox" else ("sent" if direction == "out" else "received")
        if mode == "twilio_sandbox":
            if not self.twilio.configured:
                raise AppError("twilio_not_configured", "Twilio WhatsApp Sandbox is not configured.", 503)
            if not await self.has_consent(phone):
                raise AppError("consent_required", "Supplier has not opted into Twilio WhatsApp Sandbox.", 409)
        msg = await self.repo.insert("whatsapp_messages", {
            "session_id": session["id"],
            "selected_supplier_id": sel["id"],
            "direction": direction,
            "purpose": "follow_up" if direction == "out" else "inbound",
            "mode": mode,
            "to_phone": phone if direction == "out" else None,
            "from_phone": phone if direction == "in" else None,
            "body": text,
            "status": status,
            "dedupe_key": _dedupe(session["id"], supplier_id, "chat", sender_role, now_iso(), text[:30]),
        })
        if sup and direction == "out":
            await self._create_dealer_alert(session, sel, sup, "Purzaping Buyer", None, text)
        if mode == "twilio_sandbox":
            await self.dispatch(msg["id"])
            msg = await self.repo.get("whatsapp_messages", msg["id"])
        return msg

    async def status(self, session_id: str) -> dict:
        sels = await self.repo.select("selected_suppliers", {"session_id": session_id})
        msgs = await self.repo.select("whatsapp_messages", {"session_id": session_id}, order="created_at")
        quotes = {q["selected_supplier_id"]: q for q in await self.repo.select("supplier_quotations", {"session_id": session_id})}
        out = []
        for s in sels:
            sup = await resolve_supplier_view(self.repo, session_id, s["supplier_id"])
            m = [x for x in msgs if x["selected_supplier_id"] == s["id"]]
            out.append({"selected_supplier_id": s["id"], "supplier_id": s["supplier_id"],
                        "supplier": (sup or {}).get("name", "Supplier"),
                        "phone": (sup or {}).get("phone"),
                        "contact_status": s["status"],
                        "messages": [{k: x.get(k) for k in ("id", "direction", "purpose", "mode", "status", "body", "error", "created_at")} for x in m],
                        "quotation": ({"id": quotes[s["id"]]["id"], "status": quotes[s["id"]]["status"],
                                       "missing": quotes[s["id"]]["missing"]} if s["id"] in quotes else None)})
        return {"session_id": session_id, "suppliers": out}

    # ---- Meta Cloud API webhook -------------------------------------------
    async def handle_webhook(self, payload: dict) -> dict:
        stats = {"statuses": 0, "inbound": 0, "ignored": 0}
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                v = change.get("value", {})
                for st in v.get("statuses", []):
                    await self._apply_status(st); stats["statuses"] += 1
                for m in v.get("messages", []):
                    stats["inbound" if await self._apply_inbound(m) else "ignored"] += 1
        return stats

    async def _apply_status(self, st: dict):
        rows = await self.repo.select("whatsapp_messages", {"wa_message_id": st.get("id")})
        if not rows:
            return
        new = st.get("status")
        if new not in _RANK:
            return
        row = rows[0]
        if _RANK[new] >= _RANK.get(row["status"], 0) or new == "failed":   # never move backwards (events arrive out of order)
            patch = {"status": new}
            if new == "failed":
                patch["error"] = ((st.get("errors") or [{}])[0]).get("title", "delivery failed")
            await self.repo.update("whatsapp_messages", row["id"], patch)

    async def _apply_inbound(self, m: dict) -> bool:
        sender = m.get("from")
        outs = [x for x in await self.repo.select("whatsapp_messages", {"to_phone": sender, "direction": "out"},
                                                  order="created_at", desc=True) if x["mode"] in ("cloud_api", "twilio_sandbox")]
        if not outs:
            return False
        ctx = outs[0]
        session = await self.repo.get("search_sessions", ctx["session_id"])
        is_text = m.get("type") == "text"
        text = m["text"]["body"] if is_text else f"[{m.get('type', 'unsupported')} message received - not parsed]"
        try:
            await self.repo.insert("whatsapp_messages", {
                "session_id": session["id"], "selected_supplier_id": ctx["selected_supplier_id"], "direction": "in",
                "purpose": "inbound", "mode": "inbound", "from_phone": sender, "body": text,
                "wa_message_id": m.get("id"), "status": "received", "dedupe_key": f"in:{m.get('id')}"})
        except DuplicateError:
            return False                        # WhatsApp retries webhooks; replays are harmless
        if not is_text:
            return True
        try:
            q = await self.quotes.ingest(session, ctx["selected_supplier_id"], raw_message=text, source="whatsapp")
            await self._notify_buyer_quote(session, ctx["selected_supplier_id"], q)
        except AppError as exc:
            log.warning("quotation extraction failed: %s", exc.code)
            return True
        follow = [x for x in await self.repo.select("whatsapp_messages", {"selected_supplier_id": ctx["selected_supplier_id"], "purpose": "follow_up"})]
        wanted = [m_ for m_ in q["missing"]]
        if wanted and q["status"] != "declined" and len(follow) < FOLLOWUP_LIMIT and self.cloud.configured:
            sel = await self.repo.get("selected_suppliers", ctx["selected_supplier_id"])
            fu = await self.create_followup(session, sel, wanted, "cloud_api", f"n{len(follow)}")
            if fu:
                await self.dispatch(fu["message_id"])
        return True

    # ---- Twilio Sandbox webhooks -----------------------------------------
    async def handle_twilio_status(self, params: dict[str, str]) -> dict:
        sid = params.get("MessageSid") or params.get("SmsSid")
        raw_status = (params.get("MessageStatus") or params.get("SmsStatus") or "").lower()
        new = _TWILIO_STATUS_MAP.get(raw_status)
        if not sid or not new:
            return {"updated": False}
        rows = await self.repo.select("whatsapp_messages", {"wa_message_id": sid})
        if not rows:
            return {"updated": False}
        row = rows[0]
        if _RANK[new] >= _RANK.get(row["status"], 0) or new == "failed":
            patch = {"status": new}
            if new == "failed":
                err = params.get("ErrorMessage") or params.get("ErrorCode") or "Twilio delivery failed"
                patch["error"] = str(err)
            await self.repo.update("whatsapp_messages", row["id"], patch)
            return {"updated": True, "status": new}
        return {"updated": False, "ignored_out_of_order": True}

    async def handle_twilio_inbound(self, params: dict[str, str]) -> dict:
        sender = tw.strip_twilio_wa(params.get("From"), self.s.default_country_code)
        body = (params.get("Body") or "").strip()
        sid = params.get("MessageSid") or params.get("SmsSid")
        if not sender:
            return {"handled": False, "reason": "no_sender"}

        keyword = body.upper().strip()
        if keyword in tw.STOP_KEYWORDS:
            await self.set_consent(sender, False, source="twilio_stop")
            return {"handled": True, "consent": "opted_out"}
        if keyword in tw.START_KEYWORDS:
            await self.set_consent(sender, True, source="twilio_start")

        outs = [x for x in await self.repo.select("whatsapp_messages", {"to_phone": sender, "direction": "out"},
                                                  order="created_at", desc=True) if x["mode"] in ("twilio_sandbox", "cloud_api")]
        if not outs:
            return {"handled": True, "unmatched_sender": True}
        ctx = outs[0]
        session = await self.repo.get("search_sessions", ctx["session_id"])
        try:
            await self.repo.insert("whatsapp_messages", {
                "session_id": session["id"], "selected_supplier_id": ctx["selected_supplier_id"], "direction": "in",
                "purpose": "inbound", "mode": "inbound", "from_phone": sender, "body": body or "[media]",
                "wa_message_id": sid, "status": "received", "dedupe_key": f"tw_in:{sid}" if sid else None,
            })
        except DuplicateError:
            return {"handled": False, "replay": True}

        if not body:
            return {"handled": True, "media_only": True}
        try:
            q = await self.quotes.ingest(session, ctx["selected_supplier_id"], raw_message=body, source="whatsapp")
            await self._notify_buyer_quote(session, ctx["selected_supplier_id"], q)
        except AppError as exc:
            log.warning("twilio quotation extraction failed: %s", exc.code)
            return {"handled": True, "quotation_parsed": False}

        follow = [x for x in await self.repo.select("whatsapp_messages", {"selected_supplier_id": ctx["selected_supplier_id"], "purpose": "follow_up"})]
        wanted = [m_ for m_ in q["missing"]]
        if wanted and q["status"] != "declined" and len(follow) < FOLLOWUP_LIMIT and self.twilio.configured:
            if await self.has_consent(sender):
                sel = await self.repo.get("selected_suppliers", ctx["selected_supplier_id"])
                fu = await self.create_followup(session, sel, wanted, "twilio_sandbox", f"tw{len(follow)}")
                if fu:
                    await self.dispatch(fu["message_id"])
        return {"handled": True, "quotation_id": q["id"], "quotation_status": q["status"]}

    async def _notify_buyer_quote(self, session: dict, selected_supplier_id: str, quotation: dict) -> None:
        if not self.messaging:
            return
        sel = await self.repo.get("selected_suppliers", selected_supplier_id)
        sup = await resolve_supplier_view(self.repo, session["id"], sel["supplier_id"]) if sel else None
        shop_name = (sup or {}).get("name") or "Nearby Shop"
        part_name = (session.get("part_request") or {}).get("part_name") or "Requested Part"
        buyer = await self.repo.get("users", session["user_id"])
        msg = wa.build_quote_notification(
            shop_name, part_name, quotation.get("unit_price"), quotation.get("currency", "INR"), quotation.get("delivery_text")
        )
        await self.messaging.notify(
            user_id=session["user_id"],
            title=f"New Quote from {shop_name}",
            body=msg,
            kind="quote_received",
            ref_id=quotation["id"],
            phone=(buyer or {}).get("phone"),
            send_whatsapp=True,
        )
