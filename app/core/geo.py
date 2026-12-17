import math
import re


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def norm_model(s: str | None) -> str:
    """'6205-2RS' / '6205 2rs' -> '62052RS'. Makes messy stock records comparable."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def norm_phone(s: str | None, default_cc: str = "91") -> str | None:
    """Digits-only international form for WhatsApp (no '+'). None if unusable."""
    d = re.sub(r"\D", "", s or "")
    if len(d) == 10:
        return default_cc + d
    if len(d) == 11 and d.startswith("0"):
        return default_cc + d[1:]
    if 11 <= len(d) <= 15:
        return d
    return None


def phone_key(s: str | None) -> str | None:
    d = re.sub(r"\D", "", s or "")
    return d[-10:] if len(d) >= 10 else None


def norm_name(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


_NOISE = {"car", "auto", "vehicle", "spare", "spares", "part", "parts", "item", "unit", "units", "pcs", "piece", "pieces", "need", "want", "for", "urgent"}


def _stem(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and tok[-3] in "sxz":
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _tokens(s: str, drop_noise: bool = False) -> set[str]:
    toks = {_stem(t) for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(t) >= 2}
    if drop_noise:
        filtered = toks - _NOISE
        if filtered:
            return filtered
    return toks


def match_type(req_model_norm: str, req_name: str, inv_model_norm: str, inv_name: str,
               inv_manufacturer: str | None = None, inv_category: str | None = None) -> str | None:
    """'exact' | 'similar' | None. Tolerant of plurals, messy model numbers, brands & car/spare queries."""
    if req_model_norm and inv_model_norm:
        if req_model_norm == inv_model_norm:
            return "exact"
        if len(inv_model_norm) >= 3 and len(req_model_norm) >= 3 and (
            inv_model_norm.startswith(req_model_norm) or req_model_norm.startswith(inv_model_norm)
        ):
            return "similar"
    req_raw = (req_name or "").lower().strip()
    inv_hay = " ".join(x for x in (inv_name, inv_manufacturer or "", inv_category or "") if x).lower()
    if req_raw and inv_hay and (req_raw in inv_hay or inv_hay in req_raw):
        return "exact" if req_raw == (inv_name or "").lower().strip() else "similar"
    a = _tokens(req_name, drop_noise=True)
    b = _tokens(inv_hay, drop_noise=False)
    if a and b:
        overlap = len(a & b)
        if overlap == len(a) and overlap >= 1:
            return "similar"
        if overlap / min(len(a), len(b)) >= 0.5:
            return "similar"
    # Broad category intent ("car parts", "auto parts") matches items categorized/named for auto/car parts
    req_all = _tokens(req_name, drop_noise=False)
    if req_all & {"car", "auto", "vehicle", "spare", "part"} and (
        "auto" in (inv_category or "").lower() or "car" in (inv_category or "").lower() or "car" in inv_hay
    ):
        return "similar"
    return None
