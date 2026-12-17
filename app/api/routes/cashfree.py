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
from app.services.orders import _PAID_ORDER_STATUSES

router = APIRouter(prefix="/api/v1", tags=["payments_cashfree"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


class CashfreeSessionIn(BaseModel):
    customer_phone: str = Field("9000011111", min_length=7, max_length=25)
    return_url: str | None = None


async def _validate_orders_stock(svc: Services, orders: list[dict]) -> None:
    for o in orders:
        if o.get("stock_deducted"):
            continue
        for line in o.get("items") or []:
            inv_id = line.get("inventory_id")
            qty = int(line.get("quantity") or 0)
            if not inv_id or qty <= 0:
                continue
            inv = await svc.repo.get("supplier_inventory", inv_id)
            if not inv:
                raise AppError("product_not_found", f"{line.get('part_name', 'Product')} is no longer listed.", 404)
            avail = inv.get("quantity")
            if avail is not None and qty > int(avail):
                raise AppError(
                    "insufficient_stock",
                    f"Only {avail} unit(s) of {inv.get('part_name', 'this product')} remaining in stock.",
                    409,
                )


def _payable_amount(order: dict) -> float:
    raw = order.get("payable_now_amount")
    return float(raw) if raw is not None else float(order["total_amount"])


@router.post("/orders/{order_id}/demo-pay")
async def demo_pay_order(order_id: str, svc: Services = Svc, user: User = Me):
    """Demo-only payment simulator; forbidden unless PAYMENT_MODE=demo and CASHFREE_ENV != production."""
    if (svc.settings.payment_mode or "").lower() != "demo" or (svc.settings.cashfree_env or "").lower() == "production":
        raise AppError("forbidden", "Demo payment is disabled outside demo mode.", 403)
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] == "cancelled":
        raise AppError("order_cancelled", "Cancelled orders cannot be paid.", 409)
    if order["status"] in ("paid", "partial_paid") or order["status"] in _PAID_ORDER_STATUSES:
        return {
            "status": "ok",
            "payment_mode": "demo",
            "order_status": order["status"],
            "idempotent_replay": True,
            "order": order,
        }
    await _validate_orders_stock(svc, [order])
    raw_payable = order.get("payable_now_amount")
    amt = float(raw_payable) if (raw_payable is not None and float(raw_payable) > 0) else float(order["total_amount"])
    out = await svc.orders.verify_payment(
        order_id=order_id,
        reference=f"DEMO-{order_id[:8].upper()}",
        amount=amt,
        event_id=f"demo:{order_id}:{amt}",
        verified_by="demo_gateway",
    )
    updated_order = svc.orders.enrich_order(await svc.repo.get("orders", order_id) or order)
    return {"status": "ok", "payment_mode": "demo", "order": updated_order, **out}


@router.post("/orders/{order_id}/cashfree/session")
async def cashfree_create_session(order_id: str, b: CashfreeSessionIn, svc: Services = Svc, user: User = Me):
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] in ("paid", "partial_paid") or order["status"] in _PAID_ORDER_STATUSES:
        raise AppError("already_paid", "Order payment is already verified.", 409)
    if order["status"] == "cancelled":
        raise AppError("order_cancelled", "Cancelled orders cannot be paid.", 409)
    await _validate_orders_stock(svc, [order])
    phone = norm_phone(b.customer_phone, svc.settings.default_country_code) or "919000011111"
    client = CashfreeClient(svc.settings)
    gw_order = {**order, "id": order.get("cf_gateway_order_id") or order["id"]}
    res = await client.create_order(gw_order, user.id, phone, b.return_url)
    if res.get("order_id") and res["order_id"] != order["id"]:
        await svc.repo.update("orders", order_id, {"cf_gateway_order_id": res["order_id"]})
    return {"status": "ok", **res}


@router.post("/checkout/{checkout_id}/cashfree/session")
async def cashfree_create_checkout_session(checkout_id: str, b: CashfreeSessionIn, svc: Services = Svc, user: User = Me):
    """Create a unified Cashfree payment session for a multi-dealer cart checkout batch."""
    orders = await svc.repo.select("orders", {"checkout_id": checkout_id})
    if not orders:
        raise AppError("checkout_not_found", "Checkout batch not found.", 404)
    for o in orders:
        await svc.orders.get_owned(o["id"], user.id)
    if all(o["status"] in ("paid", "partial_paid") or o["status"] in _PAID_ORDER_STATUSES for o in orders):
        raise AppError("already_paid", "Orders in this checkout are already verified paid.", 409)
    active_orders = [o for o in orders if o["status"] != "cancelled"]
    if not active_orders:
        raise AppError("order_cancelled", "Cancelled orders cannot be paid.", 409)
    await _validate_orders_stock(svc, active_orders)
    total_payable = round(sum(_payable_amount(o) for o in active_orders), 2)
    phone = norm_phone(b.customer_phone, svc.settings.default_country_code) or "919000011111"
    gw_id = active_orders[0].get("cf_gateway_order_id") or checkout_id
    synthetic = {"id": gw_id, "total_amount": total_payable, "payable_now_amount": total_payable, "currency": "INR"}
    client = CashfreeClient(svc.settings)
    res = await client.create_order(synthetic, user.id, phone, b.return_url, amount_override=total_payable)
    if res.get("order_id") and res["order_id"] != checkout_id:
        for o in active_orders:
            await svc.repo.update("orders", o["id"], {"cf_gateway_order_id": res["order_id"]})
    return {"status": "ok", "checkout_id": checkout_id, "order_ids": [o["id"] for o in active_orders], **res}


async def _verify_gateway_orders(svc: Services, orders: list[dict], cf_lookup_id: str) -> dict:
    client = CashfreeClient(svc.settings)
    cf = await client.get_order(cf_lookup_id)
    cf_status = cf.get("order_status")
    payments_list = await client.get_order_payments(cf_lookup_id)

    if cf_status == "PAID":
        expected_sum = round(sum(_payable_amount(o) for o in orders), 2)
        cf_amt = float(cf.get("order_amount") or expected_sum)
        if abs(cf_amt - expected_sum) > 0.05 and len(orders) > 1:
            raise AppError("amount_mismatch", "Cashfree order amount does not match checkout total.", 409)
        success_p = next((p for p in payments_list if p.get("payment_status") == "SUCCESS"), None)
        cf_pid = (success_p or {}).get("cf_payment_id") or cf.get("cf_order_id")
        ref = str((success_p or {}).get("bank_reference") or cf_pid or f"CF-{cf_lookup_id[:8]}")
        results = []
        for o in orders:
            amt = _payable_amount(o) if len(orders) > 1 else float(cf.get("order_amount") or _payable_amount(o))
            ev_id = (
                f"cf:{cf_pid}:{o['id']}" if (cf_pid and len(orders) > 1)
                else f"cf:{cf_pid}" if cf_pid
                else f"cf_order:{o['id']}:{amt}"
            )
            out = await svc.orders.verify_payment(
                order_id=o["id"],
                reference=ref,
                amount=amt,
                event_id=ev_id,
                verified_by="cashfree_api",
            )
            results.append(out)
        first = results[0]
        return {
            "status": "ok",
            "cf_order_status": cf_status,
            "order_status": first.get("order_status"),
            "paid_amount": round(sum(float(r.get("paid_amount") or 0) for r in results), 2),
            "balance_due": round(sum(float(r.get("balance_due") or 0) for r in results), 2),
            "idempotent_replay": all(bool(r.get("idempotent_replay")) for r in results),
            "orders_updated": len(results),
        }

    # Check individual payment attempts for FAILED / USER_DROPPED / CANCELLED
    latest_attempt = payments_list[0] if payments_list else None
    att_status = (latest_attempt or {}).get("payment_status")
    if cf_status in ("EXPIRED", "TERMINATED", "TERMINATION_REQUESTED") or att_status in ("FAILED", "USER_DROPPED", "CANCELLED"):
        label = "cancelled" if att_status in ("USER_DROPPED", "CANCELLED") else "failed"
        att_id = (latest_attempt or {}).get("cf_payment_id") or f"{cf_lookup_id}:{cf_status}"
        for o in orders:
            await svc.orders.record_payment_failure(
                o["id"],
                status_label=label,
                reference=str(att_id),
                event_id=f"cf_fail:{att_id}:{o['id']}",
                reason=f"cashfree_{label}",
            )
        return {
            "status": "failed",
            "cf_order_status": cf_status,
            "payment_attempt_status": att_status,
            "order_status": orders[0]["status"],
        }

    return {"status": "pending", "cf_order_status": cf_status, "order_status": orders[0]["status"]}


@router.post("/orders/{order_id}/cashfree/verify-status")
async def cashfree_verify_status(order_id: str, svc: Services = Svc, user: User = Me):
    """Server-side status check against Cashfree Orders API after checkout completes."""
    order = await svc.orders.get_owned(order_id, user.id)
    if order["status"] in ("paid", "partial_paid") or order["status"] in _PAID_ORDER_STATUSES:
        return {
            "status": "ok",
            "order_status": order["status"],
            "paid_amount": order.get("paid_amount"),
            "balance_due": order.get("balance_due"),
            "idempotent_replay": True,
        }
    cf_lookup_id = order.get("cf_gateway_order_id") or order.get("checkout_id") or order_id
    if order.get("checkout_id") and cf_lookup_id == order["checkout_id"]:
        batch = [o for o in await svc.repo.select("orders", {"checkout_id": order["checkout_id"]}) if o["status"] != "cancelled"]
        return await _verify_gateway_orders(svc, batch or [order], cf_lookup_id)
    return await _verify_gateway_orders(svc, [order], cf_lookup_id)


@router.post("/checkout/{checkout_id}/cashfree/verify-status")
async def cashfree_verify_checkout_status(checkout_id: str, svc: Services = Svc, user: User = Me):
    """Server-side status check for a multi-dealer checkout batch."""
    orders = await svc.repo.select("orders", {"checkout_id": checkout_id})
    if not orders:
        raise AppError("checkout_not_found", "Checkout batch not found.", 404)
    for o in orders:
        await svc.orders.get_owned(o["id"], user.id)
    active = [o for o in orders if o["status"] != "cancelled"]
    if all(o["status"] in ("paid", "partial_paid") or o["status"] in _PAID_ORDER_STATUSES for o in active):
        return {
            "status": "ok",
            "checkout_id": checkout_id,
            "order_status": active[0]["status"] if active else "paid",
            "paid_amount": round(sum(float(o.get("paid_amount") or 0) for o in active), 2),
            "balance_due": round(sum(float(o.get("balance_due") or 0) for o in active), 2),
            "idempotent_replay": True,
        }
    gw_id = (active[0].get("cf_gateway_order_id") if active else None) or checkout_id
    return await _verify_gateway_orders(svc, active or orders, gw_id)


async def _find_orders_by_cf_id(svc: Services, cf_order_id: str) -> list[dict]:
    direct = await svc.repo.get("orders", cf_order_id)
    if direct:
        return [direct]
    chk = await svc.repo.select("orders", {"checkout_id": cf_order_id})
    if chk:
        return chk
    gw = await svc.repo.select("orders", {"cf_gateway_order_id": cf_order_id})
    if gw:
        return gw
    return []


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

    evt_type = payload.get("type")
    data = payload.get("data") or {}
    cf_order = data.get("order") or {}
    cf_pay = data.get("payment") or {}
    cf_order_id = cf_order.get("order_id")

    if evt_type in ("PAYMENT_FAILED_WEBHOOK", "PAYMENT_USER_DROPPED_WEBHOOK"):
        if cf_order_id:
            targets = await _find_orders_by_cf_id(svc, cf_order_id)
            label = "cancelled" if evt_type == "PAYMENT_USER_DROPPED_WEBHOOK" else "failed"
            cf_pid = cf_pay.get("cf_payment_id") or f"{cf_order_id}:{label}"
            for o in targets:
                await svc.orders.record_payment_failure(
                    o["id"], status_label=label, reference=str(cf_pid), event_id=f"cf_fail:{cf_pid}:{o['id']}", reason=evt_type
                )
        return {"status": "ignored", "type": evt_type}

    if evt_type != "PAYMENT_SUCCESS_WEBHOOK":
        return {"status": "ignored", "type": evt_type}

    if cf_pay.get("payment_status") != "SUCCESS":
        return {"status": "ignored", "payment_status": cf_pay.get("payment_status")}

    amount = cf_pay.get("payment_amount") or cf_order.get("order_amount")
    cf_pid = cf_pay.get("cf_payment_id")
    ref = str(cf_pay.get("bank_reference") or cf_pid or "CF-TEST")
    if not cf_order_id or amount is None or not cf_pid:
        raise AppError("bad_payload", "Missing Cashfree order_id, amount or cf_payment_id.", 400)

    targets = await _find_orders_by_cf_id(svc, cf_order_id)
    if not targets:
        raise AppError("order_not_found", "Order not found.", 404)

    if len(targets) == 1:
        out = await svc.orders.verify_payment(
            order_id=targets[0]["id"],
            reference=ref,
            amount=float(amount),
            event_id=f"cf:{cf_pid}",
            verified_by="cashfree_sandbox",
        )
        return {"status": "ok", **out}

    expected_sum = round(sum(_payable_amount(o) for o in targets), 2)
    if abs(float(amount) - expected_sum) > 0.05:
        raise AppError("amount_mismatch", "Webhook payment amount does not match checkout total.", 409)
    outs = []
    for o in targets:
        outs.append(await svc.orders.verify_payment(
            order_id=o["id"],
            reference=ref,
            amount=_payable_amount(o),
            event_id=f"cf:{cf_pid}:{o['id']}",
            verified_by="cashfree_sandbox",
        ))
    return {"status": "ok", **outs[0], "orders_updated": len(outs)}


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
    amt = _payable_amount(order)
    body = json.dumps({
        "type": "PAYMENT_SUCCESS_WEBHOOK",
        "data": {
            "order": {"order_id": order["id"], "order_amount": amt, "order_currency": order.get("currency", "INR")},
            "payment": {"cf_payment_id": cf_pid, "payment_status": "SUCCESS", "payment_amount": amt, "bank_reference": f"CFUTR{ts[-6:]}"},
        },
    }).encode("utf-8")
    sig = base64.b64encode(hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + body, hashlib.sha256).digest()).decode("ascii")
    if not verify_cashfree_signature(secret, ts, body, sig):
        raise AppError("invalid_signature", "Signature generation failed.", 500)

    out = await svc.orders.verify_payment(
        order_id=order["id"],
        reference=f"CFUTR{ts[-6:]}",
        amount=amt,
        event_id=f"cf:{cf_pid}",
        verified_by="cashfree_sandbox",
    )
    return {"status": "ok", "simulated_webhook": True, **out}
