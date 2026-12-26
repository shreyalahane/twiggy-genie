from datetime import datetime
from pydantic import BaseModel, Field

from app.schemas.cart import CartItemResponse


class OrderPreviewResponse(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_name: str
    delivery_address: str
    city: str
    items: list[CartItemResponse]
    total_amount: float


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=36, max_length=36)