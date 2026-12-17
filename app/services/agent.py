"""PartsFinderAgent: orchestrates tools (parser, vision, discovery) over a persisted session.
It never invents specs or availability: it only reports what the tools returned."""
import logging

from app.core.config import SUPPORTED_TTS_LANGUAGES, Settings
from app.core.db import Repo
from app.core.errors import AppError
from app.schemas import IdentifiedPart, PartRequest
from app.services.discovery.service import SupplierDiscovery, build_map_payload
from app.services.llm import LLM
from app.services.part_parser import QUESTIONS, missing_fields, parse_part_request
from app.services.sessions import SessionService, State
from app.services.vision import identify_part
from app.services.voice.pipeline import AgentReply

log = logging.getLogger("agent")
_SCRIPTS = [("hi-IN", 0x0900, 0x097F), ("bn-IN", 0x0980, 0x09FF), ("pa-IN", 0x0A00, 0x0A7F),
            ("gu-IN", 0x0A80, 0x0AFF), ("od-IN", 0x0B00, 0x0B7F), ("ta-IN", 0x0B80, 0x0BFF),
            ("te-IN", 0x0C00, 0x0C7F), ("kn-IN", 0x0C80, 0x0CFF), ("ml-IN", 0x0D00, 0x0D7F)]
_MR = {"आहे", "आहेत", "मला", "तुम्ही", "नाही", "पाहिजे", "हवे", "हवा"}


def detect_language(text: str, default: str = "en-IN") -> str:
    counts = {}
    for ch in text:
        for code, lo, hi in _SCRIPTS:
            if lo <= ord(ch) <= hi:
                counts[code] = counts.get(code, 0) + 1
    if not counts:
        return default
    best = max(counts, key=counts.get)
    if best == "hi-IN" and ("\u0933" in text or _MR & set(text.split())):
        return "mr-IN"
    return best


class PartsFinderAgent:
    def __init__(self, repo: Repo, sessions: SessionService, llm: LLM, discovery: SupplierDiscovery, settings: Settings):
        self.repo, self.sessions, self.llm, self.discovery, self.s = repo, sessions, llm, discovery, settings

    # ---- helpers -----------------------------------------------------------
    async def _session(self, session_id, user_id, language, location, input_method) -> dict:
        if not user_id:
            raise AppError("unauthenticated", "A user is required.", 401)
        if session_id:
            s = await self.sessions.get_owned(session_id, user_id)
            patch = {}
            if location:
                patch.update(lat=location[0], lng=location[1])
            if language and language != s["language"]:
                patch["language"] = language
            return await self.repo.update("search_sessions", s["id"], patch) if patch else s
        return await self.sessions.create(user_id, language or "en-IN",
                                          location[0] if location else None, location[1] if location else None, input_method)

    async def _localize(self, text: str, lang: str) -> tuple[str, str]:
        if lang in (None, "en-IN", "en") or lang not in SUPPORTED_TTS_LANGUAGES:
            return text, "en-IN"
        try:
            out = await self.llm.text(f"Translate into the language with code {lang}. Keep numbers, part numbers, "
                                      f"brand and shop names unchanged. Output only the translation.\n\n{text}")
            return (out or text), (lang if out else "en-IN")
        except Exception as exc:  # noqa: BLE001
            log.warning("localize failed: %s", type(exc).__name__)
            return text, "en-IN"

    async def _reply(self, session: dict, text: str, data: dict) -> AgentReply:
        s = await self.repo.get("search_sessions", session["id"])
        spoken, lang = await self._localize(text, s["language"])
        data = {"state": s["state"], "part_request": s["part_request"], "text_en": text, **data}
        await self.sessions.log(s["id"], "agent_reply", {"state": s["state"]})
        return AgentReply(text=spoken, session_id=s["id"], language=lang, data=data)

    async def _advance(self, session: dict, req: PartRequest, prefix: str = "") -> AgentReply:
        """Persist the request, then ask the next question or run the search."""
        sid = session["id"]
        session = await self.repo.update("search_sessions", sid, {"part_request": req.model_dump()})
        await self.sessions.transition(sid, State.INPUT_RECEIVED)
        if req.part_name:
            await self.sessions.transition(sid, State.PART_IDENTIFIED)
        has_loc = session.get("lat") is not None and session.get("lng") is not None
        asked = list(session.get("asked_fields") or [])
        pending = [m for m in missing_fields(req, has_loc) if not (m == "identification" and m in asked)]
        if pending:
            first = pending[0]
            if first == "identification":
                await self.repo.update("search_sessions", sid, {"asked_fields": asked + [first]})
            await self.sessions.transition(sid, State.WAITING_FOR_CLARIFICATION)
            known = f"Understood: {req.part_name}. " if req.part_name else ""
            return await self._reply(session, f"{prefix}{known}{QUESTIONS[first]}".strip(),
                                     {"missing": pending, "question": QUESTIONS[first]})
        return await self._search(session, req, prefix)

    async def _search(self, session: dict, req: PartRequest, prefix: str = "", radius_km: float | None = None) -> AgentReply:
        sid = session["id"]
        await self.sessions.transition(sid, State.SEARCHING_SUPPLIERS)
        recs, warnings, used = await self.discovery.search(sid, req, session["lat"], session["lng"], radius_km)
        await self.repo.update("search_sessions", sid, {"radius_km": used})
        if not recs:
            await self.sessions.transition(sid, State.WAITING_FOR_CLARIFICATION)
            return await self._reply(
                session,
                f"{prefix}No matching shops found within {used:g} km for {req.part_name}. "
                + ("Try expanding the radius to 10 km or adjusting your search." if used < self.s.max_radius_km else "Try changing the part name or model number."),
                {
                    "suppliers": [],
                    "warnings": warnings,
                    "radius_km": used,
                    "max_radius_km": self.s.max_radius_km,
                    "can_expand_radius": used < self.s.max_radius_km,
                    "map": build_map_payload([], session["lat"], session["lng"], used),
                },
            )
        await self.sessions.transition(sid, State.SUPPLIERS_FOUND)
        await self.sessions.transition(sid, State.WAITING_FOR_SELECTION)
        lines = []
        for r in recs[:3]:
            stock = {"verified_stock_listing": "lists this item in its registry",
                     "similar_item_listed": "lists a similar item", "unconfirmed": "stock not confirmed"}[r.inventory_status]
            lines.append(f"{r.name}, {r.distance_m / 1000:.1f} kilometres away, {stock}.")
        text = (f"{prefix}I found {len(recs)} suppliers within {used:g} kilometres for {req.part_name}. "
                + " ".join(lines) + " Please choose suppliers to request quotations or view on the map.")
        connected = [r.supplier_id for r in recs if r.inventory_status in ("verified_stock_listing", "similar_item_listed")]
        return await self._reply(session, text, {
            "suppliers": [r.model_dump() for r in recs],
            "connected_warehouse_ids": connected,
            "map": build_map_payload(recs, session["lat"], session["lng"], used),
            "warnings": warnings,
            "radius_km": used,
            "max_radius_km": self.s.max_radius_km,
            "can_expand_radius": used < self.s.max_radius_km,
        })

    # ---- public entry points ---------------------------------------------------
    async def handle_text(self, *, session_id=None, text: str, language_code=None, input_method="text",
                          user_id=None, location=None) -> AgentReply:
        lang = language_code if language_code and language_code not in ("unknown", "auto") else detect_language(text)
        session = await self._session(session_id, user_id, lang, location, input_method)
        await self.repo.insert("user_requests", {"session_id": session["id"], "input_method": input_method,
                                                 "raw_text": text, "language": lang})
        existing = PartRequest(**session["part_request"]) if session["part_request"] else None
        new = await parse_part_request(self.llm, text, existing, input_method)
        if not new.part_name and text.strip():
            new = new.merged(PartRequest(part_name=text.strip()[:120], input_method=input_method))
        req = existing.merged(new) if existing else new
        return await self._advance(session, req)

    async def handle_image(self, *, user_id: str, session_id: str | None, image: bytes, mime: str,
                           media_id: str | None, hint: str | None, language_code: str | None,
                           location: tuple[float, float] | None) -> AgentReply:
        session = await self._session(session_id, user_id, language_code, location, "image")
        part = await identify_part(self.llm, image, mime, hint)
        await self.repo.insert("identified_parts", {
            "session_id": session["id"], "media_id": media_id, "result": part.model_dump(),
            "confidence": part.confidence, "requires_confirmation": part.requires_confirmation})
        existing = PartRequest(**session["part_request"]) if session["part_request"] else PartRequest()
        # Visual characteristics are merged immediately; a model number only when it is legibly printed + confident.
        seen = PartRequest(part_name=part.component_name, category=part.category, specifications=part.specifications,
                           model_number=part.possible_model if not part.requires_confirmation else None,
                           input_method="image")
        req = existing.merged(seen)
        if part.requires_confirmation:
            sid = session["id"]
            await self.repo.update("search_sessions", sid, {"part_request": req.model_dump()})
            await self.sessions.transition(sid, State.INPUT_RECEIVED)
            await self.sessions.transition(sid, State.WAITING_FOR_CLARIFICATION)
            guess = (f" It may be model {part.possible_model}, but I cannot confirm that from the photo."
                     if part.possible_model else "")
            q = (f"This looks like a {part.component_name or 'component I cannot name'}"
                 f" ({int(part.confidence * 100)} percent confident).{guess} Is that right? "
                 "Please confirm, or tell me the exact model number.")
            return await self._reply(session, q, {"identified_part": part.model_dump(),
                                                  "requires_confirmation": True, "question": q})
        return await self._advance(session, req, f"I identified this as {part.component_name}. ")

    async def clarify(self, *, user_id: str, session_id: str, answer_text: str | None,
                      confirm_identification: bool | None, language_code: str | None,
                      location: tuple[float, float] | None) -> AgentReply:
        session = await self._session(session_id, user_id, language_code, location, "text")
        req = PartRequest(**session["part_request"]) if session["part_request"] else PartRequest()
        if confirm_identification is not None:
            rows = await self.repo.select("identified_parts", {"session_id": session["id"]}, order="created_at", desc=True, limit=1)
            if not rows:
                raise AppError("nothing_to_confirm", "No image identification to confirm.", 409)
            part = IdentifiedPart(**rows[0]["result"])
            await self.repo.update("identified_parts", rows[0]["id"], {"confirmed": confirm_identification})
            if confirm_identification and part.possible_model:
                req = req.merged(PartRequest(model_number=part.possible_model))
            elif not confirm_identification and not answer_text:
                return await self._reply(session, "Okay. Please tell me the correct component or model number.",
                                         {"question": "correct_identification"})
        if answer_text:
            await self.repo.insert("user_requests", {"session_id": session["id"], "input_method": "text", "raw_text": answer_text})
            req = req.merged(await parse_part_request(self.llm, answer_text, req, "text"))
        elif confirm_identification is None and location is None:
            raise AppError("empty_answer", "Provide answer_text, confirm_identification or a location.", 422)
        return await self._advance(session, req)

    async def search_again(self, *, user_id: str, session_id: str, radius_km: float | None) -> AgentReply:
        session = await self.sessions.get_owned(session_id, user_id)
        if session.get("lat") is None or not session["part_request"].get("part_name"):
            raise AppError("incomplete_request", "Part and location are required before searching.", 409)
        await self.sessions.transition(session["id"], State.WAITING_FOR_SELECTION) if session["state"] == State.SUPPLIERS_FOUND.value else None
        return await self._search(session, PartRequest(**session["part_request"]), radius_km=radius_km)
