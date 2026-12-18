from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import auth_profile, cashfree, core, dealer, maps, marketplace, reviews, twilio, voice
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import RateLimitMiddleware, RequestIdMiddleware, setup_logging
from app.services.voice.audio_utils import AudioError

setup_logging()
log = logging.getLogger("app")
settings = get_settings()
if settings.app_env == "prod" and settings.auth_mode == "disabled":
    raise RuntimeError("AUTH_MODE=disabled is not allowed when APP_ENV=prod")


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    from app import deps
    provider = fastapi_app.dependency_overrides.get(deps.get_services) or deps.get_services
    svc = provider()
    if hasattr(svc.repo, "ping"):
        await svc.repo.ping()
    yield


app = FastAPI(title="Purzaping API", version="1.0.0", lifespan=lifespan)
app.add_middleware(RateLimitMiddleware, per_min=settings.rate_limit_per_min)
app.add_middleware(RequestIdMiddleware)
origins = [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()] if settings.cors_origins else []
if settings.app_env == "dev":
    for dev_o in ("http://localhost:3000", "http://localhost:5173", "http://127.0.0.1:5173", "http://127.0.0.1:3000"):
        if dev_o not in origins:
            origins.append(dev_o)
origin_regex = settings.cors_origin_regex.strip() or None
if origins or origin_regex:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
app.include_router(voice.router)
app.include_router(core.router)
app.include_router(maps.router)
app.include_router(twilio.router)
app.include_router(auth_profile.router)
app.include_router(dealer.router)
app.include_router(marketplace.router)
app.include_router(reviews.router)
app.include_router(cashfree.router)
app.add_exception_handler(AudioError, voice.audio_error_handler)


@app.exception_handler(AppError)
async def app_error(_: Request, exc: AppError):
    return JSONResponse(status_code=exc.status, content={
        "status": "error", "error": {"code": exc.code, "message": exc.message, "details": exc.details}})


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):
    log.exception("unhandled %s", type(exc).__name__)
    return JSONResponse(status_code=500, content={"status": "error", "error": {
        "code": "internal_error", "message": "Something went wrong."}})


@app.get("/health")
async def health(s: Settings = Depends(get_settings)):
    from app import deps
    meta_ok = bool(s.whatsapp_token and s.whatsapp_phone_number_id)
    svc = deps.get_services()
    db_backend = type(svc.repo).__name__
    if hasattr(svc.repo, "ping"):
        try:
            await svc.repo.ping()
        except Exception as exc:  # noqa: BLE001
            log.error("Health check DB ping failed (%s): %s", db_backend, exc)
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "env": s.app_env,
                    "auth_mode": s.auth_mode,
                    "db_backend": db_backend,
                    "db_connected": False,
                    "error": "Database connection check failed.",
                },
            )
    return {
        "ok": True,
        "env": s.app_env,
        "auth_mode": s.auth_mode,
        "db_backend": db_backend,
        "db_connected": True,
        "messaging_ready": meta_ok,
        "payments_ready": bool(s.cashfree_client_id and s.cashfree_client_secret),
        "payment_mode": s.payment_mode,
        "search_radius_km": s.initial_radius_km,
        "max_radius_km": s.max_radius_km,
    }
