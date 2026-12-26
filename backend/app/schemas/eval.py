from pydantic import BaseModel, Field


class EvalTokenRequest(BaseModel):
    diet: str = Field(pattern="^(veg|jain|eggetarian|nonveg)$")
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=2, max_length=100)
    budget: float = Field(default=500, gt=0, le=10000)


class EvalTokenResponse(BaseModel):
    token: str