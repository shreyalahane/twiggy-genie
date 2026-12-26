
from pydantic import BaseModel


class RestaurantResponse(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str | None
    description: str | None
    rating: float | None
    open_hours: str | None
    is_open: bool
    price_band: int | None
