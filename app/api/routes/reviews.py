"""Supplier review system tied to completed orders & verified purchases (PDF Gap 9)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.core.security import User, get_current_user
from app.deps import Services, get_services

router = APIRouter(prefix="/api/v1", tags=["reviews"])
Svc = Depends(get_services)
Me = Depends(get_current_user)


class ReviewIn(BaseModel):
    supplier_id: str
    order_id: str | None = None
    session_id: str | None = None
    rating: int = Field(ge=1, le=5)
    stock_accuracy: int | None = Field(None, ge=1, le=5)
    comment: str | None = Field(None, max_length=600)


@router.post("/reviews", status_code=201)
async def create_review(b: ReviewIn, svc: Services = Svc, user: User = Me):
    sup = await svc.repo.get("suppliers", b.supplier_id)
    if not sup:
        raise AppError("supplier_not_found", "Supplier not found.", 404)
    verified_purchase = False
    if b.order_id:
        order = await svc.orders.get_owned(b.order_id, user.id)
        if order["supplier_id"] != b.supplier_id:
            raise AppError("order_mismatch", "Order does not belong to this supplier.", 409)
        verified_purchase = order["status"] in ("paid", "shipped", "delivered")
    rev = await svc.repo.insert("supplier_reviews", {
        "supplier_id": b.supplier_id,
        "order_id": b.order_id,
        "session_id": b.session_id,
        "user_id": user.id,
        "rating": b.rating,
        "stock_accuracy": b.stock_accuracy,
        "comment": b.comment,
        "verified_purchase": verified_purchase,
    })
    all_revs = await svc.repo.select("supplier_reviews", {"supplier_id": b.supplier_id})
    if all_revs and sup.get("source") == "registered":
        avg = round(sum(r["rating"] for r in all_revs) / len(all_revs), 1)
        await svc.repo.update("suppliers", b.supplier_id, {"rating": avg, "review_count": len(all_revs)})
    return {"status": "ok", "review": rev}


@router.get("/suppliers/{supplier_id}/reviews")
async def list_reviews(supplier_id: str, svc: Services = Svc):
    rows = await svc.repo.select("supplier_reviews", {"supplier_id": supplier_id}, order="created_at", desc=True)
    return {"status": "ok", "reviews": rows}
