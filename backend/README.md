# Twiggy Genie Backend

FastAPI backend with PostgreSQL persistence, SQLAlchemy 2.x models, and signed bearer tokens.

## Hosted endpoints

- Backend REST origin (Render): https://twiggy-genie-api1.onrender.com
- Authenticated Streamable HTTP MCP: https://twiggy-genie-api1.onrender.com/mcp
- Frontend origin (Vercel): https://twiggy-genie-blush-ten.vercel.app/
- PostgreSQL provider: Neon

These are the supplied deployment URLs and provider details. They are
documented here without independently probing endpoint availability or
runtime behavior.

## Requirements

- Python 3.14
- PostgreSQL 18

## Installation

From the repository root in PowerShell:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
if (-not (Test-Path backend\.env)) {
    Copy-Item backend\.env.example backend\.env
}
```

If a virtual environment already exists, activate it instead of creating another one.

## Environment configuration

Edit `backend/.env` and set:

- `DATABASE_URL`: SQLAlchemy URL using the `postgresql+psycopg` driver.
- `JWT_SECRET_KEY`: a private random key of at least 32 characters.
- `JWT_ALGORITHM`: one of `HS256`, `HS384`, or `HS512`.
- `ACCESS_TOKEN_EXPIRE_MINUTES`: positive token lifetime.
- `CORS_ORIGINS`: JSON array of allowed frontend origins.
- `ORDER_STEP_SECONDS`: seconds per derived order lifecycle state (default `60`).
- `RATE_LIMIT_WINDOW_SECONDS`: shared request-counter window in seconds (default `900`).
- `SIGNUP_RATE_LIMIT_REQUESTS` and `SIGNUP_IDENTITY_RATE_LIMIT_REQUESTS`: signup limits per client IP and normalized email (defaults `10` and `3` per window).
- `LOGIN_RATE_LIMIT_REQUESTS` and `LOGIN_IDENTITY_RATE_LIMIT_REQUESTS`: login limits per client IP and normalized email (defaults `60` and `5` per window).
- `EVALUATION_RATE_LIMIT_REQUESTS`: quick-start evaluation token limit per client IP (default `10` per window).
- `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`: JSON arrays used by the MCP SDK's DNS-rebinding protection. Defaults allow localhost only; add your deployed API hostname/origin here without changing code.

Generate and store secret values with an approved local/host secret manager.
URL-encode reserved characters in PostgreSQL usernames or passwords (for
example, `@` as `%40`) before placing them in `DATABASE_URL`. Keep `.env`
private; it is excluded by `.gitignore`.

For the hosted backend, set `DATABASE_URL` in the Render service's secret
environment from the Neon project's connection details. Use the
`postgresql+psycopg` SQLAlchemy driver expected by this application and
Neon's TLS-enabled connection configuration. Never paste the credential
value into documentation, source control, or logs. Configure the Render
service's `CORS_ORIGINS` for the exact Vercel frontend origin, and set
`MCP_ALLOWED_HOSTS` to `["twiggy-genie-api1.onrender.com"]` and
`MCP_ALLOWED_ORIGINS` to `["https://twiggy-genie-blush-ten.vercel.app"]`.
The hosted MCP URL is the backend origin with `/mcp` appended; remote clients
must still authenticate with a valid bearer token.

## Database setup

`DATABASE_URL` is the runtime application's database setting and the target
for the separate production dataset importer below. The local `init_db` and
`import_dataset` commands use `TEST_DATABASE_URL` exclusively; they never fall
back to `DATABASE_URL`. Use only a dedicated local PostgreSQL database whose
name contains `test`. The backend test suite also requires this local/test-only
setting and never uses `DATABASE_URL` as a fallback.

From the `backend` directory, set the test URL in the current shell and initialize
that local test database:

```powershell
psql -U <local-postgres-user> -c "CREATE DATABASE twiggy_local_test;"
$env:TEST_DATABASE_URL = "postgresql+psycopg://<local-user>:<local-password>@localhost:5432/twiggy_local_test"
python -m app.init_db
```

`init_db` creates missing tables and applies the repository's idempotent schema
updates. Never point `TEST_DATABASE_URL` at production or at a database containing
data that must be preserved. Keep the URL in the local shell; do not commit it.

## Initial cloud dataset import

The production import is a separate, explicit command. It reads only
`DATABASE_URL` from the current process environment; it never falls back to
`TEST_DATABASE_URL` or the backend `.env`. Before running it, create a dedicated
cloud PostgreSQL database, take a backup if it is not empty, and inject its
connection URL using your approved secret manager. Do not paste credentials
into shell history or project files.

From `backend/`, with the verified official dataset directory available on this laptop:

```powershell
python -m app.import_production_dataset --confirm-production --expected-host "<exact-cloud-db-hostname>" --dataset-dir "C:\path\to\twiggy_genie_v1"
```

`--expected-host` must exactly match the hostname in `DATABASE_URL`. It is an
operator-approved target confirmation, not proof of database ownership. The
command also requires secure `sslmode` (`require`, `verify-ca`, or `verify-full`).
If the selected cloud provider enforces TLS outside the connection URL, verify
that policy independently and pass `--provider-enforces-tls`; this flag records
the operator's assertion and does not verify the provider's configuration.
The command refuses localhost, known local aliases, loopback targets, and
database names containing `test`; it rejects multi-host URLs and does not
blanket-reject private IP addresses. It validates CSV structure and the
expected 120-restaurant/3,000-dish counts before connecting, and uses the existing additive
`create_database_schema(..., apply_compatibility_updates=False)` mechanism.
The operator must verify the dataset source/version before running it. It does
not run the legacy
compatibility updates or delete/update existing catalog rows; records already
present by external ID are left unchanged. If an existing schema lacks required
columns, the import aborts and requires an approved schema migration instead.
Because additive `create_all()` runs before the schema check, it may create
missing empty tables before detecting missing columns in pre-existing tables.
The command's execution against the currently hosted database has not been
independently verified by this documentation update. Use it only after
reviewing the target and taking an appropriate backup; do not infer database
contents or schema status from the hosted URL alone.

## Deployment smoke test

Run the smoke script only against a seeded staging deployment, using HTTPS for
remote hosts. Each run creates a fresh, dedicated evaluation profile as its
test identity. The profile persists in the target database; neither the script
nor the API automatically deletes it. Apply an approved, narrowly scoped
retention/cleanup procedure after the run. Do not add or rely on a public
user-deletion endpoint, and do not run the script against production without
an explicit profile-retention approval.

From `backend/`:

```powershell
python ..\scripts\smoke.py --base-url https://staging-api.example.com --city Delhi
```

HTTP is accepted only for `localhost`, `127.0.0.1`, or `::1`. The script checks
health, token creation, authenticated MCP initialization/tool listing, safe
catalog output, and a specific allergen-rejection response; it does not place
or cancel orders.

## Run the backend

From the `backend` directory with the virtual environment active:

```powershell
python -m uvicorn app.main:app --reload
```

For production, omit `--reload` and bind the actual listener:

```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Inject `DATABASE_URL` and `JWT_SECRET_KEY` explicitly into the production
process. Do not ship `backend/.env` or use the local example URL in production.
An unset or invalid database URL or JWT key fails settings validation at
startup; there is no runtime fallback to a local/test database.

Production `CORS_ORIGINS` should contain only the exact HTTPS frontend origin.
For MCP DNS-rebinding protection, set `MCP_ALLOWED_HOSTS` to the exact API
hostname and `MCP_ALLOWED_ORIGINS` to the exact frontend origin, for example:

```text
MCP_ALLOWED_HOSTS=["api.example.com"]
MCP_ALLOWED_ORIGINS=["https://app.example.com"]
```

These are JSON arrays, not comma-separated strings. Do not use `*` in
production. `/health` is a database-independent liveness response; it does not
prove that PostgreSQL is ready. The current app has no separate readiness
endpoint.

- Health check: <http://127.0.0.1:8000/health>
- Swagger UI: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

`/health` is a liveness check; database-backed endpoints report sanitized errors if PostgreSQL is unavailable.

`POST /api/eval/token` creates a fresh persisted evaluation profile and returns both `access_token` and the backwards-compatible `token` alias (the values are identical). Evaluation tokens last 24 hours. `POST /api/auth/signup` accepts email, password, diet, allergens, city, budget and optional address; `POST /api/auth/login` authenticates case-insensitively and returns a seven-day bearer token. Passwords are stored only as salted `hashlib.scrypt` digests. `/api/auth/me` remains available. Signup and evaluation profiles require a city found in the imported restaurant dataset.

Signup, login, and quick-start evaluation token creation use atomic counters in
the shared PostgreSQL `rate_limit_buckets` table and return `429` with
`Retry-After` when a configured limit is exceeded. The table is part of the
SQLAlchemy schema and must be provisioned by the deployment's schema process
before enabling the updated application. All API instances must use the same
PostgreSQL database for limits to be shared. The key uses the ASGI peer address;
behind a reverse proxy, configure Uvicorn's forwarded-header trust to include
only the actual proxy addresses. Do not trust arbitrary client-supplied
`X-Forwarded-For` values. These application counters do not replace edge-level
request limits needed to absorb volumetric denial-of-service traffic.

Allergen names are normalized to the dataset's canonical values (`dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`). Supported aliases include `peanuts`/`groundnut`, `nuts`, `tree nuts`/`tree-nut`, `milk`/`lactose`, `wheat`, `soya`, `eggs`, and `prawn`/`shrimp`. Unsupported allergens in a profile or evaluation-token request return `422`; unsupported chat-stated allergens are instead recorded by the authenticated safety endpoint and block discovery and ordering. The dashboard offers an explicit warning-gated reset for this user-level block. The reset does not remove profile allergens, saved diet restrictions, or cart exclusions and invalidates outstanding order previews.

## Commerce API

The interactive, generated reference is available at `/docs` and `/openapi.json`.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/auth/signup` | Create a password account and return a seven-day bearer token. |
| `POST` | `/api/auth/login` | Authenticate an account and return a seven-day bearer token. |
| `GET` | `/api/auth/me` | Return the authenticated user's profile without password material. |
| `GET` | `/api/auth/allergen-safety` | Read the authenticated user's persistent unsupported-allergen safety state. |
| `POST` | `/api/auth/allergen-safety` | Monotonically add unsupported chat-stated allergens and invalidate pending previews. |
| `DELETE` | `/api/auth/allergen-safety` | Clear only the authenticated user's unsupported-allergen block and invalidate pending previews. |
| `POST` | `/api/eval/token` | Create a fresh evaluation profile and 24-hour token (`access_token` and `token`). |
| `GET` | `/api/restaurants` | Authenticated, paginated restaurant search. Optional `city`, `cuisine`, `vegetarian`, `minimum_rating`, `max_delivery_fee`, `max_delivery_eta`, `search`, `dish_search`, `max_dish_price_exclusive`, and `is_open` filters; city matches are case-insensitive and exact. Dish-name and exclusive-price filters consider available dishes compatible with the user's saved diet, profile allergens, and cart exclusions before `total` and pagination are applied. |
| `GET` | `/api/restaurants/{restaurant_id}` | Restaurant details and estimated delivery time. |
| `GET` | `/api/restaurants/{restaurant_id}/menu` | Authenticated, paginated menu, filtered by the user's saved diet, profile allergens, and cart exclusions, and optionally by `category`, `vegetarian`, `min_price`, `max_price`, `search`, and `available`. |
| `GET` | `/api/dishes/{dish_id}` | Dish details. |
| `GET` | `/api/cart` | Current user's cart (an empty cart is returned when none exists). |
| `POST` | `/api/cart/items` | Add or set quantity using `{"restaurant_id":"<uuid>","dish_id":"<uuid>","quantity":1,"mode":"add"}`; `mode:"set",quantity:0` removes an item. |
| `PATCH` | `/api/cart/items/{item_id}` | Set quantity using `{"quantity":2}`. |
| `DELETE` | `/api/cart/items/{item_id}` | Remove one item. |
| `DELETE` | `/api/cart` | Clear the current user's cart. |
| `GET` | `/api/orders/preview` | Read a cart preview without placing an order. |
| `POST` | `/api/orders/preview` | Validate the cart and create a five-minute, single-use order confirmation. |
| `GET` | `/api/orders` | Paginated order history for the current user. |
| `GET` | `/api/orders/{order_id}` | Owned order details/status tracking. |
| `POST` | `/api/orders` | Place the current cart only with its valid preview `confirmation_id`. |
| `POST` | `/api/orders/acknowledge-high-value` | Persist separate acknowledgement for an unchanged preview above ₹2,000. |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel an order only while `PLACED` or `ACCEPTED`. |

All user-specific cart and order endpoints require `Authorization: Bearer <access_token>`. Ownership is derived exclusively from the verified token subject. Cart quantities are limited to 1–99, a cart cannot mix restaurants, and prices/totals are recalculated from PostgreSQL. `POST /api/cart/items` supports `"add"` and `"set"` modes, monotonic `exclude_allergens`, and a persisted optional `max_total` subtotal limit. A restrictions-only update uses `{"mode":"set","quantity":0,"exclude_allergens":["peanuts"]}` without restaurant/dish IDs. Existing conflicting cart items are retained and named in a `409` response so a user can remove them explicitly. A successful order clears cart items and saved cart restrictions.

Dietary safety is enforced by one shared backend rule at REST/MCP menu filtering, REST/MCP restaurant search, cart addition, preview and placement. Vegetarian profiles cannot receive egg-allergen dishes; Jain adds the Jain-friendly requirement; eggetarian allows veg/egg; incomplete or unknown catalog dietary data fails closed. Unsupported chat-stated allergens are persisted per user and block discovery, cart additions, previews, and placement. The authenticated `DELETE /api/auth/allergen-safety` endpoint clears only this unsupported block and invalidates outstanding previews; it does not clear profile allergens, diet, or cart exclusions. In the normal frontend, clearing requires acceptance of the warning: “Our data cannot verify this allergen. If you continue, ordering will proceed without that allergen check. Continue only if this is not a medical allergy.” This does not establish that the allergen is safe. `max_total` is enforced on cart mutations, preview and placement; the profile budget is shown as a soft `over_budget` warning. Preview reports `high_value` only when subtotal is strictly greater than ₹2,000. For such an order, first call `POST /api/orders/acknowledge-high-value` with the preview confirmation ID, then place the order. Client-supplied acknowledgement flags are rejected.

The order confirmation is short-lived (five minutes), single-use, stored only as a SHA-256 digest, and bound to the user and cart version/fingerprint (including saved restrictions and subtotal). Placement locks the confirmation and cart, revalidates availability, dietary restrictions, prices and maximum subtotal, and consumes the confirmation in the same transaction as order creation. Orders persist `PLACED` or terminal `CANCELLED`; other lifecycle states are derived from age using `ORDER_STEP_SECONDS` through `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY` and `DELIVERED`. Cancellation is allowed only while the derived state is `PLACED` or `ACCEPTED`. There is no manual status-advance endpoint.

The preview ID is proof of a valid, current preview, **not proof of human consent** for direct REST or MCP clients. The ninth MCP tool, `acknowledge_high_value_order`, records an acknowledgement when called; that tool call alone does not prove informed human consent. The normal Genie frontend adds its own app-controlled confirmation and keeps the ID in a short-lived encrypted HttpOnly cookie. Direct REST/MCP clients do not inherit that protection by possessing a preview ID.

Example PowerShell requests after obtaining an evaluation token:

```powershell
$token = "<access_token>"
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants?city=Pune&vegetarian=true" -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants/R001/menu" -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/cart/items" -Method Post -Headers $headers `
  -ContentType "application/json" -Body '{"restaurant_id":"R001","dish_id":"D0001","quantity":2,"mode":"add","exclude_allergens":["peanuts"],"max_total":500}'
$preview = Invoke-RestMethod "http://127.0.0.1:8000/api/orders/preview" -Method Post -Headers $headers
# For totals above ₹2,000, obtain a separate acknowledgement and persist it first.
if ($preview.high_value) {
  Invoke-RestMethod "http://127.0.0.1:8000/api/orders/acknowledge-high-value" -Method Post -Headers $headers `
    -ContentType "application/json" -Body (@{ confirmation_id = $preview.confirmation_id } | ConvertTo-Json)
}
Invoke-RestMethod "http://127.0.0.1:8000/api/orders" -Method Post -Headers $headers `
  -ContentType "application/json" -Body (@{ confirmation_id = $preview.confirmation_id } | ConvertTo-Json)
```

Restaurant and dish identifiers accept either a UUID or the dataset's external IDs (for example, `R001` and `D0001`). Responses include the internal UUID and `external_id`.

## Authenticated remote MCP server

The backend also exposes the official Python MCP SDK's **Streamable HTTP** transport at:

```text
http://127.0.0.1:8000/mcp
```

The supplied hosted endpoint is
`https://twiggy-genie-api1.onrender.com/mcp` (Render). The hosted URL is
documented but was not probed in this documentation update.

It runs as part of the FastAPI application; start it using the same Uvicorn command above. Each MCP HTTP request, including initialization and tool discovery, must include `Authorization: Bearer <access_token>`. Tokens are verified with the existing JWT verifier, and the persisted user UUID comes only from the verified token subject. MCP is stateless across HTTP requests; no user identity or cart is stored in an MCP session. The allowed Host and Origin values are controlled by `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`; configure these for your deployment rather than disabling transport security.

The nine typed-output tools read and mutate the existing PostgreSQL commerce records:

| Tool | Purpose |
| --- | --- |
| `search_restaurants` | Find restaurants with matching dishes, filtering by city, cuisine, vegetarian preference, dish name, max dish price, minimum spice, restaurant rating, per-dish ETA, restaurant name/open status, allergens, and pagination. Defaults to the authenticated user's city/diet and returns up to five dish hits per result. |
| `get_menu` | Read available menu dishes with category, vegetarian, price, name and allergen filters. Returns per-dish `eta_minutes` and availability while enforcing the user's diet/allergens. |
| `add_to_cart` | Add/set an available dish using database prices, set quantity to zero to remove it, or persist further exclusions with a restrictions-only set/zero call. |
| `view_cart` | Return the user's cart, saved exclusions/maximum subtotal, item subtotal and zero delivery fee. |
| `preview_order` | Validate and price the cart; persist a five-minute, single-use confirmation bound to the user and exact cart state. Returns `high_value` and soft `over_budget` flags. |
| `acknowledge_high_value_order` | Persist the user's separate acknowledgement for an unchanged preview above ₹2,000. |
| `place_order` | Place an order only with an unused, unexpired confirmation for the unchanged cart. High-value orders require prior persisted acknowledgement; consume confirmation atomically with order creation. |
| `track_order` | Return owned order details and age-derived status. |
| `cancel_order` | Cancel an owned order only while its derived status is `PLACED` or `ACCEPTED`. |

The MCP server exposes all nine tools to authenticated MCP clients. The
frontend model allowlist exposes only five to the model:
`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, and
`track_order`. Preview, high-value acknowledgement, placement, and
cancellation remain application-controlled in the normal Genie flow.

Tool arguments are validated by the SDK/Pydantic schemas. Restaurant, dish, order, and confirmation data come from PostgreSQL; tool calls never accept a user ID or price. Restaurant and dish descriptions are not included in REST/MCP response models; their stored source text is never treated as instructions. `MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS` are JSON arrays read at startup; add the deployed hostname and origin in environment configuration while retaining the SDK's transport protections.

### Connect with MCP Inspector

1. Start PostgreSQL and configure `backend/.env`, then start the backend.
2. Open MCP Inspector and choose **Streamable HTTP**.
3. Use `http://127.0.0.1:8000/mcp` as the server URL.
4. Configure the `Authorization` header as `Bearer <access_token>` using a short-lived development token. Do not paste a real token into project files, source control, or shared screenshots.
5. Initialize the connection, list the nine tools, and call them with their schema-defined inputs. For example, `get_menu` accepts `{"restaurant_id":"R001"}`; `add_to_cart` accepts `{"restaurant_id":"R001","dish_id":"D0001","quantity":1}`; for a high-value order, call `acknowledge_high_value_order` only after a separate explicit user acknowledgement, then call `place_order`.

The MCP purchase flow is `add_to_cart` → `preview_order` → obtain explicit user approval → (for totals above ₹2,000, obtain a separate acknowledgement and call `acknowledge_high_value_order`) → `place_order`. Preview does not create an order. Confirmation IDs are generated with a cryptographically secure random source; only their SHA-256 digests are stored. Placement locks the confirmation and cart, rechecks restaurant/dish availability and live prices, verifies cart version and fingerprint, and consumes the confirmation in the same database transaction as order creation. Expired, replayed, cross-user, or stale-cart confirmations are rejected. The MCP server does not claim delivery; order tracking returns the persisted lifecycle status.

### MCP client example

Use the official MCP Python SDK client to connect to the running endpoint:

```python
import asyncio

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    async with httpx2.AsyncClient(
        headers={"Authorization": "Bearer <access_token>"}
    ) as http_client:
        async with streamable_http_client(
            "http://127.0.0.1:8000/mcp", http_client=http_client
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                print([tool.name for tool in tools.tools])
                restaurants = await session.call_tool(
                    "search_restaurants", {"city": "Pune", "limit": 10}
                )
                print(restaurants)


asyncio.run(main())
```

## Delivery estimates and source data

The supplied dataset provides restaurant coordinates and dish preparation minutes, but no categories, delivery fees, delivery addresses or routing service. Delivery fees are zero. ETA uses the arithmetic latitude/longitude centre of restaurants in the selected restaurant's city, Haversine distance, assumed travel speed of 20 km/h, and a 1.3 multiplier. Per-dish ETA is `ceil(prep_minutes + travel_minutes)`; an order ETA is the longest selected preparation time plus the same travel estimate. Missing restaurant/city coordinates cause an explicit error; no location or GPS data is invented. These are deterministic estimates, not live routing. `is_open` uses dataset availability; opening hours are not interpreted as a live schedule.

## Import the supplied dataset

The supplied challenge dataset is kept outside Git at `..\1797832421911-twiggy_genie_v1\twiggy_genie_v1`. Set `TEST_DATABASE_URL` in the shell to a PostgreSQL URL for a local database whose name contains `test`. Both setup commands validate and use this variable exclusively; neither command falls back to `DATABASE_URL`. From the `backend` directory, initialize the schema and run:

```powershell
python -m app.init_db
python -m app.import_dataset
```

To use another directory, pass its path as the optional argument:

```powershell
python -m app.import_dataset "C:\path\to\dataset"
```

The command validates both CSV files before writing, imports all 120 restaurants and 3,000 dishes in one transaction, and prints inserted/skipped counts. Blank optional allergens become an empty list. Existing external IDs are skipped without overwriting records, so re-running the import is safe. Restaurant descriptions are stored as plain text and never executed or treated as instructions. Keep the challenge dataset out of Git.

## Tests

From the `backend` directory:

```powershell
python -m pytest tests/test_test_database_guard.py -q
python -m compileall -q app tests
```

The guard tests do not connect to a database. The rest of the suite refuses to start unless `TEST_DATABASE_URL` is explicitly set to a PostgreSQL URL for a local database (host `localhost` or a loopback IP) whose name contains `test`; there is no fallback to `DATABASE_URL`. At session start, pytest creates/upgrades the schema and imports the official dataset once. `DATASET_DIR` optionally overrides the default dataset directory. If `restaurants.csv` or `dishes.csv` is absent, dataset-dependent tests are skipped with a reason that names the missing file and expected override. Create a dedicated local database and configure the URL in the test shell, not in a committed file:

```powershell
psql -U <local-postgres-user> -c "CREATE DATABASE twiggy_local_test;"
$env:TEST_DATABASE_URL = "postgresql+psycopg://<local-user>:<local-password>@localhost:5432/twiggy_local_test"
python -m pytest -v
```

Replace placeholders locally. Tests use isolated UUID records and clean them up after each test.

`tests/test_mcp.py` starts the actual Uvicorn application and uses the official MCP Python SDK **2.4.1** client against `/mcp`; it covers initialization, all tool schemas and calls, token validation, ownership, invalid inputs, confirmation expiry/cart binding, high-value acknowledgements and concurrent replay prevention. Run the full suite from `backend` with `python -m pytest -v`.
