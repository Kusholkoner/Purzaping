# Purzaping — Full Implementation, Configuration & Hosting Guide

## 1. Local Setup (FastAPI + SQLite + React/Vite)

### Prerequisites
- Python 3.12+ and Node.js 20+

### Backend Setup
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Recommended local `.env` defaults:
```env
APP_ENV=dev
AUTH_MODE=local
AUTH_SECRET=replace-with-a-long-random-string
ADMIN_API_KEY=replace-with-admin-key
DB_BACKEND=sqlite
SQLITE_DB_PATH=partsfinder.db
INITIAL_RADIUS_KM=5
MAX_RADIUS_KM=10
QUOTE_TTL_HOURS=24
DEFAULT_PARTIAL_PAYMENT_PCT=20
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

Seed car-parts & industrial spare-parts shops into SQLite (`partsfinder.db`):
```powershell
.\.venv\Scripts\python.exe -m scripts.seed_demo
```

Start the FastAPI backend:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

### Frontend Setup
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://127.0.0.1:8000` (configured in `frontend/vite.config.ts`).

---

## 2. Primary Messaging Setup: Meta WhatsApp Business Cloud API (Required for Automated WhatsApp)

Purzaping uses **Meta WhatsApp Business Cloud API** as the primary `MessagingProvider` (`MetaWhatsAppProvider` in `app/services/messaging.py`) for:
- **"Ask availability"** requests to shops
- **Quote received** notifications
- **Order status** updates (`Order Placed`, `Ready for Pickup` / `Out for Delivery`, `Completed`, `Cancelled`)
- Automated follow-ups when a supplier reply is missing details

### Step-by-Step Meta Setup
1. Go to [Meta for Developers](https://developers.facebook.com/) and create an **App** (type: **Business**), then add the **WhatsApp** product.
2. In **WhatsApp -> API Setup**:
   - Copy your **Phone Number ID** -> `WHATSAPP_PHONE_NUMBER_ID`.
   - Create a **System User** in Meta Business Settings with `whatsapp_business_messaging` and `whatsapp_business_management` permissions and generate a **Permanent Access Token** -> `WHATSAPP_TOKEN`.
3. In **App Settings -> Basic**, copy your **App Secret** -> `WHATSAPP_APP_SECRET` (used to verify `X-Hub-Signature-256` on webhooks).
4. Pick a random verification string -> `WHATSAPP_VERIFY_TOKEN`.
5. *(Recommended for business-initiated messages)* In Meta WhatsApp Manager, create and approve a **Utility Template** containing one body variable `{{1}}`, and set:
   ```env
   WHATSAPP_TEMPLATE_NAME=your_approved_template_name
   WHATSAPP_TEMPLATE_LANG=en
   ```
6. Configure the Meta Webhook (requires HTTPS — use `PUBLIC_BASE_URL` in production or `ngrok http 8000` locally):
   - **Callback URL**: `https://<your-backend-domain>/api/v1/webhooks/whatsapp`
   - **Verify Token**: must match `WHATSAPP_VERIFY_TOKEN`
   - **Subscribed Webhook Fields**: `messages`

Add to `.env`:
```env
WHATSAPP_TOKEN=EAA...
WHATSAPP_PHONE_NUMBER_ID=123456789012345
WHATSAPP_VERIFY_TOKEN=my-secret-verify-token
WHATSAPP_APP_SECRET=your_meta_app_secret
WHATSAPP_TEMPLATE_NAME=partsfinder_inquiry
WHATSAPP_TEMPLATE_LANG=en
```

---

## 3. Optional Fallback Messaging: Twilio WhatsApp (Optional / Disabled by Default)

Twilio is **not required** and is disabled by default (`ENABLE_TWILIO_FALLBACK=false`). Enable it **only** if Meta WhatsApp API is not yet approved or temporarily unavailable.

### Optional Twilio Steps
1. Set `ENABLE_TWILIO_FALLBACK=true` in `.env`.
2. In the [Twilio Console](https://console.twilio.com/), copy `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_WHATSAPP_NUMBER` (e.g., `whatsapp:+14155238886`).
3. Set `PUBLIC_BASE_URL=https://<your-backend-domain>`.
4. Configure Twilio Sandbox webhooks:
   - **Inbound**: `POST https://<your-backend-domain>/api/v1/twilio/webhook/inbound`
   - **Status**: `POST https://<your-backend-domain>/api/v1/twilio/webhook/status`
5. Record supplier opt-in via `POST /api/v1/twilio/consent` (or the Dealership Profile toggle).

---

## 4. Cashfree Payment Gateway Setup

Cashfree powers online full payments, configurable partial advance deposits (`DEFAULT_PARTIAL_PAYMENT_PCT`), order status checks, and cancellation refunds (`app/services/cashfree.py`).

### Step-by-Step Cashfree Setup
1. Sign up at [Cashfree Merchant Dashboard](https://merchant.cashfree.com/) and switch to **Sandbox** (for testing) or **Production**.
2. Go to **Developers -> API Keys** and copy:
   - **Client ID / App ID** -> `CASHFREE_CLIENT_ID`
   - **Client Secret** -> `CASHFREE_CLIENT_SECRET`
3. Set environment mode:
   ```env
   CASHFREE_ENV=sandbox          # sandbox | production
   DEFAULT_PARTIAL_PAYMENT_PCT=20
   ```
4. Under **Developers -> Webhooks**, add webhook endpoint:
   - **URL**: `https://<your-backend-domain>/api/v1/webhooks/cashfree`
   - **Events**: `PAYMENT_SUCCESS_WEBHOOK`
5. Cashfree Checkout JS v3 (`https://sdk.cashfree.com/js/v3/cashfree.js`) is loaded automatically in `UserWorkspace.tsx` during checkout, followed by server-side verification at `POST /api/v1/orders/{order_id}/cashfree/verify-status`.

---

## 5. Google Maps Platform Setup (Places, Routes & Maps JS)

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable:
   - **Places API (New)** (used to search nearby stores and look up missing phone numbers via `resolve_supplier_phone`)
   - **Routes API** (used for drive-time estimates)
   - **Maps JavaScript API** (used by `GoogleMapPanel.tsx`)
2. Set in `.env`:
   ```env
   GOOGLE_MAPS_API_KEY=AIza...
   ```
   *(Restrict the browser Maps JS key by HTTP referrer if using a separate `GOOGLE_MAPS_DEMO_KEY`.)*

---

## 6. Hosting & Deployment (Render Only: Backend + Static Site)

Both the FastAPI backend (`partsfinder-api`) and Vite frontend (`partsfinder-web`) are defined in `render.yaml` for 100% Render hosting. Deploy **the backend first, then update the frontend `VITE_API_BASE_URL`, then set `CORS_ORIGINS`** on the backend.

### A. Step 1 — Backend & Frontend Blueprint on Render (`render.yaml`)
This repo includes `Dockerfile`, `supabase_setup.sql`, and `render.yaml` (`plan: free`) configured to run statelessly against Supabase PostgreSQL (`DB_BACKEND=supabase`, no paid `/data` persistent disk required) with `${PORT:-8000}` binding:
1. Run `supabase_setup.sql` in your Supabase **SQL Editor** once to create/sync all tables, indexes, PostGIS RPCs, and RLS policies.
2. *(If migrating existing SQLite data)* Run `python scripts/migrate_sqlite_to_supabase.py` locally with `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` set.
3. Create a **Blueprint** on Render connected to the repository root (`render.yaml`). It provisions:
   - **`partsfinder-api`** (Docker Web Service)
   - **`partsfinder-web`** (Static Site in `frontend/`, `npm install && npm run build` -> `dist`, SPA rewrite `/* -> /index.html`)
4. When Render prompts for `sync: false` variables:
   - `SUPABASE_URL`: your Supabase project URL (`https://<project-ref>.supabase.co`).
   - `SUPABASE_SERVICE_KEY`: your Supabase `service_role` / secret key (backend only — never put on the frontend).
   - `CORS_ORIGINS`: temporarily enter `http://localhost:5173` (you will replace this with your live `partsfinder-web` Render URL in Step 3).
   - `VITE_API_BASE_URL` (on `partsfinder-web`): temporarily enter `https://partsfinder-api.onrender.com` (update to your actual `partsfinder-api` URL in Step 2).
   - `PUBLIC_BASE_URL`: your `partsfinder-api` Render URL (if left blank, `app/core/config.py` automatically falls back to `RENDER_EXTERNAL_URL`).
   - Optional integration keys (`CASHFREE_CLIENT_ID`, `CASHFREE_CLIENT_SECRET`, `GEMINI_API_KEY`, `SARVAM_API_KEY`, `GOOGLE_MAPS_API_KEY`) and `WHATSAPP_*` if enabled.
5. Wait for `https://<your-api>.onrender.com/health` to return `{"ok": true, "db_backend": "SupabaseRepo", "db_connected": true, ...}` and copy your exact `partsfinder-api` URL.

### B. Step 2 — Configure Frontend Static Site (`partsfinder-web`)
1. In Render -> `partsfinder-web` -> **Environment**, verify `VITE_API_BASE_URL` equals your exact `partsfinder-api` URL (`https://<your-api>.onrender.com`, no trailing slash).
2. If you updated `VITE_API_BASE_URL`, trigger **Manual Deploy** on `partsfinder-web` so Vite bakes it into `dist/`.
3. Copy your live `partsfinder-web` URL (e.g., `https://partsfinder-web.onrender.com`).

### C. Step 3 — Link Frontend Back to Backend (`CORS_ORIGINS`)
1. In Render -> `partsfinder-api` -> **Environment**, set `CORS_ORIGINS` to your exact `partsfinder-web` URL (e.g., `https://partsfinder-web.onrender.com`).
2. *(Optional for Render preview URLs)* Also set `CORS_ORIGIN_REGEX=https://.*\.onrender\.com` (see `.env.example`).
3. Save to trigger a backend redeploy and test login, search, and CSV export from your `partsfinder-web` URL.

---

## 7. KYC Verification & Admin Endpoints

- Dealerships submit GSTIN and shop license details in **Profile Management -> Business & KYC Verification** (`POST /api/v1/dealer/suppliers/{supplier_id}/kyc`).
- In production (`APP_ENV=prod`), KYC submissions enter `pending` status until an operator approves them via:
  ```bash
  curl -X POST https://<your-backend>/api/v1/suppliers/<supplier_id>/verify \
    -H "X-Admin-Key: <ADMIN_API_KEY>" \
    -H "Content-Type: application/json" \
    -d '{"approved": true, "badge": "Verified Shop"}'
  ```
- In local development (`APP_ENV=dev`), valid GSTIN + license submissions can be approved immediately.
