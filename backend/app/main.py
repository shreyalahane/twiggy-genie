
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api.restaurants import router as restaurants_router
from app.api.auth import router as auth_router
from app.api.profile import router as profile_router
from app.api.eval import router as eval_router
from app.api.cart import router as cart_router
from app.api import orders
from app.api.agent import router as agent_router
from app.mcp.server import mcp


# Create the MCP HTTP application.
mcp_app = mcp.streamable_http_app()


# Start and stop the MCP session manager with FastAPI.
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Genie Commerce API",
    description="Food ordering API for Twiggy Genie",
    version="1.0.0",
    lifespan=lifespan
)


# Existing REST API routes
app.include_router(restaurants_router)
app.include_router(auth_router)
app.include_router(profile_router)
app.include_router(eval_router)
app.include_router(cart_router)
app.include_router(orders.router)
app.include_router(agent_router)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/")
def home():
    return {
        "message": "Welcome to Twiggy Genie Commerce API",
        "status": "running",
        "genie_web_app": "/genie"
    }


@app.get("/genie")
def genie_web_app():
    return FileResponse(STATIC_DIR / "index.html")


# Mount MCP AFTER all REST API routes.
app.mount("/", mcp_app)
