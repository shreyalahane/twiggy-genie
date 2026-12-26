from fastapi import FastAPI

from app.api.restaurants import router as restaurants_router
from app.api.auth import router as auth_router
from app.api.profile import router as profile_router
from app.api.eval import router as eval_router
from app.api.cart import router as cart_router
from app.api import orders

app = FastAPI(
    title="Twiggy Genie Commerce API",
    description="Food ordering API for Twiggy Genie",
    version="1.0.0"
)

app.include_router(restaurants_router)
app.include_router(auth_router)
app.include_router(profile_router)
app.include_router(eval_router)
app.include_router(cart_router)
app.include_router(orders.router)

@app.get("/")
def home():
    return {
        "message": "Welcome to Twiggy Genie Commerce API",
        "status": "running"
    }