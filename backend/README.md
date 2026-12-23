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

`python -m app.init_db` also applies the commerce schema additions for an existing Day 1 database: dish category/availability, restaurant delivery fee, order-item name snapshots, the dataset's valid spice range (`0`–`5`), and the order lifecycle constraint. The migration is idempotent and preserves existing rows. Run it after deploying model changes and before importing data.

## Run the backend

From the `backend` directory with the virtual environment active:

```powershell
python -m uvicorn app.main:app --reload
```

- Health check: <http://127.0.0.1:8000/health>
- Swagger UI: <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

`/health` is a liveness check; database-backed endpoints report sanitized errors if PostgreSQL is unavailable.

`POST /api/eval/token` creates a fresh persisted user profile and returns an `access_token` bearer token. Authenticated routes verify the JWT signature and load the user using its `sub` claim; client-supplied user IDs are not used for ownership.

## Commerce API

The interactive, generated reference is available at `/docs` and `/openapi.json`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/restaurants` | Paginated restaurant search. Optional `city`, `cuisine`, `vegetarian`, `minimum_rating`, `max_delivery_fee`, `max_delivery_eta`, `search`, and `is_open` filters; city matches are case-insensitive and exact. |
| `GET` | `/api/restaurants/{restaurant_id}` | Restaurant details and estimated delivery time. |
| `GET` | `/api/restaurants/{restaurant_id}/menu` | Paginated menu, filterable by `category`, `vegetarian`, `min_price`, `max_price`, `search`, and `available`. |
| `GET` | `/api/dishes/{dish_id}` | Dish details. |
| `GET` | `/api/cart` | Current user's cart (an empty cart is returned when none exists). |
| `POST` | `/api/cart/items` | Add a dish using `{"dish_id":"<uuid>","quantity":1}`. |
| `PATCH` | `/api/cart/items/{item_id}` | Set quantity using `{"quantity":2}`. |
| `DELETE` | `/api/cart/items/{item_id}` | Remove one item. |
| `DELETE` | `/api/cart` | Clear the current user's cart. |
| `GET` | `/api/orders/preview` | Read a cart preview without placing an order. |
| `POST` | `/api/orders/preview` | Validate the cart and create a five-minute, single-use order confirmation. |
| `GET` | `/api/orders` | Paginated order history for the current user. |
| `GET` | `/api/orders/{order_id}` | Owned order details/status tracking. |
| `POST` | `/api/orders` | Place the current cart only with its valid preview `confirmation_id`. |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel an order only while `PLACED` or `ACCEPTED`. |

Cart and order endpoints require `Authorization: Bearer <access_token>`. Ownership is derived exclusively from the token subject. Cart quantities are limited to 1–99; a cart cannot mix restaurants. Prices are read from PostgreSQL, and a placed order stores the purchased dish name and unit price as a snapshot. To place an order, call `POST /api/orders/preview`, then pass its `confirmation_id` to `POST /api/orders` only after user confirmation. The confirmation is short-lived, single-use, and invalidated by cart changes. Orders start at `PLACED`; the development service advances them one step at a time through `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, and `DELIVERED`. Cancellation is terminal.

Example PowerShell requests after obtaining an evaluation token:

```powershell
$token = "<access_token>"
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants?city=Pune&vegetarian=true" -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/restaurants/R001/menu"
Invoke-RestMethod "http://127.0.0.1:8000/api/cart/items" -Method Post -Headers $headers `
  -ContentType "application/json" -Body '{"dish_id":"D0001","quantity":2}'
$preview = Invoke-RestMethod "http://127.0.0.1:8000/api/orders/preview" -Method Post -Headers $headers
# Obtain the user's confirmation before placing the order.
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

The eight tools read and mutate the existing PostgreSQL commerce records:

| Tool | Purpose |
| --- | --- |
| `search_restaurants` | Search restaurants with city, cuisine, dietary availability, rating, fee, ETA, name, open status, and pagination filters. Defaults to the authenticated user's city and dietary preference. |
| `get_menu` | Read a restaurant's available menu with category, vegetarian, price, and name filters, while applying the user's dietary/allergen profile. |
| `add_to_cart` | Add an available dish by restaurant and dish ID, using the database price and authenticated user's cart. |
| `view_cart` | Return the user's cart, subtotal, delivery fee, and total. |
| `preview_order` | Validate and price the cart; persist a five-minute, single-use confirmation bound to the user and exact cart state. |
| `place_order` | Place an order only with an unused, unexpired confirmation for the unchanged cart; consume it atomically with order creation. |
| `track_order` | Return persisted order details and status for an order owned by the caller. |
| `cancel_order` | Cancel an owned order only while its status is `PLACED` or `ACCEPTED`. |

Tool arguments are validated by the SDK/Pydantic schemas. Restaurant, dish, order, and confirmation data come from PostgreSQL; tool calls never accept a user ID or price. Restaurant and dish descriptions remain untrusted catalog text.

### Connect with MCP Inspector

1. Start PostgreSQL and configure `backend/.env`, then start the backend.
2. Open MCP Inspector and choose **Streamable HTTP**.
3. Use `http://127.0.0.1:8000/mcp` as the server URL.
4. Configure the `Authorization` header as `Bearer <access_token>` using a short-lived development token. Do not paste a real token into project files, source control, or shared screenshots.
5. Initialize the connection, list the eight tools, and call them with their schema-defined inputs. For example, `get_menu` accepts `{"restaurant_id":"R001"}`; `add_to_cart` accepts `{"restaurant_id":"R001","dish_id":"D0001","quantity":1}`; `place_order` accepts `{"confirmation_id":"<confirmation_id returned by preview_order>"}`.

The MCP purchase flow is `add_to_cart` → `preview_order` → obtain explicit user approval → `place_order`. Preview does not create an order. Confirmation IDs are generated with a cryptographically secure random source; only their SHA-256 digests are stored. Placement locks the confirmation and cart, rechecks restaurant/dish availability and live prices, verifies cart version and fingerprint, and consumes the confirmation in the same database transaction as order creation. Expired, replayed, cross-user, or stale-cart confirmations are rejected. The MCP server does not claim delivery; order tracking returns the persisted lifecycle status.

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

The provided dataset supplies restaurant coordinates and dish preparation minutes, but not categories, delivery fees, delivery addresses, or a routing service. Imported dishes therefore have no category until one is supplied by a later catalog integration. Restaurant delivery fees default to a disclosed flat estimate of ₹30. ETA is a deterministic estimate: restaurant search uses the ceiling of the average available-dish preparation time, order ETA uses the longest selected dish preparation time, and both add 9 travel minutes (assumed 3 km at 20 km/h). These values are estimates, not live routing/GPS data. `is_open` is the dataset's availability flag; opening hours are preserved but not interpreted as a live schedule.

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

The API persistence and authentication tests use the configured PostgreSQL database. They do not substitute an in-memory or SQLite database. Configure a dedicated test database before running them against data that must be kept. Commerce test fixtures use isolated UUID records and clean them up after each test.

`tests/test_mcp.py` starts the actual Uvicorn application and uses the official MCP Python SDK client against `/mcp`; it covers tool discovery and execution, token validation, ownership, invalid inputs, confirmation expiry/cart binding, and concurrent replay prevention. Run the full suite with `python -m pytest tests -v`.
