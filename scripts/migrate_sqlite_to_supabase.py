"""Idempotent one-time migration script: PartsFinder SQLite (`partsfinder.db`) -> Supabase Postgres."""
from __future__ import annotations

import argparse
import copy
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

# Ensure project root is importable when invoked as `python scripts/migrate_sqlite_to_supabase.py`
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import get_settings

# Strictly ordered parent -> child so foreign keys resolve cleanly.
TABLE_ORDER: list[str] = [
    "companies",
    "users",
    "user_locations",
    "suppliers",
    "supplier_inventory",
    "search_sessions",
    "user_requests",
    "uploaded_media",
    "identified_parts",
    "supplier_search_results",
    "selected_suppliers",
    "whatsapp_messages",
    "supplier_quotations",
    "comparison_results",
    "orders",
    "payments",
    "shipments",
    "agent_events",
    "voice_events",
    "supplier_consents",
    "dealer_alerts",
    "company_listings",
    "listing_inquiries",
    "supplier_reviews",
    "dealer_campaigns",
    "dealer_db_connections",
    "notifications",
    "quote_favorites",
    "dealer_customers",
    "dealer_packages",
    "customer_packages",
    "cart_items",
]

# Allowed columns per table matching supabase_setup.sql + migrations/004_supabase_sync.sql.
TABLE_COLUMNS: dict[str, set[str]] = {
    "companies": {"id", "name", "address", "created_at", "updated_at"},
    "users": {"id", "company_id", "full_name", "phone", "role", "email", "password_hash", "created_at", "updated_at"},
    "user_locations": {"id", "user_id", "label", "lat", "lng", "created_at", "updated_at"},
    "suppliers": {
        "id", "owner_user_id", "name", "supplier_type", "phone", "address", "lat", "lng",
        "rating", "review_count", "google_place_id", "google_cached_until", "email",
        "extra_phones", "whatsapp_opt_in", "city", "description", "categories",
        "avg_reply_minutes", "is_sponsored", "ad_budget", "ad_headline", "source",
        "verified", "kyc_status", "verification_badge", "gstin", "shop_license_no",
        "kyc_phone_verified", "kyc_email_verified", "business_doc_ref",
        "kyc_submitted_at", "kyc_verified_at", "kyc_note", "offers_delivery",
        "default_delivery_fee", "pickup_window_text", "accepts_cash_on_pickup",
        "partial_payment_pct", "cancellation_policy", "cancellation_fee_pct",
        "refund_window_hours", "active", "created_at", "updated_at",
    },
    "supplier_inventory": {
        "id", "supplier_id", "part_name", "model_number", "normalized_model",
        "manufacturer", "category", "quantity", "unit_price", "condition",
        "description", "image_url", "source", "last_confirmed_at", "created_at", "updated_at",
    },
    "search_sessions": {
        "id", "user_id", "state", "language", "lat", "lng", "input_method",
        "part_request", "asked_fields", "radius_km", "fulfilment",
        "chosen_supplier_id", "chosen_quotation_id", "created_at", "updated_at", "completed_at",
    },
    "user_requests": {"id", "session_id", "input_method", "raw_text", "language", "structured", "created_at", "updated_at"},
    "uploaded_media": {"id", "session_id", "kind", "storage_path", "mime", "size_bytes", "created_at", "updated_at"},
    "identified_parts": {
        "id", "session_id", "media_id", "result", "confidence",
        "requires_confirmation", "confirmed", "created_at", "updated_at",
    },
    "supplier_search_results": {
        "id", "session_id", "supplier_id", "source", "payload", "distance_m",
        "relevance", "rank", "inventory_status", "created_at", "updated_at",
    },
    "selected_suppliers": {"id", "session_id", "supplier_id", "result_id", "status", "created_at", "updated_at"},
    "whatsapp_messages": {
        "id", "session_id", "selected_supplier_id", "direction", "purpose", "mode",
        "to_phone", "from_phone", "body", "wa_message_id", "status", "error",
        "dedupe_key", "created_at", "updated_at",
    },
    "supplier_quotations": {
        "id", "session_id", "selected_supplier_id", "source", "availability",
        "stock_quantity", "unit_price", "total_price", "currency", "brand",
        "condition", "warranty_months", "warranty_text", "shipping_cost",
        "delivery_days", "delivery_text", "supplier_phone", "notes", "spec_match",
        "status", "missing", "warnings", "evidence", "expires_at",
        "pickup_window", "ttl_hours", "created_at", "updated_at",
    },
    "comparison_results": {"id", "session_id", "weights", "result", "created_at", "updated_at"},
    "orders": {
        "id", "session_id", "supplier_id", "quotation_id", "buyer_user_id",
        "buyer_name", "buyer_phone", "buyer_email", "order_source", "checkout_id", "items",
        "part_name", "model_number", "product_image", "supplier_name", "supplier_phone", "supplier_address",
        "maps_url", "navigation_url", "order_code", "pickup_code", "status", "payment_status",
        "cf_gateway_order_id", "stock_deducted",
        "tracking_stage", "status_timeline", "quantity", "unit_price", "shipping_cost",
        "total_amount", "payable_now_amount", "paid_amount", "balance_due",
        "payment_mode", "currency", "fulfilment_type", "pickup_window",
        "delivery_eta", "delivery_address", "payment_instructions",
        "cancellation_policy", "cancellation_fee_pct", "cancellation_fee",
        "cancellation_reason", "refund_amount", "refund_status", "refund_id",
        "idempotency_key", "created_at", "updated_at",
    },
    "payments": {"id", "order_id", "status", "reference", "amount", "provider_event_id", "verified_by", "created_at", "updated_at"},
    "shipments": {"id", "order_id", "carrier", "tracking_number", "status", "events", "created_at", "updated_at"},
    "agent_events": {"id", "session_id", "type", "payload", "created_at", "updated_at"},
    "voice_events": {
        "id", "session_id", "kind", "status", "language", "model", "transcript",
        "storage_path", "provider_request_id", "error_code", "duration_ms",
        "created_at", "updated_at", "expires_at",
    },
    "supplier_consents": {
        "id", "phone", "supplier_id", "opted_in", "source",
        "opted_in_at", "opted_out_at", "created_at", "updated_at",
    },
    "dealer_alerts": {
        "id", "supplier_id", "session_id", "selected_supplier_id", "buyer_user_id",
        "company_name", "contact_phone", "part_name", "model_number", "quantity",
        "product_details", "inquiry_type", "quote", "quoted_at", "whatsapp_link",
        "message_body", "fulfilment_preference", "status", "twilio_sid",
        "created_at", "updated_at",
    },
    "company_listings": {
        "id", "seller_user_id", "company_name", "contact_phone", "contact_email",
        "allow_direct_contact", "show_address_publicly", "supplier_id",
        "part_name", "model_number", "normalized_model", "manufacturer", "category",
        "condition", "quantity", "unit_price", "currency", "description",
        "lat", "lng", "address", "status", "visibility", "created_at", "updated_at",
    },
    "listing_inquiries": {
        "id", "listing_id", "buyer_user_id", "seller_user_id", "buyer_company", "buyer_phone",
        "quantity", "fulfilment_type", "delivery_address", "message", "status",
        "stock_deducted", "created_at", "updated_at",
    },
    "supplier_reviews": {
        "id", "supplier_id", "order_id", "session_id", "user_id",
        "rating", "stock_accuracy", "comment", "verified_purchase",
        "created_at", "updated_at",
    },
    "dealer_campaigns": {
        "id", "supplier_id", "headline", "target_categories", "radius_km",
        "budget_inr", "active", "impressions", "clicks", "created_at", "updated_at",
    },
    "dealer_db_connections": {
        "id", "supplier_id", "connector_type", "label", "connection_hint",
        "last_synced_at", "items_synced", "status", "created_at", "updated_at",
    },
    "notifications": {"id", "user_id", "kind", "title", "body", "ref_id", "supplier_id", "link_tab", "read", "created_at", "updated_at"},
    "cart_items": {"id", "user_id", "supplier_id", "inventory_id", "quantity", "created_at", "updated_at"},
    "quote_favorites": {"id", "user_id", "quotation_id", "session_id", "created_at", "updated_at"},
    "dealer_customers": {
        "id", "supplier_id", "name", "phone", "normalized_phone",
        "email", "vehicle_or_machine", "notes", "created_at", "updated_at",
    },
    "dealer_packages": {
        "id", "supplier_id", "name", "package_type", "description", "price",
        "discount_pct", "credits_total", "validity_days", "active", "created_at", "updated_at",
    },
    "customer_packages": {
        "id", "supplier_id", "customer_id", "package_id", "credits_remaining",
        "credits_total", "expires_at", "status", "notes", "created_at", "updated_at",
    },
}

INT_COLUMNS: dict[str, set[str]] = {
    "suppliers": {"review_count", "refund_window_hours"},
    "supplier_inventory": {"quantity"},
    "uploaded_media": {"size_bytes"},
    "supplier_search_results": {"rank"},
    "supplier_quotations": {"stock_quantity"},
    "orders": {"quantity"},
    "voice_events": {"duration_ms"},
    "dealer_alerts": {"quantity"},
    "company_listings": {"quantity"},
    "listing_inquiries": {"quantity"},
    "supplier_reviews": {"rating", "stock_accuracy"},
    "dealer_campaigns": {"impressions", "clicks"},
    "dealer_db_connections": {"items_synced"},
    "dealer_packages": {"credits_total", "validity_days"},
    "customer_packages": {"credits_remaining", "credits_total"},
    "cart_items": {"quantity"},
}

BOOL_COLUMNS: dict[str, set[str]] = {
    "suppliers": {
        "whatsapp_opt_in", "is_sponsored", "verified", "kyc_phone_verified",
        "kyc_email_verified", "offers_delivery", "accepts_cash_on_pickup", "active",
    },
    "identified_parts": {"requires_confirmation", "confirmed"},
    "supplier_consents": {"opted_in"},
    "supplier_reviews": {"verified_purchase"},
    "dealer_campaigns": {"active"},
    "notifications": {"read"},
    "dealer_packages": {"active"},
    "orders": {"stock_deducted"},
    "company_listings": {"allow_direct_contact", "show_address_publicly"},
    "listing_inquiries": {"stock_deducted"},
}


def load_sqlite_records(db_path: Path) -> dict[str, list[dict[str, Any]]]:
    """Read all JSON records grouped by table name from SqliteRepo."""
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite DB not found: {db_path}")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    grouped: dict[str, list[dict[str, Any]]] = {}
    try:
        rows = conn.execute("SELECT tbl, id, created_at, updated_at, data FROM records ORDER BY created_at ASC").fetchall()
        for r in rows:
            doc = json.loads(r["data"])
            doc.setdefault("id", r["id"])
            doc.setdefault("created_at", r["created_at"])
            doc.setdefault("updated_at", r["updated_at"])
            grouped.setdefault(r["tbl"], []).append(doc)
    finally:
        conn.close()
    return grouped


def normalize_row(table: str, raw: dict[str, Any], id_maps: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Convert SQLite JSON fields, defaults, types, and remapped foreign keys for Postgres."""
    row = copy.deepcopy(raw)
    sup_map = id_maps["suppliers"]
    sel_map = id_maps["selected_suppliers"]
    quot_map = id_maps["supplier_quotations"]
    ord_map = id_maps["orders"]
    cust_map = id_maps["dealer_customers"]

    for fk in ("supplier_id", "chosen_supplier_id"):
        if row.get(fk) in sup_map:
            row[fk] = sup_map[row[fk]]
    if row.get("selected_supplier_id") in sel_map:
        row["selected_supplier_id"] = sel_map[row["selected_supplier_id"]]
    for fk in ("quotation_id", "chosen_quotation_id"):
        if row.get(fk) in quot_map:
            row[fk] = quot_map[row[fk]]
    if row.get("order_id") in ord_map:
        row["order_id"] = ord_map[row["order_id"]]
    if row.get("customer_id") in cust_map:
        row["customer_id"] = cust_map[row["customer_id"]]

    if table == "company_listings":
        row.setdefault("visibility", "public")
        if row.get("normalized_model") is None:
            row["normalized_model"] = ""
    elif table == "supplier_inventory":
        if row.get("normalized_model") is None:
            row["normalized_model"] = ""
    elif table == "suppliers":
        if row.get("lat") is not None:
            row["lat"] = float(row["lat"])
        if row.get("lng") is not None:
            row["lng"] = float(row["lng"])
    elif table == "orders":
        row.setdefault("tracking_stage", "order_placed")
        row.setdefault("status_timeline", [])
        if row.get("paid_amount") is None:
            row["paid_amount"] = 0.0

    for col in INT_COLUMNS.get(table, ()):
        if row.get(col) is not None:
            row[col] = int(round(float(row[col])))
    for col in BOOL_COLUMNS.get(table, ()):
        if row.get(col) is not None:
            row[col] = bool(row[col])

    allowed = TABLE_COLUMNS.get(table)
    clean: dict[str, Any] = {}
    for k, v in row.items():
        if allowed and k not in allowed:
            continue
        if v is None:
            continue
        clean[k] = v
    return clean


def _chunked(items: list[dict[str, Any]], size: int = 100):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _fetch_all(sb, table: str, columns: str) -> list[dict[str, Any]]:
    """Fetch all rows from Supabase table using range pagination (>1000 rows safe)."""
    rows: list[dict[str, Any]] = []
    offset = 0
    page = 1000
    while True:
        batch = sb.table(table).select(columns).range(offset, offset + page - 1).execute().data or []
        rows.extend(batch)
        if len(batch) < page:
            break
        offset += page
    return rows


def _upsert_rows_idempotent(sb, table: str, rows: list[dict[str, Any]], on_conflict: str) -> None:
    for batch in _chunked(rows, 100):
        sb.table(table).upsert(batch, on_conflict=on_conflict).execute()


def migrate_all(db_path: Path, dry_run: bool = False, verify_only: bool = False) -> tuple[bool, dict[str, dict[str, int]]]:
    """Run idempotent migration and return (all_ok, summary_stats_by_table)."""
    s = get_settings()
    if not (s.supabase_url and s.supabase_service_key):
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set in environment or .env")

    from supabase import create_client
    sb = create_client(s.supabase_url, s.supabase_service_key)
    sqlite_data = load_sqlite_records(db_path)

    id_maps: dict[str, dict[str, str]] = {
        "suppliers": {},
        "selected_suppliers": {},
        "supplier_quotations": {},
        "orders": {},
        "dealer_customers": {},
    }

    summary: dict[str, dict[str, int]] = {}

    # Always resolve natural-key mappings from Supabase so both migration and verify checks match cleanly.
    existing_sups = _fetch_all(sb, "suppliers", "id,google_place_id")
    sup_by_id = {r["id"] for r in existing_sups}
    sup_by_gpid = {r["google_place_id"]: r["id"] for r in existing_sups if r.get("google_place_id")}

    for raw in sqlite_data.get("suppliers", []):
        gpid = raw.get("google_place_id")
        if raw["id"] not in sup_by_id and gpid and gpid in sup_by_gpid:
            id_maps["suppliers"][raw["id"]] = sup_by_gpid[gpid]

    ordered_tables = [t for t in TABLE_ORDER if t in sqlite_data or t in TABLE_COLUMNS]
    for extra in sorted(sqlite_data):
        if extra not in ordered_tables:
            ordered_tables.append(extra)

    if not verify_only and not dry_run:
        for tbl in ordered_tables:
            raw_rows = sqlite_data.get(tbl, [])
            if not raw_rows:
                continue

            norm_rows = [normalize_row(tbl, r, id_maps) for r in raw_rows]

            if tbl == "suppliers":
                seen_ids: set[str] = set()
                deduped: list[dict[str, Any]] = []
                for nr in norm_rows:
                    orig_id = nr["id"]
                    mapped_id = id_maps["suppliers"].get(orig_id, orig_id)
                    nr["id"] = mapped_id
                    if mapped_id not in seen_ids:
                        seen_ids.add(mapped_id)
                        deduped.append(nr)
                _upsert_rows_idempotent(sb, tbl, deduped, on_conflict="id")

            elif tbl == "selected_suppliers":
                existing = _fetch_all(sb, tbl, "id,session_id,supplier_id")
                by_pair = {(r["session_id"], r["supplier_id"]): r["id"] for r in existing}
                for raw, nr in zip(raw_rows, norm_rows):
                    pair = (nr["session_id"], nr["supplier_id"])
                    if pair in by_pair and by_pair[pair] != nr["id"]:
                        id_maps["selected_suppliers"][raw["id"]] = by_pair[pair]
                        nr["id"] = by_pair[pair]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="session_id,supplier_id")

            elif tbl == "supplier_quotations":
                existing = _fetch_all(sb, tbl, "id,selected_supplier_id")
                by_sel = {r["selected_supplier_id"]: r["id"] for r in existing}
                for raw, nr in zip(raw_rows, norm_rows):
                    sel_id = nr["selected_supplier_id"]
                    if sel_id in by_sel and by_sel[sel_id] != nr["id"]:
                        id_maps["supplier_quotations"][raw["id"]] = by_sel[sel_id]
                        nr["id"] = by_sel[sel_id]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="selected_supplier_id")

            elif tbl == "orders":
                existing = _fetch_all(sb, tbl, "id,idempotency_key")
                by_key = {r["idempotency_key"]: r["id"] for r in existing if r.get("idempotency_key")}
                for raw, nr in zip(raw_rows, norm_rows):
                    ikey = nr.get("idempotency_key")
                    if ikey and ikey in by_key and by_key[ikey] != nr["id"]:
                        id_maps["orders"][raw["id"]] = by_key[ikey]
                        nr["id"] = by_key[ikey]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="idempotency_key")

            elif tbl == "payments":
                existing = _fetch_all(sb, tbl, "id,provider_event_id,order_id,reference")
                by_ev = {r["provider_event_id"]: r["id"] for r in existing if r.get("provider_event_id")}
                by_ref = {(r["order_id"], r["reference"]): r["id"] for r in existing if r.get("reference")}
                for nr in norm_rows:
                    ev = nr.get("provider_event_id")
                    ref_k = (nr.get("order_id"), nr.get("reference")) if nr.get("reference") else None
                    if ev and ev in by_ev:
                        nr["id"] = by_ev[ev]
                    elif ref_k and ref_k in by_ref:
                        nr["id"] = by_ref[ref_k]
                    sb.table(tbl).upsert(nr, on_conflict="id").execute()

            elif tbl == "supplier_consents":
                existing = _fetch_all(sb, tbl, "id,phone")
                by_phone = {r["phone"]: r["id"] for r in existing}
                for nr in norm_rows:
                    if nr["phone"] in by_phone:
                        nr["id"] = by_phone[nr["phone"]]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="phone")

            elif tbl == "quote_favorites":
                existing = _fetch_all(sb, tbl, "id,user_id,quotation_id")
                by_pair = {(r["user_id"], r["quotation_id"]): r["id"] for r in existing}
                for nr in norm_rows:
                    k = (nr["user_id"], nr["quotation_id"])
                    if k in by_pair:
                        nr["id"] = by_pair[k]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="user_id,quotation_id")

            elif tbl == "dealer_customers":
                existing = _fetch_all(sb, tbl, "id,supplier_id,phone")
                by_pair = {(r["supplier_id"], r["phone"]): r["id"] for r in existing}
                for raw, nr in zip(raw_rows, norm_rows):
                    k = (nr["supplier_id"], nr["phone"])
                    if k in by_pair and by_pair[k] != nr["id"]:
                        id_maps["dealer_customers"][raw["id"]] = by_pair[k]
                        nr["id"] = by_pair[k]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="supplier_id,phone")

            elif tbl == "cart_items":
                existing = _fetch_all(sb, tbl, "id,user_id,inventory_id")
                by_pair = {(r["user_id"], r["inventory_id"]): r["id"] for r in existing}
                for nr in norm_rows:
                    k = (nr["user_id"], nr["inventory_id"])
                    if k in by_pair:
                        nr["id"] = by_pair[k]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="user_id,inventory_id")

            elif tbl == "whatsapp_messages":
                existing = _fetch_all(sb, tbl, "id,wa_message_id,dedupe_key")
                by_wa = {r["wa_message_id"]: r["id"] for r in existing if r.get("wa_message_id")}
                by_dk = {r["dedupe_key"]: r["id"] for r in existing if r.get("dedupe_key")}
                for nr in norm_rows:
                    if nr.get("wa_message_id") in by_wa:
                        nr["id"] = by_wa[nr["wa_message_id"]]
                    elif nr.get("dedupe_key") in by_dk:
                        nr["id"] = by_dk[nr["dedupe_key"]]
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="id")

            else:
                _upsert_rows_idempotent(sb, tbl, norm_rows, on_conflict="id")

    # Verify every table count & SQLite row coverage in Supabase
    all_ok = True
    for tbl in ordered_tables:
        sq_rows = sqlite_data.get(tbl, [])
        try:
            res = sb.table(tbl).select("id", count="exact").limit(0).execute()
            sb_count = int(res.count or 0)
            cols = "id,phone" if tbl == "supplier_consents" else "id"
            sb_fetched = _fetch_all(sb, tbl, cols)
            sb_ids = {r["id"] for r in sb_fetched}
            sb_phones = {r.get("phone") for r in sb_fetched if r.get("phone")}
        except Exception as exc:
            print(f"Table {tbl} not ready yet: {exc}")
            all_ok = False
            summary[tbl] = {
                "sqlite_rows": len(sq_rows),
                "sqlite_present_in_supabase": 0,
                "supabase_rows": 0,
            }
            continue

        present = 0
        id_map = id_maps.get(tbl, {})
        for raw in sq_rows:
            candidate_id = id_map.get(raw["id"], raw["id"])
            if candidate_id in sb_ids:
                present += 1
            elif tbl == "supplier_consents" and raw.get("phone") in sb_phones:
                present += 1

        if present < len(sq_rows) and not dry_run:
            all_ok = False

        summary[tbl] = {
            "sqlite_rows": len(sq_rows),
            "sqlite_present_in_supabase": present,
            "supabase_rows": sb_count,
        }

    return all_ok, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate PartsFinder SQLite records into Supabase Postgres.")
    parser.add_argument("--sqlite", default=None, help="Path to SQLite DB (default: Settings.sqlite_db_path)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect SQLite and Supabase without writing rows")
    parser.add_argument("--verify-only", action="store_true", help="Only verify counts without writing rows")
    args = parser.parse_args()

    s = get_settings()
    db_path = Path(args.sqlite or s.sqlite_db_path or "partsfinder.db")
    ok, summary = migrate_all(db_path, dry_run=args.dry_run, verify_only=args.verify_only)

    print(f"{'Table':<26} {'SQLite':>8} {'Matched':>8} {'Supabase':>10}")
    print("-" * 56)
    tot_sq = tot_matched = tot_sb = 0
    for tbl, st in summary.items():
        tot_sq += st["sqlite_rows"]
        tot_matched += st["sqlite_present_in_supabase"]
        tot_sb += st["supabase_rows"]
        if st["sqlite_rows"] or st["supabase_rows"]:
            print(f"{tbl:<26} {st['sqlite_rows']:>8} {st['sqlite_present_in_supabase']:>8} {st['supabase_rows']:>10}")
    print("-" * 56)
    print(f"{'TOTAL':<26} {tot_sq:>8} {tot_matched:>8} {tot_sb:>10}")
    print("Verification:", "OK" if ok else "INCOMPLETE (run migration SQL or inspect mismatches)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
