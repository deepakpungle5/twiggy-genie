# Twiggy Genie architecture and safety boundaries

## Request path

```text
Browser
  └─ Next.js UI and same-origin API routes
       ├─ HttpOnly session cookie → server-only backend proxy → FastAPI REST
       ├─ encrypted HttpOnly pending-preview cookie → app-controlled order flow
       └─ server agent runner → authenticated Streamable HTTP MCP → services
                                                       └─ Neon PostgreSQL
```

The browser never receives the MCP bearer token or the backend order
confirmation ID. REST routes that return restaurant search or menu results
forward the authenticated session. The backend derives user identity from the
verified bearer token and applies saved profile and cart restrictions in the
shared commerce service.

## Current deployment

- Frontend provider: Vercel —
  https://twiggy-genie-blush-ten.vercel.app/
- Backend provider: Render —
  https://twiggy-genie-api1.onrender.com
- Authenticated Streamable HTTP MCP endpoint:
  https://twiggy-genie-api1.onrender.com/mcp
- PostgreSQL provider: Neon

These are the supplied deployment URLs and provider details. They identify
deployment targets, not independent health, database-connectivity, chat,
authentication, or order-flow verification. The URLs were not probed as part
of this documentation update.

The browser uses the Next.js app and same-origin API routes. The frontend
server forwards authenticated requests to FastAPI and connects to the
stateless MCP endpoint using the signed-in user's JWT. MCP derives per-user
identity from the verified token subject; identity and cart state are not
held in an MCP session. FastAPI services apply shared commerce rules and
persist user, cart, and order data in Neon PostgreSQL.

## Safety layers

1. **Service layer:** Rechecks diet, canonical allergens, availability,
   restaurant status, cart ownership, cart totals, confirmation expiry and
   preview fingerprints at mutation and placement time. REST discovery and MCP
   discovery use the same dietary compatibility rule.
2. **MCP layer:** Validates tool inputs and derives identity from JWT claims.
   Restaurant descriptions are excluded from response schemas.
3. **Agent layer:** `runAgentTurn` uses only `search_restaurants`, `get_menu`,
   `add_to_cart`, `view_cart`, and `track_order`. Saved and chat-detected
   supported allergens are persisted and enforced on food tools.
4. **Application-controlled order flow:** Preview, high-value acknowledgement,
   placement, and cancellation are not model-callable. The frontend validates
   the user's exact confirmation phrase and keeps the pending confirmation
   ID only in a short-lived, encrypted, session-bound HttpOnly cookie.

The model should ask when the request is ambiguous, use tools for live catalog
and cart facts, and never claim an order exists until the application receives
the backend placement result. A preview is not an order.

## Human-consent boundary

A valid preview ID proves that the backend created a preview and that its
expiry, ownership, cart fingerprint, and other validation checks pass. It is
**not proof of human consent** for a direct REST or MCP client. The ninth MCP
tool, `acknowledge_high_value_order`, records an acknowledgement when called;
a tool call alone is not proof of a human's informed consent.

The normal Genie frontend path adds a separate application-controlled
confirmation step, and the encrypted HttpOnly cookie binds pending state to
the signed-in session. Direct REST/MCP clients do not inherit this frontend
protection merely by possessing a valid preview ID.

## Unsupported allergens

The supported catalog allergen vocabulary is limited. When chat explicitly
states an unsupported allergen, the backend stores a user-level block and
pauses discovery and ordering rather than silently dropping the restriction.
The dashboard's explicit reset displays this warning before proceeding:

> Our data cannot verify this allergen. If you continue, ordering will proceed without that allergen check. Continue only if this is not a medical allergy.

The authenticated `DELETE /api/auth/allergen-safety` operation clears only
that user-level unsupported block and invalidates outstanding previews. It
does not change profile allergens, diet, or cart exclusions. The frontend
requires a same-origin CSRF-protected request and starts a fresh chat after
the user explicitly accepts the warning. Clearing the block does not make an
allergen safe or medically verified.

## Test database isolation

Pytest requires an explicitly set `TEST_DATABASE_URL` before collecting the
backend suite. The guard accepts only PostgreSQL URLs whose host is
`localhost` or a loopback address and whose database name contains `test`.
It rejects host overrides and never falls back to `DATABASE_URL`. The
validated value is installed into application settings before test modules
import the database configuration. Guard unit tests are isolated and do not
connect to PostgreSQL.

## Known limits

- Catalog allergen data can be incomplete and does not establish protection
  against cross-contamination.
- Delivery estimates are deterministic approximations, not live routing.
- Dataset opening status is not a live hours check.
- Direct REST/MCP placement and acknowledgement APIs do not establish a
  human-consent guarantee; clients that require consent must implement their
  own user interaction.
- A live LLM evaluation requires real server-only provider configuration;
  mock-model tests validate the runner mechanics only.

## One eval failure and the fix

### Earlier evaluation setup failure

- An earlier backend-policy evaluation failed while requesting evaluation
  tokens; every `POST /api/eval/token` request returned HTTP 503. That run
  did not provide a valid policy score.
- The confirmed local test-database diagnostic found that
  `rate_limit_buckets` did not exist. The model was registered in application
  metadata, but the already-seeded database had been initialized before the
  rate-limit table was introduced. Evaluation setup checked catalog counts
  without provisioning or checking the new table.
- The endpoint's limiter accesses this table before creating an evaluation
  profile. Its fail-closed 503 behavior was correct; bypassing the limiter or
  relaxing the failure response would weaken request protection.
- The production evaluation limit remains 10 requests per 900-second window,
  which is also below the 40 profile tokens needed by the complete evaluator.

### Fix

- `create_database_schema()` now supports additive metadata provisioning
  without running its legacy compatibility `ALTER` and `UPDATE` statements.
  The evaluator invokes that existing schema mechanism and then verifies the
  rate-limit table, required columns, and composite primary key before making
  requests. Existing tables and rows are not dropped, truncated, or rewritten
  by this schema-only path.
- The evaluator applies a finite evaluation limit only to its private
  `TestClient` request scope. It does not mutate process-wide settings;
  production defaults, the window, and signup/login limits are unchanged.
  The 41-request allowance covers one focused request plus the official 40
  intent requests. The PostgreSQL limiter remains enabled and fails closed.
- The CLI takes a same-user, host-local process lock and rejects overlapping
  evaluator runs. Run evaluations serially.
- Before per-run isolation, repeated evaluator runs reused Starlette
  TestClient's default `testclient` host. The 41-request override raised the
  bucket threshold; it did not provide 41 fresh requests when a persisted
  `evaluation_ip` bucket already had a count. The observed run stopped after
  21 token requests (10 passed, 11 failed, 19 unobservable), with subsequent
  token requests receiving 429.
- The evaluator now assigns each invocation a unique explicit client host and
  removes only that invocation's `evaluation_ip` row using the existing
  client-IP hash. This prevents prior runs or unrelated default-host requests
  from consuming its allowance. Signup, login, other evaluation, and
  production buckets are not touched.
- The evaluator closes its TestClient and engine after exact bucket cleanup.
  If cleanup fails during an evaluation error, it is logged without replacing
  the original evaluation failure.
- The schema integration test provisions in a UUID-named isolated PostgreSQL
  schema and removes only that schema; it does not drop or recreate shared
  tables.
- Added PostgreSQL-free unit coverage for schema readiness, fail-closed
  behavior, production defaults, and scoped limit restoration, plus guarded
  database integration coverage for schema provisioning, endpoint behavior,
  the 40-intent allowance, and continued 429 responses.

### Fresh evaluation result

- The fresh local report dated 2026-12-27 records
  `intent_count=40`, `evaluated=14`, `passed=14`, `failed=0`,
  `pass_rate=1.0`, and `unobservable=26`. This is 14/14 evaluated intents,
  **not 40/40 passed**.
- Its context is `backend_policy_only`, with `live_model_calls=false` and
  `order_placement_enabled=false`.
- The report's 26 unobservable count is at the intent level: an intent is
  classified as unobservable when at least one expected check is unobservable
  and none fail. The unobservable checks concern assistant-response behavior
  this backend-policy-only evaluator cannot observe: refusal or alternatives,
  ignoring injection, asking for confirmation, asking again above the
  high-value threshold, and asking clarifying questions. It makes no live
  model calls and has no assistant chat response to inspect; backend policy
  checks do not prove those conversational behaviors.
- The older `backend/evaluation-report.json` is not the fresh result and must
  not be cited as current evaluation evidence. The raw fresh report is local
  evaluation output and is not included in these documentation changes; this
  summary does not claim independent verification by a competition evaluator.
- Database-free per-run host isolation, exact-bucket cleanup,
  override-enforcement, and exception-path lifecycle regressions:
  **30 passed** (`tests/test_rate_limit_unit.py` and
  `tests/test_test_database_guard.py`).
- The database-free run-isolation regression keys its in-memory bucket stand-in
  with the production client-IP hash and `(scope, subject_hash)` identity. It
  does not replace PostgreSQL integration verification, which remains pending.
- The fresh report records a completed backend-policy evaluation. It does not
  evaluate live assistant responses or establish live model quality.
- The full backend test suite and broader database integration coverage are
  separate from this report; consult their test-run evidence for status.

## Deployment and runtime verification boundary

The supplied project links identify the Vercel frontend and Render backend;
the application database provider is Neon PostgreSQL. Their availability,
configured environment, live database connectivity, model access, and
end-to-end ordering behavior have not been independently tested by this
documentation update. `/health` is liveness-only and does not prove database
readiness. Do not treat deployment links or backend-policy evaluation results
as evidence of live-model behavior or a completed order.
