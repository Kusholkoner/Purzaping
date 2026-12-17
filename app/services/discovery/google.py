"""Google Places (New) + Routes API clients. Keys go in headers, never URLs/logs."""
import asyncio
import logging

import httpx

from app.core.config import Settings

log = logging.getLogger("google")
_PLACES = "https://places.googleapis.com/v1/places:searchText"
_PLACE_DETAIL = "https://places.googleapis.com/v1/places/{place_id}"
_MATRIX = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
_PLACE_FIELDS = ("places.id,places.displayName,places.formattedAddress,places.location,"
                 "places.nationalPhoneNumber,places.internationalPhoneNumber,places.rating,"
                 "places.userRatingCount,places.googleMapsUri,places.businessStatus")
_DETAIL_FIELDS = ("id,displayName,formattedAddress,location,nationalPhoneNumber,"
                  "internationalPhoneNumber,rating,userRatingCount,googleMapsUri,businessStatus")


async def _get(url: str, headers: dict, attempts: int = 2):
    last = None
    for i in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(url, headers=headers)
            if r.status_code in (429, 500, 502, 503, 504) and i < attempts - 1:
                await asyncio.sleep(0.5 * (i + 1)); continue
            r.raise_for_status()
            return r.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            last = exc
            if i == attempts - 1:
                raise
            await asyncio.sleep(0.5 * (i + 1))
    raise last  # type: ignore[misc]


async def _post(url: str, headers: dict, body: dict, attempts: int = 3):
    last = None
    for i in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(url, headers=headers, json=body)
            if r.status_code in (429, 500, 502, 503, 504) and i < attempts - 1:
                await asyncio.sleep(0.5 * (i + 1)); continue
            r.raise_for_status()
            return r.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            last = exc
            if i == attempts - 1:
                raise
            await asyncio.sleep(0.5 * (i + 1))
    raise last  # type: ignore[misc]


def _normalize_place(p: dict) -> dict | None:
    loc = p.get("location") or {}
    if "latitude" not in loc or p.get("businessStatus") in ("CLOSED_PERMANENTLY",):
        return None
    return {
        "place_id": p["id"],
        "name": (p.get("displayName") or {}).get("text", "Unknown"),
        "address": p.get("formattedAddress"),
        "lat": loc["latitude"],
        "lng": loc["longitude"],
        "phone": p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber"),
        "rating": p.get("rating"),
        "review_count": p.get("userRatingCount"),
        "maps_url": p.get("googleMapsUri"),
    }


class GooglePlacesClient:
    def __init__(self, settings: Settings, api_key: str | None = None):
        self.key = api_key if api_key is not None else (settings.google_maps_api_key or settings.google_maps_demo_key)

    async def search_text(self, lat: float, lng: float, radius_m: float, query: str) -> list[dict]:
        """Returns normalized dicts. NOTE: locationBias is a hint, not a filter - callers must re-filter by distance."""
        if not self.key:
            return []
        data = await _post(_PLACES, {"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": _PLACE_FIELDS}, {
            "textQuery": query, "maxResultCount": 20,
            "locationBias": {"circle": {"center": {"latitude": lat, "longitude": lng},
                                        "radius": min(radius_m, 50000.0)}}})
        out = []
        for p in data.get("places", []):
            norm = _normalize_place(p)
            if norm:
                out.append(norm)
        return out

    async def get_place(self, place_id: str) -> dict | None:
        """Refetch live place details by place_id (Google storage policy compliant)."""
        if not self.key or not place_id:
            return None
        data = await _get(_PLACE_DETAIL.format(place_id=place_id),
                          {"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": _DETAIL_FIELDS})
        return _normalize_place(data)


class GoogleRoutesClient:
    def __init__(self, settings: Settings):
        self.key = settings.google_maps_api_key

    async def matrix(self, lat: float, lng: float, dests: list[tuple[float, float]]) -> dict[int, dict]:
        """One origin -> many destinations. Returns {dest_index: {duration_s, distance_m}}."""
        if not self.key or not dests:
            return {}
        wp = lambda a, b: {"waypoint": {"location": {"latLng": {"latitude": a, "longitude": b}}}}
        data = await _post(_MATRIX, {"X-Goog-Api-Key": self.key,
                                     "X-Goog-FieldMask": "originIndex,destinationIndex,duration,distanceMeters,condition"},
                           {"origins": [wp(lat, lng)], "destinations": [wp(a, b) for a, b in dests],
                            "travelMode": "DRIVE"})
        out = {}
        for el in data if isinstance(data, list) else []:
            if el.get("condition") == "ROUTE_EXISTS":
                out[el["destinationIndex"]] = {"duration_s": int(str(el.get("duration", "0s")).rstrip("s") or 0),
                                               "distance_m": el.get("distanceMeters")}
        return out
