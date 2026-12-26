# Twiggy Genie Architecture

## Overview

```text
Browser (/genie)
   |
   | REST + Bearer JWT
   v
FastAPI backend
   ├── /api/auth, /api/profile, /api/restaurants, /api/cart, /api/orders, /api/eval
   ├── /api/agent/chat -> LangGraph + Groq (hosted) / Ollama (local dev)
   └── /mcp (FastMCP Streamable HTTP, bearer JWT)  <-- MCP clients
          │
          ├── search_restaurants / get_menu
          ├── add_to_cart / view_cart
          └── preview_order / place_order / track_order / cancel_order
          │
          v
       MySQL
```

The same MCP tools are used by both external MCP clients and the Genie agent. The API forwards the authenticated user's JWT to the MCP server as the bearer token, so every tool call is scoped to that user.

## Components

### 1. Commerce API (`backend/app/api`)

- `auth.py`: signup, login, JWT issuance.
- `profile.py`: diet, budget, allergens, delivery addresses.
- `restaurants.py`: public restaurant list and menu browsing.
- `cart.py`: REST cart endpoints with diet/allergen/budget/city validation.
- `orders.py`: preview, place, simulate status, track, cancel, order history.
- `eval.py`: creates fresh eval users and returns a usable bearer token.
- `agent.py`: Genie chat endpoint with optional server-side conversation memory.

### 2. MCP server (`backend/app/mcp`)

- `server.py` registers the tool groups on FastMCP.
- Auth: `get_authenticated_user_id` reads `Authorization: Bearer <JWT>` from the MCP HTTP request context and verifies it with the same JWT secret as REST.
- Tool input/output schemas come from Python type hints (for example `dish_id: str`, `quantity: int`, returning `dict`/`list[dict]`).
- Mounted at `/mcp` using `mcp.streamable_http_app()`.

### 3. Genie agent (`backend/app/agent`)

- `service.py` connects LangGraph to the MCP tools via `MultiServerMCPClient`.
- `SYSTEM_PROMPT` defines city, profile, safety, cart, confirmation, tracking and conversation rules.
- Deterministic shortcuts handle:
  - `Choose/Select/Pick <dish ID> ... add <quantity> ...` -> calls `add_to_cart` directly; the MCP tool validates the dish, city, restaurant, diet, allergens and budget.
  - `Add <quantity> <dish name> from <restaurant name>` -> resolves restaurant and dish via MCP, then adds.
- Menu display is formatted deterministically from `get_menu` tool results when `get_menu` is the last tool.
- `memory.py` stores optional server-side conversations in `agent_conversations` and `agent_messages`, isolated by `user_id`.

### 4. Genie web app (`backend/app/static/index.html`)

- Served at `/genie`.
- Login/signup, profile/address setup, chat, tool trace, and live cart panel.
- The chat keeps full browser-side history and also sends the server-issued `conversation_id` when available.
- No build step; it calls the same REST endpoints on the same origin.

## Database tables used

Existing commerce tables (created by the project schema):

- `users`, `user_profiles`, `user_allergens`, `allergens`, `user_addresses`
- `restaurants`, `dishes`, `dish_allergens`
- `carts`, `cart_items`
- `order_confirmations`, `orders`, `order_items`, `order_status_history`

Agent memory tables (auto-created on first chat request):

- `agent_conversations(conversation_id, user_id, created_at, updated_at)`
- `agent_messages(message_id, conversation_id, user_id, role, content, created_at)`

## Confirmation ID design (why it lives in code)

`preview_order` (MCP and REST) does all of this on the server:

1. Finds the authenticated user's active cart and checks the restaurant/city/open state.
2. Rechecks dietary and allergen safety against the current profile.
3. Creates a deterministic SHA-256 `cart_snapshot` of cart ID, restaurant ID, address ID and items.
4. Generates a random UUID `confirmation_id`, stores it in `order_confirmations` with `user_id`, `cart_id`, `expires_at` (10 minutes) and `cart_snapshot`.

`place_order` then:

1. Locks the confirmation row by `confirmation_id` and `user_id`.
2. Rejects missing, already-used or expired confirmations.
3. Rechecks restaurant open/city and current cart safety.
4. Recomputes the cart snapshot and rejects if the cart changed since preview.
5. Creates the order, items and initial status history, marks confirmation used, clears the cart, and commits in one transaction.

This prevents the model or client from placing an order without a fresh, user-scoped preview.

## Order lifecycle

`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`

`order_simulator.advance_order_statuses()` moves every non-delivered/non-cancelled order one step forward and writes `order_status_history`. It is triggered by `POST /api/orders/simulate-status`.

Cancellation is allowed only in `PLACED` or `ACCEPTED`.

Delivery ETA is computed as:

```text
max(dish prep_minutes) + ceil(distance_km / 20 km/h * 60)
```

Distance uses the Haversine formula between restaurant latitude/longitude and the user's default address. If coordinates are missing, a 5 km fallback distance is used.

## Guardrails in code

- Allergen filtering in `search_restaurants`, `get_menu`, `add_to_cart`, and `validate_cart_dietary_safety`.
- Diet filtering for `veg`, `jain`, `eggetarian`, `nonveg` in MCP and REST tools.
- Saved budget checked when adding a dish.
- Restaurant `is_open` and city checks before adding/ordering.
- `place_order` requires server-issued confirmation ID.
- Restaurant descriptions are not selected by MCP search results, so injection text is not passed to the LLM.
- Prompt injection handling is also instructed in `SYSTEM_PROMPT`, but safety-critical checks are in backend code.

## Request flow examples

### Menu then dish selection

1. User asks for a menu in `/genie` or sends a first `/api/agent/chat` request.
2. Agent calls `search_restaurants` and `get_menu`.
3. Response returns menu plus `conversation_id`.
4. User sends `Choose D0404 and add 2 quantities to my cart.` with the same `conversation_id`.
5. Agent shortcut calls MCP `add_to_cart`; the tool validates dish, restaurant, city, open state, diet/allergen/budget and updates/creates the active cart.
6. Agent calls `view_cart` and returns the updated cart.

### Preview and place order

1. User/agent calls `preview_order`; server returns `confirmation_id`.
2. User confirms.
3. Agent calls `place_order(confirmation_id)`.
4. Server verifies confirmation and snapshot, creates order, clears cart.

## Trade-offs

- **Shared MCP tools for the agent and external clients:** one implementation means the same auth and safety checks apply everywhere, at the cost of the agent making HTTP/MCP round trips to its own process.
- **Deterministic backend guardrails over prompt-only rules:** allergen, diet, budget, city, open-state and confirmation checks live in tools/SQL; the LLM is only a planner. This makes safety testable and consistent, though prompt behaviour can still vary across models.
- **Server-side confirmation snapshot:** `preview_order` stores a SHA-256 cart snapshot and `place_order` rechecks it, preventing stale or invented confirmations; this adds an extra table/transaction but removes a major ordering risk.
- **Hosted free-tier LLM with fallback:** Groq keeps the live app self-contained without a local GPU, but free-tier TPM/RPD limits are tight. A compact hosted prompt, capped output tokens and model fallbacks trade some reasoning depth for reliability; local Ollama remains available for development.
- **SSE over WebSockets:** chat and order tracking use plain FastAPI Server-Sent Events, avoiding extra socket infrastructure while supporting one-way streaming; client-to-server actions still use REST.
- **Raw SQL transactions for commerce logic:** predictable locking, joins and snapshot checks with PyMySQL/SQLAlchemy; less ORM convenience but explicit control over order consistency.
- **Simulated order lifecycle:** status advances through an explicit simulator endpoint rather than a real delivery partner; this keeps the demo deterministic and testable, with real tracking/payments left as the next integration step.
