# Deploy Twiggy Genie from Windows

Use PostgreSQL for persistent storage on Vercel. SQLite is available for local development.

## 1. Prepare a database

Create a Supabase project and save its database password privately. In **Connect**, select the transaction pooler connection string (normally port 6543). Substitute your URL-encoded database password in the URI. Use TLS. The deployable app uses a private schema named twiggy. Leave it outside the Data API exposed schemas.

Choose one setup route.

- **Empty start, easiest.** Paste the entire contents of migrations/001_twiggy.sql into the Supabase SQL Editor and run once. Use the default project database owner for setup. No catalogue upload is required.
- **Existing local accounts.** Stop the local server. Back up your SQLite file, use a fresh Supabase project and follow the PowerShell steps below. The script creates the schema and copies users, hashed sessions, carts, orders, chat history and group data. Checkout approvals expire during migration. It refuses to merge into a populated users table. Only move data you are authorized to transfer.

Open PowerShell in the extracted directory containing requirements.txt and vercel.json. Create a local .env from .env.example if you do not already have one. Set DATABASE_URL there with the transaction pooler URI. Use the same local file for your chosen AI provider credentials. Keep .env out of Git.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/check_catalogue.py
# Only for migrating existing data. Adjust the SQLite source path.
.\.venv\Scripts\python.exe scripts/migrate.py --sqlite C:\path\to\twiggy.db
~~~

For an empty schema you can run scripts/migrate.py without --sqlite instead of using the SQL Editor. If you already ran the SQL in Supabase, skip that step. Each server instance reads 120 restaurants and 3,000 dishes from the bundled JSON on startup. CSV files remain in the source for reference.

## 2. Configure a dedicated app login

After installing the schema as the owner, run [002_scoped.sql](migrations/002_scoped.sql) once as the administrator on a fresh installation. It enables row-level security and creates the restricted role `twiggy_web`. On Supabase also run `REVOKE ALL ON SCHEMA twiggy FROM anon, authenticated;` and keep the schema private.

In an administrator psql session, use `\password twiggy_web` to set a unique random password privately. Then run `ALTER ROLE twiggy_web LOGIN;`. Use the pooler username `twiggy_web.<project-ref>` and the URL-encoded app password in the runtime DATABASE_URL. Remove the owner URL from the local environment after setup. Never commit credentials.

## 3. Import on Vercel

Import the updated GitHub repository. Select the directory containing vercel.json as the root. Use FastAPI automatic detection, Python 3.12 and the default build and output settings. No custom Docker or Uvicorn command is required. The app entrypoint is app/main.py. Add the following server environment variables before deploying.

| Variable | Value |
|---|---|
| DATABASE_URL | Supabase transaction pooler URI with the real password and sslmode=require |
| LLM_PROVIDER | gemini, groq or fallback |
| GEMINI_API_KEY | Your private key when using Gemini |
| GEMINI_MODEL | A model available to your key that supports function calling |
| GROQ_API_KEY, GROQ_MODEL | Optional secondary provider settings |
| ENABLE_FALLBACK | true to permit the existing provider fallback chain |
| ALLOWED_HOSTS | Optional extra domain names separated by commas, no scheme or path |
| WORD_DELAY | 0 for evaluation or 0.012 for visible streaming |

The app adds VERCEL_URL, VERCEL_BRANCH_URL and VERCEL_PROJECT_PRODUCTION_URL to its host list when provided. Set ALLOWED_HOSTS explicitly for custom domains or if system environment variables are disabled. Never prefix secrets with a public client variable prefix. Use a separate database for previews. Redeploy after changing environment values.

## 4. Verify the public URL

Substitute the actual production domain below. The judge needs network access to the token endpoint and authenticated MCP endpoint. Platform-level login protection can block these requests. Keep the application's bearer authentication enabled.

~~~powershell
$base = "https://YOUR-DEPLOYMENT.vercel.app"
Invoke-RestMethod "$base/api/health"
Invoke-RestMethod "$base/api/status"
.\.venv\Scripts\python.exe tests/mcp_client.py $base
~~~

Health should return ok=true, storage=postgresql, restaurants=120 and dishes=3000. The SDK smoke test creates a test account and checks all eight required tools. Test a cart edit, double confirmation and live tracking in a browser. Confirm that orders persist after a new deployment. Verify the provider shown for each response in the tool activity. Status alone only reports configured providers.

For a live benchmark, use a dedicated test instance with a spending limit. This command creates 40 test users and may consume provider quota.

~~~powershell
.\.venv\Scripts\python.exe evals/run.py $base --out results_deployed.json --delay 2
~~~

Review the actual provider counts and fallback count before reporting AI results. Protect public demo endpoints with platform rate limits and provider spending limits. This challenge API intentionally allows anyone to issue an isolated test token. It is unsuitable for real purchases.

## Troubleshooting

- **Database unavailable** — check URL encoding, pooler password, TLS, schema installation and database permissions. Do not switch to temporary local storage on Vercel.
- **Invalid host header** — add the exact hostname to ALLOWED_HOSTS and redeploy.
- **AI fallback** — check provider keys, model availability and quota. Retry using a new request after reviewing the cart.
- **MCP returns 401** — obtain a fresh bearer token using POST /api/eval/token. See README.md.
- **Browser shows a Vercel sign-in page** — check production deployment access and the URL sent to judges.

## What was verified

The updated application ran locally with Python 3.12 and PostgreSQL 16 as well as SQLite. The Vercel demo uses Supabase PostgreSQL. A live MCP smoke test and a Gemini cart preview succeeded. The recorded benchmarks are separate runs.

References

- [FastAPI on Vercel](https://vercel.com/docs/frameworks/backend/fastapi)
- [Supabase PostgreSQL connections](https://supabase.com/docs/guides/database/connecting-to-postgres)
