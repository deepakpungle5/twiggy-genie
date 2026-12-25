# Twiggy Genie

Twiggy Genie is a Next.js ordering assistant backed by a FastAPI/PostgreSQL
commerce service and a stateless Streamable HTTP MCP server.

## Run locally

1. Follow [backend setup](./backend/README.md) and import the supplied dataset
   into a local PostgreSQL database.
2. Follow [frontend setup](./frontend/README.md), configure the server-only
   environment variables, then start the backend and frontend in separate
   terminals.
3. Open `http://localhost:3000`. Use signup, login, or the quick-start page.

The challenge dataset is local-only and ignored by Git. It is needed for city
validation and realistic restaurant/menu behavior.

## Tests

Backend tests refuse to run unless `TEST_DATABASE_URL` explicitly names a
PostgreSQL database on `localhost` or a loopback IP, with `test` in the
database name. They never fall back to `DATABASE_URL`. Create a dedicated
local database and set the variable only in the test shell, for example:

```powershell
psql -U <local-postgres-user> -c "CREATE DATABASE twiggy_local_test;"
$env:TEST_DATABASE_URL = "postgresql+psycopg://<local-user>:<local-password>@localhost:5432/twiggy_local_test"
Set-Location backend
python -m pytest
```

Replace placeholders locally; do not put real credentials in project files.
The database guard's unit tests do not connect and can run without the
variable:

```powershell
Set-Location backend
python -m pytest tests/test_test_database_guard.py -q
```

Frontend tests, including deterministic mock-model tests, need no live LLM
credentials:

```powershell
Set-Location frontend
npm test
npx next typegen
npx tsc --noEmit
npm run lint
```

The live chat route requires server-only `LLM_API_KEY` and `LLM_MODEL`.
Without them it returns a safe configuration error; the injected mock tests do
not use `createLanguageModel` and do not represent live model quality.

## Safety and consent

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the trust boundaries and known
limits. Restaurant search and menus are filtered on the backend using the
authenticated user's diet, profile allergens, and saved cart exclusions.
Unsupported chat-stated allergens pause discovery and ordering. The dashboard
offers an explicit, warning-gated reset that clears only that unsupported
allergen block and starts a new chat; profile allergens, diet, and cart
exclusions remain.

Order preview and placement are application-controlled in the normal Genie
flow. A valid preview ID proves backend validation of a preview, not human
consent for direct REST/MCP clients. Likewise, an MCP acknowledgement call
records an acknowledgement but does not prove informed human consent.

## Further documentation

- [Backend API, database and MCP guide](./backend/README.md)
- [Frontend configuration and chat behavior](./frontend/README.md)
- [Architecture and deployment readiness](./ARCHITECTURE.md)

## Deployment readiness (prepare only)

No hosting provider has been selected. Provider-specific build commands,
environment dashboards, network rules, database attachment, and rollback
buttons remain pending that choice. Do not treat this checklist as a deployment
or run the production dataset import until the production target is approved.

### Backend

- Production start command, from `backend/`:
  `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000`
  (no `--reload`; adapt port binding only to the selected host).
- Inject `DATABASE_URL` and `JWT_SECRET_KEY` explicitly. Do not deploy
  `backend/.env`; the application has no fallback to `TEST_DATABASE_URL`.
- Set backend `CORS_ORIGINS` to the exact HTTPS app origin and set exact JSON
  arrays for `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`. Never use wildcards
  in production.
- `/health` returns `{"status":"ok"}` without a database query. It is a
  liveness endpoint, not a database-readiness check.
- For the initial cloud dataset import, use the guarded command in
  [backend README](./backend/README.md#initial-cloud-dataset-import) only after
  verifying the target cloud database and taking an appropriate backup. It
  refuses localhost and test-named databases, provisions only through the
  additive existing schema mechanism, and skips existing external IDs without
  updating rows. **This command has not been run.**

### Smoke test

From `backend/` using an environment that has the backend requirements installed:

```powershell
python ..\scripts\smoke.py --help
python ..\scripts\smoke.py --base-url https://api.example.com --city Delhi
```

The first command only prints help. The second contacts the selected backend,
creates a fresh, dedicated evaluation profile as its test identity, checks health, token
creation, MCP initialize/tools/list and safe restaurant/menu outputs, and
attempts one known soy-incompatible catalog add that must be rejected. It does
not place/cancel orders or payments. It requires the official seeded dataset,
including the known `R003`/`D0051` soy fixture. The profile persists; neither
the script nor API automatically deletes it. Use a staging database, then
apply an approved, narrowly scoped retention/cleanup procedure. Do not add or
rely on a public user-deletion endpoint. Never run against production without
an explicit profile-retention approval.

### Pre-deployment checklist

- Select a provider and review its networking, persistent environment,
  outbound MCP/model access, TLS, logging, and health-check behavior.
- Establish and back up a dedicated cloud PostgreSQL database. Confirm
  `DATABASE_URL` uses TLS according to that provider's guidance.
- Review the dataset source/version and run the explicit import command once.
- Inject backend and frontend secrets through the provider's secret manager;
  verify the frontend/backend origin relationship and MCP Host/Origin allowlists.
- Run lint, type checks, tests against a validated local test database, build,
  and the smoke script against a seeded staging deployment.
- Confirm HTTPS cookies, origin protection, authentication, and rate limits.
  Do not place a real order as a smoke test.

### Post-deployment verification and rollback

- Confirm backend `/health` liveness, API token creation, MCP initialization
  and expected tool list, safe allergen rejection, and no catalog descriptions
  in public restaurant/menu responses.
- Confirm frontend login, same-origin API proxying, chat/tool behavior, and
  order preview/confirmation boundaries using a non-production account.
- Review sanitized logs and provider metrics; independently verify PostgreSQL
  connectivity because `/health` does not test the database.
- Keep the public live link available and monitored through **31 January 2027**.
- For rollback, revert the application release to the previously verified
  artifact and preserve the database. The importer is additive; do not drop
  tables or delete imported rows as an application rollback. Schema rollback
  and data repair require an approved backup/restore or provider-specific DBA
  procedure.

Provider-specific deployment and rollback instructions remain **PENDING**
until a hosting provider is selected.
