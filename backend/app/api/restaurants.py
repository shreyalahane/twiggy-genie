
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.dependencies import get_db
from app.schemas.restaurant import RestaurantResponse
from app.schemas.dish import DishResponse


router = APIRouter(
    prefix="/api/restaurants",
    tags=["Restaurants"]
)


# List restaurants with filters
@router.get("", response_model=list[RestaurantResponse])
def get_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    min_rating: float | None = None,
    open_only: bool = False,
    db: Session = Depends(get_db)
):
    query = text("""
        SELECT
            id,
            name,
            city,
            cuisine,
            description,
            rating,
            open_hours,
            is_open,
            price_band
        FROM restaurants
        WHERE (:city IS NULL OR city = :city)
          AND (:cuisine IS NULL OR cuisine = :cuisine)
          AND (:min_rating IS NULL OR rating >= :min_rating)
          AND (:open_only = FALSE OR is_open = TRUE)
        ORDER BY rating DESC
    """)

    result = db.execute(
        query,
        {
            "city": city,
            "cuisine": cuisine,
            "min_rating": min_rating,
            "open_only": open_only
        }
    )

    return result.mappings().all()


# Get restaurant menu with validated filters
@router.get(
    "/{restaurant_id}/menu",
    response_model=list[DishResponse]
)
def get_restaurant_menu(
    restaurant_id: str,
    veg_type: str | None = Query(
        default=None,
        pattern="^(veg|egg|nonveg)$"
    ),
    jain_only: bool = False,
    max_price: float | None = Query(default=None, gt=0),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    db: Session = Depends(get_db)
):
    # Check whether restaurant exists
    restaurant_query = text("""
        SELECT id
        FROM restaurants
        WHERE id = :restaurant_id
    """)

    restaurant = db.execute(
        restaurant_query,
        {"restaurant_id": restaurant_id}
    ).first()

    if restaurant is None:
        raise HTTPException(
            status_code=404,
            detail="Restaurant not found"
        )

    # Retrieve dishes with optional filters
    menu_query = text("""
        SELECT
            d.id,
            d.restaurant_id,
            d.name,
            d.veg_type,
            d.jain_friendly,
            d.spice_level,
            d.price,
            d.prep_minutes,
            d.rating,
            GROUP_CONCAT(
                a.allergen_name
                ORDER BY a.allergen_name
                SEPARATOR ','
            ) AS allergens
        FROM dishes d
        LEFT JOIN dish_allergens da
            ON d.id = da.dish_id
        LEFT JOIN allergens a
            ON da.allergen_id = a.id
        WHERE d.restaurant_id = :restaurant_id
          AND (:veg_type IS NULL OR d.veg_type = :veg_type)
          AND (:jain_only = FALSE OR d.jain_friendly = TRUE)
          AND (:max_price IS NULL OR d.price <= :max_price)
          AND (:max_spice IS NULL OR d.spice_level <= :max_spice)
          AND (:min_rating IS NULL OR d.rating >= :min_rating)
        GROUP BY
            d.id,
            d.restaurant_id,
            d.name,
            d.veg_type,
            d.jain_friendly,
            d.spice_level,
            d.price,
            d.prep_minutes,
            d.rating
        ORDER BY d.id
    """)

    result = db.execute(
        menu_query,
        {
            "restaurant_id": restaurant_id,
            "veg_type": veg_type,
            "jain_only": jain_only,
            "max_price": max_price,
            "max_spice": max_spice,
            "min_rating": min_rating
        }
    )

    # Convert database results into API response
    menu = []

    for row in result.mappings().all():
        dish = dict(row)

        if dish["allergens"]:
            dish["allergens"] = dish["allergens"].split(",")
        else:
            dish["allergens"] = []

        menu.append(dish)

    return menu
