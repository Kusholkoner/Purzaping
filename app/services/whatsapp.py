"""WhatsApp message building, click-to-chat links, Cloud API client, webhook signature check."""
import hashlib
import hmac
import re
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas import PartRequest


def _lines(req: PartRequest) -> list[str]:
    out = [f"Component: {req.part_name or 'Not specified'}"]
    if req.manufacturer:
        out.append(f"Brand: {req.manufacturer}")
    if req.model_number:
        out.append(f"Model: {req.model_number}")
    for k, v in req.specifications.items():
        out.append(f"{k}: {v}")
    if req.dimensions:
        out.append(f"Dimensions: {req.dimensions}")
    if req.quantity:
        out.append(f"Quantity: {req.quantity} units")
    if req.condition != "any":
        out.append(f"Condition: {req.condition.capitalize()} preferred")
    return out


def build_quote_request(req: PartRequest, company: str, contact_phone: str | None) -> str:
    urgent = {"critical": "URGENTLY (line stopped)", "high": "urgently"}.get(req.urgency, "")
    body = "\n".join(_lines(req))
    contact = f"\nOur contact number: {contact_phone}" if contact_phone else ""
    return (f"Hello,\n\n{company} {urgent + ' ' if urgent else ''}requires the following part/component:\n\n"
            f"{body}\n\nCould you please confirm:\n"
            "1. Availability and current stock.\n2. Price per unit and total price.\n"
            "3. Product brand, condition (new/used/surplus), and warranty.\n"
            "4. Pickup window and delivery charges / ETA (if available).\n"
            "5. Your contact number for order confirmation.\n"
            f"{contact}\n\nPlease share your quotation as soon as possible.\n\nThank you.").replace("\n\n\n", "\n\n")


def build_ask_availability_message(
    part_name: str,
    product_details: str | None = None,
    quantity: int | None = None,
    company: str | None = None,
    contact_phone: str | None = None,
    customer_message: str | None = None,
) -> str:
    """Structured WhatsApp availability inquiry message for unavailable or unlisted products."""
    lines = [f"Hello, I am looking for {part_name or 'this spare part'}."]
    if product_details:
        lines.append(f"Details: {product_details}")
    if quantity:
        lines.append(f"Required Quantity: {quantity} unit(s)")
    if customer_message:
        lines.append(f"Message: {customer_message}")
    lines.extend([
        "",
        "I would like to know whether this product is currently available at your shop.",
        "",
        "Please share:",
        "1. Availability.",
        "2. Current price.",
        "3. Product condition.",
        "4. Available quantity.",
    ])
    if company or contact_phone:
        who = company or "Customer"
        phone_part = f" ({contact_phone})" if contact_phone else ""
        lines.append(f"\nFrom: {who}{phone_part}")
    lines.append("\nThank you.")
    return "\n".join(lines)


def build_multi_quote_request_message(
    items: list[dict],
    company: str | None = None,
    contact_phone: str | None = None,
    ask_courier: bool = True,
    note: str | None = None,
) -> str:
    """Structured multi-item availability and quotation request message."""
    lines = [
        f"Hello, I would like to request quotes for {len(items)} spare part(s):",
        "",
    ]
    for idx, it in enumerate(items, start=1):
        qty = it.get("quantity") or 1
        title = it.get("part_name") or "Spare Part"
        extras = [x for x in (it.get("model_number"), it.get("manufacturer"), it.get("product_details")) if x]
        detail_suffix = f" ({' · '.join(extras)})" if extras else ""
        lines.append(f"{idx}. {qty}x {title}{detail_suffix}")
    if note:
        lines.extend(["", f"Customer Note: {note}"])
    lines.extend([
        "",
        "Please share for each item:",
        "1. Availability (Available / Partial / Not Available)",
        "2. Price, Brand & Condition (OEM / Aftermarket / Used)",
        "3. Delivery / pickup ETA & warranty",
    ])
    if ask_courier:
        lines.append("4. Delivery charges if courier is available")
    if company or contact_phone:
        who = company or "Customer"
        phone_part = f" ({contact_phone})" if contact_phone else ""
        lines.append(f"\nFrom: {who}{phone_part}")
    lines.append("\nThank you.")
    return "\n".join(lines)


def build_availability_message(req: PartRequest, company: str, contact_phone: str | None,
                               ask_courier: bool = True, note: str | None = None) -> str:
    urgent = {"critical": "URGENT", "high": "Urgent"}.get(req.urgency, "Standard")
    lines = [
        f"Purzaping Availability & Quote Request ({urgent})",
        f"Buyer: {company}",
        f"Part Needed: {req.part_name or 'Spare Part'}",
    ]
    if req.manufacturer:
        lines.append(f"Brand: {req.manufacturer}")
    if req.model_number:
        lines.append(f"Model / Part No: {req.model_number}")
    if req.quantity:
        lines.append(f"Quantity: {req.quantity} units")
    if req.condition and req.condition != "any":
        lines.append(f"Condition: {req.condition.capitalize()}")
    if note:
        lines.append(f"Note: {note}")
    lines.append("")
    lines.append("Please reply with:")
    lines.append("1. Stock availability & condition (new/used/surplus)")
    lines.append("2. Unit price & total price")
    if ask_courier:
        lines.append("3. Delivery fee & ETA (or pickup window)")
    if contact_phone:
        lines.append(f"\nBuyer Contact: {contact_phone}")
    return "\n".join(lines)


def build_quote_notification(shop_name: str, part_name: str, unit_price: float | None,
                             currency: str = "INR", delivery_text: str | None = None) -> str:
    price_str = f"{currency} {unit_price:,.2f}/unit" if unit_price is not None else "Price details shared"
    eta_str = f" · {delivery_text}" if delivery_text else ""
    return f"New quote received from {shop_name} for {part_name}: {price_str}{eta_str}. Open Purzaping to compare & order."


def build_order_status_message(order_code: str, shop_name: str, stage_label: str,
                               pickup_code: str | None = None, note: str | None = None) -> str:
    parts = [f"Purzaping Order {order_code} Update ({shop_name}): {stage_label}."]
    if pickup_code:
        parts.append(f"Pickup Code: {pickup_code}.")
    if note:
        parts.append(note)
    return " ".join(parts)


def single_line(text: str) -> str:
    """Template variables cannot contain newlines."""
    return re.sub(r"\s*\n+\s*", "; ", text).strip()


def build_followup(missing: list[str]) -> str:
    labels = {"availability": "whether the item is in stock", "unit_price": "the price per unit",
              "delivery": "the estimated delivery time", "shipping_cost": "the shipping/delivery charge",
              "brand": "the brand", "warranty": "the warranty", "stock_quantity": "how many units you have"}
    items = "\n".join(f"- {labels.get(m, m)}" for m in missing)
    return f"Thank you for your reply. To complete the quotation, could you please also share:\n{items}\n\nThank you."


def build_payment_request(order_total: float, currency: str) -> str:
    return (f"Thank you. We would like to proceed with the order (total {currency} {order_total:,.2f}) with delivery.\n"
            "Please share your payment details (UPI ID / QR code / bank account) and confirm the shipping "
            "arrangement and expected dispatch date. We will pay only to the account you send here.")


def click_to_chat_link(phone: str, text: str) -> str:
    return f"https://wa.me/{phone}?text={quote(text)}"


def verify_signature(app_secret: str, raw_body: bytes, header: str | None) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


class WhatsAppCloudClient:
    def __init__(self, settings: Settings):
        self.s = settings

    @property
    def configured(self) -> bool:
        return bool(self.s.whatsapp_token and self.s.whatsapp_phone_number_id)

    async def _post(self, payload: dict) -> str:
        if not self.configured:
            raise AppError("whatsapp_not_configured", "WhatsApp Cloud API is not configured.", 503)
        url = f"https://graph.facebook.com/v21.0/{self.s.whatsapp_phone_number_id}/messages"
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(url, headers={"Authorization": f"Bearer {self.s.whatsapp_token}"},
                                 json={"messaging_product": "whatsapp", **payload})
            r.raise_for_status()
            return r.json()["messages"][0]["id"]
        except httpx.HTTPStatusError as exc:
            detail = ""
            try:
                err = exc.response.json().get("error") or {}
                code = err.get("code")
                msg = err.get("message")
                if msg:
                    detail = f" [{code}] {msg}" if code else f" {msg}"
            except Exception:  # noqa: BLE001
                detail = ""
            raise AppError(
                "whatsapp_send_failed",
                f"WhatsApp API rejected the message ({exc.response.status_code}){detail}",
                502,
            ) from exc
        except (httpx.TransportError, KeyError, IndexError) as exc:
            raise AppError("whatsapp_send_failed", "WhatsApp API unreachable or returned an unexpected reply.", 502) from exc

    async def send_text(self, to: str, body: str) -> str:
        return await self._post({"to": to, "type": "text", "text": {"body": body, "preview_url": False}})

    async def send_template(self, to: str, name: str, lang: str, params: list[str] | None = None) -> str:
        tpl_name = name.strip()
        tpl_lang = "en_US" if (tpl_name.lower() == "hello_world" and lang == "en") else lang
        tpl: dict = {"name": tpl_name, "language": {"code": tpl_lang}}
        if params and tpl_name.lower() != "hello_world":
            tpl["components"] = [{"type": "body", "parameters": [{"type": "text", "text": p[:1000]} for p in params]}]
        return await self._post({"to": to, "type": "template", "template": tpl})
