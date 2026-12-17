"""Session lifecycle: persisted state machine + event log (survives restarts)."""
import logging
from enum import Enum

from app.core.db import Repo, now_iso
from app.core.errors import AppError

log = logging.getLogger("sessions")


class State(str, Enum):
    CREATED = "CREATED"
    INPUT_RECEIVED = "INPUT_RECEIVED"
    PART_IDENTIFIED = "PART_IDENTIFIED"
    WAITING_FOR_CLARIFICATION = "WAITING_FOR_CLARIFICATION"
    SEARCHING_SUPPLIERS = "SEARCHING_SUPPLIERS"
    SUPPLIERS_FOUND = "SUPPLIERS_FOUND"
    WAITING_FOR_SELECTION = "WAITING_FOR_SELECTION"
    MESSAGES_PENDING = "MESSAGES_PENDING"
    WAITING_FOR_QUOTES = "WAITING_FOR_QUOTES"
    COMPARISON_READY = "COMPARISON_READY"
    WAITING_FOR_PURCHASE_DECISION = "WAITING_FOR_PURCHASE_DECISION"
    COLLECTION_SELECTED = "COLLECTION_SELECTED"
    SHIPMENT_SELECTED = "SHIPMENT_SELECTED"
    ORDER_CREATED = "ORDER_CREATED"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    SHIPMENT_TRACKING = "SHIPMENT_TRACKING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


S = State
TERMINAL = {S.COMPLETED, S.CANCELLED}
_ALLOWED = {
    S.CREATED: {S.INPUT_RECEIVED},
    S.INPUT_RECEIVED: {S.PART_IDENTIFIED, S.WAITING_FOR_CLARIFICATION},
    S.PART_IDENTIFIED: {S.WAITING_FOR_CLARIFICATION, S.SEARCHING_SUPPLIERS, S.INPUT_RECEIVED},
    S.WAITING_FOR_CLARIFICATION: {S.INPUT_RECEIVED, S.PART_IDENTIFIED, S.SEARCHING_SUPPLIERS},
    S.SEARCHING_SUPPLIERS: {S.SUPPLIERS_FOUND, S.WAITING_FOR_CLARIFICATION},
    S.SUPPLIERS_FOUND: {S.WAITING_FOR_SELECTION},
    S.WAITING_FOR_SELECTION: {S.MESSAGES_PENDING, S.INPUT_RECEIVED, S.SEARCHING_SUPPLIERS},
    S.MESSAGES_PENDING: {S.WAITING_FOR_QUOTES, S.WAITING_FOR_SELECTION},
    S.WAITING_FOR_QUOTES: {S.COMPARISON_READY, S.MESSAGES_PENDING, S.WAITING_FOR_SELECTION},
    S.COMPARISON_READY: {S.WAITING_FOR_PURCHASE_DECISION, S.WAITING_FOR_QUOTES, S.WAITING_FOR_SELECTION},
    S.WAITING_FOR_PURCHASE_DECISION: {S.COLLECTION_SELECTED, S.SHIPMENT_SELECTED, S.COMPARISON_READY},
    S.COLLECTION_SELECTED: {S.WAITING_FOR_PURCHASE_DECISION, S.SHIPMENT_SELECTED},
    S.SHIPMENT_SELECTED: {S.ORDER_CREATED, S.WAITING_FOR_PURCHASE_DECISION, S.COLLECTION_SELECTED},
    S.ORDER_CREATED: {S.PAYMENT_PENDING},
    S.PAYMENT_PENDING: {S.SHIPMENT_TRACKING},
    S.SHIPMENT_TRACKING: set(),
}


class SessionService:
    def __init__(self, repo: Repo):
        self.repo = repo

    async def create(self, user_id: str, language: str, lat: float | None, lng: float | None,
                     input_method: str) -> dict:
        s = await self.repo.insert("search_sessions", {
            "user_id": user_id, "state": S.CREATED.value, "language": language, "lat": lat, "lng": lng,
            "input_method": input_method, "part_request": {}, "asked_fields": []})
        await self.log(s["id"], "session_created", {"input_method": input_method})
        return s

    async def get_owned(self, session_id: str, user_id: str) -> dict:
        s = await self.repo.get("search_sessions", session_id)
        if not s:
            raise AppError("session_not_found", "Session not found.", 404)
        if s["user_id"] != user_id:
            raise AppError("forbidden", "You do not have access to this session.", 403)
        return s

    async def log(self, session_id: str, type_: str, payload: dict | None = None):
        await self.repo.insert("agent_events", {"session_id": session_id, "type": type_, "payload": payload or {}})

    async def transition(self, session_id: str, new: State, **patch) -> bool:
        """Lenient: an illegal move is logged and ignored (returns False) rather than crashing a flow."""
        s = await self.repo.get("search_sessions", session_id)
        cur = State(s["state"])
        if cur == new:
            ok = True
        elif cur in TERMINAL:
            ok = False
        elif new in TERMINAL:
            ok = True            # the user can end a session from any state
        else:
            ok = new in _ALLOWED.get(cur, set())
        body = dict(patch)
        if ok and cur != new:
            body["state"] = new.value
            if new in TERMINAL:
                body["completed_at"] = now_iso()
            await self.log(session_id, "state_changed", {"from": cur.value, "to": new.value})
        elif not ok:
            log.warning("illegal transition %s -> %s ignored", cur.value, new.value)
            await self.log(session_id, "illegal_transition", {"from": cur.value, "to": new.value})
        if body:
            await self.repo.update("search_sessions", session_id, body)
        return ok

    async def snapshot(self, session_id: str) -> dict:
        """Everything needed to resume a session after an interruption."""
        r = self.repo
        f = {"session_id": session_id}
        orders = await r.select("orders", f)
        return {
            "session": await r.get("search_sessions", session_id),
            "requests": await r.select("user_requests", f, order="created_at"),
            "identified_parts": await r.select("identified_parts", f, order="created_at"),
            "supplier_results": await r.select("supplier_search_results", f, order="rank"),
            "selected_suppliers": await r.select("selected_suppliers", f),
            "messages": await r.select("whatsapp_messages", f, order="created_at"),
            "quotations": await r.select("supplier_quotations", f),
            "comparison": (await r.select("comparison_results", f, order="created_at", desc=True, limit=1) or [None])[0],
            "orders": orders,
            "events": await r.select("agent_events", f, order="created_at"),
        }
