# Purzaping API Quick Reference

Base: `http://localhost:8000/api/v1` · interactive docs at `/docs` · all responses `{"status":"ok"|"error", ...}`
Errors: `{"status":"error","error":{"code","message","details"}}`. Auth: `Authorization: Bearer <supabase token>`
(dev mode: none). Admin routes: `X-Admin-Key`.

## Typical flow
```bash
H='Content-Type: application/json'

# 1 text request (location is required before a search; the agent asks if missing)
curl -X POST $B/input/text -H "$H" -d '{"text":"I need 10 pieces of 6205 bearing urgently","location":{"lat":18.6298,"lng":73.7997}}'
#  → session_id, text (spoken-friendly), language, data{state, part_request, missing|suppliers[], warnings}

# 1b voice / image
curl -X POST $B/voice/converse -F file=@req.wav -F lat=18.6298 -F lng=73.7997      # STT → agent → TTS (audio_b64)
curl -X POST $B/input/image   -F file=@part.jpg -F lat=18.6298 -F lng=73.7997       # → requires_confirmation?
curl -X POST $B/agent/clarify -H "$H" -d '{"session_id":"…","confirm_identification":true}'
curl -X POST $B/agent/clarify -H "$H" -d '{"session_id":"…","answer_text":"quantity 10, model 6205-2RS"}'

# 2 choose suppliers (3–5 recommended, manual choices allowed) and message them
curl -X POST $B/communication/select -H "$H" -d '{"session_id":"…","supplier_ids":["…","…","…"]}'
curl -X POST $B/communication/send   -H "$H" -d '{"session_id":"…","mode":"twilio_sandbox","company_name":"XYZ Manufacturing","contact_phone":"9000011111"}'
#  or single-click ask shop + dealer alert:
curl -X POST $B/communication/ask-shop -H "$H" -d '{"session_id":"…","supplier_id":"…","mode":"twilio_sandbox","company_name":"XYZ Manufacturing","contact_phone":"9000011111"}'
#  or multi-item quote request bundled per shop:
curl -X POST $B/communication/quote-requests/batch -H "$H" -d '{"company_name":"XYZ Manufacturing","requests":[{"supplier_id":"…","items":[{"part_name":"Brake Pad","quantity":2},{"part_name":"Oil Filter","quantity":1}]}]}'
#  click_to_chat → whatsapp_link per supplier (status link_generated) → after the user taps send:
curl -X POST $B/communication/messages/{message_id}/confirm-sent
#  twilio_sandbox → status queued → sent → delivered → read   (GET /communication/{session_id}/status)

# 3 quotes: automatic via Cloud API webhook, or paste manually
curl -X POST $B/quotations -H "$H" -d '{"session_id":"…","selected_supplier_id":"…","raw_message":"In stock, SKF 6205, Rs 150 each, 12 months warranty, shipping Rs 200, 2 days"}'
#  → quotation{status complete|incomplete|declined, missing[], warnings[], evidence[]}, follow_up{whatsapp_link}

# 4 compare (weights optional: spec_match, price, quality, delivery, distance, reputation)
curl -X POST $B/comparison/generate -H "$H" -d '{"session_id":"…","weights":{"price":0.4}}'
#  → best_overall, cheapest_suitable, nearest_suitable, best_verified_quality (+why), items[] with scores & unavailable[]

# 5a collect locally
curl -X POST $B/sessions/{sid}/collection -H "$H" -d '{"quotation_id":"…"}'      # address, phone, maps_url, navigation_url
# 5b ship + pay
curl -X POST $B/orders -H "$H" -d '{"session_id":"…","quotation_id":"…","delivery_address":"Plot 5, MIDC Bhosari","idempotency_key":"uuid-1234"}'
#   409 shipping_details_missing → a follow-up message to the supplier is prepared
curl -X POST $B/orders/{id}/payment/instructions -H "$H" -d '{"payee_name":"Shree Bearing House","upi_id":"shree@upi"}'
curl -X POST $B/orders/{id}/payment -H "$H" -d '{"reference":"UTR123456","amount":1700}'   # a CLAIM, order stays unpaid
curl -X POST $B/orders/{id}/payment/verify -H "X-Admin-Key: …" -H "$H" -d '{"reference":"UTR123456","amount":1700}'   # → paid
curl -X POST $B/orders/{id}/shipment -H "X-Admin-Key: …" -H "$H" -d '{"carrier":"DTDC","tracking_number":"D123","status":"dispatched"}'
curl $B/orders/{id}/tracking
curl -X POST $B/sessions/{sid}/complete
```

## Endpoint index
| Method & path | Purpose |
|---|---|
| POST `/input/text` · `/input/audio` · `/input/image` | entry points (audio = STT → agent, image = vision → agent) |
| POST `/agent/process` · `/agent/clarify` · GET `/agent/session/{id}` | agent turn · answer a question · full resumable state |
| POST `/voice/stt` · `/voice/tts` · `/voice/converse` | speech-to-text · text-to-speech · full voice loop |
| POST `/suppliers/search` · GET `/suppliers/nearby` · GET `/suppliers/{id}` | discovery |
| POST `/suppliers` · `/suppliers/{id}/inventory/import` · `/suppliers/{id}/verify` | register · CSV stock import (owner/admin) · mark verified (admin) |
| GET `/maps/config` · GET `/maps/places/search` | Google Maps demo config & Places search returning `map.markers` |
| POST `/communication/select` · `/send` · `/ask-shop` · `/chat` · `/messages/{id}/confirm-sent` · GET `/{session_id}/status` | Twilio / Click-to-Chat / In-App workflow & dealer alert trigger |
| POST `/twilio/consent` · GET `/twilio/consent/{phone}` · POST `/twilio/webhook/inbound` · `/webhook/status` · `/retry/{id}` · `/test-send` · `/call-alert` | Twilio WhatsApp Sandbox consent, signed webhooks & call alerts |
| GET/POST `/webhooks/whatsapp` · POST `/webhooks/payment` | optional Meta WhatsApp & payment HMAC webhooks |
| POST `/quotations` · GET `/quotations/{session_id}` | quotes |
| POST `/comparison/generate` · GET `/comparison/{session_id}` | comparison |
| POST `/sessions/{id}/collection` · `/complete` · `/cancel` | collection path · end session |
| POST `/orders` · POST `/orders/direct` · GET `/orders/{id}` · POST `/orders/{id}/payment/instructions` · `/payment` · `/payment/verify`(admin) · `/shipment`(admin) · GET `/orders/{id}/tracking` | direct pickup/courier & shipment path |
| POST `/auth/register` · `/auth/login` · GET/PUT `/profile` · POST `/profile/locations` · GET `/profile/sessions` · `/profile/orders` | authentication & company profile |
| GET `/dealer/me` · PATCH `/dealer/suppliers/{id}` · CRUD `/dealer/.../inventory` · POST `.../import-excel` · POST `.../connectors/sync` · GET `/dealer/alerts` · POST `/dealer/alerts/{id}/respond` · GET `/dealer/suppliers/{id}/sales` · POST `.../ads` · GET `/dealer/ads/sponsored` | dealership hub (contacts, stock, Excel/SQL sync, alerts, sales, ads) |
| POST/GET `/selling/listings` · PATCH `/selling/listings/{id}` · POST `/selling/listings/{id}/inquire` · GET `/selling/my-inquiries` · POST `/selling/inquiries/{id}/status` | company surplus selling marketplace |
| POST `/reviews` · GET `/suppliers/{id}/reviews` | verified-purchase supplier reviews |
| POST `/demo/seed` | dev-only demo data seeding |

## Voice details
`POST /voice/stt` form fields: `file`, `session_id?`, `mode` (transcribe|codemix|translit|translate|verbatim),
`language_code` (default `unknown` = auto), `forward_to_agent`, `lat/lng`. Error codes: `empty_audio`,
`unsupported_format`, `audio_too_large`, `audio_too_long` (`fallback:"batch"`), `no_speech`, `provider_*`
(all include `fallback:"text_input"` so the site can switch to typing).
`POST /voice/tts` JSON: `text`, `language_code?`, `speaker?`, `response_format` json|audio. If TTS fails inside
`/voice/converse`, the text reply is still returned with `tts_error`.
