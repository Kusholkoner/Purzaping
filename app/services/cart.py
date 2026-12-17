"""Persistent per-user Shopping Cart service backed by `cart_items`, `supplier_inventory`, and `suppliers`.
All prices and stock limits are validated against authoritative database rows on every read and write."""
from collections import defaultdict

from app.core.db import Repo
from app.core.errors import AppError


class CartService:
    def __init__(self, repo: Repo):
        self.repo = repo

    async def _require_item(self, inventory_id: str) -> tuple[dict, dict]:
        item = await self.repo.get("supplier_inventory", inventory_id)
        if not item:
            raise AppError("product_not_found", "Product not found in catalog.", 404)
        sup = await self.repo.get("suppliers", item["supplier_id"])
        if not sup or not sup.get("active", True):
            raise AppError("supplier_not_found", "Dealer is unavailable.", 404)
        return item, sup

    @staticmethod
    def _validate_purchasable(item: dict, desired_qty: int) -> None:
        if item.get("unit_price") is None:
            raise AppError(
                "price_not_listed",
                "This product has no listed unit price. Please use Ask Availability to request a quote.",
                409,
            )
        avail = item.get("quantity")
        if avail is not None:
            if avail <= 0:
                raise AppError(
                    "out_of_stock",
                    f"{item.get('part_name', 'This product')} is currently out of stock. Use Ask Availability instead.",
                    409,
                )
            if desired_qty > avail:
                raise AppError(
                    "insufficient_stock",
                    f"Only {avail} unit(s) of {item.get('part_name', 'this product')} available in stock.",
                    409,
                    {"available_stock": avail, "requested": desired_qty},
                )

    async def get_cart(self, user_id: str) -> dict:
        raw_rows = await self.repo.select("cart_items", {"user_id": user_id}, order="created_at", desc=False)
        items_out: list[dict] = []
        by_dealer: dict[str, dict] = {}
        subtotal = 0.0
        total_units = 0
        stock_issues: list[dict] = []

        for r in raw_rows:
            inv = await self.repo.get("supplier_inventory", r["inventory_id"])
            sup = await self.repo.get("suppliers", r["supplier_id"]) if r.get("supplier_id") else None
            if not inv or not sup or not sup.get("active", True):
                stock_issues.append({
                    "cart_item_id": r["id"],
                    "inventory_id": r["inventory_id"],
                    "reason": "Product or dealer is no longer available.",
                })
                continue

            qty = int(r.get("quantity") or 1)
            unit_price = float(inv["unit_price"]) if inv.get("unit_price") is not None else None
            avail = inv.get("quantity")
            in_stock = avail is None or avail > 0
            exceeds_stock = avail is not None and qty > avail
            line_total = round(unit_price * qty, 2) if unit_price is not None else None

            if not in_stock:
                stock_issues.append({
                    "cart_item_id": r["id"],
                    "inventory_id": inv["id"],
                    "part_name": inv["part_name"],
                    "reason": f"{inv['part_name']} is out of stock.",
                })
            elif exceeds_stock:
                stock_issues.append({
                    "cart_item_id": r["id"],
                    "inventory_id": inv["id"],
                    "part_name": inv["part_name"],
                    "reason": f"Only {avail} unit(s) of {inv['part_name']} remaining in stock.",
                })
            elif unit_price is None:
                stock_issues.append({
                    "cart_item_id": r["id"],
                    "inventory_id": inv["id"],
                    "part_name": inv["part_name"],
                    "reason": f"{inv['part_name']} has no listed unit price.",
                })

            if line_total is not None:
                subtotal = round(subtotal + line_total, 2)
            total_units += qty

            verified = bool(sup.get("verified") or sup.get("kyc_status") == "verified")
            entry = {
                "id": r["id"],
                "inventory_id": inv["id"],
                "supplier_id": sup["id"],
                "supplier_name": sup["name"],
                "supplier_address": sup.get("address"),
                "supplier_phone": sup.get("phone"),
                "verified_supplier": verified,
                "part_name": inv["part_name"],
                "model_number": inv.get("model_number"),
                "manufacturer": inv.get("manufacturer"),
                "category": inv.get("category"),
                "condition": inv.get("condition") or "new",
                "description": inv.get("description"),
                "image_url": inv.get("image_url"),
                "quantity": qty,
                "available_stock": avail,
                "in_stock": in_stock,
                "exceeds_stock": exceeds_stock,
                "unit_price": unit_price,
                "line_total": line_total,
                "currency": "INR",
            }
            items_out.append(entry)

            grp = by_dealer.setdefault(sup["id"], {
                "supplier_id": sup["id"],
                "supplier_name": sup["name"],
                "supplier_address": sup.get("address"),
                "verified_supplier": verified,
                "offers_delivery": bool(sup.get("offers_delivery", True)),
                "default_delivery_fee": float(sup.get("default_delivery_fee") or 0.0),
                "accepts_cash_on_pickup": bool(sup.get("accepts_cash_on_pickup", True)),
                "partial_payment_pct": float(sup.get("partial_payment_pct") or 20.0),
                "pickup_window_text": sup.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
                "items": [],
                "subtotal": 0.0,
            })
            grp["items"].append(entry)
            if line_total is not None:
                grp["subtotal"] = round(grp["subtotal"] + line_total, 2)

        dealer_groups = list(by_dealer.values())
        return {
            "items": items_out,
            "dealer_groups": dealer_groups,
            "dealer_count": len(dealer_groups),
            "item_count": len(items_out),
            "total_units": total_units,
            "subtotal": subtotal,
            "currency": "INR",
            "has_stock_issues": len(stock_issues) > 0,
            "stock_issues": stock_issues,
        }

    async def add_item(self, user_id: str, inventory_id: str, quantity: int = 1) -> dict:
        inv, sup = await self._require_item(inventory_id)
        existing = await self.repo.select("cart_items", {"user_id": user_id, "inventory_id": inventory_id})
        new_qty = (int(existing[0]["quantity"]) if existing else 0) + int(quantity)
        self._validate_purchasable(inv, new_qty)
        if existing:
            await self.repo.update("cart_items", existing[0]["id"], {"quantity": new_qty})
        else:
            await self.repo.insert("cart_items", {
                "user_id": user_id,
                "supplier_id": sup["id"],
                "inventory_id": inventory_id,
                "quantity": new_qty,
            })
        return await self.get_cart(user_id)

    async def update_item(self, user_id: str, cart_item_id: str, quantity: int) -> dict:
        row = await self.repo.get("cart_items", cart_item_id)
        if not row or row.get("user_id") != user_id:
            raise AppError("cart_item_not_found", "Cart item not found.", 404)
        if quantity <= 0:
            await self.repo.delete("cart_items", {"id": cart_item_id})
            return await self.get_cart(user_id)
        inv, _ = await self._require_item(row["inventory_id"])
        self._validate_purchasable(inv, int(quantity))
        await self.repo.update("cart_items", cart_item_id, {"quantity": int(quantity)})
        return await self.get_cart(user_id)

    async def remove_item(self, user_id: str, cart_item_id: str) -> dict:
        row = await self.repo.get("cart_items", cart_item_id)
        if not row or row.get("user_id") != user_id:
            raise AppError("cart_item_not_found", "Cart item not found.", 404)
        await self.repo.delete("cart_items", {"id": cart_item_id})
        return await self.get_cart(user_id)

    async def clear(self, user_id: str) -> dict:
        await self.repo.delete("cart_items", {"user_id": user_id})
        return await self.get_cart(user_id)
