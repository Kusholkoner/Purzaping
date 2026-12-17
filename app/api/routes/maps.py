"""Google Maps Demo routes (Places search + Maps JS API markers & config)."""
from fastapi import APIRouter, Depends, Query

from app.core.security import User, get_current_user
from app.deps import Services, get_services
from app.services.discovery.places_search import search_places_demo

router = APIRouter(prefix="/api/v1/maps", tags=["maps"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


@router.get("/config")
async def maps_config(svc: Services = Svc, user: User = Me):
    """Returns Google Maps JS demo key (when configured) and demo mode flag."""
    js_key = svc.settings.google_maps_api_key or svc.settings.google_maps_demo_key or ""
    return {
        "status": "ok",
        "maps_js_api_key": js_key,
        "google_maps_js_enabled": bool(js_key),
        "places_api_enabled": bool(js_key),
        "default_radius_km": svc.settings.initial_radius_km,
    }


@router.get("/places/search")
async def maps_places_search(
    query: str = Query(..., min_length=1, max_length=200),
    lat: float = Query(18.6298, ge=-90, le=90),
    lng: float = Query(73.7997, ge=-180, le=180),
    radius_km: float = Query(5.0, gt=0, le=50),
    svc: Services = Svc,
    user: User = Me,
):
    """Search nearby industrial spare-part shops via Google Places Demo Key + connected suppliers."""
    places_client = getattr(svc.discovery, "places", None)
    data = await search_places_demo(
        repo=svc.repo,
        settings=svc.settings,
        query=query,
        lat=lat,
        lng=lng,
        radius_m=radius_km * 1000.0,
        places_client=places_client if getattr(places_client, "key", None) else None,
    )
    return {"status": "ok", **data}
