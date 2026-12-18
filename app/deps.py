"""Composition root. Tests override get_services() with in-memory fakes."""
from dataclasses import dataclass
from functools import lru_cache

from app.core.config import Settings, get_settings
from app.core.db import InMemoryRepo, Repo, SqliteRepo, SupabaseRepo
from app.services.agent import PartsFinderAgent
from app.services.cart import CartService
from app.services.communication import CommunicationService
from app.services.comparison import ComparisonService
from app.services.discovery.google import GooglePlacesClient, GoogleRoutesClient
from app.services.discovery.service import SupplierDiscovery
from app.services.llm import GeminiLLM
from app.services.media import MediaStore
from app.services.messaging import MessagingService
from app.services.orders import OrderService
from app.services.quotations import QuotationService
from app.services.sessions import SessionService
from app.services.twilio_whatsapp import TwilioWhatsAppClient
from app.services.whatsapp import WhatsAppCloudClient


@dataclass
class Services:
    settings: Settings
    repo: Repo
    sessions: SessionService
    llm: object
    discovery: SupplierDiscovery
    agent: PartsFinderAgent
    quotes: QuotationService
    comm: CommunicationService
    comparison: ComparisonService
    orders: OrderService
    media: MediaStore
    messaging: MessagingService
    cart: CartService = None  # initialized in build_services

    def __post_init__(self):
        if self.cart is None:
            self.cart = CartService(self.repo)


def _build_repo(settings: Settings) -> Repo:
    backend = (settings.db_backend or "auto").lower().strip()
    if backend == "memory":
        return InMemoryRepo(state_file=settings.local_state_file or None)
    if backend == "supabase":
        if not (settings.supabase_url and settings.supabase_service_key):
            raise RuntimeError(
                "DB_BACKEND=supabase requires both SUPABASE_URL and SUPABASE_SERVICE_KEY."
            )
        return SupabaseRepo(settings.supabase_url, settings.supabase_service_key)
    if backend == "sqlite":
        return SqliteRepo(db_path=settings.sqlite_db_path or "partsfinder.db")
    if backend == "auto":
        if settings.supabase_url and settings.supabase_service_key:
            return SupabaseRepo(settings.supabase_url, settings.supabase_service_key)
        if settings.app_env == "prod":
            raise RuntimeError(
                "Database misconfigured in production: configure SUPABASE_URL and SUPABASE_SERVICE_KEY or set DB_BACKEND=sqlite."
            )
        return SqliteRepo(db_path=settings.sqlite_db_path or "partsfinder.db")
    raise RuntimeError(f"Unsupported DB_BACKEND={settings.db_backend!r}")


def build_services(settings: Settings, repo: Repo | None = None, llm=None, places=None, routes=None,
                   cloud=None, twilio=None) -> Services:
    repo = repo or _build_repo(settings)
    llm = llm or GeminiLLM(settings)
    sessions = SessionService(repo)
    discovery = SupplierDiscovery(repo, places or GooglePlacesClient(settings), routes or GoogleRoutesClient(settings), settings)
    quotes = QuotationService(repo, sessions, llm)
    cloud_client = cloud or WhatsAppCloudClient(settings)
    twilio_client = twilio or TwilioWhatsAppClient(settings)
    messaging = MessagingService(repo, settings, cloud_client, twilio_client)
    comm = CommunicationService(repo, sessions, cloud_client, quotes, settings, twilio_client, messaging=messaging)
    return Services(settings, repo, sessions, llm, discovery,
                    PartsFinderAgent(repo, sessions, llm, discovery, settings), quotes, comm,
                    ComparisonService(repo, sessions, settings.max_radius_km), OrderService(repo, sessions, comm, messaging=messaging),
                    MediaStore(settings), messaging, CartService(repo))


@lru_cache
def get_services() -> Services:
    return build_services(get_settings())
