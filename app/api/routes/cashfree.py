"""Cashfree Sandbox payment session, signed webhook & dev test simulator."""
import base64
import hashlib
import hmac
import json
import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.core.geo import norm_phone
from app.core.security import User, get_current_user, require_admin
from app.deps import Services, get_services
from app.services.cashfree import CashfreeClient, verify_cashfree_signature

router = APIRouter(prefix="/api/v1", tags=["payments_cashfree"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


class CashfreeSessionIn(BaseModel):
    customer_phone: str = Field("9000011111", min_length=7, max_length=25)
    return_url: str | None = None


@router.post("/orders/{order_id}/demo-pay")
async def demo_pay_order(order_id: str, svc: Services = Svc, user: User = Me):
    """Demo-only payment simulator; forbidden unless PAYMENT_MODE=demo and CASHFREE_ENV != production."""
    if (svc.settings.payment_mode or "").lower() != "demo" or (svc.settings.cashfree_env or "").lower() == "production":
        raise AppError("forbidden", "Demo payment is disabled outside demo mode.", 403)
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] == "cancelled":
        raise AppError("order_cancelled", "Cancelled orders cannot be paid.", 409)
    if order["status"] in ("paid", "partial_paid"):
        return {
            "status": "ok",
            "payment_mode": "demo",
            "order_status": order["status"],
            "idempotent_replay": True,
            "order": order,
        }
    raw_payable = order.get("payable_now_amount")
    amt = float(raw_payable) if (raw_payable is not None and float(raw_payable) > 0) else float(order["total_amount"])
    out = await svc.orders.verify_payment(
        order_id=order_id,
        reference=f"DEMO-{order_id[:8].upper()}",
        amount=amt,
        event_id=f"demo:{order_id}:{amt}",
        verified_by="demo_gateway",
    )
    updated_order = await svc.repo.get("orders", order_id)
    return {"status": "ok", "payment_mode": "demo", "order": updated_order, **out}


@router.post("/orders/{order_id}/cashfree/session")
async def cashfree_create_session(order_id: str, b: CashfreeSessionIn, svc: Services = Svc, user: User = Me):
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] in ("paid", "partial_paid"):
        raise AppError("already_paid", "Order payment is already verified.", 409)
    if order["status"] == "cancelled":
        raise AppError("order_cancelled", "Cancelled orders cannot be paid.", 409)
    phone = norm_phone(b.customer_phone, svc.settings.default_country_code) or "919000011111"
    client = CashfreeClient(svc.settings)
    res = await client.create_order(order, user.id, phone, b.return_url)
    return {"status": "ok", **res}


@router.post("/orders/{order_id}/cashfree/verify-status")
async def cashfree_verify_status(order_id: str, svc: Services = Svc, user: User = Me):
    """Server-side status check against Cashfree Orders API after checkout completes."""
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] in ("paid", "partial_paid"):
        return {
            "status": "ok",
            "order_status": order["status"],
            "paid_amount": order.get("paid_amount"),
            "balance_due": order.get("balance_due"),
            "idempotent_replay": True,
        }
    client = CashfreeClient(svc.settings)
    cf = await client.get_order(order_id)
    cf_status = cf.get("order_status")
    if cf_status == "PAID":
        amt = float(cf.get("order_amount") or order.get("payable_now_amount") or order["total_amount"])
        out = await svc.orders.verify_payment(
            order_id=order_id,
            reference=str(cf.get("cf_order_id") or f"CF-{order_id[:8]}"),
            amount=amt,
            event_id=f"cf_order:{order_id}:{amt}",
            verified_by="cashfree_api",
        )
        return {"status": "ok", "cf_order_status": cf_status, **out}
    if cf_status in ("EXPIRED", "TERMINATED", "TERMINATION_REQUESTED"):
        return {"status": "failed", "cf_order_status": cf_status, "order_status": order["status"]}
    return {"status": "pending", "cf_order_status": cf_status, "order_status": order["status"]}


@router.post("/webhooks/cashfree")
async def cashfree_webhook(request: Request, svc: Services = Svc):
    """Cashfree signed payment webhook (verifies x-webhook-timestamp + x-webhook-signature)."""
    raw = await request.body()
    secret = svc.settings.cashfree_client_secret or svc.settings.payment_webhook_secret
    ts = request.headers.get("x-webhook-timestamp")
    sig = request.headers.get("x-webhook-signature")
    if not verify_cashfree_signature(secret, ts, raw, sig):
        raise AppError("invalid_signature", "Bad Cashfree webhook signature.", 403)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError("bad_payload", "Invalid JSON.", 400) from exc

    if payload.get("type") != "PAYMENT_SUCCESS_WEBHOOK":
        return {"status": "ignored", "type": payload.get("type")}

    data = payload.get("data") or {}
    cf_order = data.get("order") or {}
    cf_pay = data.get("payment") or {}
    if cf_pay.get("payment_status") != "SUCCESS":
        return {"status": "ignored", "payment_status": cf_pay.get("payment_status")}

    order_id = cf_order.get("order_id")
    amount = cf_pay.get("payment_amount") or cf_order.get("order_amount")
    cf_pid = cf_pay.get("cf_payment_id")
    ref = str(cf_pay.get("bank_reference") or cf_pid or "CF-TEST")
    if not order_id or amount is None or not cf_pid:
        raise AppError("bad_payload", "Missing Cashfree order_id, amount or cf_payment_id.", 400)

    out = await svc.orders.verify_payment(
        order_id=order_id,
        reference=ref,
        amount=float(amount),
        event_id=f"cf:{cf_pid}",
        verified_by="cashfree_sandbox",
    )
    return {"status": "ok", **out}


@router.post("/orders/{order_id}/cashfree/simulate-test")
async def cashfree_simulate_test(order_id: str, svc: Services = Svc, _: str = Depends(require_admin)):
    """Dev-only helper: signs and processes a Cashfree PAYMENT_SUCCESS_WEBHOOK payload for testing."""
    if svc.settings.app_env == "prod":
        raise AppError("forbidden", "Test simulation is disabled in production.", 403)
    secret = svc.settings.cashfree_client_secret or svc.settings.payment_webhook_secret
    if not secret:
        raise AppError("secret_missing", "Set PAYMENT_WEBHOOK_SECRET or CASHFREE_CLIENT_SECRET first.", 409)
    order = await svc.repo.get("orders", order_id)
    if not order:
        raise AppError("order_not_found", "Order not found.", 404)

    ts = str(int(time.time() * 1000))
    cf_pid = f"sim_{ts}"
    body = json.dumps({
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {
            "order": {"order_id": order["id"], "order_amount": float(order["total_amount"]), "order_currency": order.get("currency", "INR")},
            "payment": {"cf_payment_id": cf_pid, "payment_status": "SUCCESS", "payment_amount": float(order["total_amount"]), "bank_reference": f"CFUTR{ts[-6:]}"},
        },
    }).encode("utf-8")
    sig = base64.b64encode(hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + body, hashlib.sha256).digest()).decode("ascii")
    if not verify_cashfree_signature(secret, ts, body, sig):
        raise AppError("invalid_signature", "Signature generation failed.", 500)

    out = await svc.orders.verify_payment(
        order_id=order["id"],
        reference=f"CFUTR{ts[-6:]}",
        amount=float(order["total_amount"]),
        event_id=f"cf:{cf_pid}",
        verified_by="cashfree_sandbox",
    )
    return {"status": "ok", "simulated_webhook": True, **out}
