"""Collection vs delivery workflows, direct/cart purchases, orders, payment verification,
stage tracking, cancellations & refunds.
A QR/UPI detail or a user's claim is NEVER proof of payment - only verify_payment() marks an order paid."""
import logging
import secrets
import uuid
from collections import defaultdict

from app.core.db import Repo, now_iso
from app.core.errors import AppError, DuplicateError
from app.core.geo import norm_phone
from app.schemas import PartRequest
from app.services import whatsapp as wa
from app.services.communication import CommunicationService
from app.services.discovery.service import directions_link, maps_link, resolve_supplier_view
from app.services.quotations import is_quote_expired
from app.services.sessions import SessionService, State

log = logging.getLogger("orders")

STAGE_LABELS = {
    "quote_requested": "Quote Requested",
    "quote_received": "Quote Received",
    "order_placed": "Order Placed",
    "payment_confirmed": "Payment Confirmed",
    "accepted": "Order Accepted",
    "processing": "Processing",
    "ready_for_pickup": "Ready for Pickup",
    "out_for_delivery": "Shipped / Out for Delivery",
    "completed": "Delivered",
    "cancelled": "Cancelled",
}

VALID_DEALER_STAGES = (
    "accepted",
    "processing",
    "ready_for_pickup",
    "out_for_delivery",
    "completed",
)

_PAID_ORDER_STATUSES = {"paid", "ready_for_pickup", "shipped", "delivered", "completed"}


def compute_payment_status(order: dict) -> str:
    """Derive a consistent normalized payment_status from persisted order fields."""
    st = order.get("status") or ""
    if st == "cancelled":
        return "refunded" if float(order.get("refund_amount") or 0) > 0 else "cancelled"
    paid = float(order.get("paid_amount") or 0)
    total = float(order.get("total_amount") or 0)
    bal = float(order.get("balance_due") if order.get("balance_due") is not None else max(0.0, total - paid))
    if order.get("payment_mode") == "cash_on_pickup":
        if (paid > 0 and bal <= 0.01) or st in ("paid", "delivered", "completed"):
            return "paid"
        return "cash_on_pickup"
    if st == "partial_paid" and paid > 0:
        return "partial_paid"
    if st in _PAID_ORDER_STATUSES or (total > 0 and paid >= total - 0.01 and paid > 0):
        return "paid"
    if order.get("payment_status") in ("failed", "cancelled"):
        return str(order["payment_status"])
    return "pending"


def _order_items_view(order: dict) -> list[dict]:
    items = order.get("items")
    if isinstance(items, list) and len(items) > 0:
        return items
    return [{
        "inventory_id": None,
        "part_name": order.get("part_name") or "Spare Part",
        "model_number": order.get("model_number"),
        "manufacturer": None,
        "condition": None,
        "image_url": order.get("product_image"),
        "quantity": int(order.get("quantity") or 1),
        "unit_price": float(order.get("unit_price") or 0),
        "line_total": round(float(order.get("unit_price") or 0) * int(order.get("quantity") or 1), 2),
    }]


class OrderService:
    def __init__(self, repo: Repo, sessions: SessionService, comm: CommunicationService, messaging=None):
        self.repo, self.sessions, self.comm, self.messaging = repo, sessions, comm, messaging

    async def _quotation(self, session: dict, quotation_id: str) -> tuple[dict, dict, dict]:
        q = await self.repo.get("supplier_quotations", quotation_id)
        if not q or q["session_id"] != session["id"]:
            raise AppError("quotation_not_found", "Quotation not found in this session.", 404)
        sel = await self.repo.get("selected_suppliers", q["selected_supplier_id"])
        sup = await resolve_supplier_view(self.repo, session["id"], sel["supplier_id"])
        return q, sel, sup

    async def _buyer_contact(self, user_id: str | None) -> tuple[str | None, str | None, str | None]:
        if not user_id:
            return None, None, None
        u = await self.repo.get("users", user_id)
        comp = await self.repo.get("companies", u["company_id"]) if (u and u.get("company_id")) else None
        name = (u or {}).get("full_name") or (comp or {}).get("name") or (u or {}).get("email")
        phone = (u or {}).get("phone")
        email = (u or {}).get("email")
        return name, phone, email

    async def _adjust_inventory_stock(self, order: dict, deduct: bool) -> None:
        items = order.get("items") or []
        if not items:
            return
        already = bool(order.get("stock_deducted"))
        if deduct and already:
            return
        if not deduct and not already:
            return
        changed = False
        for line in items:
            inv_id = line.get("inventory_id")
            qty = int(line.get("quantity") or 0)
            if not inv_id or qty <= 0:
                continue
            inv = await self.repo.get("supplier_inventory", inv_id)
            if not inv or inv.get("quantity") is None:
                continue
            cur = int(inv["quantity"])
            new_qty = max(0, cur - qty) if deduct else (cur + qty)
            await self.repo.update("supplier_inventory", inv_id, {"quantity": new_qty})
            changed = True
        if changed or deduct != already:
            await self.repo.update("orders", order["id"], {"stock_deducted": bool(deduct)})

    async def choose_collection(self, session: dict, quotation_id: str) -> dict:
        q, sel, sup = await self._quotation(session, quotation_id)
        if q["status"] == "declined":
            raise AppError("quotation_declined", "That supplier declined or has no stock.", 409)
        await self.sessions.transition(session["id"], State.COLLECTION_SELECTED, fulfilment="collection",
                                       chosen_supplier_id=sup["id"], chosen_quotation_id=q["id"])
        return {"supplier": {"name": sup["name"], "address": sup.get("address"), "phone": sup.get("phone"),
                             "lat": sup["lat"], "lng": sup["lng"]},
                "maps_url": maps_link(sup["lat"], sup["lng"]), "navigation_url": directions_link(sup["lat"], sup["lng"]),
                "quoted_unit_price": q["unit_price"], "currency": q["currency"],
                "note": "Confirm stock with the supplier by phone before travelling.",
                "next_options": ["contact_supplier", "track_location", "end_session"]}

    async def _notify_order_event(self, order: dict, stage_label: str, note: str | None = None):
        if not self.messaging:
            return
        session = await self.repo.get("search_sessions", order["session_id"]) if order.get("session_id") else None
        sup = await self.repo.get("suppliers", order["supplier_id"])
        shop_name = (sup or {}).get("name") or order.get("supplier_name") or "Shop"
        code = order.get("order_code") or f"#{order['id'][:8]}"
        pickup_code = order.get("pickup_code") if order.get("fulfilment_type") == "pickup" else None
        msg = wa.build_order_status_message(code, shop_name, stage_label, pickup_code=pickup_code, note=note)
        buyer_uid = order.get("buyer_user_id") or (session.get("user_id") if session else None)
        if buyer_uid:
            buyer = await self.repo.get("users", buyer_uid)
            await self.messaging.notify(
                user_id=buyer_uid,
                title=f"Order {code}: {stage_label}",
                body=msg,
                kind="order_status",
                ref_id=order["id"],
                link_tab="orders",
                phone=order.get("buyer_phone") or (buyer or {}).get("phone"),
                send_whatsapp=True,
            )
        if sup and sup.get("owner_user_id"):
            await self.messaging.notify(
                user_id=sup["owner_user_id"],
                title=f"Dealership Order {code}: {stage_label}",
                body=msg,
                kind="dealer_order",
                ref_id=order["id"],
                supplier_id=sup["id"],
                link_tab="orders",
                phone=sup.get("phone"),
                send_whatsapp=False,
            )

    async def create(self, session: dict, quotation_id: str, delivery_address: str | None, idempotency_key: str,
                     mode: str = "auto", fulfilment_type: str = "courier", payment_option: str = "full",
                     pickup_window: str | None = None, default_partial_pct: float = 20.0) -> dict:
        prior = await self.repo.select("orders", {"idempotency_key": idempotency_key})
        if prior:
            if prior[0].get("session_id") != session["id"]:
                raise AppError("idempotency_conflict", "That idempotency key belongs to another session.", 409)
            return {"order": prior[0], "idempotent_replay": True}
        q, sel, sup = await self._quotation(session, quotation_id)
        if is_quote_expired(q):
            raise AppError("quote_expired", "This quotation has expired. Please request a fresh quote.", 409)
        req = PartRequest(**session["part_request"])
        qty = req.quantity or 1
        if q["availability"] not in ("in_stock", "partial") or q["unit_price"] is None:
            raise AppError("quotation_not_orderable", "The quotation lacks confirmed stock or a unit price.", 409)

        ft = "pickup" if fulfilment_type == "pickup" else "courier"
        if ft == "courier":
            if not sup.get("offers_delivery", True):
                raise AppError("delivery_not_offered", "This shop only offers local pickup.", 409)
            miss = [m for m, bad in (("shipping_cost", q.get("shipping_cost") is None),
                                     ("delivery", q.get("delivery_days") is None and not q.get("delivery_text"))) if bad]
            if miss:
                fu = await self.comm.create_followup(session, sel, miss, mode, "order")
                raise AppError("shipping_details_missing", "Shipping charge or delivery time not yet provided by the supplier.", 409,
                               {"missing": miss, "follow_up_message": fu})
            if not delivery_address or len(delivery_address.strip()) < 5:
                raise AppError("delivery_address_required", "Delivery address is required for delivery orders.", 422)
            ship_cost = float(q["shipping_cost"])
        else:
            ship_cost = 0.0

        total = round(float(q["unit_price"]) * qty + ship_cost, 2)
        if payment_option == "cash_on_pickup":
            if ft != "pickup" or not sup.get("accepts_cash_on_pickup", True):
                raise AppError("cash_on_pickup_unavailable", "Cash on pickup is only available for eligible pickup orders.", 409)
            payable_now = 0.0
            balance_due = total
            pay_mode = "cash_on_pickup"
            init_status = "confirmed"
            init_pay_status = "cash_on_pickup"
        elif payment_option == "partial":
            pct = float(sup.get("partial_payment_pct") or default_partial_pct or 20.0)
            pct = max(5.0, min(95.0, pct))
            payable_now = round(total * pct / 100.0, 2)
            balance_due = round(total - payable_now, 2)
            pay_mode = "cashfree_partial"
            init_status = "awaiting_payment_details"
            init_pay_status = "pending"
        else:
            payable_now = total
            balance_due = 0.0
            pay_mode = "cashfree_full"
            init_status = "awaiting_payment_details"
            init_pay_status = "pending"

        if ft == "pickup":
            await self.sessions.transition(session["id"], State.COLLECTION_SELECTED, fulfilment="collection",
                                           chosen_supplier_id=sup["id"], chosen_quotation_id=q["id"])
        else:
            await self.sessions.transition(session["id"], State.SHIPMENT_SELECTED, fulfilment="shipment",
                                           chosen_supplier_id=sup["id"], chosen_quotation_id=q["id"])

        msgs = await self.repo.select("whatsapp_messages", {"selected_supplier_id": sel["id"], "direction": "out"}, order="created_at")
        req_ts = msgs[0]["created_at"] if msgs else sel.get("created_at") or now_iso()
        quote_ts = q.get("created_at") or now_iso()
        placed_ts = now_iso()
        timeline = [
            {"stage": "quote_requested", "label": STAGE_LABELS["quote_requested"], "timestamp": req_ts, "actor": "buyer"},
            {"stage": "quote_received", "label": STAGE_LABELS["quote_received"], "timestamp": quote_ts, "actor": "supplier"},
            {"stage": "order_placed", "label": STAGE_LABELS["order_placed"], "timestamp": placed_ts,
             "note": f"{'Pickup' if ft == 'pickup' else 'Delivery'} · {pay_mode.replace('_', ' ')}", "actor": "buyer"},
        ]

        buyer_name, buyer_phone, buyer_email = await self._buyer_contact(session.get("user_id"))
        order_code = f"PF-{secrets.token_hex(3).upper()}"
        pickup_code = secrets.token_hex(3).upper()
        chosen_window = pickup_window or q.get("pickup_window") or sup.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM"
        line_items = [{
            "inventory_id": None,
            "part_name": req.part_name or "Spare Part",
            "model_number": req.model_number,
            "manufacturer": q.get("brand"),
            "condition": q.get("condition"),
            "image_url": None,
            "quantity": qty,
            "unit_price": float(q["unit_price"]),
            "line_total": round(float(q["unit_price"]) * qty, 2),
        }]
        try:
            order = await self.repo.insert("orders", {
                "session_id": session["id"], "supplier_id": sup["id"], "quotation_id": q["id"],
                "buyer_user_id": session.get("user_id"),
                "buyer_name": buyer_name, "buyer_phone": buyer_phone, "buyer_email": buyer_email,
                "order_source": "quotation",
                "items": line_items,
                "part_name": req.part_name or "Spare Part",
                "model_number": req.model_number,
                "supplier_name": sup["name"],
                "supplier_phone": sup.get("phone"),
                "supplier_address": sup.get("address"),
                "maps_url": maps_link(sup["lat"], sup["lng"]),
                "navigation_url": directions_link(sup["lat"], sup["lng"]),
                "order_code": order_code, "pickup_code": pickup_code,
                "status": init_status, "payment_status": init_pay_status,
                "tracking_stage": "order_placed",
                "status_timeline": timeline,
                "fulfilment_type": ft, "pickup_window": chosen_window if ft == "pickup" else None,
                "delivery_eta": q.get("delivery_text") or (f"{int(q['delivery_days'])} day(s)" if q.get("delivery_days") is not None else None),
                "quantity": qty, "unit_price": q["unit_price"], "shipping_cost": ship_cost,
                "total_amount": total, "payable_now_amount": payable_now,
                "paid_amount": 0.0, "balance_due": balance_due,
                "payment_mode": pay_mode, "currency": q["currency"],
                "cancellation_policy": sup.get("cancellation_policy") or "free_before_dispatch",
                "cancellation_fee_pct": float(sup.get("cancellation_fee_pct") or 0.0),
                "delivery_address": delivery_address, "idempotency_key": idempotency_key,
                "stock_deducted": False,
            })
        except DuplicateError:
            return {"order": (await self.repo.select("orders", {"idempotency_key": idempotency_key}))[0], "idempotent_replay": True}

        await self.sessions.transition(session["id"], State.ORDER_CREATED)
        if pay_mode == "cash_on_pickup":
            await self.sessions.transition(session["id"], State.PAYMENT_PENDING)
            await self.sessions.transition(session["id"], State.SHIPMENT_TRACKING)
        req_msg = await self.comm.create_payment_request(session, sel, total, q["currency"], mode) if ft == "courier" else None
        await self._notify_order_event(order, STAGE_LABELS["order_placed"], f"Total {q['currency']} {total:,.2f}")
        return {"order": order, "payment_request_message": req_msg, "idempotent_replay": False,
                "next": "Complete checkout via Cashfree or proceed with pickup reservation."}

    async def create_direct_purchase(
        self,
        *,
        user_id: str,
        source: str,
        requested_items: list[dict],
        fulfilment_type: str,
        payment_option: str,
        idempotency_key: str,
        pickup_window: str | None = None,
        delivery_address: str | None = None,
        customer_name: str | None = None,
        customer_phone: str | None = None,
        default_partial_pct: float = 20.0,
    ) -> dict:
        """Create backend-validated direct purchase or cart checkout order(s) (one order per dealer)."""
        # 1. Idempotency check across single-dealer and multi-dealer batches
        existing_single = await self.repo.select("orders", {"idempotency_key": idempotency_key})
        if existing_single:
            if existing_single[0].get("buyer_user_id") != user_id:
                raise AppError("idempotency_conflict", "That idempotency key belongs to another account.", 409)
            cid = existing_single[0].get("checkout_id")
            batch = (await self.repo.select("orders", {"checkout_id": cid}) if cid else existing_single)
            return {
                "orders": batch,
                "order": batch[0],
                "checkout_id": cid,
                "total_payable_now": round(sum(float(o.get("payable_now_amount") or 0) for o in batch), 2),
                "idempotent_replay": True,
            }
        all_orders = await self.repo.select("orders", {"buyer_user_id": user_id}, order="created_at", desc=True)
        prefix_matches = [o for o in all_orders if str(o.get("idempotency_key") or "").startswith(f"{idempotency_key}:")]
        if prefix_matches:
            return {
                "orders": prefix_matches,
                "order": prefix_matches[0],
                "checkout_id": prefix_matches[0].get("checkout_id"),
                "total_payable_now": round(sum(float(o.get("payable_now_amount") or 0) for o in prefix_matches), 2),
                "idempotent_replay": True,
            }

        # 2. Load authoritative items from DB (never trust client prices!)
        raw_pairs: list[tuple[str, int]] = []
        if source == "cart":
            cart_rows = await self.repo.select("cart_items", {"user_id": user_id}, order="created_at")
            if not cart_rows:
                raise AppError("empty_cart", "Your shopping cart is empty.", 409)
            merged: dict[str, int] = defaultdict(int)
            for cr in cart_rows:
                merged[cr["inventory_id"]] += int(cr.get("quantity") or 1)
            raw_pairs = list(merged.items())
        else:
            if not requested_items:
                raise AppError("items_required", "Select at least one product to purchase.", 422)
            merged = defaultdict(int)
            for it in requested_items:
                merged[it["inventory_id"]] += int(it.get("quantity") or 1)
            raw_pairs = list(merged.items())

        ft = "pickup" if fulfilment_type == "pickup" else "courier"
        if ft == "courier" and (not delivery_address or len(delivery_address.strip()) < 5):
            raise AppError("delivery_address_required", "Delivery address is required for delivery orders.", 422)

        # 3. Validate stock, price & dealer rules
        grouped: dict[str, tuple[dict, list[tuple[dict, int]]]] = {}
        for inv_id, qty in raw_pairs:
            if qty <= 0:
                raise AppError("invalid_quantity", "Quantity must be at least 1.", 422)
            inv = await self.repo.get("supplier_inventory", inv_id)
            if not inv:
                raise AppError("product_not_found", "One of the selected products is no longer available.", 404)
            sup = await self.repo.get("suppliers", inv["supplier_id"])
            if not sup or not sup.get("active", True):
                raise AppError("supplier_not_found", "Dealer is unavailable.", 404)
            if inv.get("unit_price") is None:
                raise AppError("price_not_listed", f"{inv['part_name']} has no listed unit price. Please use Ask Availability.", 409)
            avail = inv.get("quantity")
            if avail is not None:
                if avail <= 0:
                    raise AppError("out_of_stock", f"{inv['part_name']} is currently out of stock.", 409)
                if qty > avail:
                    raise AppError("insufficient_stock", f"Only {avail} unit(s) of {inv['part_name']} available in stock.", 409)
            if sup["id"] not in grouped:
                grouped[sup["id"]] = (sup, [])
            grouped[sup["id"]][1].append((inv, qty))

        for sup, _ in grouped.values():
            if ft == "courier" and not sup.get("offers_delivery", True):
                raise AppError("delivery_not_offered", f"{sup['name']} only offers local pickup.", 409)
            if payment_option == "cash_on_pickup" and (ft != "pickup" or not sup.get("accepts_cash_on_pickup", True)):
                raise AppError("cash_on_pickup_unavailable", f"Cash on pickup is not available for {sup['name']}.", 409)

        u_name, u_phone, u_email = await self._buyer_contact(user_id)
        buyer_name = (customer_name or "").strip() or u_name or "Customer"
        buyer_phone = (customer_phone or "").strip() or u_phone

        multi_dealer = len(grouped) > 1
        checkout_id = f"chk_{uuid.uuid4().hex[:20]}" if multi_dealer else None
        placed_ts = now_iso()
        created_orders: list[dict] = []

        for sup_id, (sup, item_pairs) in grouped.items():
            line_items = []
            subtotal = 0.0
            total_qty = 0
            for inv, qty in item_pairs:
                unit_p = float(inv["unit_price"])
                lt = round(unit_p * qty, 2)
                subtotal = round(subtotal + lt, 2)
                total_qty += qty
                line_items.append({
                    "inventory_id": inv["id"],
                    "part_name": inv["part_name"],
                    "model_number": inv.get("model_number"),
                    "manufacturer": inv.get("manufacturer"),
                    "condition": inv.get("condition") or "new",
                    "image_url": inv.get("image_url"),
                    "quantity": qty,
                    "unit_price": unit_p,
                    "line_total": lt,
                })

            ship_cost = float(sup.get("default_delivery_fee") or 0.0) if ft == "courier" else 0.0
            total = round(subtotal + ship_cost, 2)

            if payment_option == "cash_on_pickup":
                payable_now = 0.0
                balance_due = total
                pay_mode = "cash_on_pickup"
                init_status = "confirmed"
                init_pay_status = "cash_on_pickup"
            elif payment_option == "partial":
                pct = float(sup.get("partial_payment_pct") or default_partial_pct or 20.0)
                pct = max(5.0, min(95.0, pct))
                payable_now = round(total * pct / 100.0, 2)
                balance_due = round(total - payable_now, 2)
                pay_mode = "cashfree_partial"
                init_status = "awaiting_payment_details"
                init_pay_status = "pending"
            else:
                payable_now = total
                balance_due = 0.0
                pay_mode = "cashfree_full"
                init_status = "awaiting_payment_details"
                init_pay_status = "pending"

            summary_name = (
                line_items[0]["part_name"]
                if len(line_items) == 1
                else f"{line_items[0]['part_name']} (+{len(line_items) - 1} more)"
            )
            order_code = f"PF-{secrets.token_hex(3).upper()}"
            pickup_code = secrets.token_hex(3).upper()
            chosen_window = pickup_window or sup.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM"
            order_idem = f"{idempotency_key}:{sup_id}" if multi_dealer else idempotency_key
            timeline = [{
                "stage": "order_placed",
                "label": STAGE_LABELS["order_placed"],
                "timestamp": placed_ts,
                "note": f"{'Pickup' if ft == 'pickup' else 'Delivery'} · {pay_mode.replace('_', ' ')}",
                "actor": "buyer",
            }]
            order = await self.repo.insert("orders", {
                "session_id": None,
                "supplier_id": sup["id"],
                "quotation_id": None,
                "buyer_user_id": user_id,
                "buyer_name": buyer_name,
                "buyer_phone": buyer_phone,
                "buyer_email": u_email,
                "order_source": "cart" if source == "cart" else "direct_product",
                "checkout_id": checkout_id,
                "items": line_items,
                "part_name": summary_name,
                "model_number": line_items[0].get("model_number") if len(line_items) == 1 else None,
                "product_image": line_items[0].get("image_url"),
                "supplier_name": sup["name"],
                "supplier_phone": sup.get("phone"),
                "supplier_address": sup.get("address"),
                "maps_url": maps_link(sup["lat"], sup["lng"]),
                "navigation_url": directions_link(sup["lat"], sup["lng"]),
                "order_code": order_code,
                "pickup_code": pickup_code,
                "status": init_status,
                "payment_status": init_pay_status,
                "tracking_stage": "order_placed",
                "status_timeline": timeline,
                "fulfilment_type": ft,
                "pickup_window": chosen_window if ft == "pickup" else None,
                "delivery_eta": "1–2 days" if ft == "courier" else "Same day pickup",
                "quantity": total_qty,
                "unit_price": line_items[0]["unit_price"] if len(line_items) == 1 else subtotal,
                "shipping_cost": ship_cost,
                "total_amount": total,
                "payable_now_amount": payable_now,
                "paid_amount": 0.0,
                "balance_due": balance_due,
                "payment_mode": pay_mode,
                "currency": "INR",
                "cancellation_policy": sup.get("cancellation_policy") or "free_before_dispatch",
                "cancellation_fee_pct": float(sup.get("cancellation_fee_pct") or 0.0),
                "delivery_address": delivery_address if ft == "courier" else None,
                "idempotency_key": order_idem,
                "stock_deducted": False,
            })
            if pay_mode == "cash_on_pickup":
                await self._adjust_inventory_stock(order, deduct=True)
                order = await self.repo.get("orders", order["id"]) or order
            await self._notify_order_event(order, STAGE_LABELS["order_placed"], f"Total INR {total:,.2f}")
            created_orders.append(order)

        if source == "cart":
            await self.repo.delete("cart_items", {"user_id": user_id})

        return {
            "orders": created_orders,
            "order": created_orders[0],
            "checkout_id": checkout_id,
            "total_payable_now": round(sum(float(o.get("payable_now_amount") or 0) for o in created_orders), 2),
            "idempotent_replay": False,
        }

    async def _owned(self, order_id: str, user_id: str, allow_dealer: bool = False) -> tuple[dict, dict | None]:
        o = await self.repo.get("orders", order_id)
        if not o:
            raise AppError("order_not_found", "Order not found.", 404)
        if o.get("buyer_user_id") == user_id:
            sess = await self.repo.get("search_sessions", o["session_id"]) if o.get("session_id") else None
            return o, sess
        if o.get("session_id"):
            try:
                sess = await self.sessions.get_owned(o["session_id"], user_id)
                return o, sess
            except AppError:
                if not allow_dealer:
                    raise
        if allow_dealer and o.get("supplier_id"):
            sup = await self.repo.get("suppliers", o["supplier_id"])
            if sup and sup.get("owner_user_id") == user_id:
                return o, None
        raise AppError("forbidden", "You do not have access to this order.", 403)

    async def get_owned(self, order_id: str, user_id: str, allow_dealer: bool = False) -> dict:
        o, _ = await self._owned(order_id, user_id, allow_dealer=allow_dealer)
        return self.enrich_order(o)

    def enrich_order(self, order: dict, sup: dict | None = None) -> dict:
        out = dict(order)
        out["payment_status"] = compute_payment_status(out)
        out["order_status"] = out.get("status")
        out["items"] = _order_items_view(out)
        if sup:
            verified = bool(sup.get("verified") or sup.get("kyc_status") == "verified")
            out.setdefault("supplier_name", sup.get("name"))
            out.setdefault("supplier_phone", sup.get("phone"))
            out.setdefault("supplier_address", sup.get("address"))
            out["verified_supplier"] = verified
            out["verification_badge"] = sup.get("verification_badge") or ("Verified Shop" if verified else None)
        return out

    async def list_for_buyer(self, user_id: str) -> list[dict]:
        sessions = {s["id"]: s for s in await self.repo.select("search_sessions", {"user_id": user_id})}
        all_orders = await self.repo.select("orders", order="created_at", desc=True)
        sups_cache: dict[str, dict | None] = {}
        mine = []
        for o in all_orders:
            if o.get("buyer_user_id") == user_id or (o.get("session_id") and o["session_id"] in sessions):
                sid = o.get("supplier_id")
                if sid and sid not in sups_cache:
                    sups_cache[sid] = await self.repo.get("suppliers", sid)
                mine.append(self.enrich_order(o, sups_cache.get(sid)))
        return mine

    async def set_instructions(self, order_id: str, user_id: str, instr: dict) -> dict:
        o, _ = await self._owned(order_id, user_id)
        if o["status"] not in ("awaiting_payment_details", "awaiting_payment"):
            raise AppError("invalid_state", f"Cannot set payment details while order is {o['status']}.", 409)
        data = {**instr, "source": "supplier_provided", "verified": False}
        o = await self.repo.update("orders", order_id, {"payment_instructions": data, "status": "awaiting_payment"})
        return {"order": o, "warning": "These details were supplied by the supplier and are unverified. "
                "Confirm the payee name matches the supplier before paying. Sending money does not mark the order paid."}

    async def claim_payment(self, order_id: str, user_id: str, reference: str, amount: float) -> dict:
        o, _ = await self._owned(order_id, user_id)
        if o["status"] not in ("awaiting_payment", "payment_claimed"):
            raise AppError("invalid_state", f"Order is {o['status']}; payment details are needed first.", 409)
        try:
            p = await self.repo.insert("payments", {"order_id": order_id, "status": "claimed",
                                                    "reference": reference, "amount": amount})
        except DuplicateError:
            p = next(x for x in await self.repo.select("payments", {"order_id": order_id}) if x["reference"] == reference)
        await self.repo.update("orders", order_id, {"status": "payment_claimed"})
        if o.get("session_id"):
            await self.sessions.transition(o["session_id"], State.PAYMENT_PENDING)
        warn = [] if abs(amount - o["total_amount"]) < 0.01 else [f"Amount differs from order total {o['total_amount']}."]
        return {"payment": p, "order_status": "payment_claimed", "warnings": warn,
                "note": "Recorded as a CLAIM. The order becomes 'paid' only after trusted verification."}

    async def record_payment_failure(
        self,
        order_id: str,
        status_label: str = "failed",
        reference: str | None = None,
        event_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        o = await self.repo.get("orders", order_id)
        if not o:
            return
        if o["status"] in ("paid", "ready_for_pickup", "shipped", "delivered", "completed", "cancelled"):
            return
        if event_id:
            seen = await self.repo.select("payments", {"provider_event_id": event_id})
            if not seen:
                try:
                    await self.repo.insert("payments", {
                        "order_id": order_id,
                        "status": "rejected",
                        "reference": reference or event_id,
                        "amount": float(o.get("payable_now_amount") or o["total_amount"]),
                        "provider_event_id": event_id,
                        "verified_by": reason or status_label,
                    })
                except DuplicateError:
                    pass
        await self.repo.update("orders", order_id, {"payment_status": status_label})

    async def verify_payment(self, order_id: str, reference: str | None, amount: float,
                             event_id: str | None, verified_by: str) -> dict:
        o = await self.repo.get("orders", order_id)
        if not o:
            raise AppError("order_not_found", "Order not found.", 404)
        if event_id:
            seen = await self.repo.select("payments", {"provider_event_id": event_id})
            if seen:
                return {
                    "payment": seen[0],
                    "idempotent_replay": True,
                    "order_status": o["status"],
                    "paid_amount": o.get("paid_amount"),
                    "balance_due": o.get("balance_due"),
                }
        full_total = float(o["total_amount"])
        cur_paid = float(o.get("paid_amount") or 0.0)
        cur_bal = float(o.get("balance_due") if o.get("balance_due") is not None else max(0.0, full_total - cur_paid))

        # Prevent duplicate online verification if order is already paid or advance was already settled
        if o["status"] in _PAID_ORDER_STATUSES or (o["status"] == "partial_paid" and cur_bal <= 0.01):
            existing_ver = next(
                (p for p in await self.repo.select("payments", {"order_id": order_id}) if p.get("status") == "verified"),
                None,
            )
            return {
                "payment": existing_ver,
                "idempotent_replay": True,
                "order_status": o["status"],
                "paid_amount": cur_paid,
                "balance_due": cur_bal,
            }
        if o["status"] == "partial_paid" and verified_by != "dealer_cash":
            expected_now = float(o.get("payable_now_amount") or full_total)
            if abs(amount - expected_now) <= 0.01 and abs(cur_paid - expected_now) <= 0.01:
                existing_ver = next(
                    (p for p in await self.repo.select("payments", {"order_id": order_id}) if p.get("status") == "verified"),
                    None,
                )
                return {
                    "payment": existing_ver,
                    "idempotent_replay": True,
                    "order_status": o["status"],
                    "paid_amount": cur_paid,
                    "balance_due": cur_bal,
                }

        expected_now = float(o.get("payable_now_amount") if o.get("payable_now_amount") is not None else full_total)
        valid_amounts = [expected_now, full_total]
        if cur_bal > 0:
            valid_amounts.append(cur_bal)
        if not any(abs(amount - va) <= 0.01 for va in valid_amounts):
            raise AppError("amount_mismatch", "Verified amount does not equal the payable or total order amount.", 409,
                           {"expected": expected_now, "total": full_total, "balance_due": cur_bal, "received": amount})

        claimed = [p for p in await self.repo.select("payments", {"order_id": order_id}) if reference and p.get("reference") == reference]
        patch = {"status": "verified", "verified_by": verified_by, "amount": amount, "provider_event_id": event_id}
        try:
            p = await self.repo.update("payments", claimed[0]["id"], patch) if claimed else await self.repo.insert(
                "payments", {"order_id": order_id, "reference": reference, **patch})
        except DuplicateError:
            return {"idempotent_replay": True, "order_status": o["status"], "paid_amount": cur_paid, "balance_due": cur_bal}

        new_paid = min(full_total, round(cur_paid + float(amount), 2))
        balance_due = max(0.0, round(full_total - new_paid, 2))
        new_status = "partial_paid" if balance_due > 0.01 else "paid"
        timeline = list(o.get("status_timeline") or [])
        timeline.append({
            "stage": "payment_confirmed",
            "label": f"Payment Confirmed ({o.get('currency', 'INR')} {amount:,.2f})",
            "timestamp": now_iso(),
            "note": f"Verified via {verified_by}",
            "actor": verified_by,
        })
        cur_stage = o.get("tracking_stage") or "order_placed"
        next_stage = "payment_confirmed" if cur_stage == "order_placed" else cur_stage
        o = await self.repo.update("orders", order_id, {
            "status": new_status,
            "payment_status": new_status,
            "tracking_stage": next_stage,
            "paid_amount": new_paid,
            "balance_due": balance_due,
            "status_timeline": timeline,
        })
        await self._adjust_inventory_stock(o, deduct=True)
        if o.get("session_id"):
            await self.sessions.transition(o["session_id"], State.PAYMENT_PENDING)
            await self.sessions.transition(o["session_id"], State.SHIPMENT_TRACKING)
            await self.sessions.log(o["session_id"], "payment_verified", {"order_id": order_id, "by": verified_by})
        await self._notify_order_event(o, "Payment Confirmed", f"Paid {o.get('currency', 'INR')} {amount:,.2f}")
        return {"payment": p, "order_status": new_status, "paid_amount": new_paid, "balance_due": balance_due, "idempotent_replay": False}

    async def update_stage(self, order_id: str, stage: str, actor: str = "dealer", note: str | None = None,
                           carrier: str | None = None, tracking_number: str | None = None,
                           mark_balance_paid: bool = False) -> dict:
        o = await self.repo.get("orders", order_id)
        if not o:
            raise AppError("order_not_found", "Order not found.", 404)
        if o["status"] == "cancelled":
            raise AppError("order_cancelled", "Cancelled orders cannot progress.", 409)
        if stage not in VALID_DEALER_STAGES:
            raise AppError("invalid_stage", f"Stage must be one of: {', '.join(VALID_DEALER_STAGES)}.", 422)
        if stage == "ready_for_pickup" and o.get("fulfilment_type") != "pickup":
            raise AppError("invalid_stage", "Only pickup orders can move to Ready for Pickup.", 409)
        if o.get("payment_mode") != "cash_on_pickup" and o["status"] in ("awaiting_payment_details", "awaiting_payment", "payment_claimed"):
            raise AppError("order_not_paid", "Customer payment must be verified before processing or fulfilling this order.", 409)

        timeline = list(o.get("status_timeline") or [])
        timeline.append({
            "stage": stage,
            "label": STAGE_LABELS[stage],
            "timestamp": now_iso(),
            "note": note,
            "actor": actor,
        })
        patch: dict = {"tracking_stage": stage, "status_timeline": timeline}
        if stage == "ready_for_pickup":
            patch["status"] = "ready_for_pickup"
        elif stage == "out_for_delivery":
            patch["status"] = "shipped"
            await self._upsert_shipment_event(order_id, carrier, tracking_number, "in_transit", note)
        elif stage == "completed":
            patch["status"] = "delivered"
            if mark_balance_paid or o.get("payment_mode") == "cash_on_pickup":
                patch["paid_amount"] = float(o["total_amount"])
                patch["balance_due"] = 0.0
                patch["payment_status"] = "paid"
            if o.get("fulfilment_type") != "pickup":
                await self._upsert_shipment_event(order_id, carrier, tracking_number, "delivered", note)
        updated = await self.repo.update("orders", order_id, patch)
        await self._notify_order_event(updated, STAGE_LABELS[stage], note)
        return self.enrich_order(updated)

    async def _upsert_shipment_event(self, order_id: str, carrier: str | None, tracking_number: str | None,
                                     status: str, note: str | None) -> dict:
        ev = {"at": now_iso(), "status": status, "note": note}
        cur = (await self.repo.select("shipments", {"order_id": order_id}) or [None])[0]
        if cur:
            return await self.repo.update("shipments", cur["id"], {
                "carrier": carrier or cur["carrier"], "tracking_number": tracking_number or cur["tracking_number"],
                "status": status, "events": [*cur["events"], ev]})
        return await self.repo.insert("shipments", {"order_id": order_id, "carrier": carrier,
                                                  "tracking_number": tracking_number, "status": status, "events": [ev]})

    async def update_shipment(self, order_id: str, carrier: str | None, tracking_number: str | None,
                              status: str, note: str | None) -> dict:
        o = await self.repo.get("orders", order_id)
        if not o:
            raise AppError("order_not_found", "Order not found.", 404)
        if o["status"] not in ("paid", "partial_paid", "confirmed", "shipped", "ready_for_pickup"):
            raise AppError("order_not_paid", "Shipment can only start after verified payment.", 409)
        sh = await self._upsert_shipment_event(order_id, carrier, tracking_number, status, note)
        next_stage = "completed" if status == "delivered" else "out_for_delivery"
        timeline = list(o.get("status_timeline") or [])
        timeline.append({"stage": next_stage, "label": STAGE_LABELS[next_stage], "timestamp": now_iso(), "note": note, "actor": "dealer"})
        updated = await self.repo.update("orders", order_id, {
            "status": "delivered" if status == "delivered" else "shipped",
            "tracking_stage": next_stage,
            "status_timeline": timeline,
        })
        await self._notify_order_event(updated, STAGE_LABELS[next_stage], note)
        return sh

    async def cancel_order(self, order_id: str, actor: str, reason: str | None = None,
                           cashfree_client=None, is_shop_or_admin: bool = False) -> dict:
        o = await self.repo.get("orders", order_id)
        if not o:
            raise AppError("order_not_found", "Order not found.", 404)
        if o["status"] in ("delivered", "completed", "cancelled"):
            raise AppError("cannot_cancel", f"Cannot cancel an order that is already {o['status']}.", 409)
        policy = o.get("cancellation_policy") or "free_before_dispatch"
        stage = o.get("tracking_stage") or "order_placed"
        if not is_shop_or_admin and policy == "no_cancel_after_ready" and stage in ("ready_for_pickup", "out_for_delivery"):
            raise AppError("cancellation_blocked_by_policy",
                           "Shop policy does not allow buyer cancellation once ready for pickup or out for delivery.", 409)

        paid = float(o.get("paid_amount") or 0.0)
        fee_pct = float(o.get("cancellation_fee_pct") or 0.0)
        if policy == "free_before_dispatch" and stage in ("order_placed", "payment_confirmed", "accepted"):
            fee = 0.0
        elif fee_pct > 0:
            fee = round(paid * fee_pct / 100.0, 2)
        else:
            fee = 0.0
        refund_amount = max(0.0, round(paid - fee, 2))
        refund_status = "not_applicable"
        refund_id = None
        if refund_amount > 0:
            refund_id = f"rfnd_{uuid.uuid4().hex[:12]}"
            gateway_oid = o.get("cf_gateway_order_id") or o.get("checkout_id") or order_id
            if cashfree_client and getattr(cashfree_client, "configured", False) and str(o.get("payment_mode", "")).startswith("cashfree"):
                res = await cashfree_client.create_refund(gateway_oid, refund_amount, refund_id, reason or "Order cancelled")
                refund_status = res.get("status", "initiated")
                refund_id = res.get("refund_id", refund_id)
            else:
                refund_status = "pending_manual"

        timeline = list(o.get("status_timeline") or [])
        timeline.append({
            "stage": "cancelled",
            "label": STAGE_LABELS["cancelled"],
            "timestamp": now_iso(),
            "note": reason or f"Cancelled by {actor}",
            "actor": actor,
        })
        await self._adjust_inventory_stock(o, deduct=False)
        updated = await self.repo.update("orders", order_id, {
            "status": "cancelled",
            "payment_status": "refunded" if refund_amount > 0 else "cancelled",
            "tracking_stage": "cancelled",
            "cancellation_reason": reason,
            "cancellation_fee": fee,
            "refund_amount": refund_amount,
            "refund_status": refund_status,
            "refund_id": refund_id,
            "status_timeline": timeline,
        })
        await self._notify_order_event(updated, "Cancelled", f"Refund: {o.get('currency', 'INR')} {refund_amount:,.2f} ({refund_status})")
        return self.enrich_order(updated)

    async def tracking(self, order_id: str, user_id: str) -> dict:
        o, _ = await self._owned(order_id, user_id, allow_dealer=True)
        sh = (await self.repo.select("shipments", {"order_id": order_id}) or [None])[0]
        payments = await self.repo.select("payments", {"order_id": order_id})
        verified_by = next((p.get("verified_by") for p in payments if p.get("status") == "verified"), None)
        sup = await self.repo.get("suppliers", o["supplier_id"])
        phone = (sup or {}).get("phone") or o.get("supplier_phone")
        digits = norm_phone(phone, "91") if phone else None
        verified = bool(sup and (sup.get("verified") or sup.get("kyc_status") == "verified"))
        enriched_o = self.enrich_order(o, sup)
        return {
            "order_id": order_id,
            "order": enriched_o,
            "order_status": enriched_o["status"],
            "payment_status": enriched_o["payment_status"],
            "tracking_stage": enriched_o.get("tracking_stage") or "order_placed",
            "status_timeline": enriched_o.get("status_timeline") or [],
            "verified_by": verified_by,
            "supplier": {
                "id": o["supplier_id"],
                "name": (sup or {}).get("name") or o.get("supplier_name"),
                "phone": phone,
                "address": (sup or {}).get("address") or o.get("supplier_address"),
                "tel_url": f"tel:+{digits}" if digits else None,
                "whatsapp_link": wa.click_to_chat_link(digits, f"Hi, checking on my order {o.get('order_code') or order_id[:8]}") if digits else None,
                "maps_url": o.get("maps_url"),
                "navigation_url": o.get("navigation_url"),
                "verified_supplier": verified,
                "verification_badge": (sup or {}).get("verification_badge") or ("Verified Shop" if verified else None),
            },
            "shipment": sh,
            "message": None if sh else "Order tracking active.",
        }
