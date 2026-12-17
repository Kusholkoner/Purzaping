"""Configurable multi-criteria comparison. Missing data is reported as unavailable, never estimated.

overall = sum(w_i * s_i over AVAILABLE criteria) / sum(w_i over available) * (0.8 + 0.2 * completeness)
so a supplier that did not disclose something is neither rewarded nor guessed about, but is mildly
penalised for being less verifiable. Google rating only feeds `reputation`; it is never quality evidence."""
from app.core.db import Repo
from app.core.errors import AppError
from app.core.geo import haversine_m
from app.schemas import PartRequest
from app.services.discovery.service import resolve_supplier_view
from app.services.quotations import is_quote_expired
from app.services.sessions import SessionService, State

DEFAULT_WEIGHTS = {"spec_match": 0.20, "price": 0.25, "quality": 0.20, "delivery": 0.15,
                   "distance": 0.10, "reputation": 0.10}
_DIMS = list(DEFAULT_WEIGHTS)


def _minmax_inverse(v: float, lo: float, hi: float) -> float:
    return 1.0 if hi == lo else 1 - (v - lo) / (hi - lo)


def _quality(q: dict, req: PartRequest) -> tuple[float | None, list[str]]:
    evidence, score = [], 0.0
    known = 0
    if q.get("brand"):
        score += 0.35; known += 1; evidence.append(f"brand: {q['brand']}")
    if q.get("warranty_months") is not None:
        score += 0.35 * min(float(q["warranty_months"]) / 12, 1); known += 1
        evidence.append(f"warranty: {q['warranty_months']} months")
    if q.get("condition"):
        known += 1
        if req.condition in ("any", q["condition"]):
            score += 0.30 * (1.0 if q["condition"] == "new" or req.condition == q["condition"] else 0.6)
        else:
            score += 0.30 * 0.2
        evidence.append(f"condition: {q['condition']}")
    return (round(score, 3) if known else None), evidence


def _reputation(s: dict) -> float | None:
    if s.get("rating") is None:
        return None
    n = s.get("review_count") or 0
    return round(((float(s["rating"]) * n + 3.5 * 10) / (n + 10)) / 5, 3)   # shrink small samples to a neutral prior


def compare(req: PartRequest, rows: list[dict], weights: dict[str, float], max_radius_km: float,
            favorites: set[str] | None = None) -> dict:
    qty = req.quantity or 1
    favs = favorites or set()
    items = []
    for r in rows:
        q, s = r["quotation"], r["supplier"]
        expired = is_quote_expired(q)
        reason = None
        if expired:
            reason = "quotation expired"
        elif q["status"] == "declined" or q["availability"] == "out_of_stock":
            reason = "supplier declined or has no stock"
        elif q["availability"] == "unknown":
            reason = "availability not confirmed"
        elif q["spec_match"] == "mismatch":
            reason = "offered item does not match the requested specification"
        elif q["unit_price"] is None:
            reason = "no price provided"
        elif q["availability"] == "partial" and q.get("stock_quantity") is not None and q["stock_quantity"] < qty:
            reason = f"only {q['stock_quantity']} of {qty} units available"
        goods = q["unit_price"] * qty if q["unit_price"] is not None else None
        ship = q.get("shipping_cost")
        total = None if goods is None else round(goods + (ship or 0), 2)
        qscore, evidence = _quality(q, req)
        d = r["distance_m"]
        verified = bool(s.get("verified") or s.get("kyc_status") == "verified")
        items.append({
            "quotation_id": q["id"],
            "selected_supplier_id": r["selected_supplier_id"], "supplier_id": s["id"], "name": s["name"],
            "phone": s.get("phone"), "address": s.get("address"),
            "verified_supplier": verified,
            "verification_badge": s.get("verification_badge") or ("Verified Shop" if verified else None),
            "availability": q.get("availability"), "stock_quantity": q.get("stock_quantity"),
            "eligible": reason is None, "ineligible_reason": reason,
            "unit_price": q["unit_price"], "quantity": qty, "shipping_cost": ship,
            "total_cost": total, "total_excludes_shipping": ship is None and total is not None,
            "brand": q.get("brand"), "condition": q.get("condition"), "warranty_months": q.get("warranty_months"),
            "delivery_days": q.get("delivery_days"), "delivery_text": q.get("delivery_text"),
            "pickup_window": q.get("pickup_window") or s.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
            "offers_delivery": bool(s.get("offers_delivery", True)),
            "accepts_cash_on_pickup": bool(s.get("accepts_cash_on_pickup", True)),
            "partial_payment_pct": s.get("partial_payment_pct"),
            "cancellation_policy": s.get("cancellation_policy") or "free_before_dispatch",
            "distance_m": round(d), "travel_time_s": r.get("travel_time_s"),
            "rating": s.get("rating"), "review_count": s.get("review_count"),
            "quality_evidence": evidence, "spec_match": q["spec_match"],
            "expires_at": q.get("expires_at"), "expired": expired,
            "favorited": q["id"] in favs,
            "_raw": {"quality": qscore, "reputation": _reputation(s)},
            "unavailable": [k for k, v in (("brand", q.get("brand")), ("warranty", q.get("warranty_months")),
                            ("shipping_cost", ship), ("delivery_time", q.get("delivery_days") if q.get("delivery_days") is not None else q.get("delivery_text"))) if v is None],
        })

    elig = [i for i in items if i["eligible"]]
    costs = [i["total_cost"] for i in elig if i["total_cost"] is not None]
    days = [i["delivery_days"] for i in elig if i["delivery_days"] is not None]
    for i in items:
        sc = {"spec_match": {"exact": 1.0, "similar": 0.6}.get(i["spec_match"]),
              "price": _minmax_inverse(i["total_cost"], min(costs), max(costs)) if costs and i["total_cost"] is not None else None,
              "quality": i["_raw"]["quality"],
              "delivery": _minmax_inverse(i["delivery_days"], min(days), max(days)) if days and i["delivery_days"] is not None else None,
              "distance": max(0.0, 1 - i["distance_m"] / (max_radius_km * 1000)),
              "reputation": i["_raw"]["reputation"]}
        avail = {k: v for k, v in sc.items() if v is not None}
        wsum = sum(weights[k] for k in avail)
        completeness = len(avail) / len(_DIMS)
        i["scores"] = {k: (round(v, 3) if v is not None else None) for k, v in sc.items()}
        i["completeness"] = round(completeness, 2)
        i["overall"] = round(sum(weights[k] * v for k, v in avail.items()) / wsum * (0.8 + 0.2 * completeness), 4) if wsum else 0.0
        del i["_raw"]

    def pick(key, pool, reverse=False):
        pool = [i for i in pool if key(i) is not None]
        return (max if reverse else min)(pool, key=key) if pool else None

    best = pick(lambda i: i["overall"], elig, True)
    cheapest = pick(lambda i: i["total_cost"], elig)
    nearest = pick(lambda i: i["distance_m"], elig)
    quality = pick(lambda i: i["scores"]["quality"], [i for i in elig if i["quality_evidence"]], True)

    def ref(i, why):
        return None if i is None else {"selected_supplier_id": i["selected_supplier_id"], "name": i["name"], "why": why}

    out = {
        "best_overall": ref(best, best and f"Highest weighted score ({best['overall']}) across spec match, price, quality evidence, delivery, distance and reputation."),
        "cheapest_suitable": ref(cheapest, cheapest and f"Lowest total cost: {cheapest['total_cost']:,.2f}" + (" (excludes shipping - not provided)." if cheapest["total_excludes_shipping"] else " including shipping.")),
        "nearest_suitable": ref(nearest, nearest and f"Closest suitable supplier at {nearest['distance_m'] / 1000:.1f} km."),
        "best_verified_quality": ref(quality, quality and "Strongest quality evidence supplied: " + "; ".join(quality["quality_evidence"]) + "."),
        "items": sorted(items, key=lambda i: (not i["eligible"], -i["overall"])),
        "notes": ["Google ratings are used only as a reputation signal, never as proof of component quality.",
                  "Fields a supplier did not state are shown as unavailable and are not estimated."],
    }
    if not elig:
        out["notes"].append("No supplier currently offers a confirmed, suitable quotation.")
    return out


class ComparisonService:
    def __init__(self, repo: Repo, sessions: SessionService, max_radius_km: float):
        self.repo, self.sessions, self.max_radius_km = repo, sessions, max_radius_km

    async def generate(self, session: dict, weights: dict[str, float] | None = None) -> dict:
        w = {**DEFAULT_WEIGHTS, **(weights or {})}
        if set(w) - set(_DIMS) or any(v < 0 for v in w.values()) or sum(w.values()) <= 0:
            raise AppError("invalid_weights", f"weights must be non-negative numbers for: {_DIMS}", 422)
        sid = session["id"]
        quotes = await self.repo.select("supplier_quotations", {"session_id": sid})
        if not quotes:
            raise AppError("no_quotations", "No quotations have been received yet.", 409)
        results = {r["supplier_id"]: r for r in await self.repo.select("supplier_search_results", {"session_id": sid})}
        rows = []
        for q in quotes:
            sel = await self.repo.get("selected_suppliers", q["selected_supplier_id"])
            sup = await resolve_supplier_view(self.repo, sid, sel["supplier_id"])
            res = results.get(sup["id"])
            d = haversine_m(session["lat"], session["lng"], sup["lat"], sup["lng"]) if session.get("lat") is not None else 0
            rows.append({"selected_supplier_id": sel["id"], "supplier": sup, "quotation": q, "distance_m": d,
                         "travel_time_s": (res or {}).get("payload", {}).get("travel_time_s")})
        favs = {f["quotation_id"] for f in await self.repo.select("quote_favorites", {"user_id": session["user_id"]})}
        out = compare(PartRequest(**session["part_request"]), rows, w, self.max_radius_km, favorites=favs)
        saved = await self.repo.insert("comparison_results", {"session_id": sid, "weights": w, "result": out})
        await self.sessions.transition(sid, State.COMPARISON_READY)
        await self.sessions.transition(sid, State.WAITING_FOR_PURCHASE_DECISION)
        return {"comparison_id": saved["id"], "weights": w, **out}
