# Purzaping — Spare Parts Marketplace

Purzaping connects buyers searching for car parts and spare parts with nearby shops within a **5 km radius** (expandable to **10 km**), enabling instant WhatsApp availability checks, multi-item & multi-shop quote comparison, Cashfree checkout, pickup QR codes, and real-time order tracking.

## Tech Stack

- **Backend**: Python 3.12+, FastAPI, Uvicorn, Pydantic (`app/`)
- **Frontend**: React 19, TypeScript, Vite 6, Tailwind CSS v4 (`frontend/`)
- **Database**: Local persistent SQLite (`SqliteRepo`, `DB_BACKEND=auto` / `sqlite`) with optional Supabase/PostGIS (`DB_BACKEND=supabase`) or in-memory test backend (`DB_BACKEND=memory`)
- **Authentication**: Role-gated local password auth with HMAC-signed bearer tokens (`AUTH_MODE=local`, roles: `buyer` for Company User Dashboard and `supplier` for Dealership Dashboard), plus optional Supabase Auth (`AUTH_MODE=supabase`)
- **Messaging**: `MessagingService` (`app/services/messaging.py`) with **Meta WhatsApp Business Cloud API** as the primary provider, plus `wa.me` direct messaging and **optional** Twilio fallback (`ENABLE_TWILIO_FALLBACK=true`)
- **Payments**: Cashfree Payment Gateway (full online payment, configurable partial advance deposit, Cash on Pickup, and policy-based refunds)
- **Maps & Discovery**: Local SQLite inventory/supplier search + Google Maps Platform (`Places API (New)`, `Routes API`, `Maps JavaScript API`)

## Quick Start

```powershell
# 1. Backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env

# Optional: seed initial car-parts & spare-parts shops + starter accounts into SQLite (partsfinder.db)
.\.venv\Scripts\python.exe -m scripts.seed_demo

# Run tests & start backend
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

```powershell
# 2. Frontend (second terminal)
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.
If you ran `python -m scripts.seed_demo`, you can sign in with:
- **Company User**: `buyer@company.in` / `buyer123` (Find, Surplus, Profile)
- **Dealership**: `dealer@apexauto.in` / `dealer123` (Customer Management, Stock Management, Profile Management)

For full Meta WhatsApp Business API, optional Twilio fallback, Cashfree, Google Maps, and Render/Vercel hosting setup, see **[SETUP.md](SETUP.md)** and **[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md)**.
