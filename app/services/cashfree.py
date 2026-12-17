"""Cashfree Payment Gateway (Sandbox & Production) order session & webhook verification."""
import base64
import hashlib
import hmac

import httpx

from app.core.config import Settings
from app.core.errors import AppError


def verify_cashfree_signature(secret: str, timestamp: str | None, raw_body: bytes, signature: str | None) -> bool:
    """Verify Cashfree webhook signature: base64(HMAC-SHA256(secret, timestamp + raw_body))."""
    if not secret or not timestamp or not signature:
        return False
    signed_payload = timestamp.encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature.strip())


class CashfreeClient:
    def __init__(self, settings: Settings):
        self.s = settings

    @property
    def configured(self) -> bool:
        return bool(self.s.cashfree_client_id and self.s.cashfree_client_secret)

    @property
    def base_url(self) -> str:
        return "https://api.cashfree.com/pg" if self.s.cashfree_env == "production" else "https://sandbox.cashfree.com/pg"

    async def create_order(self, order: dict, customer_id: str, customer_phone: str,
                           return_url: str | None = None, amount_override: float | None = None) -> dict:
        if not self.configured:
            raise AppError("cashfree_not_configured", "CASHFREE_CLIENT_ID and CASHFREE_CLIENT_SECRET are not set.", 503)
        headers = {
            "x-client-id": self.s.cashfree_client_id,
            "x-client-secret": self.s.cashfree_client_secret,
            "x-api-version": self.s.cashfree_api_version,
            "Content-Type": "application/json",
        }
        pay_amount = float(
            amount_override if amount_override is not None
            else (order.get("payable_now_amount") if order.get("payable_now_amount") is not None else order["total_amount"])
        )
        payload: dict = {
            "order_id": order["id"],
            "order_amount": round(pay_amount, 2),
            "order_currency": order.get("currency", "INR"),
            "customer_details": {
                "customer_id": customer_id,
                "customer_phone": customer_phone,
            },
        }
        meta: dict = {}
        if return_url:
            meta["return_url"] = return_url
        if self.s.public_base_url:
            meta["notify_url"] = f"{self.s.public_base_url.rstrip('/')}/api/v1/webhooks/cashfree"
        if meta:
            payload["order_meta"] = meta

        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(f"{self.base_url}/orders", headers=headers, json=payload)
            if r.status_code == 409:
                existing = await self.get_order(str(payload["order_id"]))
                if existing.get("order_status") == "PAID":
                    raise AppError("already_paid", "Order is already paid.", 409)
                if existing.get("payment_session_id") and existing.get("order_status") == "ACTIVE":
                    return {
                        "cf_order_id": existing.get("cf_order_id"),
                        "order_id": existing.get("order_id", payload["order_id"]),
                        "payment_session_id": existing.get("payment_session_id"),
                        "order_status": existing.get("order_status"),
                        "order_amount": round(float(existing.get("order_amount") or pay_amount), 2),
                        "cashfree_env": self.s.cashfree_env,
                        "sandbox": self.s.cashfree_env != "production",
                    }
                if existing.get("order_status") in ("EXPIRED", "TERMINATED", "TERMINATION_REQUESTED") and not str(payload["order_id"]).endswith("-r"):
                    import secrets
                    retry_id = f"{str(payload['order_id'])[:32]}-{secrets.token_hex(3)}"
                    payload["order_id"] = retry_id
                    async with httpx.AsyncClient(timeout=15) as c:
                        r = await c.post(f"{self.base_url}/orders", headers=headers, json=payload)
            if r.status_code >= 400:
                msg = r.json().get("message") if "application/json" in r.headers.get("content-type", "") else r.text[:200]
                raise AppError("cashfree_error", f"Cashfree rejected order ({r.status_code}): {msg}", 502)
            j = r.json()
            return {
                "cf_order_id": j.get("cf_order_id"),
                "order_id": j.get("order_id", payload["order_id"]),
                "payment_session_id": j.get("payment_session_id"),
                "order_status": j.get("order_status"),
                "order_amount": round(pay_amount, 2),
                "cashfree_env": self.s.cashfree_env,
                "sandbox": self.s.cashfree_env != "production",
            }
        except httpx.TransportError as exc:
            raise AppError("cashfree_unreachable", "Cashfree API unreachable.", 502) from exc

    async def get_order(self, order_id: str) -> dict:
        if not self.configured:
            raise AppError("cashfree_not_configured", "CASHFREE_CLIENT_ID and CASHFREE_CLIENT_SECRET are not set.", 503)
        headers = {
            "x-client-id": self.s.cashfree_client_id,
            "x-client-secret": self.s.cashfree_client_secret,
            "x-api-version": self.s.cashfree_api_version,
        }
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(f"{self.base_url}/orders/{order_id}", headers=headers)
            if r.status_code >= 400:
                raise AppError("cashfree_error", f"Cashfree lookup failed ({r.status_code}).", 502)
            return r.json()
        except httpx.TransportError as exc:
            raise AppError("cashfree_unreachable", "Cashfree API unreachable.", 502) from exc

    async def get_order_payments(self, order_id: str) -> list[dict]:
        """Fetch individual payment attempts for a Cashfree order (to distinguish FAILED/CANCELLED vs PENDING)."""
        if not self.configured:
            return []
        headers = {
            "x-client-id": self.s.cashfree_client_id,
            "x-client-secret": self.s.cashfree_client_secret,
            "x-api-version": self.s.cashfree_api_version,
        }
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(f"{self.base_url}/orders/{order_id}/payments", headers=headers)
            if r.status_code >= 400:
                return []
            data = r.json()
            return data if isinstance(data, list) else []
        except Exception:  # noqa: BLE001
            return []

    async def create_refund(self, order_id: str, refund_amount: float, refund_id: str, note: str = "Order cancelled") -> dict:
        if not self.configured:
            return {"status": "pending_manual", "refund_id": refund_id}
        headers = {
            "x-client-id": self.s.cashfree_client_id,
            "x-client-secret": self.s.cashfree_client_secret,
            "x-api-version": self.s.cashfree_api_version,
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(
                    f"{self.base_url}/orders/{order_id}/refunds",
                    headers=headers,
                    json={"refund_amount": round(refund_amount, 2), "refund_id": refund_id, "refund_note": note[:200]},
                )
            if r.status_code >= 400:
                return {"status": "pending_manual", "refund_id": refund_id, "error": r.text[:200]}
            j = r.json()
            return {"status": (j.get("refund_status") or "initiated").lower(), "refund_id": j.get("cf_refund_id", refund_id)}
        except httpx.TransportError:
            return {"status": "pending_manual", "refund_id": refund_id}
