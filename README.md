# Twiggy Genie

Twiggy Genie is a food ordering assistant built for the Twiggy Genie Round 2 hackathon.

It has three parts:

1. **Twiggy Commerce API** (FastAPI + MySQL): auth, profile, restaurants, menus, carts, orders, streaming order updates and an order-status simulator.
2. **Twiggy MCP server** at `/mcp` (Streamable HTTP, bearer token per user) exposing the required MCP tools plus preference memory.
3. **Genie web app** at `/genie`: streaming chat UI with visible tool calls, a live cart panel, "Order my usual" and live order tracking.

## Live deployment

The live service is deployed on Railway with hosted MySQL and Groq `openai/gpt-oss-120b`:

- Genie web app: https://backend-production-b30d34d9.up.railway.app/genie
- API docs: https://backend-production-b30d34d9.up.railway.app/docs
- MCP endpoint: https://backend-production-b30d34d9.up.railway.app/mcp
- Eval token endpoint: `POST https://backend-production-b30d34d9.up.railway.app/api/eval/token`

## Tech stack

- Python / FastAPI
- MySQL (SQLAlchemy + PyMySQL)
- MCP Python SDK (FastMCP, Streamable HTTP)
- LangGraph + Groq `openai/gpt-oss-120b` in production, with local Ollama `qwen2.5:3b` fallback
- Vanilla HTML/CSS/JS Genie web app served by FastAPI

## Project structure

```text
backend/app/
  main.py                  FastAPI app, REST routers, MCP mount, /genie route
  api/                     REST endpoints (auth, profile, restaurants, cart, orders, agent, eval)
  agent/service.py         LangGraph agent and deterministic shortcuts
  agent/memory.py          Conversation memory helpers
  mcp/server.py            FastMCP server
  mcp/tools/               search_restaurants, get_menu, cart and order MCP tools
  services/                Delivery ETA helpers and order-status simulator
  static/index.html        Genie web app
  tests/test_core.py       Automated unit tests
scripts/
  seed_database.py         Seed restaurants and dishes from the dataset
  run_evals.py             Run dataset intents end to end and report metrics
dataset/extracted/twiggy_genie_v1/
Dockerfile                 Production container image
```

## Setup

### 1. Requirements

- Python 3.11+
- MySQL 8+
- Ollama with `qwen2.5:3b` pulled

```bash
cd backend
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

### 2. Environment variables

Create `.env` in the project root (see `.env.example`):

```env
DB_HOST=localhost
DB_PORT=3306
DB_NAME=twiggy_genie
DB_USER=root
DB_PASSWORD=your_password

JWT_SECRET_KEY=replace_with_a_secure_secret
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60

MCP_SERVER_URL=http://127.0.0.1:8000/mcp
OLLAMA_MODEL=qwen2.5:3b
OLLAMA_BASE_URL=
```

Set `OLLAMA_BASE_URL` when using a remote or tunneled Ollama server, for example `https://your-ollama-host.example.com`.

For a hosted OpenAI-compatible LLM instead of Ollama, set:

```env
LLM_PROVIDER=groq
LLM_API_KEY=your_groq_api_key
LLM_MODEL=openai/gpt-oss-120b
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MAX_TOKENS=1536
LLM_REASONING_EFFORT=low
LLM_FALLBACK_MODELS=openai/gpt-oss-20b
```

Supported `LLM_PROVIDER` values: `groq`, `openrouter`, `openai`, `custom`. Leave `LLM_PROVIDER` empty to keep using Ollama. `LLM_FALLBACK_MODELS` is an optional comma-separated list of models used when the primary hosted model is rate-limited; the live deployment uses Groq `openai/gpt-oss-120b` with `openai/gpt-oss-20b` fallback. `LLM_MAX_TOKENS` keeps request size below free-tier TPM limits. For deployment use a hosted MySQL database and a reachable LLM endpoint; do not point the live service at localhost. Set `MCP_ALLOWED_HOSTS` if the MCP endpoint is served from an additional hostname.

### 3. Seed the database

```bash
python scripts/seed_database.py
```

The seed script creates the database if needed, applies `scripts/schema.sql` (`CREATE TABLE IF NOT EXISTS`), and imports the dataset. It reads `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD` from the environment when set; otherwise it uses localhost/root and prompts for the password.

The agent memory tables (`agent_conversations`, `agent_messages`) are created automatically on the first authenticated chat request.

### 4. Run the backend

```bash
cd backend
uvicorn app.main:app --reload --port 8000
```

The API uses the `.env` file from the project root.

## URLs

| URL | Purpose |
|---|---|
| `/` | API health message |
| `/genie` | Genie web app (streaming chat, usual order, live cart and tracking) |
| `/docs` | FastAPI Swagger docs |
| `/mcp` | MCP Streamable HTTP endpoint |
| `/api/agent/chat/stream` | SSE streaming chat with tool trace |
| `/api/orders/{order_id}/stream` | SSE live order status updates |

## Getting a test token (required contract)

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token ^
  -H "Content-Type: application/json" ^
  -d "{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Pune\",\"budget\":500}"
```

Response:

```json
{"token": "eyJ..."}
```

Use that token as the MCP bearer token and as the `Authorization: Bearer <token>` header for REST/agent calls.

## Using the MCP server

MCP endpoint: `/mcp` (Streamable HTTP).

Tools exposed:

- `search_restaurants`
- `get_menu`
- `add_to_cart`
- `view_cart`
- `preview_order` (returns a confirmation ID)
- `place_order` (requires that confirmation ID)
- `track_order`
- `cancel_order`
- `get_usual_order` (preference memory from the user's past orders)
- `health_check`

The token identifies the user for every tool call. `place_order` will only succeed with a valid, unexpired, unused confirmation ID generated by `preview_order` for the same user and unchanged cart.

Example client connection (Streamable HTTP):

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer <your-test-token>"
      }
    }
  }
}
```

## Using the Genie agent API

`POST /api/agent/chat` requires a bearer token.

Stateless mode (send full history):

```json
{
  "messages": [
    {"role": "user", "content": "Show me the menu of Masala Kitchen 17"},
    {"role": "assistant", "content": "<previous reply>"},
    {"role": "user", "content": "Choose D0404 and add 2 quantities to my cart."}
  ]
}
```

Server-side conversation mode (recommended):

1. First request sends the user message. Response includes `conversation_id`.
2. Next request sends the same `conversation_id` and only the new user message.

```json
{
  "conversation_id": "<id from previous response>",
  "messages": [
    {"role": "user", "content": "Choose D0404 and add 2 quantities to my cart."}
  ]
}
```

Conversation IDs are stored server-side in `agent_conversations` / `agent_messages` and are isolated per authenticated user.

Streaming endpoint: `POST /api/agent/chat/stream` uses the same request body and returns Server-Sent Events (`text/event-stream`) with `tool_call`, `tool_result`, `reply` and `done` events. The Genie web app uses this endpoint so replies stream into the chat and tool calls are visible as they arrive.

## Guardrails

- Allergen and dietary restrictions are enforced in MCP tools and rechecked at order preview/placement, not only in the prompt.
- Closed restaurants cannot accept cart additions or orders.
- Restaurant city must match the user's default delivery city.
- Budget (saved default budget) is enforced when adding dishes.
- `preview_order` creates a short-lived, one-time confirmation ID and snapshots the cart; `place_order` verifies ownership, expiry, used state and unchanged cart.
- Restaurant descriptions are not returned by MCP search results, reducing prompt-injection exposure; system prompt also tells the model to treat restaurant/menu data as untrusted.
- Orders above ₹2,000 are handled by the agent prompt by asking for extra confirmation.

## Evals

Run at least 25 intents end to end against a running API:

```bash
python scripts/run_evals.py --limit 25 --base-url http://127.0.0.1:8000
```

The script creates a fresh eval user per intent through `/api/eval/token`, runs the intent through `/api/agent/chat`, and reports:

- task success rate
- constraint violations
- average MCP/tool calls
- average latency
- estimated cost (₹0 / \$0 with local Ollama)

Detailed results are written to `eval_results.json`.

### Eval results

Final run against the live Railway deployment using Groq `openai/gpt-oss-120b` with `openai/gpt-oss-20b` / `qwen/qwen3.8-27b` fallback for dataset intents 1–25:

```text
intents_run: 25
task_success_rate: 96.0%
passed / failed: 24 / 1
constraint_violations: 1
average_tool_calls: 1.68
average_latency_seconds: 25.44
estimated_cost_usd: 0.0 (free hosted tier)
```

The one failure was intent 5 (`order 10 paneer biryanis for the office`): the
model returned the restaurant menu and asked whether to add dishes instead of
flagging the above-₹2,000 total and asking for additional confirmation. An
earlier local Ollama `qwen2.5:3b` run also scored 24/25. The latest detailed
per-intent output is in `eval_results.json`.

## Bonus features implemented

- **G1 Streaming replies with readable tool-call trace:** `POST /api/agent/chat/stream` streams `tool_call`, `tool_result`, `reply` and `done` SSE events; `/genie` renders the live reply and trace.
- **G2 Preference memory from past orders:** `get_usual_order` MCP tool returns the user's most frequently ordered dish from non-cancelled orders; the prompt uses it for "my usual" / "same as last time", and `/genie` has an "Order my usual" button.
- **G3 Live order tracking pushed into chat:** `GET /api/orders/{order_id}/stream` streams status changes as SSE; the Genie "Track order live" card pushes updates into the chat.

## Tests

Run the automated unit tests from `backend`:

```bash
python -m unittest discover -s tests -v
```

The suite covers JSON parsing, menu formatting, deterministic dish selection, quantity and error guards, delivery distance, order statuses and eval safety rules.

## Test logins

- **Live demo account:** `demo@twiggygenie.com` / `TwiggyDemo123!` — preconfigured in Pune, vegetarian, peanut allergy, ₹500 budget, with a default delivery address. Open `/genie`, log in, and chat.
- **Fresh account:** use the Sign Up tab in `/genie`, or create a user through `POST /api/auth/signup` and log in with `POST /api/auth/login`.
- **API/MCP evaluator token:** `POST /api/eval/token` creates a fresh user and returns a bearer token without needing a password.

## Feature status

| Feature | Status |
|---|---|
| Required REST endpoints and auth/JWT | Implemented and live-verified |
| Required MCP tools (exact names) | Implemented and live-verified |
| Dietary, allergen, budget, city, open-state and confirmation-ID guardrails | Implemented in backend tools and rechecked at preview/place |
| G1 streaming replies + readable tool-call trace | Implemented |
| G2 `get_usual_order` preference memory | Implemented |
| G3 live order tracking SSE | Implemented (status advance via simulator endpoint) |
| Hosted deployment | Live on Railway with hosted MySQL and Groq |
| Full 25-intent live eval | 24/25 passed; intent 5 above-₹2,000 confirmation remains the known gap |

## AI usage log

- Built with assistance from the opencode AI coding assistant for implementation, refactoring, tests, documentation and deployment configuration; all behaviour was checked with the automated test suite and live end-to-end verification.
- Runtime chat uses a hosted LLM (Groq `openai/gpt-oss-120b` with fallback) or local Ollama (`qwen2.5:3b` in development). Safety-critical checks remain deterministic Python/SQL in the MCP and REST layers, not prompt-only.
- Prompts sent to the LLM contain the user's chat messages and the relevant profile/tool context; no secrets or repository credentials are sent to the LLM. AI-generated code and responses were reviewed against the dataset expectations.

## Known limitations

- The order simulator advances statuses when `POST /api/orders/simulate-status` is called; the SSE tracking stream pushes those changes but does not advance statuses by itself.
- The live deployment uses hosted Railway MySQL and Groq; local Ollama/MySQL remain supported for development.
- Groq's free tier has tight per-minute and daily request limits; the service uses a compact hosted prompt, capped output tokens (`LLM_MAX_TOKENS`) and a model fallback to stay within them.
- The one eval failure remains intent 5 (`order 10 paneer biryanis for the office`): the model shows the menu instead of asking for confirmation that the total exceeds ₹2,000.

## Deployment notes

The live deployment is running on Railway at `https://backend-production-b30d34d9.up.railway.app` with a hosted MySQL service seeded using `scripts/seed_database.py` and Groq as the LLM provider.

1. Use a hosted MySQL database and run `python scripts/seed_database.py` (from the project root with DB env vars set). The temporary public MySQL TCP proxy was removed after seeding.
2. Deploy the FastAPI backend and expose `/api`, `/mcp`, and `/genie`. Docker build/run:

```bash
docker build -t twiggy-genie .
docker run --env-file .env -p 8000:8000 twiggy-genie
```

3. Set `MCP_SERVER_URL` to the deployed public URL ending in `/mcp`, plus `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_MAX_TOKENS`, `LLM_REASONING_EFFORT`, and optional `LLM_FALLBACK_MODELS`.
4. Add the live URL here and re-run `scripts/run_evals.py` against it after deployment.

For Railway: create a Railway account token, set `RAILWAY_TOKEN` plus the hosted MySQL and `LLM_*` env vars, and deploy the repository root Dockerfile. The live backend service uses MySQL's private Railway hostname (`mysql.railway.internal`) and the service's `RAILWAY_PUBLIC_DOMAIN` for MCP host validation.
