# Twiggy Genie frontend

The Next.js app proxies browser requests to the FastAPI backend. Keep
`BACKEND_URL` server-side; browser code should only call same-origin `/api/*`
routes. Authentication tokens are stored in the `HttpOnly` `twiggy_session`
cookie and are never returned to client code.

## Configuration

Copy `.env.example` to `.env.local`. Set `APP_ORIGIN`, `BACKEND_URL`,
`MCP_SERVER_URL`, and a private `CONFIRMATION_SECRET` of at least 32 characters.
In development, `localhost` and `127.0.0.1` are accepted as aliases only when
the scheme and port match `APP_ORIGIN`. Production requires an exact origin
match.
Generate the confirmation secret with:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

The AI model variables are used by the chat endpoint:

- `LLM_API_KEY`: provider key, configured only on the server.
- `LLM_MODEL`: provider model identifier.
- `LLM_BASE_URL`: optional OpenAI-compatible endpoint.

The chat route authenticates to Streamable HTTP MCP using the JWT held in the
HttpOnly session cookie. It exposes restaurant search, menu, cart, and tracking
tools only; order preview and placement are server-controlled. `place_order`
and cancellation are never model-callable. Chat-stated supported allergens are
normalized and saved to the user's cart before model tools run; unsupported
allergens stop recommendations and preview.

The authenticated home page is the commerce workspace: it renders restaurant
and matching-dish cards from MCP search results, loads safe menu data through
the backend proxy, and manages the live cart, restrictions, secure order review,
and tracked order status. It verifies `/api/auth/allergen-safety` before
enabling discovery or checkout and fails closed if that state cannot be read.
Dish names, catalog allergens, prices, ratings, and ETA values are rendered
from backend responses; descriptions are not displayed.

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

Run checks with `npm test`, `npm run lint`, `npx tsc --noEmit`, and
`npm run build`.
