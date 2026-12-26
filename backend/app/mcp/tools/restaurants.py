
from mcp.server.fastmcp import Context
from sqlalchemy import text

from app.database.connection import SessionLocal
from app.mcp.tools.cart import get_authenticated_user_id


def normalize_veg_type(value: str | None) -> str | None:
    """Normalize dietary values sent by the AI."""

    if value is None or not value.strip():
        return None

    value = (
        value.strip()
        .lower()
        .replace("-", "")
        .replace("_", "")
        .replace(" ", "")
    )

    aliases = {
        "veg": "veg",
        "vegetarian": "veg",
        "egg": "egg",
        "eggetarian": "egg",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }

    normalized = aliases.get(value)

    if normalized is None:
        raise ValueError("veg_type must be veg, egg or nonveg")

    return normalized


def get_user_profile(db, user_id: int):
    """Retrieve the authenticated user's saved profile."""

    profile = db.execute(
        text("""
            SELECT diet, default_budget
            FROM user_profiles
            WHERE user_id = :user_id
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not profile:
        raise ValueError("User profile not found")

    return profile


def get_default_city(db, user_id: int) -> str:
    """Retrieve the user's default delivery city."""

    address = db.execute(
        text("""
            SELECT city
            FROM user_addresses
            WHERE user_id = :user_id
              AND is_default = TRUE
            LIMIT 1
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not address or not address["city"]:
        raise ValueError(
            "No default delivery city found. Please add a delivery address."
        )

    return address["city"]


def apply_budget_limit(requested_price, saved_budget):
    """Prevent AI requests from exceeding the saved budget."""

    if requested_price is not None and requested_price <= 0:
        raise ValueError("max_price must be greater than 0")

    if saved_budget is None:
        return requested_price

    saved_budget = float(saved_budget)

    if saved_budget <= 0:
        raise ValueError("Saved budget must be greater than 0")

    if requested_price is None:
        return saved_budget

    return min(float(requested_price), saved_budget)


def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    restaurant_name: str | None = None,
    min_rating: float | None = None,
    open_only: bool | None = None,
    veg_type: str | None = None,
    jain_only: bool | None = None,
    max_price: float | None = None,
    ctx: Context = None
) -> list[dict]:
    """
    Search restaurants using the authenticated user's
    saved city, diet, allergens and budget.

    When an exact restaurant name is provided, prioritize
    the name and ignore an unrelated AI-generated cuisine filter.
    """

    if ctx is None:
        raise ValueError("Authenticated MCP context is required")

    user_id = get_authenticated_user_id(ctx)

    open_only = False if open_only is None else open_only
    jain_only = False if jain_only is None else jain_only

    if min_rating is not None and not 0 <= min_rating <= 5:
        raise ValueError("min_rating must be between 0 and 5")

    veg_type = normalize_veg_type(veg_type)

    city = city.strip() or None if city else None
    cuisine = cuisine.strip() or None if cuisine else None
    restaurant_name = (
        restaurant_name.strip() or None
        if restaurant_name else None
    )

    # An exact restaurant-name search takes priority.
    # Do not let an unrelated AI-generated cuisine filter
    # hide a restaurant that matches the requested name.
    if restaurant_name:
        cuisine = None

    # Dietary preferences must not be treated as cuisines.
    if cuisine and cuisine.lower() in (
        "indian",
        "vegetarian", "veg", "non-vegetarian",
        "non vegetarian", "nonveg", "jain", "eggetarian"
    ):
        cuisine = None

    with SessionLocal() as db:

        profile = get_user_profile(db, user_id)
        diet = profile["diet"]

        if diet not in ("veg", "jain", "eggetarian", "nonveg"):
            raise ValueError("Invalid dietary preference in user profile")

        effective_city = city or get_default_city(db, user_id)

        effective_max_price = apply_budget_limit(
            max_price,
            profile["default_budget"]
        )

        query = text("""
            SELECT
                r.id,
                r.name,
                r.city,
                r.cuisine,
                r.rating,
                r.open_hours,
                r.is_open,
                r.price_band

            FROM restaurants r

            WHERE LOWER(r.city) = LOWER(:city)

              AND (
                  :cuisine IS NULL
                  OR LOWER(r.cuisine) = LOWER(:cuisine)
              )

              AND (
                  :restaurant_name IS NULL
                  OR LOWER(TRIM(r.name)) = LOWER(:restaurant_name)
              )

              AND (
                  :min_rating IS NULL
                  OR r.rating >= :min_rating
              )

              AND (
                  :open_only = FALSE
                  OR r.is_open = TRUE
              )

              AND EXISTS (
                  SELECT 1
                  FROM dishes d
                  WHERE d.restaurant_id = r.id

                    AND (
                        :diet NOT IN ('veg', 'jain')
                        OR d.veg_type = 'veg'
                    )

                    AND (
                        :diet != 'jain'
                        OR d.jain_friendly = TRUE
                    )

                    AND (
                        :diet != 'eggetarian'
                        OR d.veg_type IN ('veg', 'egg')
                    )

                    AND (
                        :veg_type IS NULL
                        OR d.veg_type = :veg_type
                    )

                    AND (
                        :jain_only = FALSE
                        OR (
                            d.veg_type = 'veg'
                            AND d.jain_friendly = TRUE
                        )
                    )

                    AND (
                        :max_price IS NULL
                        OR d.price <= :max_price
                    )

                    AND NOT EXISTS (
                        SELECT 1
                        FROM dish_allergens da
                        JOIN user_allergens ua
                            ON ua.allergen_id = da.allergen_id
                        WHERE da.dish_id = d.id
                          AND ua.user_id = :user_id
                    )
              )

            ORDER BY r.rating DESC
        """)

        result = db.execute(
            query,
            {
                "user_id": user_id,
                "city": effective_city,
                "restaurant_name": restaurant_name,
                "cuisine": cuisine,
                "min_rating": min_rating,
                "open_only": open_only,
                "diet": diet,
                "veg_type": veg_type,
                "jain_only": jain_only,
                "max_price": effective_max_price,
            }
        )

        return [
            dict(row)
            for row in result.mappings().all()
        ]

def get_menu(
    restaurant_id: str,
    veg_type: str | None = None,
    jain_only: bool | None = None,
    max_price: float | None = None,
    max_spice: int | None = None,
    min_rating: float | None = None,
    ctx: Context = None
) -> list[dict]:
    """
    Retrieve a menu while automatically enforcing
    the authenticated user's diet, allergens and budget.
    """

    if ctx is None:
        raise ValueError("Authenticated MCP context is required")

    user_id = get_authenticated_user_id(ctx)

    veg_type = normalize_veg_type(veg_type)
    jain_only = False if jain_only is None else jain_only

    if max_spice is not None and not 0 <= max_spice <= 5:
        raise ValueError("max_spice must be between 0 and 5")

    if min_rating is not None and not 0 <= min_rating <= 5:
        raise ValueError("min_rating must be between 0 and 5")

    with SessionLocal() as db:

        profile = get_user_profile(db, user_id)
        diet = profile["diet"]

        if diet not in ("veg", "jain", "eggetarian", "nonveg"):
            raise ValueError("Invalid dietary preference in user profile")

        effective_max_price = apply_budget_limit(
            max_price,
            profile["default_budget"]
        )

        restaurant = db.execute(
            text("""
                SELECT id
                FROM restaurants
                WHERE id = :restaurant_id
            """),
            {"restaurant_id": restaurant_id}
        ).first()

        if restaurant is None:
            raise ValueError("Restaurant not found")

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
                    DISTINCT a.allergen_name
                    ORDER BY a.allergen_name
                    SEPARATOR ','
                ) AS allergens

            FROM dishes d

            LEFT JOIN dish_allergens da
                ON d.id = da.dish_id

            LEFT JOIN allergens a
                ON da.allergen_id = a.id

            WHERE d.restaurant_id = :restaurant_id

              AND (
                  :diet NOT IN ('veg', 'jain')
                  OR d.veg_type = 'veg'
              )

              AND (
                  :diet != 'jain'
                  OR d.jain_friendly = TRUE
              )

              AND (
                  :diet != 'eggetarian'
                  OR d.veg_type IN ('veg', 'egg')
              )

              AND (
                  :veg_type IS NULL
                  OR d.veg_type = :veg_type
              )

              AND (
                  :jain_only = FALSE
                  OR (
                      d.veg_type = 'veg'
                      AND d.jain_friendly = TRUE
                  )
              )

              AND (
                  :max_price IS NULL
                  OR d.price <= :max_price
              )

              AND (
                  :max_spice IS NULL
                  OR d.spice_level <= :max_spice
              )

              AND (
                  :min_rating IS NULL
                  OR d.rating >= :min_rating
              )

              AND NOT EXISTS (
                  SELECT 1
                  FROM dish_allergens da2
                  JOIN user_allergens ua
                      ON ua.allergen_id = da2.allergen_id
                  WHERE da2.dish_id = d.id
                    AND ua.user_id = :user_id
              )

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

            ORDER BY d.rating DESC, d.id
        """)

        result = db.execute(
            menu_query,
            {
                "restaurant_id": restaurant_id,
                "user_id": user_id,
                "diet": diet,
                "veg_type": veg_type,
                "jain_only": jain_only,
                "max_price": effective_max_price,
                "max_spice": max_spice,
                "min_rating": min_rating,
            }
        )

        menu = []

        for row in result.mappings().all():
            dish = dict(row)

            if dish["allergens"]:
                dish["allergens"] = dish["allergens"].split(",")
            else:
                dish["allergens"] = []

            menu.append(dish)

        return menu


def register_restaurant_tools(mcp):
    """Register restaurant-related MCP tools."""
    mcp.tool()(search_restaurants)
    mcp.tool()(get_menu)
