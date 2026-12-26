
from pydantic import BaseModel


class DishResponse(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    price: float
    prep_minutes: int
    rating: float | None
    allergens: list[str]
