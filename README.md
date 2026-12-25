# Twiggy Genie

[Live demo](https://twiggy-genie-gamma-taupe.vercel.app) · [MCP endpoint](https://twiggy-genie-gamma-taupe.vercel.app/mcp) (bearer token required)

An AI-powered Indian food-ordering assistant and authenticated Streamable HTTP MCP server built on FastAPI, FastMCP, Google Gemini (`google-genai`), and Groq (`groq`). Backed by all **120 restaurants** and **3,000 dishes** from the unmodified six-city dataset (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune).

**Deploy on Vercel** · Follow [VERCEL.md](VERCEL.md) to set up Supabase, migrate local data and verify the hosted MCP endpoint.

> Orders are simulated. PostgreSQL is selected by DATABASE_URL and SQLite remains available locally. No real payment or external delivery service is connected.

## Test login and guest access

**No shared password is needed.** Open the [live demo](https://twiggy-genie-gamma-taupe.vercel.app) in a fresh private window. On first load, the app calls `POST /api/eval/token` and stores the isolated guest token in the tab's session storage. The token expires after 24 hours.

1. Select the city at the top or **Edit**. Choose **Bengaluru**, **Vegetarian**, exclude **peanut**, and set a ₹500 budget. Leave the sample address in place and select **Save preferences**. Saving clears any existing cart and pending approval.
2. Send “Order something spicy under ₹300 that arrives in 30 minutes.” Check the tool activity, price, delivery estimate and cart preview.
3. Reply **yes** to place a simulated order, then open **Orders** to track it. To test the extra approval, start a fresh guest session in Chennai with a vegetarian profile and ask for ten paneer biryanis. A total above ₹2,000 requires a second confirmation.

**Account testing** is optional. Select **Sign in → New here? Create an account**, enter a unique test email and a password of 8–128 characters, then select **Create account**. Use those credentials in another private session to test sign-in. Guest orders stay with the guest account.

## Feature status

| Area | Status | What to expect |
|---|---|---|
| Commerce and MCP | Implemented | Six cities, 120 restaurants, 3,000 dishes and all eight required tools over authenticated Streamable HTTP |
| Chat and cart | Implemented | Streamed replies, tool activity, cart edits, previews and server-enforced checkout approvals |
| Safety | Implemented | Diet and allergen checks against catalogue labels, closed-restaurant checks and single-use approvals |
| Tracking and groups | Simulated orders | Five delivery stages over SSE, order history and invite links with host safety checks |
| Voice and languages | Partial | Speech input and read-aloud depend on browser support. Hinglish and Tanglish cover common phrases. |
| Hosted evaluation | 35/40 strict | Five requested meals were unavailable. See the [report](EVALUATION.md) for latency, provider usage and limitations. |

## AI usage log

| Phase | Tool | Contribution and verification |
|---|---|---|
| Development | ChatGPT / Codex | Generated and revised backend, MCP, UI, tests, documentation and deployment code. Automated checks covered order isolation, diet restrictions, approvals and provider failures. |
| Development | Google Antigravity | Assisted with the chat interface, Gemini and Groq integration, multilingual input and evaluation workflow. The original [live benchmark](evals/results_llm.json) recorded 13/40 strict passes. |
| Evaluation and fixes | ChatGPT / Codex | Investigated missed previews and refusals, added constrained dish ranking and reran all 40 cases on the hosted app. The [recorded run](evals/results_hybrid.json) keeps the original scoring criteria. |
| Runtime | Gemini and Groq | Rank compatible dishes or request MCP tools. The backend verifies selections and controls checkout. The hosted run used Gemini on 27 tasks, Groq on 5 and backend-only handling on 8. |

## Quick Start

### Windows (One-Click)
Double-click **`run.bat`**. It creates `.venv`, installs dependencies, copies `.env.example` to `.env` if missing, and starts the server at `http://127.0.0.1:8000`.

### Manual Setup (Windows PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env locally to add GEMINI_API_KEY and/or GROQ_API_KEY (optional)
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser. If no API keys are configured in `.env`, the app runs cleanly in **clearly labelled rule-based fallback mode**.

## Configuring API Keys (`.env`)

Never hardcode keys or paste them into frontend JavaScript. Create `.env` from [`.env.example`](.env.example) (`.env` is gitignored):

```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.1-flash-lite
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
LLM_PROVIDER=gemini
ENABLE_FALLBACK=true
```

- **Primary provider:** Google Gemini (`google-genai` SDK) with native function calling.
- **Secondary provider:** Groq (`groq` SDK) with native tool calling, automatically used on Gemini timeout/rate limit/outage when `GROQ_API_KEY` is set.
- **Fallback:** Deterministic multilingual rule-based parser used when `ENABLE_FALLBACK=true` and no LLM provider is available. The top status pill and each chat message honestly display the active engine and fallback reason.

## Connecting an External MCP Client (Cursor / MCP Inspector)

For the live demo, replace `http://127.0.0.1:8000` in both steps with `https://twiggy-genie-gamma-taupe.vercel.app`.

1. Start the server and obtain an isolated bearer token via the exact eval endpoint:

```powershell
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType application/json -Body $body).token
```

```sh
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

2. Add this to Cursor's MCP config (`.cursor/mcp.json`) or MCP Inspector:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer REPLACE_WITH_TOKEN"
      }
    }
  }
}
```

### Registered MCP Tools

| Tool | Required? | Purpose |
|---|---|---|
| `search_restaurants` | Required | Filter open restaurants & safe dishes by city, query, cuisine, diet, allergens, per-portion price, ETA, rating, spice (1–5) |
| `get_menu` | Required | List profile-compatible dishes and availability for a restaurant ID (e.g. `R001`) |
| `add_to_cart` | Required | Add portions (or swap atomically via `replace_dish_id`), single restaurant per cart, invalidates preview |
| `view_cart` | Required | Inspect cart lines, restaurant, ETA, budget status, address, and total |
| `preview_order` | Required | Generate a single-use, 5-minute `confirmation_id` bound to the exact cart snapshot |
| `place_order` | Required | Execute checkout only with valid `confirmation_id`; enforces double confirmation above ₹2,000 or budget |
| `track_order` | Required | Read simulated lifecycle stage (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) |
| `cancel_order` | Required | Cancel before `PREPARING` begins |
| `update_cart` | Extra | Set absolute quantity (`0` removes line) |
| `clear_cart` | Extra | Empty cart and invalidate pending preview |
| `order_history` | Extra | Return last 10 orders, most recent first |
| `get_recommendations` | Bonus | Time-of-day (IST) & order-history personalized safe picks |

## Verification & Evaluation

```powershell
# 1. Automated test suite (30 tests)
.venv\Scripts\python.exe -m unittest discover -s tests

# 2. Live MCP Streamable HTTP SDK client test (server must be running)
.venv\Scripts\python.exe tests/mcp_client.py http://127.0.0.1:8000

# 3. Run all 40 benchmark intents (set WORD_DELAY=0 on server for raw latency)
.venv\Scripts\python.exe evals/run.py http://127.0.0.1:8000 --out results_fallback.json
```

See **[EVALUATION.md](EVALUATION.md)** for full measured results, token/cost tracking columns, and failure explanations.

| Metric (Measured) | Result |
|---|---:|
| Automated tests (`unittest`) | **30/30 passed** |
| Official MCP SDK Streamable HTTP smoke test | **PASS (8/8 required tools)** |
| 40-intent benchmark (Fallback mode) | **35/40 (87.5%), 0 violations, 50.54 ms avg** |
| [Hosted hybrid benchmark](evals/results_hybrid.json) | **35/40 strict (87.5%), 0 measured violations**, 3.5 mean calls, 40,656.29 ms per task, estimated \$0.002553 total |
| Original live LLM baseline | **13/40 strict (32.5%), 0 violations, 1.82 avg tool calls, \$0.0262 total** — see [EVALUATION.md](EVALUATION.md) for breakdown |

The hosted run used Gemini for 27 requests, Groq for 5, local fallback for 0 and backend clarifications or refusals for 8. The five strict misses had no matching dish in the requested city. Genie left those carts empty and asked before any substitution. [Review the availability checks](EVALUATION.md#five-strict-misses).

## Deployment (Railway / Render)

1. Build and run with Docker (uses persistent `/state` volume for SQLite):
   ```sh
   docker build -t twiggy-genie .
   docker run --rm -p 8000:8000 -v twiggy-state:/state --env-file .env twiggy-genie
   ```
2. On **Railway** or **Render**:
   - Attach a persistent disk mounted at `/state`.
   - Set env vars: `TWIGGY_DB=/state/twiggy.db`, `ALLOWED_HOSTS=<your-service-hostname>`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_PROVIDER=gemini`, `ENABLE_FALLBACK=true`.
   - Use **one replica / one worker** with SQLite.
   - Health check path: `GET /api/health`.
   - Ensure reverse proxy disables response buffering for SSE (`/api/chat`, `/api/live/{order_id}`).

## Documentation
- [ARCHITECTURE.md](ARCHITECTURE.md) — Mermaid request flow, guardrails, MCP design, bonus features
- [EVALUATION.md](EVALUATION.md) — Measured 40-intent evaluation & test breakdown
- [`.env.example`](.env.example) — Environment variable template
