# Twiggy Genie Backend

FastAPI backend with PostgreSQL persistence, SQLAlchemy 2.x models, and signed bearer tokens.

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
- `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`: JSON arrays used by the MCP SDK's DNS-rebinding protection. Defaults allow localhost only; add your deployed API hostname/origin here without changing code.

Generate a key with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

URL-encode reserved characters in PostgreSQL usernames or passwords (for example, `@` as `%40`) before placing them in `DATABASE_URL`. Keep `.env` private; it is excluded by `.gitignore`.

## Database setup

Create a PostgreSQL database, for example:

```powershell
psql -U postgres -c "CREATE DATABASE twiggy_genie;"
```

After configuring `DATABASE_URL`, create the tables from the `backend` directory:

```powershell
python -m app.init_db
```

The schema uses UUID primary keys, foreign keys, check constraints, uniqueness rules, and indexes. `init_db` creates missing tables without dropping existing data.

`python -m app.init_db` also applies idempotent migrations for existing databases: dish category/availability and order-item name snapshots; nullable user email, scrypt salt/hash and address; cart version, allergen exclusions and optional maximum subtotal; order preview confirmations; zero delivery fees; dataset spice constraints; and the terminal-only persisted order status constraint. Existing restaurant fees are zeroed, and historic order delivery fees are subtracted from stored totals once before being zeroed. Existing non-cancelled order status values are normalized to `PLACED`; lifecycle progress is now derived from order age. The migration preserves user/catalog/order rows. Run it after deploying model changes and before serving the updated API.

## Run the backend

From the `backend` directory with the virtual environment active:

```powershell
python -m uvicorn app.main:app --reload
```

- Health check: <http://127.0.0.1:8000/health>
- Swagger UI: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

`/health` is a liveness check; database-backed endpoints report sanitized errors if PostgreSQL is unavailable.

`POST /api/eval/token` creates a fresh persisted evaluation profile and returns both `access_token` and the backwards-compatible `token` alias (the values are identical). Evaluation tokens last 24 hours. `POST /api/auth/signup` accepts email, password, diet, allergens, city, budget and optional address; `POST /api/auth/login` authenticates case-insensitively and returns a seven-day bearer token. Passwords are stored only as salted `hashlib.scrypt` digests. `/api/auth/me` remains available. Signup and evaluation profiles require a city found in the imported restaurant dataset.

Allergen names are normalized to the dataset's canonical values (`dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`). Supported aliases include `peanuts`/`groundnut`, `nuts`, `tree nuts`/`tree-nut`, `milk`/`lactose`, `wheat`, `soya`, `eggs`, and `prawn`/`shrimp`. Unsupported allergens in a profile or evaluation-token request return `422`; unsupported chat-stated allergens are instead recorded by the authenticated safety endpoint and block ordering.

## Commerce API

The interactive, generated reference is available at `/docs` and `/openapi.json`.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/auth/signup` | Create a password account and return a seven-day bearer token. |
| `POST` | `/api/auth/login` | Authenticate an account and return a seven-day bearer token. |
| `GET` | `/api/auth/me` | Return the authenticated user's profile without password material. |
| `GET` | `/api/auth/allergen-safety` | Read the authenticated user's persistent unsupported-allergen safety state. |
| `POST` | `/api/auth/allergen-safety` | Monotonically add unsupported chat-stated allergens and invalidate pending previews. |
| `POST` | `/api/eval/token` | Create a fresh evaluation profile and 24-hour token (`access_token` and `token`). |
| `GET` | `/api/restaurants` | Paginated restaurant search. Optional `city`, `cuisine`, `vegetarian`, `minimum_rating`, `max_delivery_fee`, `max_delivery_eta`, `search`, and `is_open` filters; city matches are case-insensitive and exact. |
| `GET` | `/api/restaurants/{restaurant_id}` | Restaurant details and estimated delivery time. |
| `GET` | `/api/restaurants/{restaurant_id}/menu` | Paginated menu, filterable by `category`, `vegetarian`, `min_price`, `max_price`, `search`, and `available`. |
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

Dietary safety is enforced by one shared backend rule at menu filtering, cart addition, preview and placement. Vegetarian profiles cannot receive egg-allergen dishes; Jain adds the Jain-friendly requirement; eggetarian allows veg/egg; incomplete or unknown catalog dietary data fails closed. Unsupported chat-stated allergens are persisted per user and block MCP discovery, cart additions, previews, and placement; this state can only accumulate. `max_total` is enforced on cart mutations, preview and placement; the profile budget is shown as a soft `over_budget` warning. Preview reports `high_value` only when subtotal is strictly greater than ₹2,000. For such an order, first call `POST /api/orders/acknowledge-high-value` with the preview confirmation ID, then place the order. Client-supplied acknowledgement flags are rejected.

The order confirmation is short-lived (five minutes), single-use, stored only as a SHA-256 digest, and bound to the user and cart version/fingerprint (including saved restrictions and subtotal). Placement locks the confirmation and cart, revalidates availability, dietary restrictions, prices and maximum subtotal, and consumes the confirmation in the same transaction as order creation. Orders persist `PLACED` or terminal `CANCELLED`; other lifecycle states are derived from age using `ORDER_STEP_SECONDS` through `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY` and `DELIVERED`. Cancellation is allowed only while the derived state is `PLACED` or `ACCEPTED`. There is no manual status-advance endpoint.

Example PowerShell requests after obtaining an evaluation token:

```powershell
$token = "<access_token>"
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants?city=Pune&vegetarian=true" -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants/R001/menu"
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

The supplied challenge dataset is kept outside Git at `..\1797832421911-twiggy_genie_v1\twiggy_genie_v1`. From the `backend` directory, initialize the schema and run:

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
python -m pytest
python -m compileall -q app tests
```

The persistence and authentication tests use the configured PostgreSQL database, not fake success responses or SQLite. Configure a dedicated test database before running them against data that must be kept. Tests use isolated UUID records and clean them up after each test.

`tests/test_mcp.py` starts the actual Uvicorn application and uses the official MCP Python SDK **2.4.1** client against `/mcp`; it covers initialization, all tool schemas and calls, token validation, ownership, invalid inputs, confirmation expiry/cart binding, high-value acknowledgements and concurrent replay prevention. Run the full suite with `python -m pytest tests -v`.
