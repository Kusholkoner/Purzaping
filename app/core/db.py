"""Repository layer: `SqliteRepo` (persistent local DB), `InMemoryRepo` (tests), and `SupabaseRepo`."""
import asyncio
import copy
import json
import logging
import os
import sqlite3
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from app.core.errors import AppError, DuplicateError
from app.core.geo import haversine_m, match_type, norm_model

log = logging.getLogger("db")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Repo(Protocol):
    async def insert(self, table: str, row: dict) -> dict: ...
    async def get(self, table: str, id: str) -> dict | None: ...
    async def update(self, table: str, id: str, patch: dict) -> dict: ...
    async def select(self, table: str, filters: dict | None = None, order: str | None = None,
                     desc: bool = False, limit: int | None = None) -> list[dict]: ...
    async def upsert(self, table: str, row: dict, on_conflict: str) -> dict: ...
    async def delete(self, table: str, filters: dict) -> None: ...
    async def nearby_suppliers(self, lat: float, lng: float, radius_m: float, limit: int = 50) -> list[dict]: ...
    async def nearby_inventory(self, lat: float, lng: float, radius_m: float, model_norm: str, name: str) -> list[dict]: ...


_UNIQUE = {
    "whatsapp_messages": [("dedupe_key",), ("wa_message_id",)],
    "orders": [("idempotency_key",)],
    "payments": [("provider_event_id",), ("order_id", "reference")],
    "selected_suppliers": [("session_id", "supplier_id")],
    "supplier_consents": [("phone",)],
    "suppliers": [("google_place_id",)],
    "supplier_quotations": [("selected_supplier_id",)],
    "quote_favorites": [("user_id", "quotation_id")],
    "dealer_customers": [("supplier_id", "phone")],
    "cart_items": [("user_id", "inventory_id")],
}

# Canonical Postgres tables managed via Repo (including synced/new dealer & buyer tables).
SUPABASE_TABLES = (
    "companies", "users", "user_locations", "suppliers", "supplier_inventory",
    "parts_catalog", "part_specifications", "search_sessions", "user_requests",
    "uploaded_media", "identified_parts", "supplier_search_results", "selected_suppliers",
    "whatsapp_messages", "supplier_quotations", "comparison_results", "orders",
    "payments", "shipments", "agent_events", "voice_events", "supplier_consents",
    "dealer_alerts", "company_listings", "listing_inquiries", "supplier_reviews",
    "dealer_campaigns", "dealer_db_connections",
    "notifications", "quote_favorites", "dealer_customers", "dealer_packages", "customer_packages",
    "cart_items",
)


class InMemoryRepo:
    def __init__(self, state_file: str | None = None):
        self.t: dict[str, dict[str, dict]] = defaultdict(dict)
        self._state_file = Path(state_file) if state_file else None
        if self._state_file and self._state_file.exists():
            try:
                raw = json.loads(self._state_file.read_text(encoding="utf-8"))
                for tbl, rows in (raw or {}).items():
                    self.t[tbl] = dict(rows)
            except Exception:
                pass

    def _flush(self):
        if not self._state_file:
            return
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: v for k, v in self.t.items()}, default=str), encoding="utf-8")
        os.replace(tmp, self._state_file)

    def _check_unique(self, table: str, row: dict, ignore: str | None = None):
        for cols in _UNIQUE.get(table, []):
            vals = tuple(row.get(c) for c in cols)
            if any(v is None for v in vals):
                continue
            for r in self.t[table].values():
                if r["id"] != ignore and tuple(r.get(c) for c in cols) == vals:
                    raise DuplicateError(f"{table}{cols}")

    async def insert(self, table, row):
        row = copy.deepcopy(row)
        row.setdefault("id", str(uuid.uuid4()))
        row.setdefault("created_at", now_iso())
        row.setdefault("updated_at", row["created_at"])
        self._check_unique(table, row)
        self.t[table][row["id"]] = row
        self._flush()
        return copy.deepcopy(row)

    async def get(self, table, id):
        r = self.t[table].get(id)
        return copy.deepcopy(r) if r else None

    async def update(self, table, id, patch):
        r = self.t[table].get(id)
        if r is None:
            raise KeyError(f"{table}/{id}")
        new = {**r, **copy.deepcopy(patch), "updated_at": now_iso()}
        self._check_unique(table, new, ignore=id)
        self.t[table][id] = new
        self._flush()
        return copy.deepcopy(new)

    async def select(self, table, filters=None, order=None, desc=False, limit=None):
        rows = [r for r in self.t[table].values()
                if all(r.get(k) == v for k, v in (filters or {}).items())]
        if order:
            rows.sort(key=lambda r: (r.get(order) is None, r.get(order)), reverse=desc)
        return copy.deepcopy(rows[:limit] if limit else rows)

    async def upsert(self, table, row, on_conflict):
        key = row.get(on_conflict)
        if key is not None:
            for r in self.t[table].values():
                if r.get(on_conflict) == key:
                    return await self.update(table, r["id"], row)
        return await self.insert(table, row)

    async def delete(self, table, filters):
        for rid in [r["id"] for r in self.t[table].values()
                    if all(r.get(k) == v for k, v in filters.items())]:
            del self.t[table][rid]
        self._flush()

    async def nearby_suppliers(self, lat, lng, radius_m, limit=50):
        return _filter_nearby_suppliers(self.t["suppliers"].values(), lat, lng, radius_m, limit)

    async def nearby_inventory(self, lat, lng, radius_m, model_norm, name):
        return _filter_nearby_inventory(self.t["supplier_inventory"].values(), self.t["suppliers"], lat, lng, radius_m, model_norm, name)


def _filter_nearby_suppliers(suppliers_iter, lat: float, lng: float, radius_m: float, limit: int = 50) -> list[dict]:
    out = []
    for s in suppliers_iter:
        if not s.get("active", True):
            continue
        d = haversine_m(lat, lng, s["lat"], s["lng"])
        if d <= radius_m:
            out.append({**copy.deepcopy(s), "distance_m": d})
    return sorted(out, key=lambda x: x["distance_m"])[:limit]


def _filter_nearby_inventory(inv_iter, suppliers_by_id: dict[str, dict], lat: float, lng: float,
                             radius_m: float, model_norm: str, name: str) -> list[dict]:
    out = []
    for i in inv_iter:
        s = suppliers_by_id.get(i["supplier_id"])
        if not s or not s.get("active", True):
            continue
        if i.get("quantity") is not None and i["quantity"] <= 0:
            continue
        d = haversine_m(lat, lng, s["lat"], s["lng"])
        if d > radius_m:
            continue
        mt = match_type(model_norm, name, i.get("normalized_model", ""), i.get("part_name", ""),
                        i.get("manufacturer", ""), i.get("category", ""))
        if mt:
            out.append({**copy.deepcopy(i), "inventory_id": i["id"], "distance_m": d, "match_type": mt})
    return sorted(out, key=lambda x: x["distance_m"])


class SqliteRepo:
    """Thread-safe local SQLite repository persisting all application tables in a single DB file."""

    def __init__(self, db_path: str = "partsfinder.db"):
        self.db_path = Path(db_path)
        if db_path != ":memory:":
            parent = self.db_path.parent
            if str(parent) not in ("", ".") and not parent.is_dir():
                parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS records (
                       tbl TEXT NOT NULL,
                       id TEXT NOT NULL,
                       created_at TEXT NOT NULL,
                       updated_at TEXT NOT NULL,
                       data TEXT NOT NULL,
                       PRIMARY KEY (tbl, id)
                   )"""
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_records_tbl ON records(tbl)")
            self._conn.commit()

    def _rows_sync(self, table: str) -> list[dict]:
        cur = self._conn.execute("SELECT data FROM records WHERE tbl = ?", (table,))
        return [json.loads(r["data"]) for r in cur.fetchall()]

    def _check_unique_sync(self, table: str, row: dict, ignore: str | None = None):
        cols_list = _UNIQUE.get(table, [])
        if not cols_list:
            return
        rows = self._rows_sync(table)
        for cols in cols_list:
            vals = tuple(row.get(c) for c in cols)
            if any(v is None for v in vals):
                continue
            for r in rows:
                if r["id"] != ignore and tuple(r.get(c) for c in cols) == vals:
                    raise DuplicateError(f"{table}{cols}")

    def _insert_sync(self, table: str, row: dict) -> dict:
        row = copy.deepcopy(row)
        row.setdefault("id", str(uuid.uuid4()))
        row.setdefault("created_at", now_iso())
        row.setdefault("updated_at", row["created_at"])
        with self._lock:
            self._check_unique_sync(table, row)
            self._conn.execute(
                "INSERT INTO records (tbl, id, created_at, updated_at, data) VALUES (?, ?, ?, ?, ?)",
                (table, row["id"], row["created_at"], row["updated_at"], json.dumps(row, default=str)),
            )
            self._conn.commit()
        return copy.deepcopy(row)

    def _get_sync(self, table: str, id: str) -> dict | None:
        with self._lock:
            cur = self._conn.execute("SELECT data FROM records WHERE tbl = ? AND id = ?", (table, id))
            r = cur.fetchone()
            return json.loads(r["data"]) if r else None

    def _update_sync(self, table: str, id: str, patch: dict) -> dict:
        with self._lock:
            r = self._get_sync(table, id)
            if r is None:
                raise KeyError(f"{table}/{id}")
            new = {**r, **copy.deepcopy(patch), "updated_at": now_iso()}
            self._check_unique_sync(table, new, ignore=id)
            self._conn.execute(
                "UPDATE records SET updated_at = ?, data = ? WHERE tbl = ? AND id = ?",
                (new["updated_at"], json.dumps(new, default=str), table, id),
            )
            self._conn.commit()
            return copy.deepcopy(new)

    def _select_sync(self, table: str, filters: dict | None = None, order: str | None = None,
                     desc: bool = False, limit: int | None = None) -> list[dict]:
        with self._lock:
            rows = [r for r in self._rows_sync(table)
                    if all(r.get(k) == v for k, v in (filters or {}).items())]
        if order:
            rows.sort(key=lambda r: (r.get(order) is None, r.get(order)), reverse=desc)
        return rows[:limit] if limit else rows

    def _upsert_sync(self, table: str, row: dict, on_conflict: str) -> dict:
        with self._lock:
            key = row.get(on_conflict)
            if key is not None:
                for r in self._rows_sync(table):
                    if r.get(on_conflict) == key:
                        return self._update_sync(table, r["id"], row)
            return self._insert_sync(table, row)

    def _delete_sync(self, table: str, filters: dict) -> None:
        with self._lock:
            ids = [r["id"] for r in self._rows_sync(table)
                   if all(r.get(k) == v for k, v in filters.items())]
            for rid in ids:
                self._conn.execute("DELETE FROM records WHERE tbl = ? AND id = ?", (table, rid))
            self._conn.commit()

    async def insert(self, table, row):
        return await asyncio.to_thread(self._insert_sync, table, row)

    async def get(self, table, id):
        return await asyncio.to_thread(self._get_sync, table, id)

    async def update(self, table, id, patch):
        return await asyncio.to_thread(self._update_sync, table, id, patch)

    async def select(self, table, filters=None, order=None, desc=False, limit=None):
        return await asyncio.to_thread(self._select_sync, table, filters, order, desc, limit)

    async def upsert(self, table, row, on_conflict):
        return await asyncio.to_thread(self._upsert_sync, table, row, on_conflict)

    async def delete(self, table, filters):
        await asyncio.to_thread(self._delete_sync, table, filters)

    async def nearby_suppliers(self, lat, lng, radius_m, limit=50):
        with self._lock:
            sups = self._rows_sync("suppliers")
        return _filter_nearby_suppliers(sups, lat, lng, radius_m, limit)

    async def nearby_inventory(self, lat, lng, radius_m, model_norm, name):
        with self._lock:
            sups = {s["id"]: s for s in self._rows_sync("suppliers")}
            inv = self._rows_sync("supplier_inventory")
        return _filter_nearby_inventory(inv, sups, lat, lng, radius_m, model_norm, name)


class SupabaseRepo:
    """Thread-safe Supabase PostgREST repository supporting all application tables."""

    def __init__(self, url: str, key: str):
        if not url or not key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_KEY are required for SupabaseRepo.")
        from supabase import create_client
        self.c = create_client(url, key)

    @staticmethod
    def _wrap(exc: Exception):
        if isinstance(exc, (AppError, DuplicateError, KeyError, ValueError)):
            raise exc
        msg = str(exc)
        if getattr(exc, "code", None) == "23505" or "23505" in msg or "duplicate key" in msg.lower():
            raise DuplicateError(msg) from exc
        log.error("Supabase operation failed: %s: %s", type(exc).__name__, exc)
        raise AppError("database_error", "Database request failed.", 503) from exc

    async def ping(self) -> bool:
        await self._run(lambda: self.c.table("suppliers").select("id").limit(1).execute())
        return True

    async def _run(self, fn):
        try:
            return await asyncio.to_thread(fn)
        except Exception as exc:  # noqa: BLE001
            self._wrap(exc)

    @staticmethod
    def _apply_filters(q, filters: dict | None):
        for k, v in (filters or {}).items():
            if v is None:
                q = q.is_(k, "null")
            else:
                q = q.eq(k, v)
        return q

    async def insert(self, table, row):
        payload = {k: v for k, v in row.items() if v is not None}
        r = await self._run(lambda: self.c.table(table).insert(payload).execute())
        return r.data[0]

    async def get(self, table, id):
        r = await self._run(lambda: self.c.table(table).select("*").eq("id", id).limit(1).execute())
        return r.data[0] if r.data else None

    async def update(self, table, id, patch):
        if not patch:
            existing = await self.get(table, id)
            if existing is None:
                raise KeyError(f"{table}/{id}")
            return existing
        r = await self._run(lambda: self.c.table(table).update(patch).eq("id", id).execute())
        if not r.data:
            raise KeyError(f"{table}/{id}")
        return r.data[0]

    async def select(self, table, filters=None, order=None, desc=False, limit=None):
        def go():
            q = self._apply_filters(self.c.table(table).select("*"), filters)
            if order:
                q = q.order(order, desc=desc)
            if limit:
                q = q.limit(limit)
            return q.execute()
        return (await self._run(go)).data or []

    async def upsert(self, table, row, on_conflict):
        payload = {k: v for k, v in row.items() if k not in ("id", "created_at", "updated_at") or v is not None}
        r = await self._run(lambda: self.c.table(table).upsert(payload, on_conflict=on_conflict).execute())
        return r.data[0]

    async def delete(self, table, filters):
        if not filters:
            raise ValueError(f"Refusing unfiltered delete on {table}")
        def go():
            q = self._apply_filters(self.c.table(table).delete(), filters)
            return q.execute()
        await self._run(go)

    async def nearby_suppliers(self, lat, lng, radius_m, limit=50):
        r = await self._run(lambda: self.c.rpc("nearby_suppliers", {
            "p_lat": lat, "p_lng": lng, "p_radius_m": radius_m, "p_limit": limit}).execute())
        return r.data or []

    async def nearby_inventory(self, lat, lng, radius_m, model_norm, name):
        r = await self._run(lambda: self.c.rpc("search_inventory", {
            "p_lat": lat, "p_lng": lng, "p_radius_m": radius_m,
            "p_model": model_norm, "p_name": name}).execute())
        return r.data or []
