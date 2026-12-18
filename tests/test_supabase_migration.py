"""Unit tests verifying SupabaseRepo CRUD parity on new tables and migration helpers."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.core.db import DuplicateError, SupabaseRepo
from scripts.migrate_sqlite_to_supabase import TABLE_COLUMNS, load_sqlite_records, normalize_row


class _FakeExecResult:
    def __init__(self, data):
        self.data = data


class _FakeTableQuery:
    def __init__(self, store: dict[str, dict[str, dict]], table: str):
        self._store = store.setdefault(table, {})
        self._table = table
        self._op = "select"
        self._payload = None
        self._eqs: list[tuple[str, object]] = []
        self._nulls: list[str] = []
        self._order: str | None = None
        self._desc = False
        self._limit: int | None = None
        self._on_conflict: str | None = None

    def insert(self, row):
        self._op = "insert"
        self._payload = row
        return self

    def select(self, *_cols, **_kw):
        self._op = "select"
        return self

    def update(self, patch):
        self._op = "update"
        self._payload = patch
        return self

    def upsert(self, row, on_conflict="id"):
        self._op = "upsert"
        self._payload = row
        self._on_conflict = on_conflict
        return self

    def delete(self):
        self._op = "delete"
        return self

    def eq(self, k, v):
        self._eqs.append((k, v))
        return self

    def is_(self, k, val):
        if val == "null":
            self._nulls.append(k)
        return self

    def order(self, col, desc=False):
        self._order = col
        self._desc = desc
        return self

    def limit(self, n):
        self._limit = n
        return self

    def _matches(self, r: dict) -> bool:
        return (
            all(r.get(k) == v for k, v in self._eqs)
            and all(r.get(k) is None for k in self._nulls)
        )

    def execute(self):
        if self._op == "insert":
            row = dict(self._payload)
            rid = row.setdefault("id", f"{self._table}-{len(self._store) + 1}")
            if rid in self._store:
                raise RuntimeError("duplicate key value violates unique constraint (23505)")
            self._store[rid] = row
            return _FakeExecResult([dict(row)])

        if self._op == "upsert":
            row = dict(self._payload)
            keys = [c.strip() for c in (self._on_conflict or "id").split(",")]
            match_id = None
            for eid, erow in self._store.items():
                if all(erow.get(k) == row.get(k) for k in keys if row.get(k) is not None):
                    match_id = eid
                    break
            rid = match_id or row.setdefault("id", f"{self._table}-{len(self._store) + 1}")
            row["id"] = rid
            self._store[rid] = {**self._store.get(rid, {}), **row}
            return _FakeExecResult([dict(self._store[rid])])

        if self._op == "select":
            rows = [dict(r) for r in self._store.values() if self._matches(r)]
            if self._order:
                rows.sort(key=lambda r: (r.get(self._order) is None, r.get(self._order)), reverse=self._desc)
            if self._limit is not None:
                rows = rows[: self._limit]
            return _FakeExecResult(rows)

        if self._op == "update":
            updated = []
            for eid, erow in list(self._store.items()):
                if self._matches(erow):
                    erow.update(self._payload)
                    updated.append(dict(erow))
            return _FakeExecResult(updated)

        if self._op == "delete":
            deleted = []
            for eid, erow in list(self._store.items()):
                if self._matches(erow):
                    deleted.append(dict(erow))
                    del self._store[eid]
            return _FakeExecResult(deleted)

        return _FakeExecResult([])


class _FakeSupabaseClient:
    def __init__(self):
        self.store: dict[str, dict[str, dict]] = {}

    def table(self, name: str):
        return _FakeTableQuery(self.store, name)


def _make_fake_repo() -> SupabaseRepo:
    repo = SupabaseRepo.__new__(SupabaseRepo)
    repo.c = _FakeSupabaseClient()
    return repo


def test_supabase_repo_crud_for_all_five_new_tables():
    repo = _make_fake_repo()

    async def run():
        # 1. notifications (including null ref_id filter)
        n1 = await repo.insert("notifications", {"id": "n-1", "user_id": "u-1", "kind": "order", "title": "Paid", "body": "Done", "read": False})
        assert n1["id"] == "n-1"
        got = await repo.select("notifications", {"user_id": "u-1", "ref_id": None})
        assert len(got) == 1 and got[0]["title"] == "Paid"
        upd = await repo.update("notifications", "n-1", {"read": True})
        assert upd["read"] is True

        # 2. quote_favorites + DuplicateError on 23505
        qf = await repo.insert("quote_favorites", {"id": "qf-1", "user_id": "u-1", "quotation_id": "q-1"})
        assert qf["quotation_id"] == "q-1"
        with pytest.raises(DuplicateError):
            await repo.insert("quote_favorites", {"id": "qf-1", "user_id": "u-1", "quotation_id": "q-1"})
        await repo.delete("quote_favorites", {"user_id": "u-1", "quotation_id": "q-1"})
        assert await repo.get("quote_favorites", "qf-1") is None

        # 3. dealer_customers
        cust = await repo.upsert("dealer_customers", {"id": "dc-1", "supplier_id": "s-1", "name": "Ravi", "phone": "+919800000001"}, "supplier_id,phone")
        assert cust["name"] == "Ravi"

        # 4. dealer_packages & 5. customer_packages
        pkg = await repo.insert("dealer_packages", {"id": "dp-1", "supplier_id": "s-1", "name": "Annual Kit", "credits_total": 5})
        cp = await repo.insert("customer_packages", {"id": "cp-1", "supplier_id": "s-1", "customer_id": "dc-1", "package_id": pkg["id"], "credits_remaining": 5, "credits_total": 5})
        assert (await repo.update("customer_packages", cp["id"], {"credits_remaining": 4}))["credits_remaining"] == 4

    asyncio.run(run())

def test_migration_sql_and_row_normalization():
    sql = Path("supabase_setup.sql").read_text(encoding="utf-8").lower()
    for tbl in (
        "notifications", "quote_favorites", "dealer_customers",
        "dealer_packages", "customer_packages", "cart_items",
    ):
        assert f"create table if not exists {tbl}" in sql

    for col in (
        "buyer_user_id", "part_name", "model_number", "product_image", "order_code", "pickup_code",
        "tracking_stage", "status_timeline", "payable_now_amount", "paid_amount",
        "balance_due", "payment_mode", "pickup_window",
        "gstin", "shop_license_no", "kyc_note", "seller_user_id", "stock_deducted",
    ):
        assert f"add column if not exists {col}" in sql

    for status in ("confirmed", "partial_paid", "ready_for_pickup"):
        assert f"'{status}'" in sql
    assert "add column if not exists visibility" in sql

    # Normalization casts ints cleanly, preserves defaults, and remaps supplier_id
    id_maps = {
        "suppliers": {"old-sup": "new-sup"},
        "selected_suppliers": {},
        "supplier_quotations": {},
        "orders": {},
        "dealer_customers": {},
    }
    norm_listing = normalize_row(
        "company_listings",
        {"id": "l-1", "seller_user_id": "u-1", "supplier_id": "old-sup", "quantity": 3.0, "unit_price": 150, "extra_ignored": "x"},
        id_maps,
    )
    assert norm_listing["supplier_id"] == "new-sup"
    assert norm_listing["visibility"] == "public"
    assert norm_listing["quantity"] == 3 and isinstance(norm_listing["quantity"], int)
    assert "extra_ignored" not in norm_listing
    assert "notifications" in TABLE_COLUMNS and "company_listings" in TABLE_COLUMNS
    assert "gstin" in TABLE_COLUMNS["suppliers"] and "product_image" in TABLE_COLUMNS["orders"]
    assert "seller_user_id" in TABLE_COLUMNS["listing_inquiries"]


def test_build_repo_never_silently_falls_back_to_sqlite():
    from app.core.config import Settings
    from app.deps import _build_repo

    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        _build_repo(Settings(_env_file=None, db_backend="supabase", supabase_url="", supabase_service_key=""))

    with pytest.raises(RuntimeError, match="production"):
        _build_repo(Settings(_env_file=None, app_env="prod", db_backend="auto", supabase_url="", supabase_service_key=""))
