"""Tolerant CSV, Excel (.xlsx) and SQL/JSON stock import for small factories & dealerships."""
import csv
import io
import re

from app.core.db import Repo, now_iso
from app.core.errors import AppError
from app.core.geo import norm_model

_ALIASES = {
    "part_name": {"part", "partname", "item", "itemname", "description", "name", "material", "product", "particulars"},
    "model_number": {"model", "modelno", "modelnumber", "partno", "partnumber", "code", "sku", "type", "size"},
    "manufacturer": {"brand", "make", "manufacturer", "company", "mfr"},
    "category": {"category", "type", "group", "dept"},
    "quantity": {"qty", "quantity", "stock", "balance", "available", "nos", "pcs", "units"},
    "unit_price": {"price", "rate", "unitprice", "mrp", "cost", "amount", "priceperunit"},
    "condition": {"condition", "state", "newused"},
}
MAX_ROWS, MAX_BYTES = 5000, 2_000_000


def _num(v: str | float | int | None) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d[\d,]*\.?\d*", (str(v or "")).replace("₹", "").replace("Rs.", "").replace("Rs", ""))
    return float(m.group().replace(",", "")) if m else None


def _map_headers(headers: list[str]) -> dict[str, str]:
    out = {}
    for h in headers:
        key = re.sub(r"[^a-z]", "", str(h).lower())
        for field, names in _ALIASES.items():
            if key in names and field not in out.values():
                out[h] = field; break
    return out


async def _import_mapped_rows(repo: Repo, supplier_id: str, headers: list[str], rows_iter, source: str) -> dict:
    cols = _map_headers(headers)
    if "part_name" not in cols.values() and "model_number" not in cols.values():
        raise AppError("unrecognised_columns", "Need a column for part name or model (e.g. 'Item', 'Description', 'Model').", 422,
                       {"found_columns": headers, "recognised": cols})
    imported, skipped = 0, []
    for n, row in enumerate(rows_iter, start=2):
        if n - 1 > MAX_ROWS:
            skipped.append({"row": n, "reason": "row limit reached"}); break
        rec = {cols[h]: ("" if v is None else str(v)).strip() for h, v in row.items() if h in cols}
        name, model = rec.get("part_name", ""), rec.get("model_number", "")
        if not (name or model):
            skipped.append({"row": n, "reason": "no part name or model"}); continue
        q, p = _num(rec.get("quantity")), _num(rec.get("unit_price"))
        cond = rec.get("condition", "").lower()
        await repo.insert("supplier_inventory", {
            "supplier_id": supplier_id, "part_name": name or model, "model_number": model or None,
            "normalized_model": norm_model(model or (name if re.search(r"\d", name) else "")),
            "manufacturer": rec.get("manufacturer") or None,
            "category": rec.get("category") or None,
            "quantity": int(q) if q is not None else None, "unit_price": p,
            "condition": cond if cond in ("new", "used", "surplus", "refurbished") else "new",
            "source": source, "last_confirmed_at": now_iso()})
        imported += 1
    return {"imported": imported, "skipped": skipped[:50], "skipped_count": len(skipped), "column_mapping": cols}


def _decode_csv(raw: bytes) -> tuple[list[str], list[dict]]:
    if len(raw) > MAX_BYTES:
        raise AppError("file_too_large", "CSV must be under 2 MB.", 413)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return list(reader.fieldnames or []), list(reader)


async def import_csv(repo: Repo, supplier_id: str, raw: bytes, mode: str = "add") -> dict:
    headers, rows = _decode_csv(raw)
    if mode == "remove":
        return await remove_csv(repo, supplier_id, headers, rows)
    if mode == "replace":
        await repo.delete("supplier_inventory", {"supplier_id": supplier_id})
    res = await _import_mapped_rows(repo, supplier_id, headers, rows, "csv_import")
    res["mode"] = mode
    return res


async def remove_csv(repo: Repo, supplier_id: str, headers: list[str], rows_iter) -> dict:
    """Remove matching inventory items for a supplier using part_name and/or model_number columns in CSV."""
    cols = _map_headers(headers)
    if "part_name" not in cols.values() and "model_number" not in cols.values():
        raise AppError("unrecognised_columns", "Need a column for part name or model to remove items.", 422,
                       {"found_columns": headers, "recognised": cols})
    existing = await repo.select("supplier_inventory", {"supplier_id": supplier_id})
    targets_models: set[str] = set()
    targets_names: set[str] = set()
    for row in rows_iter:
        rec = {cols[h]: ("" if v is None else str(v)).strip() for h, v in row.items() if h in cols}
        if rec.get("model_number"):
            targets_models.add(norm_model(rec["model_number"]))
        elif rec.get("part_name"):
            targets_names.add(rec["part_name"].lower())
    removed = 0
    for item in existing:
        m = item.get("normalized_model") or ""
        n = (item.get("part_name") or "").lower().strip()
        if (m and m in targets_models) or (n and n in targets_names):
            await repo.delete("supplier_inventory", {"id": item["id"]})
            removed += 1
    return {"removed": removed, "mode": "remove", "column_mapping": cols}


def export_csv(items: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["part_name", "model_number", "manufacturer", "category", "quantity", "unit_price", "condition"])
    for it in items:
        writer.writerow([
            it.get("part_name") or "",
            it.get("model_number") or "",
            it.get("manufacturer") or "",
            it.get("category") or "",
            it.get("quantity") if it.get("quantity") is not None else "",
            it.get("unit_price") if it.get("unit_price") is not None else "",
            it.get("condition") or "new",
        ])
    return buf.getvalue()


async def import_excel(repo: Repo, supplier_id: str, raw: bytes) -> dict:
    if len(raw) > MAX_BYTES * 2:
        raise AppError("file_too_large", "Excel file must be under 4 MB.", 413)
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    except Exception as exc:
        raise AppError("invalid_excel", "Could not read Excel (.xlsx) workbook.", 422) from exc
    if not rows:
        raise AppError("empty_excel", "Excel sheet is empty.", 422)
    headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
    dict_rows = [dict(zip(headers, r)) for r in rows[1:]]
    return await _import_mapped_rows(repo, supplier_id, headers, dict_rows, "excel_import")


def parse_sql_inserts(sql_text: str) -> tuple[list[str], list[dict]]:
    """Parse simple SQL INSERT INTO tbl (col1, col2, ...) VALUES (...), (...) statements."""
    pattern = re.compile(
        r"insert\s+into\s+[`\"\w.]+\s*\(([^)]+)\)\s*values\s*(.+?);",
        re.IGNORECASE | re.DOTALL,
    )
    headers: list[str] = []
    parsed_rows: list[dict] = []
    for m in pattern.finditer(sql_text if sql_text.strip().endswith(";") else sql_text + ";"):
        cols = [c.strip().strip("`\" ") for c in m.group(1).split(",")]
        if not headers:
            headers = cols
        vals_block = m.group(2).strip()
        for tuple_match in re.finditer(r"\(([^)]+)\)", vals_block):
            parts = [p.strip().strip("'\" ") for p in tuple_match.group(1).split(",")]
            if len(parts) == len(cols):
                parsed_rows.append(dict(zip(cols, parts)))
    return headers, parsed_rows


async def import_sql(repo: Repo, supplier_id: str, sql_text: str) -> dict:
    headers, rows = parse_sql_inserts(sql_text)
    if not headers or not rows:
        raise AppError("invalid_sql", "No valid INSERT INTO ... VALUES (...) rows found.", 422)
    return await _import_mapped_rows(repo, supplier_id, headers, rows, "sql_import")
