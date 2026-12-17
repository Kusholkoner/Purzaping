from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Location(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class PartRequest(BaseModel):
    part_name: str | None = None
    category: str | None = None
    manufacturer: str | None = None
    model_number: str | None = None
    specifications: dict[str, str] = {}
    dimensions: str | None = None
    quantity: int | None = Field(default=None, ge=1)
    condition: Literal["new", "used", "any"] = "any"
    urgency: Literal["critical", "high", "normal"] = "normal"
    max_budget: float | None = Field(default=None, ge=0)
    input_method: Literal["text", "voice", "image"] = "text"

    @field_validator("specifications", mode="before")
    @classmethod
    def _stringify(cls, v):
        if not isinstance(v, dict):
            return {}
        return {str(k): str(x) for k, x in (v or {}).items() if x not in (None, "")}

    def merged(self, new: "PartRequest") -> "PartRequest":
        """Newly stated values override; unstated ones are preserved across turns."""
        data = self.model_dump()
        for k, v in new.model_dump().items():
            if k == "specifications":
                data[k] = {**data[k], **v}
            elif k in ("condition", "urgency"):
                if v != PartRequest.model_fields[k].default:
                    data[k] = v
            elif k == "input_method":
                data[k] = v
            elif v is not None:
                data[k] = v
        return PartRequest(**data)


class IdentifiedPart(BaseModel):
    component_name: str | None = None
    category: str | None = None
    visible_markings: list[str] = []
    possible_model: str | None = None        # a guess or a read marking; never trusted alone
    model_visible_in_image: bool = False
    specifications: dict[str, str] = {}
    confidence: float = Field(default=0.0, ge=0, le=1)
    notes: str | None = None
    requires_confirmation: bool = True

    @field_validator("specifications", mode="before")
    @classmethod
    def _stringify(cls, v):
        return {str(k): str(x) for k, x in (v or {}).items() if x not in (None, "")}


class Recommendation(BaseModel):
    result_id: str | None = None
    supplier_id: str
    name: str
    address: str | None = None
    phone: str | None = None
    phone_available: bool = False
    lat: float
    lng: float
    rating: float | None = None            # Google/registry rating - reputation only, NOT quality proof
    review_count: int | None = None
    distance_m: float
    travel_time_s: int | None = None
    travel_distance_m: int | None = None
    source: Literal["registered", "google_maps", "both"]
    verified_supplier: bool
    kyc_status: str = "unverified"
    verification_badge: str | None = None
    inventory_status: Literal["verified_stock_listing", "similar_item_listed", "unconfirmed"]
    stock_status: Literal["registry_listed", "unconfirmed"]   # never "confirmed" until supplier replies
    inventory: list[dict[str, Any]] = []
    contact_status: Literal["not_contacted", "contacted", "quoted", "declined"] = "not_contacted"
    maps_url: str | None = None
    directions_url: str | None = None
    ask_confirmation_prompt: str | None = None
    offers_delivery: bool = True
    default_delivery_fee: float | None = None
    pickup_window_text: str | None = None
    accepts_cash_on_pickup: bool = True
    partial_payment_pct: float | None = None
    cancellation_policy: str | None = None
    is_sponsored: bool = False
    ad_headline: str | None = None
    relevance: float = 0.0
    rank: int = 0


class Quotation(BaseModel):
    availability: Literal["in_stock", "partial", "out_of_stock", "unknown"] = "unknown"
    stock_quantity: int | None = Field(default=None, ge=0)
    unit_price: float | None = Field(default=None, ge=0)
    total_price: float | None = Field(default=None, ge=0)
    currency: str = "INR"
    brand: str | None = None
    condition: str | None = None
    warranty_months: float | None = Field(default=None, ge=0)
    warranty_text: str | None = None
    shipping_cost: float | None = Field(default=None, ge=0)
    delivery_days: float | None = Field(default=None, ge=0)
    delivery_text: str | None = None
    pickup_window: str | None = None
    ttl_hours: int | None = Field(default=None, ge=1, le=72)
    supplier_phone: str | None = None
    notes: str | None = None
    spec_match: Literal["exact", "similar", "mismatch", "unknown"] = "unknown"
    declined: bool = False

import logging
from pydantic import ValidationError

_log = logging.getLogger("schemas")
_STR_FIELDS = {"part_name", "category", "manufacturer", "model_number", "dimensions",
               "component_name", "possible_model", "notes"}
_LOWER_FIELDS = {"condition", "urgency", "input_method"}


def build_lenient(cls, data: dict):
    """Build a model from untrusted LLM JSON. Bad fields are dropped (stay null) instead of crashing."""
    clean: dict = {}
    for k, v in (data or {}).items():
        if k not in cls.model_fields or v is None or v == "":
            continue
        if k in _STR_FIELDS and isinstance(v, (int, float)):
            v = str(v)
        if k in _LOWER_FIELDS and isinstance(v, str):
            v = v.strip().lower()
        if k == "confidence" and isinstance(v, (int, float)) and v > 1:
            v = v / 100.0                      # model returned a percentage
        try:
            cls(**{**clean, k: v})
            clean[k] = v
        except ValidationError:
            _log.warning("dropped invalid LLM field %s", k)
    return cls(**clean)

