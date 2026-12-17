"""Supplier discovery: registry inventory (PostGIS) + Google Places -> dedupe -> rank -> persist."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.core.config import Settings
from app.core.db import Repo
from app.core.geo import _tokens, haversine_m, norm_model, norm_name, phone_key
from app.schemas import PartRequest, Recommendation

log = logging.getLogger("discovery")
GOOGLE_PLACE_PLACEHOLDER = "Google Maps Listing"


def maps_link(lat: float, lng: float, name: str | None = None) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"


def directions_link(lat: float, lng: float) -> str:
    return f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}"


def _cache_expiry_iso(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def build_map_payload(recs: list[Recommendation], lat: float, lng: float, radius_km: float) -> dict:
    """Google Maps JS API payload (Gap 2: Google Places results must render on a Google Map)."""
    markers = []
    for r in recs:
        markers.append({
            "supplier_id": r.supplier_id,
            "rank": r.rank,
            "title": r.name,
            "position": {"lat": r.lat, "lng": r.lng},
            "source": r.source,
            "inventory_status": r.inventory_status,
            "verified_supplier": r.verified_supplier,
            "kyc_status": r.kyc_status,
            "verification_badge": r.verification_badge,
            "phone": r.phone,
            "address": r.address,
            "distance_m": r.distance_m,
            "travel_time_s": r.travel_time_s,
            "maps_url": r.maps_url,
            "directions_url": r.directions_url or directions_link(r.lat, r.lng),
            "pin_type": ("verified_stock" if r.inventory_status == "verified_stock_listing"
                         else "similar_stock" if r.inventory_status == "similar_item_listed"
                         else "maps_listing"),
        })
    return {
        "center": {"lat": lat, "lng": lng},
        "radius_km": radius_km,
        "zoom": 13 if radius_km <= 6 else 12,
        "markers": markers,
    }


async def resolve_supplier_phone(view: dict, places=None) -> tuple[str | None, str | None]:
    """Database phone (primary or extra_phones) first; Google Places details as fallback."""
    phone = (view or {}).get("phone")
    if not phone and (view or {}).get("extra_phones"):
        extras = [p for p in view["extra_phones"] if p]
        phone = extras[0] if extras else None
    if phone:
        return str(phone), "database"
    pid = (view or {}).get("google_place_id")
    if pid and places:
        try:
            live = await places.get_place(pid)
            if live and live.get("phone"):
                return str(live["phone"]), "google"
        except Exception as exc:  # noqa: BLE001
            log.warning("place phone fetch failed: %s", type(exc).__name__)
    return None, None


async def resolve_supplier_view(repo: Repo, session_id: str | None, supplier_id: str, places=None) -> dict | None:
    """Resolve full supplier display fields without storing Google Places data permanently in `suppliers`."""
    sup = await repo.get("suppliers", supplier_id)
    if not sup:
        return None
    view = dict(sup)
    if session_id:
        sr = await repo.select("supplier_search_results", {"session_id": session_id, "supplier_id": supplier_id})
        if sr and isinstance(sr[0].get("payload"), dict):
            p = sr[0]["payload"]
            for k in ("name", "address", "phone", "rating", "review_count", "maps_url", "lat", "lng"):
                if p.get(k) is not None:
                    view[k] = p[k]
    if view.get("source") == "google_maps" and view.get("name") == GOOGLE_PLACE_PLACEHOLDER and places and view.get("google_place_id"):
        try:
            live = await places.get_place(view["google_place_id"])
            if live:
                for k in ("name", "address", "phone", "rating", "review_count", "maps_url", "lat", "lng"):
                    if live.get(k) is not None:
                        view[k] = live[k]
        except Exception as exc:  # noqa: BLE001
            log.warning("place detail refetch failed: %s", type(exc).__name__)
    return view


async def purge_expired_google_cache(repo: Repo) -> int:
    """Clear 30-day cached lat/lng on unreferenced google_maps rows past google_cached_until."""
    now = datetime.now(timezone.utc).isoformat()
    rows = await repo.select("suppliers", {"source": "google_maps"})
    cleaned = 0
    for s in rows:
        exp = s.get("google_cached_until")
        if exp and str(exp) < now:
            await repo.update("suppliers", s["id"], {
                "name": GOOGLE_PLACE_PLACEHOLDER, "phone": None, "address": None,
                "rating": None, "review_count": None, "active": False,
            })
            cleaned += 1
    return cleaned


class SupplierDiscovery:
    def __init__(self, repo: Repo, places, routes, settings: Settings):
        self.repo, self.places, self.routes, self.s = repo, places, routes, settings

    @staticmethod
    def _queries(req: PartRequest) -> list[str]:
        name = (req.part_name or "").strip()
        cat = (req.category or "").strip()
        low = name.lower()
        auto = (
            cat == "auto_parts"
            or any(w in low for w in ("car", "auto", "vehicle", "tyre", "tire", "brake", "clutch", "filter", "spark", "headlight", "wiper", "battery"))
        )
        qs = [name] if name else []
        if name:
            qs.extend([f"{name} shop", f"{name} dealer", f"{name} spare parts"])
        if cat and cat != "auto_parts":
            qs.append(f"{cat} spare parts")
        qs.append("car auto spare parts shop" if auto else "spare parts shop")
        seen, out = set(), []
        for q in qs:
            if q.strip() and q.lower() not in seen:
                seen.add(q.lower()); out.append(q)
        return out

    @staticmethod
    def _shop_matches_query(s: dict, req: PartRequest) -> bool:
        """True if a registered shop's name, description, or category directly aligns with the query."""
        req_str = f"{req.part_name or ''} {req.category or ''} {req.manufacturer or ''}".strip()
        q_toks = _tokens(req_str, drop_noise=True)
        q_all = _tokens(req_str, drop_noise=False)
        shop_text = " ".join(
            str(x) for x in (
                s.get("name") or "",
                s.get("description") or "",
                " ".join(s.get("categories") or []),
                s.get("supplier_type") or "",
            )
        )
        s_toks = _tokens(shop_text, drop_noise=False)
        if q_toks & s_toks:
            return True
        if (q_all & {"car", "auto", "vehicle"}) and (s_toks & {"car", "auto", "vehicle", "motor", "garage", "automotive"}):
            return True
        return False

    def _find_known(self, place: dict, known: list[dict]) -> dict | None:
        pk, nn = phone_key(place.get("phone")), norm_name(place["name"])
        for s in known:
            if s.get("google_place_id") and s["google_place_id"] == place["place_id"]:
                return s
        for s in known:
            if pk and phone_key(s.get("phone")) == pk:
                return s
        for s in known:
            if norm_name(s["name"]) == nn and haversine_m(place["lat"], place["lng"], s["lat"], s["lng"]) < 150:
                return s
        return None

    async def _pass(self, req: PartRequest, lat: float, lng: float, radius_m: float):
        warnings: list[str] = []
        model_n = norm_model(req.model_number)
        inv_task = self.repo.nearby_inventory(lat, lng, radius_m, model_n, req.part_name or "")
        sup_task = self.repo.nearby_suppliers(lat, lng, radius_m, 200)

        async def one(q):
            try:
                return await self.places.search_text(lat, lng, radius_m, q)
            except Exception as exc:  # noqa: BLE001
                log.warning("places query failed: %s", type(exc).__name__)
                warnings.append("Google Maps search was partly unavailable; showing registry results where possible.")
                return []

        inv, known, *place_lists = await asyncio.gather(inv_task, sup_task, *[one(q) for q in self._queries(req)])
        known = list(known)
        by_id = {s["id"]: s for s in known}

        cands: dict[str, dict] = {}   # supplier_id -> working record

        for s in known:
            if not s.get("id"):
                continue
            is_maps_stub = s.get("source") == "google_maps" and s.get("name") == GOOGLE_PLACE_PLACEHOLDER
            if is_maps_stub:
                continue
            if s.get("source") != "google_maps" and self._shop_matches_query(s, req):
                cands[s["id"]] = {
                    "s": dict(s), "inv": [],
                    "from_registry": True,
                    "from_maps": s.get("source") in ("google_maps", "both"),
                }

        for row in inv:
            s = by_id.get(row["supplier_id"]) or await self.repo.get("suppliers", row["supplier_id"])
            if not s:
                continue
            c = cands.setdefault(s["id"], {"s": dict(s), "inv": [], "from_registry": True, "from_maps": False})
            item_id = row.get("inventory_id") or row.get("id")
            c["inv"].append({
                "id": item_id,
                "inventory_id": item_id,
                "supplier_id": row.get("supplier_id") or s["id"],
                **{k: row.get(k) for k in ("part_name", "model_number", "manufacturer", "category", "quantity",
                                            "unit_price", "condition", "description", "image_url",
                                            "last_confirmed_at", "match_type")},
            })

        seen_places = set()
        for places in place_lists:
            for p in places:
                if p["place_id"] in seen_places:
                    continue
                seen_places.add(p["place_id"])
                if haversine_m(lat, lng, p["lat"], p["lng"]) > radius_m:
                    continue
                s = self._find_known(p, known)
                if s is None:
                    # Gap 1 (Google Places policy): store only place_id long-term + lat/lng <= 30 days.
                    # Never persist Google's business name/phone/address/rating permanently in `suppliers`.
                    s = await self.repo.upsert("suppliers", {
                        "name": GOOGLE_PLACE_PLACEHOLDER, "supplier_type": "maps_listing",
                        "phone": None, "address": None, "lat": p["lat"], "lng": p["lng"],
                        "rating": None, "review_count": None,
                        "google_place_id": p["place_id"], "google_cached_until": _cache_expiry_iso(30),
                        "source": "google_maps", "verified": False, "active": True}, "google_place_id")
                    known.append(s)
                c = cands.setdefault(s["id"], {"s": dict(s), "inv": [], "from_registry": False, "from_maps": False})
                c["from_maps"] = True
                c["maps_url"] = p.get("maps_url")
                if not c["from_registry"]:
                    c["s"] = {**c["s"], "name": p["name"], "phone": p.get("phone"), "address": p.get("address"),
                              "rating": p.get("rating"), "review_count": p.get("review_count"),
                              "lat": p["lat"], "lng": p["lng"]}
                elif c["s"].get("rating") is None and p.get("rating") is not None:   # transient view enrichment
                    c["s"] = {**c["s"], "rating": p["rating"], "review_count": p.get("review_count")}
        return cands, warnings

    def _rank(self, cands: dict, lat: float, lng: float, radius_m: float, req: PartRequest | None = None) -> list[Recommendation]:
        recs = []
        part_label = (req.part_name if req and req.part_name else "this spare part")
        for c in cands.values():
            s = c["s"]
            d = haversine_m(lat, lng, s["lat"], s["lng"])
            kinds = {i["match_type"] for i in c["inv"]}
            inv_status = ("verified_stock_listing" if "exact" in kinds else
                          "similar_item_listed" if kinds else "unconfirmed")
            relevance = {"verified_stock_listing": 1.0, "similar_item_listed": 0.75, "unconfirmed": 0.3}[inv_status]
            score = 0.65 * relevance + 0.35 * max(0.0, 1 - d / radius_m)
            source = "both" if c["from_registry"] and c["from_maps"] else ("registered" if c["from_registry"] else "google_maps")
            ask_prompt = (
                f"{s['name']} lists {part_label} in its connected warehouse. Ask for exact price, courier charges & dispatch time?"
                if inv_status == "verified_stock_listing" else
                f"{s['name']} has a related part in its warehouse. Ask if they have {part_label}, price & courier cost?"
                if inv_status == "similar_item_listed" else
                f"Ask {s['name']} for availability, total price and courier charges for {part_label}?"
            )
            verified = bool(s.get("verified") or s.get("kyc_status") == "verified")
            kyc_status = s.get("kyc_status") or ("verified" if verified else "unverified")
            badge = s.get("verification_badge") or ("Verified Shop" if verified else None)
            recs.append(Recommendation(
                supplier_id=s["id"], name=s["name"], address=s.get("address"), phone=s.get("phone"),
                phone_available=bool(s.get("phone")), lat=s["lat"], lng=s["lng"],
                rating=float(s["rating"]) if s.get("rating") is not None else None,
                review_count=s.get("review_count"), distance_m=round(d), source=source,
                verified_supplier=verified, kyc_status=kyc_status, verification_badge=badge,
                inventory_status=inv_status,
                stock_status="registry_listed" if c["inv"] else "unconfirmed", inventory=c["inv"],
                maps_url=c.get("maps_url") or maps_link(s["lat"], s["lng"]),
                directions_url=directions_link(s["lat"], s["lng"]),
                ask_confirmation_prompt=ask_prompt,
                offers_delivery=bool(s.get("offers_delivery", True)),
                default_delivery_fee=s.get("default_delivery_fee"),
                pickup_window_text=s.get("pickup_window_text") or "Mon–Sat, 9:30 AM – 7:00 PM",
                accepts_cash_on_pickup=bool(s.get("accepts_cash_on_pickup", True)),
                partial_payment_pct=s.get("partial_payment_pct"),
                cancellation_policy=s.get("cancellation_policy") or "free_before_dispatch",
                is_sponsored=bool(s.get("is_sponsored")),
                ad_headline=s.get("ad_headline"),
                relevance=round(score, 4)))
        # Keep sponsored ads OUT of organic ranking (Gap 9).
        recs.sort(key=lambda r: (-r.relevance, r.distance_m))
        # Cap unconfirmed Google Maps listings so map & list remain legible while keeping all registered matches
        registered = [r for r in recs if r.source != "google_maps"]
        maps_only = [r for r in recs if r.source == "google_maps"][:12]
        recs = sorted(registered + maps_only, key=lambda r: (-r.relevance, r.distance_m))[:20]
        for i, r in enumerate(recs, 1):
            r.rank = i
        return recs

    async def search(self, session_id: str, req: PartRequest, lat: float, lng: float,
                     radius_km: float | None = None) -> tuple[list[Recommendation], list[str], float]:
        used = float(radius_km or self.s.initial_radius_km)
        cap = float(self.s.max_radius_km or 5.0)
        used = min(max(used, 0.1), cap)
        recs: list[Recommendation] = []
        warnings: list[str] = []
        cands, warnings = await self._pass(req, lat, lng, used * 1000)
        recs = self._rank(cands, lat, lng, used * 1000, req)
        await self._enrich_routes(recs, lat, lng)
        await self.repo.delete("supplier_search_results", {"session_id": session_id})
        selected = {x["supplier_id"]: x["status"] for x in await self.repo.select("selected_suppliers", {"session_id": session_id})}
        for r in recs:
            st = selected.get(r.supplier_id)
            r.contact_status = {"contacted": "contacted", "quoted": "quoted", "declined": "declined"}.get(st, "not_contacted")
            row = await self.repo.insert("supplier_search_results", {
                "session_id": session_id, "supplier_id": r.supplier_id, "source": r.source,
                "payload": r.model_dump(), "distance_m": r.distance_m, "relevance": r.relevance,
                "rank": r.rank, "inventory_status": r.inventory_status})
            r.result_id = row["id"]
        return recs, list(dict.fromkeys(warnings)), used

    async def _enrich_routes(self, recs: list[Recommendation], lat: float, lng: float):
        top = recs[: self.s.routes_top_n]
        try:
            m = await self.routes.matrix(lat, lng, [(r.lat, r.lng) for r in top])
        except Exception as exc:  # noqa: BLE001
            log.warning("routes failed: %s", type(exc).__name__)
            return
        for i, r in enumerate(top):
            if i in m:
                r.travel_time_s, r.travel_distance_m = m[i]["duration_s"], m[i]["distance_m"]
