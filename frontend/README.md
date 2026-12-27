# Twiggy Genie frontend

The Next.js app proxies browser requests to the FastAPI backend. Keep
`BACKEND_URL` server-side; browser code should only call same-origin `/api/*`
routes. Authentication tokens are stored in the `HttpOnly` `twiggy_session`
cookie and are never returned to client code.

## Hosted application

- Production frontend (Vercel): https://twiggy-genie-blush-ten.vercel.app/
- Backend API origin (Render): https://twiggy-genie-api1.onrender.com
- Streamable HTTP MCP endpoint:
  https://twiggy-genie-api1.onrender.com/mcp

These are the supplied deployment URLs. This documentation update did not
probe them or independently verify their runtime behavior.

## Configuration

Set server-only variables in the hosting environment (or in an untracked
`.env.local` for development); do not place secrets in browser code or
`NEXT_PUBLIC_*` variables. The chat-history budgets are public build-time
settings.

| Variable | Purpose | Required | Server-only |
| --- | --- | --- | --- |
| `APP_ORIGIN` | Exact public frontend origin used by origin/CSRF checks. | Yes, for protected browser requests. | Yes |
| `BACKEND_URL` | FastAPI HTTP(S) origin; code rejects paths other than `/`. | Yes, for backend-proxy routes. | Yes |
| `MCP_SERVER_URL` | MCP endpoint; path must be `/mcp` or `/mcp/`. Remote HTTP is rejected; HTTPS is required except loopback development. | Yes, for chat tools. | Yes |
| `CONFIRMATION_SECRET` | Key material for AES-GCM encrypted, session-bound order-preview cookies; at least 32 characters. | Yes, for secure preview/confirmation flows. | Yes |
| `LLM_PROVIDER` | Chat provider: `google` (default) or `openai`. | No; defaults to `google`. | Yes |
| `LLM_API_KEY` | OpenAI or Google provider credential used by the server-side chat model. | Yes, for live chat. | Yes |
| `LLM_MODEL` | Provider-specific model ID. Defaults to `gemini-3.8-flash` with Google; required for OpenAI. | No for Google; yes for OpenAI. | Yes |
| `LLM_FALLBACK_MODEL` | Explicit optional Google fallback model ID; unset disables automatic fallback. | No. | Yes |
| `LLM_BASE_URL` | Optional custom OpenAI-compatible endpoint; non-loopback HTTP is rejected. Not supported with `LLM_PROVIDER=google`. | No; OpenAI only. | Yes |
| `NEXT_PUBLIC_CHAT_HISTORY_MAX_MESSAGES` | Maximum chat-history messages sent per request (default 20, maximum 20). | No. | No |
| `NEXT_PUBLIC_CHAT_HISTORY_MAX_TOKENS` | Approximate chat-history token budget per request (default 8,000, maximum 8,000). | No. | No |

Chat history is trimmed by complete user turns to the configured message/token
budget and a 48 KB serialized request-body budget, below the API route's 64 KB
request-size guard. The latest user message and pending tool interactions are
never truncated; if they alone exceed the budget, the request fails explicitly.
Token usage is estimated from serialized UTF-8 size, not provider tokenizer
counts.

The default chat provider is now Google Gemini, using the stable
[`gemini-3.8-flash` model](https://aistudio.google.com/docs/models/gemini-3.8-flash.md).
The Google provider uses `LLM_API_KEY`; if `LLM_MODEL` is unset, it selects
`gemini-3.8-flash`. Gemini 3.8 Flash supports function calling used by the chat
agent. To keep using OpenAI, explicitly set `LLM_PROVIDER=openai` and provide an
OpenAI model ID in `LLM_MODEL`; optional `LLM_BASE_URL` remains OpenAI-only.
A non-empty `LLM_BASE_URL` with Google is a configuration error. Restart the
Next.js development server after changing provider or model environment
variables so the server reloads them.

Automatic fallback is opt-in and Google-only. Set `LLM_FALLBACK_MODEL` to an
explicit model ID that is available to your Google API project and supports
streaming function calls. There is no built-in fallback model. The runner makes
at most one fallback attempt, only for transient provider HTTP statuses
`408`, `429`, `500`, `502`, `503`, or `504`, or when no user-visible text or
tool activity arrives within 15 seconds. Fallback is allowed only before
visible output, tool activity, or side effects begin. It never falls back for
authentication, permission, invalid-request, or configuration errors, or after
a tool/side effect has started. The official
[Gemini 3.6 Flash documentation](https://aistudio.google.com/docs/models/gemini-3.6-flash)
lists `gemini-3.6-flash` as stable and supports function calling; this does not
guarantee access for every API project. Configure the fallback explicitly only
after verifying project access, then restart Next.js.
The fallback ID must differ from the primary `LLM_MODEL`.

`APP_ORIGIN` must be the browser-visible frontend origin. `BACKEND_URL` must
point to the backend API origin. `MCP_SERVER_URL` must point to the same backend
deployment with `/mcp` appended. The backend's `CORS_ORIGINS` must include the
exact frontend origin; its `MCP_ALLOWED_HOSTS` must allow the backend host and
`MCP_ALLOWED_ORIGINS` must allow the frontend origin. Production URLs must use
HTTPS. Development's localhost aliases are accepted only when scheme and port
match; production requires exact origin matching. For the supplied deployments,
the frontend origin is `https://twiggy-genie-blush-ten.vercel.app`, the backend
origin is `https://twiggy-genie-api1.onrender.com`, and its MCP endpoint is
the backend origin plus `/mcp`.

Generate and store secret values with an approved local/host secret manager.
Never commit generated values. `BACKEND_URL`, `MCP_SERVER_URL`,
`CONFIRMATION_SECRET`, `LLM_API_KEY`, and `LLM_BASE_URL` must never be exposed
to browser-side code. `APP_ORIGIN` and `LLM_MODEL` are also configured and
consumed server-side; do not add `NEXT_PUBLIC_` prefixes to any of these
variables.

The chat route authenticates to Streamable HTTP MCP using the JWT held in the
HttpOnly session cookie. `lib/agent-runner.ts` owns the injectable AI SDK turn
and its tool allowlist: restaurant search, menu, cart, and tracking tools only.
Order preview, high-value acknowledgement, placement, and cancellation are
application-controlled. `place_order`, `preview_order`, `cancel_order`, and
`acknowledge_high_value_order` are never model-callable. Chat-stated supported
allergens are normalized and saved to the user's cart before model tools run;
unsupported allergens pause recommendations and ordering.

The chat API route exports `maxDuration = 60`, setting its route duration to
60 seconds. Actual limits may depend on the Vercel plan and platform
configuration. The backend proxy applies a 30-second timeout to each backend
fetch; MCP initialization has 8-second and 15-second client timeouts. These
are application request timeouts, distinct from the route's `maxDuration`
setting.

The root layout imports Geist and Geist Mono through `next/font/google`.
Next.js downloads these fonts during `next build`; if Google Fonts cannot be
reached during the build, the build can fail before deployment. No local-font
fallback is configured.

The authenticated home page is the commerce workspace: it renders restaurant
cards from authenticated backend search results, loads safe menu data through
the authenticated backend proxy, and manages the live cart,
restrictions, secure order review, and tracked order status. It verifies
`/api/auth/allergen-safety` before enabling discovery or checkout and fails
closed if that state cannot be read. Dish names, catalog allergens, prices,
ratings, and ETA values are rendered from backend responses; descriptions are
not displayed.

When unsupported allergens block the user's account, the dashboard explains
why and offers “Clear block and start a new chat.” The action requires explicit
browser confirmation with the warning: “Our data cannot verify this allergen.
If you continue, ordering will proceed without that allergen check. Continue
only if this is not a medical allergy.” It calls the authenticated,
CSRF/origin-protected reset route, which clears only the unsupported-allergen
block and invalidates pending previews. Saved diet, profile allergens, and cart
exclusions remain in force. A visible status explains that the new chat has
started and that the allergen is not verified or safe.

Order previews omit the backend confirmation ID from JSON and store it only in
a short-lived, AES-GCM-encrypted, HttpOnly cookie bound to the current session.
Placement requires a separate explicit confirmation. Totals above ₹2,000
require an additional distinct acknowledgement. Confirmation IDs are never
sent to the model or exposed in browser-readable state.

## Development

```bash
npm install
npm run dev
```

Run deterministic mock-model tests without `LLM_API_KEY` or `LLM_MODEL`:

```bash
npm test -- tests/agent.test.ts tests/agent-runner.test.ts
```

The agent runner receives the model as a dependency, so these tests do not
call the live provider. A live chat request still needs the server-only
`LLM_API_KEY` and `LLM_MODEL`; without them the route reports that the language
model is not configured. No live LLM result is implied by the mock suite.

Run checks with:

```bash
npm test
npm run lint
npx next typegen
npx tsc --noEmit
npm run build
```

Run `npx next typegen` before `npx tsc --noEmit` on a fresh clone so Next.js
route types exist before the TypeScript check.

## Order consent boundary

The confirmation ID is never returned to browser JavaScript or sent to the
model; the Next server stores it in the encrypted, HttpOnly,
session-bound preview cookie. The normal Genie UI asks for an exact normalized
confirmation phrase before placement. A valid preview ID is not proof of human
consent for direct REST/MCP clients, and an MCP high-value acknowledgement
tool call alone does not prove informed human consent. See the root
[architecture notes](../ARCHITECTURE.md).
