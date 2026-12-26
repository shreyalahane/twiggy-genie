
from pydantic import BaseModel, Field


class AddressResponse(BaseModel):
    address_id: int
    address_line: str
    city: str
    state: str | None
    pincode: str | None
    is_default: bool


class ProfileResponse(BaseModel):
    user_id: int
    diet: str
    default_budget: float
    allergens: list[str]
    addresses: list[AddressResponse]


from pydantic import Field


class ProfileUpdateRequest(BaseModel):
    diet: str = Field(
        pattern="^(veg|jain|eggetarian|nonveg)$"
    )
    default_budget: float = Field(
        gt=0,
        le=10000
    )
    allergens: list[str] = Field(default_factory=list)


class AddressCreateRequest(BaseModel):
    address_line: str = Field(min_length=5, max_length=500)
    city: str = Field(min_length=2, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    pincode: str | None = Field(default=None, min_length=6, max_length=10)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    is_default: bool = False
