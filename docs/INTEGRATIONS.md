# Integrations Reference

## 1. MessagingProvider Abstraction (`app/services/messaging.py`)
- **`MetaWhatsAppProvider`** (Primary & Default): Uses Meta Graph API `v21.0` (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`) with `X-Hub-Signature-256` verification on `/api/v1/webhooks/whatsapp`.
- **`TwilioFallbackProvider`** (Optional Secondary): Disabled unless `ENABLE_TWILIO_FALLBACK=true`. Only triggered when Meta is unconfigured or fails and `ENABLE_TWILIO_FALLBACK=true`.
- **Click-to-Chat & In-App Notifications**: Direct `https://wa.me/...` links for per-shop messaging and persisted `notifications` records for quote arrivals and order status changes.

## 2. Database Layer (`app/core/db.py`)
- **`SqliteRepo`** (`DB_BACKEND=sqlite` or `auto` without Supabase): Thread-safe SQLite WAL persistence in `SQLITE_DB_PATH` (`partsfinder.db` by default).
- **`InMemoryRepo`** (`DB_BACKEND=memory`): Used for fast isolated `pytest` runs.
- **`SupabaseRepo`** (`DB_BACKEND=supabase`): Optional Postgres/PostGIS backend via `SUPABASE_URL` + `SUPABASE_SERVICE_KEY`.

## 3. Cashfree Payment Gateway (`app/services/cashfree.py`, `app/api/routes/cashfree.py`)
- Creates payment sessions for full or partial advance amounts (`payable_now_amount`).
- Verifies signed webhooks at `POST /api/v1/webhooks/cashfree` (`x-webhook-timestamp` + `x-webhook-signature`).
- Verifies order status server-side at `POST /api/v1/orders/{order_id}/cashfree/verify-status`.
- Initiates refunds via Cashfree `/orders/{order_id}/refunds` on policy-eligible cancellations (`POST /api/v1/orders/{order_id}/cancel`).

## 4. Google Maps Platform (`app/services/discovery/google.py`, `app/services/discovery/service.py`)
- `Places API (New)` discovers nearby auto/spare parts shops within 5 km (expandable to 10 km) and looks up missing shop phone numbers via `resolve_supplier_phone`.
- `Routes API` computes driving ETA for top results.
- `Maps JavaScript API` renders interactive shop markers in `GoogleMapPanel.tsx`.
