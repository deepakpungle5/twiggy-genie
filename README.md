# Twiggy Genie

**AccioJob India AI Open 2026 — AI Engineer, Build track**

Twiggy Genie helps people who need food choices to respect dietary
preferences and allergen restrictions discover restaurants and dishes through
conversation, manage a persistent cart, and review an order before deciding
whether to confirm it. Search and menu results are filtered using the
authenticated user's saved diet and allergen restrictions.

## Project links

- **GitHub:** [deepakpungle5/twiggy-genie](https://github.com/deepakpungle5/twiggy-genie)
- **Frontend (Vercel):** [twiggy-genie-blush-ten.vercel.app](https://twiggy-genie-blush-ten.vercel.app/)
- **Backend (Render):** [twiggy-genie-api1.onrender.com](https://twiggy-genie-api1.onrender.com)
- **MCP endpoint:** [Streamable HTTP `/mcp`](https://twiggy-genie-api1.onrender.com/mcp)

These are the supplied deployment URLs. This documentation update did not
probe them; listing a URL does not establish current availability or runtime
behavior.

## Architecture and capabilities

The Next.js frontend uses same-origin API routes for browser requests. Those
server routes authenticate to the FastAPI service, which applies per-user
commerce rules and persists profiles, carts, and orders in PostgreSQL hosted
on Neon. The server-side agent connects to the backend's stateless
Streamable HTTP MCP endpoint using the signed-in user's bearer token.

The MCP server exposes nine tools: `search_restaurants`, `get_menu`,
`add_to_cart`, `view_cart`, `preview_order`,
`acknowledge_high_value_order`, `place_order`, `track_order`, and
`cancel_order`. The model can call only five: restaurant search, menu, cart
updates, cart viewing, and order tracking. Preview, confirmation,
high-value acknowledgement, placement, and cancellation remain
application-controlled.

The normal order path is add to cart → preview → explicit user confirmation
→ placement. Orders above ₹2,000 require a separate high-value
acknowledgement. Tracking reads the resulting persisted order status. A
preview is not an order, and a valid preview identifier alone does not prove
human consent for direct REST/MCP clients.

The supplied challenge catalog contains **120 restaurants and 3,000 dishes**.
See [ARCHITECTURE.md](./ARCHITECTURE.md) for request flow, trust boundaries,
and known limitations; the [backend guide](./backend/README.md) documents
local database setup and MCP; the [frontend guide](./frontend/README.md)
covers frontend configuration and chat behavior.

## Evaluation

The fresh local report dated 2026-12-27 records the deterministic
`backend_policy_only` evaluation:

- Total intents: **40**
- Evaluated: **14**; passed: **14**; failed: **0**
- Unobservable: **26**
- Pass rate: **1.0 (100% of evaluated intents)**
- Live model calls: **false**; order placement enabled: **false**

This is **14/14 evaluated intents**, not 40/40. The 26 unobservable intents
cover assistant response behavior this backend-only evaluator does not
observe, including confirmation wording, refusal/alternatives, injection
handling, clarifying questions, and high-value acknowledgement wording. The
evaluation does not measure live-model response quality.
The generated JSON is local evaluation output and is not included in this
submission's documentation changes.

## Local development

1. Follow [backend setup](./backend/README.md) and prepare a dedicated local
   PostgreSQL database. Import the supplied dataset if needed.
2. Follow [frontend setup](./frontend/README.md), configure server-only
   environment variables locally, and start the backend and frontend in
   separate terminals.
3. Open `http://localhost:3000` and use signup, login, or quick start.

The official dataset is kept outside Git. Backend tests require an explicitly
configured local PostgreSQL `TEST_DATABASE_URL` whose database name contains
`test`; they never fall back to `DATABASE_URL`:

```powershell
psql -U <local-postgres-user> -c "CREATE DATABASE twiggy_local_test;"
$env:TEST_DATABASE_URL = "postgresql+psycopg://<local-user>:<local-password>@localhost:5432/twiggy_local_test"
Set-Location backend
python -m pytest
```

Replace placeholders locally; do not put real credentials in project files.
The isolated database-guard test does not connect to PostgreSQL:

```powershell
Set-Location backend
python -m pytest tests/test_test_database_guard.py -q
```

Frontend tests use deterministic mock-model coverage and do not require live
LLM credentials:

```powershell
Set-Location frontend
npm test
npx next typegen
npx tsc --noEmit
npm run lint
npm run build
```

The live chat route requires server-only `LLM_API_KEY` and `LLM_MODEL`. Mock
tests do not establish live model quality.

## Demo and smoke-test walkthrough

For a product walkthrough, sign in, search a city and dietary preference,
inspect a restaurant menu, add a dish to the cart, and request an order
preview. Stop at the preview unless you intentionally want to place an order;
placement requires explicit confirmation, with a second acknowledgement for
orders above ₹2,000. Use an existing non-production order to demonstrate
tracking.

The backend smoke script checks health, evaluation-token creation, safe REST
catalog output, and authenticated MCP initialization/tool listing. It also
checks rejection of a known soy-incompatible cart addition; it does not place
or cancel orders:

```powershell
Set-Location backend
python ..\scripts\smoke.py --help
python ..\scripts\smoke.py --base-url http://127.0.0.1:8000 --city Delhi
```

The smoke script may create and persist an evaluation profile. The command
above targets a local backend; if using a hosted backend, use a seeded
non-production deployment and an approved profile-retention procedure. Do not
run it against production unless separately approved. This command is
documented, not executed or independently verified here.

## Safety and known limitations

Restaurant search and menus use saved diet, profile allergens, and cart
exclusions. Unsupported chat-stated allergens pause discovery and ordering;
the warning-gated reset clears only that block. Catalog allergen data can be
incomplete and does not establish cross-contamination safety. Delivery ETAs
are deterministic estimates, not live routing, and dataset opening status is
not a live-hours check.

Order preview and placement are application-controlled in the normal Genie
flow. A valid preview ID is not proof of human consent for direct REST/MCP
clients, and an MCP acknowledgement call alone does not prove informed
consent. See [ARCHITECTURE.md](./ARCHITECTURE.md) for details.
