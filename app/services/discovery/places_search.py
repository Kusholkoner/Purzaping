"""Nearby Places search service (Google Places API + registered shops + map markers)."""
import logging

from app.core.config import Settings
from app.core.db import Repo
from app.core.geo import haversine_m
from app.services.discovery.google import GooglePlacesClient
from app.services.discovery.service import directions_link, maps_link

log = logging.getLogger("maps_search")


async def search_places_demo(
    repo: Repo,
    settings: Settings,
    query: str,
    lat: float,
    lng: float,
    radius_m: float = 5000.0,
    places_client: GooglePlacesClient | None = None,
) -> dict:
    """Search Google Places (when configured) + registered nearby shops within radius."""
    key = settings.google_maps_api_key or settings.google_maps_demo_key
    client = places_client or GooglePlacesClient(settings, api_key=key)

    google_places: list[dict] = []
    warnings: list[str] = []

    if client.key:
        try:
            raw = await client.search_text(lat, lng, radius_m, query)
            for p in raw:
                d = haversine_m(lat, lng, p["lat"], p["lng"])
                if d <= radius_m:
                    google_places.append({
                        **p,
                        "distance_m": round(d),
                        "source": "google_maps",
                        "verified_supplier": False,
                        "directions_url": directions_link(p["lat"], p["lng"]),
                        "maps_url": p.get("maps_url") or maps_link(p["lat"], p["lng"]),
                    })
        except Exception as exc:  # noqa: BLE001
            log.warning("Google Places search failed: %s", type(exc).__name__)
            warnings.append("Google Places lookup unavailable; showing registered nearby shops.")

    nearby_reg = await repo.nearby_suppliers(lat, lng, radius_m, 50)
    registered_places = [
        {
            "place_id": s.get("google_place_id") or s["id"],
            "supplier_id": s["id"],
            "name": s["name"],
            "address": s.get("address"),
            "lat": s["lat"],
            "lng": s["lng"],
            "phone": s.get("phone"),
            "rating": float(s["rating"]) if s.get("rating") is not None else None,
            "review_count": s.get("review_count"),
            "distance_m": round(s.get("distance_m", haversine_m(lat, lng, s["lat"], s["lng"]))),
            "source": s.get("source", "registered"),
            "supplier_type": s.get("supplier_type", "dealer"),
            "verified_supplier": bool(s.get("verified") or s.get("kyc_status") == "verified"),
            "kyc_status": s.get("kyc_status") or ("verified" if s.get("verified") else "unverified"),
            "verification_badge": s.get("verification_badge") or ("Verified Shop" if s.get("verified") else None),
            "maps_url": maps_link(s["lat"], s["lng"]),
            "directions_url": directions_link(s["lat"], s["lng"]),
        }
        for s in nearby_reg
        if s.get("source") != "google_maps"
    ]

    combined = registered_places + google_places
    combined.sort(key=lambda x: x["distance_m"])

    markers = [
        {
            "id": p.get("supplier_id") or p["place_id"],
            "title": p["name"],
            "position": {"lat": p["lat"], "lng": p["lng"]},
            "source": p["source"],
            "verified_supplier": p["verified_supplier"],
            "phone": p.get("phone"),
            "address": p.get("address"),
            "distance_m": p["distance_m"],
            "rating": p.get("rating"),
            "maps_url": p["maps_url"],
            "directions_url": p["directions_url"],
            "pin_type": "connected_shop" if p["source"] == "registered" else "maps_listing",
        }
        for p in combined
    ]

    radius_km = round(radius_m / 1000.0, 2)
    return {
        "query": query,
        "places_api_enabled": bool(client.key),
        "places": combined,
        "warnings": warnings,
        "map": {
            "center": {"lat": lat, "lng": lng},
            "radius_km": radius_km,
            "zoom": 13 if radius_km <= 6 else 12,
            "markers": markers,
        },
    }
