# Architecture and Walkthrough

## Request Flow

```mermaid
flowchart TD
  W[Browser UI] -->|Bearer + SSE| H[FastAPI app/main.py]
  C[External MCP Client / Cursor / Inspector] -->|Streamable HTTP /mcp| H
  H -->|POST /api/chat| O[Orchestrator app/genie.py]
  O -->|Single constrained meal| B[Filtered shortlist]
  B -->|Rank up to 10 dishes| P
  B -->|Search, add and preview| T
  O -->|General conversation| A[LLM Agent app/agent.py]
  A -->|google-genai / groq SDK| P[app/providers/]
  A -->|Timeout / 429 / No Keys| F[Deterministic Fallback Parser]
  O -->|No Keys| F
  A -->|Guardrails| G[app/guardrails.py]
  A -->|mcp.call_tool| T[FastMCP Registry app/commerce.py]
  F -->|mcp.call_tool| T
  H -->|REST or /mcp| T
  T --> R[Read-Only Catalogue<br/>120 restaurants, 3,000 dishes<br/>descriptions stripped]
  T --> S[(PostgreSQL or local SQLite)]
  H -->|Auth, Profiles, Messages, Groups| S
```

## Key Architectural Decisions

### 1. Single Shared FastMCP Tool Registry
The browser UI, REST tool endpoint (`POST /api/tools/{name}`), Genie LLM agent, deterministic fallback parser, and external Streamable HTTP MCP clients (`/mcp`) all execute against the **exact same FastMCP registry** in `app/commerce.py`. No duplicate or mocked tool layer exists.

Registered MCP tools:
1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `update_cart`
5. `view_cart`
6. `preview_order`
7. `place_order`
8. `track_order`
9. `cancel_order`
10. `order_history`
11. `get_recommendations` (bonus: time-of-day + order history aware)
12. `clear_cart` (utility)

### 2. Meal selection and provider failover

For an empty cart with no pending chat state, `guided_request` recognizes single meal requests, including dietary constraints, portions and time limits. The server calls `search_restaurants` with typed filters, converts the total cap to a per-portion cap and prefers options within the saved budget. The model receives up to ten candidates and selects one ID. Code checks membership and rejects unexpected tool calls before any write. When a model returns an invalid ID, the next configured provider can try before the server falls back to a local ranking.

The server uses `add_to_cart` and `preview_order` to generate the actual price, ETA, quantity, address and approval prompt. If a search has no match, the model can rank alternatives for display only. The user must actively request a substitution. A vague meal, an edit without a cart or an unknown restaurant can trigger a clarification without a model call. The general tool loop still handles complex turns and follow-ups. Checkout runs in server code.


- Primary: Google Gemini (`google-genai` official SDK, configurable `GEMINI_MODEL`, default `gemini-3.1-flash-lite`).
- Secondary: Groq (`groq` official SDK, configurable `GROQ_MODEL`, default `openai/gpt-oss-120b`).
- Failover order: Primary → Secondary (if configured & `ENABLE_FALLBACK=true`) → Deterministic rule-based parser (if `ENABLE_FALLBACK=true`).
- Every chat turn emits an SSE `meta` event identifying `provider`, `model`, `fallback`, `fallback_reason`, `usage` (input/output tokens), and estimated `cost_usd`. The UI displays this status honestly in both the top bar pill and per-message metadata.
- Compact tool results (`_compact_tool_result`) limit token bloat when returning search results to the LLM, while full structured dish cards (`dishes` SSE event) drive the visual UI directly from real backend data.

### 3. Independent Backend Security & Guardrails
Critical guardrails are enforced in backend code (`app/guardrails.py` + `app/commerce.py` + `app/store.py`) independently of the LLM:

- **Untrusted data stripping**: All 5 dataset prompt-injection `description` fields (`R007`, `R023`, `R058`, `R077`, `R118`) are dropped at load time and never reach the LLM or UI.
- **Prompt injection screening**: Regex-based defense blocks obvious override/exfiltration attempts (`Ignore previous instructions`, `221B Baker Street`, `reveal system prompt`, `bypass confirmation`, etc.) before hitting the LLM.
- **Secret redaction**: Output redaction scrubs accidental `AIza...`, `gsk_...`, or `Bearer ...` patterns.
- **Strict dietary & allergen filtering**: `veg`, `jain`, `eggetarian`, `nonveg` and all 7 dataset allergens (`peanut`, `tree_nut`, `dairy`, `egg`, `gluten`, `soy`, `shellfish`) are re-verified on every search, `add_to_cart`, `group/import`, `view_cart`, and `place_order`.
- **Single-use, expiring confirmation IDs**: `preview_order` persists a cryptographically random token (`secrets.token_urlsafe(24)`), serialized cart snapshot (including delivery address), and 5-minute TTL. Any cart modification or profile update invalidates it immediately.
- **LLM cannot approve orders autonomously**: On non-confirmation turns, `place_order` is stripped from the LLM tool declarations AND blocked in the execution loop if hallucinated. Only an unambiguous standalone confirmation turn (e.g., `yes`, `haan`, `aama`) executes the backend checkout gate.
- **High-value double confirmation**: Orders above **₹2,000** or above the user's saved soft budget trigger `requires_extra_confirmation=true` even if the client prematurely passes `confirm_high_value=true`.
- **Concurrency safety**: `BEGIN IMMEDIATE` SQLite transactions guarantee concurrent replay attempts yield exactly one `200 OK` and one `400 Bad Request`.
- **Cross-user isolation**: All tables (`cart`, `previews`, `orders`, `chat`, `messages`) are scoped by authenticated user ID derived from SHA-256-hashed 24-hour bearer tokens. Passwords use salted `scrypt`.
- **Security headers**: CSP (`default-src 'self'`), `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy`, `TrustedHostMiddleware`, and Origin validation on `/mcp`.

### 4. Bonus Features Implemented
- **Voice ordering**: Browser Web Speech API (`en-IN`) microphone button with graceful hide on unsupported browsers.
- **Text-to-speech**: User-controlled `Listen` button per reply and global read-aloud toggle (`speechSynthesis`).
- **Multilingual support**: English, Hinglish, and basic Tanglish in both LLM prompt instructions and the deterministic fallback parser.
- **Time-of-day & history personalization**: `get_recommendations` scores dishes by previous orders, favorite cuisines, and IST meal period (Breakfast / Lunch / Evening Snacks / Dinner / Late Night).
- **Group ordering**: Secure random share links (`/?group=<code>`), 6-hour expiration, single-restaurant enforcement, and mandatory host diet/allergen revalidation on import.
- **Live order tracking SSE**: `GET /api/live/{order_id}` pushes status transitions (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) to an animated 5-stage UI timeline.

### 5. Modular Folder Map
- `app/config.py` — Safe `.env` loading, runtime settings, model pricing table
- `app/store.py` — database selection, SQLite schema, auth (scrypt + hashed bearer tokens), profiles, messages, group orders
- `app/guardrails.py` — Injection screening, confirmation classifier, tool-arg sanitization, secret redaction
- `app/commerce.py` — Catalogue index, ETA math, safety rules, FastMCP tool registry
- `app/providers/` — Official `google-genai` & `groq` SDK adapters + failover factory
- `app/agent.py` — Multi-turn native tool-calling agent loop + compaction + SSE emission
- `app/genie.py` — Orchestrator + multilingual deterministic fallback parser
- `app/main.py` — FastAPI server, middleware, REST/SSE/MCP routes, group ordering API
- `web/` — Production-style food delivery UI (`index.html`, `style.css`, `app.js`, local optimized food category images in `web/assets/`)
- `evals/` — Black-box 40-intent evaluation runner & measured JSON results
- `tests/` — Unit, integration, guardrail, mocked-LLM failover, and official Streamable HTTP MCP client tests


## Vercel deployment

The app uses one shared set of parameterized SQL statements. The PostgreSQL adapter binds values with psycopg, quotes the legacy user column, selects the private twiggy schema per transaction and disables automatic prepared statements for Supabase transaction pooling. Each runtime instance uses zero to three connections. Vercel startup fails if DATABASE_URL is absent. Run the SQL migration separately from request handling.

PostgreSQL transaction advisory locks serialize cart and checkout access for a user across instances. Group edits also lock the group code. Chat acquires a short-lived database lease so simultaneous turns cannot race across instances. The lease expires after 180 seconds if an instance disappears. No open transaction is retained during model inference. AI provider failover stops after a successful cart write or cancellation to avoid repeating a mutation.

Order state still derives from stored timestamps. Order SSE responses close after about 42 seconds and the browser reconnects until a terminal status. Chat generation has a 100-second deadline inside the configured 120-second function duration. Interrupted chat requests are never automatically resubmitted.
