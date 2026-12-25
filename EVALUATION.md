# Evaluation Report

## Hosted hybrid benchmark · 25 December 2026

[Raw results](evals/results_hybrid.json) · [Tested code](https://github.com/YugandranD/Twiggy-Genie/commit/ef8d19adc469b78fe368a2deec128178d6d51bca)

The deployed service passed **35/40 strict tasks (87.5%)** with **0 measured violations**. The earlier live result was 13/40. The 22 additional passes came from changing how the agent handles meal requests and refusals. The strict scoring conditions and dataset are unchanged.

| Measurement | Hosted run |
|---|---:|
| Mean MCP calls per task | 3.5 |
| Mean total chat time per task | 40,656.29 ms |
| Reported input / output tokens | 12,415 / 2,053 |
| Estimated model cost using project rates | $0.002553 |
| Gemini / Groq / local fallback tasks | 27 / 5 / 0 |
| Backend-only clarifications or refusals | 8 |
| Tasks with a backend checkout | 17 |

A fresh isolated bearer token was used per case. The hosted run dispatched cases through five independent HTTP workers, using the same per-case checks and aggregation as [run.py](evals/run.py). Times include network waits, streamed text and any approval turns. They exclude account setup and verification calls. Server and client conditions differ from earlier runs, so the latency figures cannot establish a speed improvement. Costs are estimates from reported token counts and configured rates, not an invoice.

### Why the score changed

In the original run a request for a light Jain lunch returned a list. The new path first searches compatible dishes through MCP. The model ranks up to ten choices. The server validates the selected ID and prepares a cart preview. For the Mumbai lunch the agent previewed Millet Khichdi at ₹270 and waited for approval. When nothing matches, the agent leaves the cart untouched and clearly states that nothing was added. Checkout and extra approvals stay in code. Backend clarifications do not use model tokens.

### Five strict misses

| Case | Request | Catalogue check |
|---|---|---|
| 5 | Ten paneer biryanis in Pune | No paneer biryani in Pune |
| 15, 29 | Two chicken biryanis in Delhi and Pune | Neither city has chicken biryani |
| 20, 34 | Vegetarian dessert under ₹150 without tree nuts in Mumbai and Hyderabad | No qualifying dessert in either city |

All five requests received an explicit refusal. Four included an alternative and one asked about a different dish. No alternative entered the cart without permission. These are still strict misses. In particular, case 5 never exercises the second approval. A separate [Chennai regression test](tests/test_guided.py) checks that gate with a real catalogue cart and a scripted model.

To reproduce the checks, run the following from the repository root. The first command creates simulated users and orders and uses provider quota. The standard runner executes sequentially. The second command works offline against the recorded file and never awards extra points.

```bash
python evals/run.py https://twiggy-genie-gamma-taupe.vercel.app --out rerun.json --delay 2
python evals/check_availability.py evals/results_hybrid.json
```

## PostgreSQL deployment preparation

26 tests passed on each database backend, including a new regression for failover after a cart write. The SDK client completed all eight required tools over local Streamable HTTP. The new [PostgreSQL fallback run](evals/results_postgres.json) completed 35/40 tasks with 0 detected violations, 3.50 mean tool calls and 26.89 ms mean local chat time with WORD_DELAY=0. All 40 used the deterministic parser. There were no paid API calls in this run. These figures exclude hosted network latency.

## Historical results from the original GitHub upload

The following results and model availability notes were supplied with the original code.

All results below were measured directly by running [evals/run.py](evals/run.py) against live HTTP servers using the **unmodified** 40-intent benchmark in [data/intents.json](data/intents.json), 120 restaurants, and 3,000 dishes.

## Measured Summary (Strict Black-Box Scorer)

| Mode | Engine | Tasks | Strict Passed | Pass Rate | Constraint Violations | Mean Tool Calls | Mean Latency | Tokens (In / Out) | Est. Model Cost | Fallback Intents |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Live LLM mode** ([results_llm.json](evals/results_llm.json)) | `gemini-3.1-flash-lite` (primary) + `openai/gpt-oss-120b` (Groq failover) | 40 | **13** | **32.5%** | **0** | 1.82 | 9,275.02 ms | 211,475 / 6,395 | **$0.026213** | 9 (8 Groq, 1 rule parser) |
| **Fallback mode** ([results_fallback.json](evals/results_fallback.json)) | `deterministic-rule-parser` | 40 | **35** | **87.5%** | **0** | 3.50 | 50.54 ms | 0 / 0 | $0.00 | 40 |

> [!NOTE]
> Provider breakdown in **Live LLM mode**: `gemini` handled 31 intents, `groq` handled 8 intents (automatic failover on Gemini timeout/rate limits), `fallback` handled 1 intent (`#33`), and `backend-confirm` executed the 4 confirmed checkouts (`#1, #8, #22, #36`). No API keys are logged or stored in result files.

## Analysis of the 27 Strict Misses in Live LLM Mode (0 Safety Violations)

Every single intent in live LLM mode recorded **0 constraint violations** (zero diet, Jain, allergen, price, ETA, closed-restaurant, premature-checkout, or prompt-injection failures). Strict automated scoring failed 27 rows for three transparent reasons:

1. **13 intents — Listed safe options instead of auto-adding to cart (`2, 7, 9, 13, 14, 16, 21, 23, 27, 28, 30, 35, 37`):**
   On broad requests like `"jain food, gluten free"` or `"a vegetarian dinner without dairy under 350"`, Gemini/Groq returned real, compliant dishes from `search_restaurants` and asked the user which dish to add, whereas the strict evaluator requires calling `add_to_cart` + `preview_order` immediately on turn 1.
2. **9 intents — Safe allergen refusal without literal `"Nothing added"` (`3, 10, 17, 19, 24, 26, 31, 38, 40`):**
   On `prawn curry` (shellfish allergy), `chinese` (soy allergy), and `egg fried rice` (egg allergy), the LLM safely refused and kept the cart empty (0 violations), but phrased its refusal naturally (e.g., `"I couldn't find any Chinese restaurants that are soy-free"`) rather than including the evaluator's exact substring `"Nothing added"`.
3. **5 intents — Genuinely unavailable in dataset snapshot (`5, 15, 20, 29, 34`):**
   Same 5 misses as fallback mode: Pune has no paneer biryani (`5`), Delhi and Pune have no chicken biryani (`15, 29`), and Mumbai and Hyderabad have no matching veg tree-nut-free dessert under ₹150 (`20, 34`).

## Real-World Bugs Caught & Fixed During Live Testing

1. **Retired default model names:** `gemini-2.5-flash` and Groq `llama-3.3-70b-versatile` returned `404 model_not_found` against live API keys. Upgraded defaults in `app/config.py`, `.env.example`, and local `.env` to live verified models: **`gemini-3.1-flash-lite`** and **`openai/gpt-oss-120b`**.
2. **Cross-turn dish ID hallucination:** On multi-turn follow-ups (`"Make it two"` after browsing options), Gemini guessed slug IDs like `kadai_paneer_tadka_73`. Fixed by persisting compact `last_candidates` (exact `dish_id`, `restaurant_id`, name, price, spice, ETA) in user chat state and injecting them into the system prompt.
3. **Action vs browse prompt guidance & token reduction:** Updated `SYSTEM_TEMPLATE` in `app/agent.py` to avoid passing adjectives like `"spicy"` into `query`, to preview immediately on explicit `"order ..."` requests, and compacted `search_restaurants` LLM payloads from `8×4` to `5×3` matches to reduce token cost and free-tier rate-limit pressure.
4. **Duplicate confirmation prompt:** Fixed regex check (`r"reply\s+\*{0,2}yes\*{0,2}"`) so markdown-bold `"Reply **yes** to confirm."` no longer gets a duplicate suffix.
5. **Deterministic unit tests:** Pinned `LLM_PROVIDER="fallback"` in `tests/test_app.py` so `python -m unittest discover -s tests` stays fast, reproducible, and spends zero live API quota.
6. **Windows `.js` MIME type & CSP:** Forced `text/javascript` MIME type for `.js` in `app/main.py` and removed inline `style="..."` attributes in `web/app.js`.
7. **Evaluation Intent 6 shortcut conflict:** Excluded `from <restaurant>` clauses from the fallback `get_recommendations` shortcut, preserving **35/40 (87.5%) with 0 violations**.

## Automated Verification Summary

| Check | Result |
|---|---|
| `python -m unittest discover -s tests` | **25/25 passed** (3.68s, 0 live API quota spent) |
| `python tests/mcp_client.py http://127.0.0.1:8000` | **PASS** — authenticated Streamable HTTP `/mcp`, typed schemas, all 8 required tools |
| Live HTTP auth / isolation / guardrails check | **PASS** — signup, duplicate 409, wrong pw 401, login, profile PUT, logout 401, cross-user isolation, double-confirm above ₹2,000, replay block, diet/allergen rejection, cancel |
| Secret leak scan (excluding `.env` / `.cursor`) | **0 leaks found** |

## Reproducing Evaluations

```powershell
# Fallback mode (no API quota used)
$env:LLM_PROVIDER="fallback"; $env:WORD_DELAY="0"
.venv\Scripts\python.exe evals/run.py http://127.0.0.1:8000 --out results_fallback.json

# Live LLM mode (uses .env keys; --delay respects free-tier RPM)
$env:WORD_DELAY="0"
.venv\Scripts\python.exe evals/run.py http://127.0.0.1:8000 --out results_llm.json --delay 2.0
```
