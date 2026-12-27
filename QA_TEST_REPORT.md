# Twiggy Genie QA Test Report

Date: 2026-12-27
Scope: Existing worktree; no production services or production databases contacted.

## 1. Project areas inspected

- Git status and existing uncommitted changes.
- Frontend tests, Vitest configuration, auth forms, dashboard, catalog, profile UI,
  order-confirmation proxy, chat/agent implementation, and API route handlers.
- Backend auth and commerce API routes/schemas, commerce services, database-test
  guard and pytest fixtures, MCP auth/server/tool definitions, and existing tests.
- Build and lint scripts and local test-DB validation rules.

No environment files were opened or printed. `TEST_DATABASE_URL` was checked
without exposing its value; it is unset in the process environment.

## 2. Test plan inventory

This inventory includes all **198 requested scenarios**. Status applies to the
named case unless a specific status is noted in its row.

Status definitions:

- **PASS** — directly exercised by a test or visual check listed in §3.
- **BLOCKED** — requires database-backed tests; they were not started.
- **NOT VERIFIED** — no safe, direct test was available in this run.

### A. Authentication & authorization (18)

| ID | Scenario | Status |
|---|---|---|
| A01 | Valid signup | BLOCKED |
| A02 | Duplicate email signup | BLOCKED |
| A03 | Invalid email | BLOCKED |
| A04 | Weak password | BLOCKED |
| A05 | Missing signup fields | BLOCKED |
| A06 | Valid login | BLOCKED |
| A07 | Invalid password | BLOCKED |
| A08 | Unknown email | BLOCKED |
| A09 | Logout | BLOCKED |
| A10 | Expired token | BLOCKED |
| A11 | Missing token | BLOCKED |
| A12 | Invalid token | BLOCKED |
| A13 | Tampered token | BLOCKED |
| A14 | Protected endpoint without authentication | BLOCKED |
| A15 | User A cannot access User B profile/cart/orders | BLOCKED |
| A16 | Session persistence and refresh | NOT VERIFIED |
| A17 | HttpOnly session cookie; frontend response does not expose token | PASS — frontend proxy unit tests |
| A18 | No credentials/tokens in frontend responses or logs | PASS — proxy/stream sanitization unit tests; runtime logs not exhaustively audited |

### B. User profile & preferences (10)

| ID | Scenario | Status |
|---|---|---|
| B01 | Fetch current-user profile | BLOCKED |
| B02 | Update supported preferences | BLOCKED |
| B03 | City validation | BLOCKED |
| B04 | Diet validation for veg/Jain/eggetarian/nonveg | BLOCKED |
| B05 | Allergen preferences | BLOCKED |
| B06 | Budget validation | BLOCKED |
| B07 | Invalid or missing profile data | BLOCKED |
| B08 | Profile isolation between users | BLOCKED |
| B09 | Profile UI renders supplied API values | PASS — component regression test |
| B10 | Missing profile fields have safe fallbacks; empty allergens show None | PASS — component regression test |

### C. Restaurant catalog (18)

| ID | Scenario | Status |
|---|---|---|
| C01 | Restaurant listing | BLOCKED |
| C02 | Restaurant search | BLOCKED |
| C03 | Cuisine filtering | BLOCKED |
| C04 | Vegetarian filtering | BLOCKED |
| C05 | Dish-name search | BLOCKED |
| C06 | Strict less-than dish-price filter | BLOCKED |
| C07 | Under-₹300 cases at ₹299/₹300/₹301 | BLOCKED |
| C08 | Open restaurant filter | BLOCKED |
| C09 | Delivery ETA filter | BLOCKED |
| C10 | Empty search results | BLOCKED |
| C11 | Invalid filters | BLOCKED |
| C12 | Backend pagination | BLOCKED |
| C13 | First five displayed initially | PASS — pagination helper/component regression test |
| C14 | Show More reveals/fetches the next page | PASS — helper/component coverage; live catalog fetch not verified |
| C15 | Show Less returns to first five | PASS — component regression test |
| C16 | Search/filter change resets pagination | NOT VERIFIED — no interaction-level test |
| C17 | Combined search and filters | BLOCKED |
| C18 | Available/profile-compatible dishes determine matches | BLOCKED |

### D. Menu & food compatibility (12)

| ID | Scenario | Status |
|---|---|---|
| D01 | Fetch a real restaurant menu | BLOCKED |
| D02 | Available and unavailable dishes | BLOCKED |
| D03 | Veg/nonveg compatibility | BLOCKED |
| D04 | Jain compatibility | BLOCKED |
| D05 | Allergen matches | BLOCKED |
| D06 | Unsupported allergens block unsafe behavior | BLOCKED |
| D07 | Missing allergen metadata behavior | BLOCKED |
| D08 | Dish price accuracy | BLOCKED |
| D09 | Quantity and valid menu item IDs | BLOCKED |
| D10 | Invalid restaurant/dish IDs | BLOCKED |
| D11 | Closed restaurant behavior | BLOCKED |
| D12 | No fabricated menu/prices/ETAs | NOT VERIFIED — no live catalog data was queried |

### E. Cart (19)

| ID | Scenario | Status |
|---|---|---|
| E01 | Add one item | BLOCKED |
| E02 | Add multiple items | BLOCKED |
| E03 | Increase quantity | BLOCKED |
| E04 | Decrease quantity | BLOCKED |
| E05 | Remove item | BLOCKED |
| E06 | Empty cart | BLOCKED |
| E07 | Add unavailable item | BLOCKED |
| E08 | Add from another restaurant | BLOCKED |
| E09 | Zero/negative/excessive quantity | BLOCKED |
| E10 | Invalid cart item ID | BLOCKED |
| E11 | Subtotal calculation | BLOCKED |
| E12 | Line total calculation | BLOCKED |
| E13 | Budget enforcement | BLOCKED |
| E14 | Max-total enforcement | BLOCKED |
| E15 | Saved allergen exclusions | BLOCKED |
| E16 | Profile compatibility enforcement | BLOCKED |
| E17 | User A cannot read/modify User B cart | BLOCKED |
| E18 | Concurrent cart update handling | BLOCKED |
| E19 | Cart UI totals equal backend totals | NOT VERIFIED — no authenticated cart |

### F. Order preview & confirmation (14)

| ID | Scenario | Status |
|---|---|---|
| F01 | Preview valid cart | BLOCKED |
| F02 | Preview empty cart | BLOCKED |
| F03 | Preview invalid items | BLOCKED |
| F04 | Preview allergen conflict | BLOCKED |
| F05 | Preview budget conflict | BLOCKED |
| F06 | Preview expiration | BLOCKED |
| F07 | Preview/cart version mismatch | BLOCKED |
| F08 | Cart changed after preview | BLOCKED |
| F09 | Confirmation ID ownership | BLOCKED |
| F10 | Confirmation replay prevention | BLOCKED |
| F11 | Confirmation ID is not exposed to browser JS | PASS — proxy unit test |
| F12 | Encrypted HttpOnly confirmation cookie | PASS — proxy unit test |
| F13 | Dismissal clears only pending confirmation state | PASS — mocked route unit test |
| F14 | Preview and placement totals match | BLOCKED |

### G. Order placement & high-value safeguards (16)

| ID | Scenario | Status |
|---|---|---|
| G01 | Order below ₹2,000 | BLOCKED |
| G02 | Order exactly ₹2,000 | BLOCKED |
| G03 | Order above ₹2,000 | BLOCKED |
| G04 | High-value order requires separate acknowledgement | BLOCKED |
| G05 | Ordinary “yes” cannot replace acknowledgement | PASS — mocked agent/route unit coverage; backend integration BLOCKED |
| G06 | Acknowledgement alone cannot skip initial confirmation | PASS — mocked agent unit coverage; backend integration BLOCKED |
| G07 | Wrong acknowledgement phrase | PASS — mocked agent unit coverage |
| G08 | Expired acknowledgement | BLOCKED |
| G09 | Replayed acknowledgement | BLOCKED |
| G10 | Acknowledgement belongs to another user | BLOCKED |
| G11 | Cart modification after acknowledgement | BLOCKED |
| G12 | Successful simulated order | BLOCKED |
| G13 | Duplicate placement prevention | BLOCKED |
| G14 | Order ownership validation | BLOCKED |
| G15 | No order before all confirmations | PASS — mocked agent/route unit coverage; backend integration BLOCKED |
| G16 | Backend placement failure is not reported as success | PASS — mocked stream/route failure tests |

### H. Order tracking & cancellation (12)

| ID | Scenario | Status |
|---|---|---|
| H01 | Track valid order | BLOCKED |
| H02 | Track unknown order | BLOCKED |
| H03 | Track another user's order | BLOCKED |
| H04 | Every supported status | BLOCKED |
| H05 | Status derived from order age | BLOCKED |
| H06 | ETA display | BLOCKED |
| H07 | Eligible-order cancellation | BLOCKED |
| H08 | Ineligible-order cancellation | BLOCKED |
| H09 | Repeated cancellation | BLOCKED |
| H10 | Cancellation ownership | BLOCKED |
| H11 | UI displays real ID/status | NOT VERIFIED — no authenticated order history |
| H12 | No false live-location/logistics claim | PASS — source review only; runtime tracking not verified |

### I. MCP server & tool security (15)

| ID | Scenario | Status |
|---|---|---|
| I01 | Streamable HTTP MCP endpoint | BLOCKED |
| I02 | MCP authentication required | BLOCKED |
| I03 | Missing/invalid bearer token | BLOCKED |
| I04 | User-scoped tool execution | BLOCKED |
| I05 | Valid tool input validation | BLOCKED |
| I06 | Invalid tool arguments | BLOCKED |
| I07 | Tool error handling | BLOCKED |
| I08 | Structured tool responses | BLOCKED |
| I09 | No cross-user leakage | BLOCKED |
| I10 | Prompt injection in restaurant/dish descriptions | BLOCKED |
| I11 | Model cannot directly call restricted placement tools | PASS — frontend allowlist unit test; MCP runtime BLOCKED |
| I12 | Model allowlist is the intended five tools | PASS — frontend agent unit test |
| I13 | Application-controlled confirmation and placement | PASS — mocked agent/confirmation unit tests; backend integration BLOCKED |
| I14 | MCP execution remains intact without trace UI | NOT VERIFIED at runtime; source confirms backend/tool execution is separate from removed UI |
| I15 | Tool errors do not produce false success | PASS — mocked agent/stream tests; MCP runtime BLOCKED |

The nine registered tools inspected were `search_restaurants`, `get_menu`,
`add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`,
`cancel_order`, and `acknowledge_high_value_order`. MCP integration tests were
not run.

### J. AI chat & streaming (24)

| ID | Scenario | Status |
|---|---|---|
| J01 | Normal food request | PASS — mocked stream/agent suite |
| J02 | Vegetarian request | PASS — rule/unit coverage; backend catalog BLOCKED |
| J03 | Jain request | PASS — rule/unit coverage; backend catalog BLOCKED |
| J04 | Budget-constrained request | NOT VERIFIED end-to-end |
| J05 | Allergen-constrained request | PASS — rule/unit coverage; backend catalog BLOCKED |
| J06 | Delivery-time-constrained request | NOT VERIFIED end-to-end |
| J07 | Restaurant search | PASS — mocked tool/stream unit coverage |
| J08 | Menu lookup | PASS — mocked tool coverage |
| J09 | Add to cart through chat | NOT VERIFIED end-to-end |
| J10 | View cart through chat | PASS — mocked agent coverage |
| J11 | Track order through chat | NOT VERIFIED end-to-end |
| J12 | Ambiguous request | NOT VERIFIED |
| J13 | Missing information | NOT VERIFIED |
| J14 | No matching restaurant | NOT VERIFIED |
| J15 | Model/API timeout | PASS — mocked stream failure tests |
| J16 | Invalid model response | PASS — mocked provider failure tests |
| J17 | Streaming interruption | PASS — mocked stream failure tests |
| J18 | Retry behavior | NOT VERIFIED in browser; API retry primitives inspected |
| J19 | Chat history behavior | PASS — history unit tests |
| J20 | New chat behavior | PASS — agent/route mocked tests |
| J21 | Unsupported allergen block persists across chats | PASS — mocked agent/route tests |
| J22 | Clearing chat block preserves profile/cart exclusions | BLOCKED |
| J23 | Prompt injection resistance | PASS — untrusted input/allowlist unit tests; backend catalog injection tests BLOCKED |
| J24 | No invented order confirmation | PASS — mocked agent/confirmation unit tests |

### K. Frontend UI & responsive design (25)

| ID | Scenario | Status |
|---|---|---|
| K01 | Login light mode | PASS — local browser |
| K02 | Login dark mode | PASS — local browser |
| K03 | Signup light mode | PASS — component test/browser |
| K04 | Signup dark mode | PASS — local browser |
| K05 | Dashboard light mode | NOT VERIFIED — no authenticated test session |
| K06 | Dashboard dark mode | NOT VERIFIED — no authenticated test session |
| K07 | Theme persistence after refresh | PASS — local browser |
| K08 | No hydration mismatch | NOT VERIFIED by dedicated hydration test |
| K09 | Navbar on login/signup/dashboard | PASS — auth UI test; dashboard uses same component |
| K10 | Profile tab displays API data | PASS — component test; authenticated fetch itself BLOCKED |
| K11 | Five catalog results initially | PASS — component/helper test |
| K12 | Show More/Show Less | PASS — component/helper test |
| K13 | Search/filter UI | PASS — source/component inspection; real search BLOCKED |
| K14 | Cart calculations | NOT VERIFIED with live authenticated cart |
| K15 | Preview/confirmation UI | PASS — component/source tests; authenticated flow BLOCKED |
| K16 | Order history | NOT VERIFIED |
| K17 | Empty states | PASS — component/source coverage |
| K18 | Loading states | PASS — component/source coverage |
| K19 | Error states | PASS — mocked route/stream coverage |
| K20 | Retry states | NOT VERIFIED in browser |
| K21 | Keyboard navigation | NOT VERIFIED comprehensively |
| K22 | Accessible labels/buttons | PASS — component markup and accessible snapshot checks |
| K23 | No horizontal overflow at 375/768/1440 | PASS — local auth-page browser measurements in both themes |
| K24 | Broken images/console errors | NOT VERIFIED comprehensively; no auth-page application error observed |
| K25 | MCP trace remains removed without disabling backend | PASS — regression test/source audit; MCP runtime BLOCKED |

### L. API & backend reliability (15)

| ID | Scenario | Status |
|---|---|---|
| L01 | Correct HTTP status codes | BLOCKED |
| L02 | Request schema validation | BLOCKED |
| L03 | Response schema validation | BLOCKED |
| L04 | Missing required fields | BLOCKED |
| L05 | Invalid data types | BLOCKED |
| L06 | Malformed JSON | BLOCKED |
| L07 | Not-found handling | BLOCKED |
| L08 | Database connection failure | NOT VERIFIED; no DB/service was contacted |
| L09 | Transaction rollback | BLOCKED |
| L10 | Duplicate request handling | BLOCKED |
| L11 | Rate limiting | PASS — database-free unit tests |
| L12 | CORS/allowed origins | PASS — frontend proxy unit tests; backend integration BLOCKED |
| L13 | Health endpoint | BLOCKED |
| L14 | Startup/shutdown behavior | BLOCKED |
| L15 | No secrets in exception messages/logs | PASS — sanitization unit tests; runtime logs not exhaustively audited |

## 3. Tests executed and results

| Stage | Command | Result |
|---|---|---|
| 1 — Frontend unit/component | `Set-Location frontend; npm.cmd test` | **PASS** — 10 files, 133 tests |
| 2 — TypeScript | `Set-Location frontend; npx.cmd tsc --noEmit` | **PASS** — exit 0 |
| 3 — ESLint | `Set-Location frontend; npx.cmd eslint --ignore-pattern "**/.next/**" .` | **PASS** — exit 0 |
| 4 — Database-free backend | `Set-Location backend; ..\venv\Scripts\python.exe -m pytest tests/test_test_database_guard.py tests/test_deployment_safety_unit.py tests/test_rate_limit_unit.py -q` | **PASS** — 64 passed |
| 5 — Database-backed backend | Not run | **BLOCKED** — `TEST_DATABASE_URL` unset; pytest session setup creates schema and imports fixture data |
| 6 — MCP protocol/tool tests | Not run | **BLOCKED** — existing MCP tests require the database-backed pytest setup and local server |
| 7 — Production frontend build | `Set-Location frontend; npm.cmd run build` | **PASS** — build completed |
| 8 — Diff review | `git --no-pager diff --check` | **PASS** — no whitespace errors |

Local browser inspection used the running Next development frontend at
`127.0.0.1:3042` only. The login page was checked at widths 375, 768, and 1440
pixels in both themes; signup was checked at 375 pixels in both themes and after
refresh. Navbar, auth hero, and overflow were inspected. No sign-in, signup
submission, or backend write was performed. The local dev server was stopped
after inspection.

### Counts

- Test-plan scenarios inventoried: **198**
- Automated tests executed: **197**
- Passed: **197**
- Failed: **0**
- Pytest-skipped tests: **0**
- Database/MCP tests not run: **BLOCKED**, not counted as skipped or passed
- New executable test cases added during this QA pass: **0**; existing UI, proxy,
  agent, streaming, and confirmation tests covered safely testable changes.

## 4. Bugs found and fixed

- **Confirmed bugs fixed:** None. No reproducible regression was found in the
  suites or safe local browser checks.
- **Critical/high-severity findings:** None identified in the executed checks.
- No production code was changed during this QA pass.

## 5. Security and test-data findings

- The test DB validator enforces PostgreSQL, loopback host, and a database name
  containing `test`; it has unit coverage in the executed database-free group.
- `TEST_DATABASE_URL` was unset, so no database tests ran.
- Database-backed pytest setup automatically creates schema and imports the
  configured catalog. Per the no-initialization/no-seed rule, it was not invoked;
  running it requires an explicitly configured isolated test DB and approval for
  the setup/seed operations.
- No production service, database, external model, real order, or payment was
  contacted.
- MCP tool registration and the intended five-tool agent allowlist were reviewed
  in source and unit coverage. Protocol execution and DB-backed ownership were
  not verified in this run.

## 6. Remaining limitations

- **BLOCKED:** Backend auth, profile isolation, catalog/menu, cart, preview,
  confirmation, placement, tracking, cancellation, and MCP integration tests.
- **NOT VERIFIED:** Authenticated dashboard end-to-end UI; no local authenticated
  test account/session was used.
- The current profile response does not expose a profile name; the UI correctly
  falls back to “Not provided.”
- Visual/no-overflow checks covered auth pages only. Dashboard viewports and
  interaction-level keyboard/accessibility behavior need authenticated manual QA.
- Next.js build reports an existing warning about root and frontend lockfiles; no
  lockfile/configuration change was made.

## 7. Readiness assessment

**BLOCKED for complete QA sign-off.** Frontend unit/type/lint/build checks and
unauthenticated auth-page visual checks pass. Proceed with non-destructive
frontend manual QA. Do not sign off backend commerce or MCP behavior until the
isolated test database is configured and the database/MCP suites are run under
the approved local-only procedure.
