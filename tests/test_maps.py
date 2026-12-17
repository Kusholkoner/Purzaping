"""Google Maps Demo Search, map.markers, Google Places storage compliance & sponsored ad separation."""
from app.services.discovery.service import GOOGLE_PLACE_PLACEHOLDER
from tests.test_flow import ADMIN, LOC, seed


def test_google_places_policy_storage_compliance(env):
    c, svc, _ = env
    seed(svc)

    r = c.post("/api/v1/input/text", json={"text": "10 pcs 6205 bearing", "location": LOC}).json()
    assert r["status"] == "ok"
    sup_list = r["data"]["suppliers"]
    om = next(s for s in sup_list if s["name"] == "Om Industrial Traders")
    assert om["source"] == "google_maps"
    assert om["phone"] == "9822012345"

    # Gap 1: `suppliers` table must NOT permanently persist Google's business name/phone/rating
    stored_om = svc.repo.t["suppliers"][om["supplier_id"]]
    assert stored_om["google_place_id"] == "pC"
    assert stored_om["name"] == GOOGLE_PLACE_PLACEHOLDER
    assert stored_om["phone"] is None
    assert stored_om["rating"] is None
    assert stored_om["google_cached_until"] is not None

    # Gap 2: search returns Google Maps JS markers
    assert "map" in r["data"]
    assert len(r["data"]["map"]["markers"]) == len(sup_list)
    assert any(m["directions_url"].startswith("https://www.google.com/maps/dir/") for m in r["data"]["map"]["markers"])


def test_maps_demo_search_and_config(env):
    c, svc, _ = env
    seed(svc)

    cfg = c.get("/api/v1/maps/config").json()
    assert cfg["status"] == "ok"
    assert "maps_js_api_key" in cfg

    res = c.get("/api/v1/maps/places/search?query=bearing&lat=18.6298&lng=73.7997&radius_km=10")
    assert res.status_code == 200
    body = res.json()
    assert len(body["places"]) >= 2
    assert len(body["map"]["markers"]) == len(body["places"])
    assert body["map"]["center"] == {"lat": 18.6298, "lng": 73.7997}


def test_sponsored_ads_do_not_alter_organic_ranking(env):
    c, svc, _ = env
    a, b = seed(svc)

    # Sponsor supplier `b` (no bearing inventory) -> must STILL rank below `a` (connected stock match)
    ad = c.post(f"/api/v1/dealer/suppliers/{b['id']}/ads", headers=ADMIN, json={
        "headline": "Fast Repairs 24x7", "budget_inr": 5000, "active": True,
    })
    assert ad.status_code == 201

    r = c.post("/api/v1/input/text", json={"text": "10 pcs 6205 bearing", "location": LOC}).json()
    sups = r["data"]["suppliers"]
    assert sups[0]["supplier_id"] == a["id"]
    ads_feed = c.get("/api/v1/dealer/ads/sponsored").json()
    assert any(x["supplier_id"] == b["id"] and x["sponsored"] is True for x in ads_feed["sponsored_dealers"])
