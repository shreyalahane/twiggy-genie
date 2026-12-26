
from sqlalchemy import text
from mcp.server.fastmcp import Context
import jwt

from app.database.connection import SessionLocal
from app.services.security import verify_access_token


def get_authenticated_user_id(ctx: Context) -> int:
    """Identify the user from the MCP HTTP Bearer token."""

    request = ctx.request_context.request
    authorization = request.headers.get("authorization", "")

    if not authorization.startswith("Bearer "):
        raise ValueError("Authentication required. Provide a Bearer token.")

    token = authorization.split(" ", 1)[1].strip()

    try:
        return verify_access_token(token)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise ValueError("Invalid or expired authentication token")


def validate_cart_dietary_safety(db, user_id: int, cart_id: int):
    """
    Recheck every cart item against the authenticated user's
    current dietary preference and allergen restrictions.
    Reject the cart if any item violates the profile.
    """

    profile = db.execute(
        text("""
            SELECT diet
            FROM user_profiles
            WHERE user_id = :user_id
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not profile:
        raise ValueError("User dietary profile not found")

    diet = (profile["diet"] or "").strip().lower()

    allowed_diets = {"veg", "jain", "eggetarian", "nonveg"}

    if diet not in allowed_diets:
        raise ValueError("Invalid dietary profile. Please update your profile.")

    user_allergens = {
        str(a).strip().lower()
        for a in db.execute(
            text("""
                SELECT a.allergen_name
                FROM user_allergens ua
                JOIN allergens a ON a.id = ua.allergen_id
                WHERE ua.user_id = :user_id
            """),
            {"user_id": user_id}
        ).scalars().all()
    }

    items = db.execute(
        text("""
            SELECT
                ci.dish_id,
                d.name AS dish_name,
                d.veg_type,
                d.jain_friendly
            FROM cart_items ci
            LEFT JOIN dishes d ON d.id = ci.dish_id
            WHERE ci.cart_id = :cart_id
        """),
        {"cart_id": cart_id}
    ).mappings().all()

    if not items:
        raise ValueError("Your cart is empty")

    for item in items:
        if not item["dish_name"]:
            raise ValueError(
                "A cart item could not be verified. Please remove it."
            )

        veg_type = (item["veg_type"] or "").strip().lower()
        dish_name = item["dish_name"]

        if diet == "veg" and veg_type != "veg":
            raise ValueError(
                f"{dish_name} violates your vegetarian preference."
            )

        if diet == "jain":
            if veg_type != "veg" or not item["jain_friendly"]:
                raise ValueError(
                    f"{dish_name} is not suitable for your Jain preference."
                )

        if diet == "eggetarian" and veg_type not in ("veg", "egg"):
            raise ValueError(
                f"{dish_name} violates your eggetarian preference."
            )

        if diet == "nonveg" and veg_type not in ("veg", "egg", "nonveg"):
            raise ValueError(
                f"{dish_name} has an unverified dietary classification."
            )

    dish_allergens = db.execute(
        text("""
            SELECT
                ci.dish_id,
                d.name AS dish_name,
                LOWER(a.allergen_name) AS allergen_name
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            JOIN dish_allergens da ON da.dish_id = d.id
            JOIN allergens a ON a.id = da.allergen_id
            WHERE ci.cart_id = :cart_id
        """),
        {"cart_id": cart_id}
    ).mappings().all()

    for item in dish_allergens:
        allergen = item["allergen_name"]

        if allergen in user_allergens:
            raise ValueError(
                f"{item['dish_name']} contains your restricted allergen: "
                f"{allergen}."
            )

    return {
        "validated": True,
        "message": "All cart items passed dietary and allergen checks."
    }


def add_to_cart(
    dish_id: str,
    quantity: int,
    restaurant_id: str | None = None,
    ctx: Context = None
) -> dict:
    """
    Add a dish to the authenticated user's cart.
    Enforces restaurant availability, diet and allergen restrictions.
    """

    if quantity < 1 or quantity > 20:
        raise ValueError("Quantity must be between 1 and 20")

    user_id = get_authenticated_user_id(ctx)

    with SessionLocal() as db:
        try:
            
            # 1. Find the requested dish by its actual ID first.
            dish = db.execute(
                text("""
                    SELECT
                        id, restaurant_id, name,
                        veg_type, jain_friendly, price
                    FROM dishes
                    WHERE id = :dish_id
                """),
                {"dish_id": dish_id}
            ).mappings().first()

            # 2. If it is not an ID, try resolving it as an exact dish name.
            if not dish:
                dish_name = dish_id.strip().replace("_", " ")

                # Get the authenticated user's default city.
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
                    raise ValueError("No default delivery city found")

                # Resolve the name only within the user's city.
                # If restaurant_id is supplied, restrict it to that restaurant.
                matches = db.execute(
                    text("""
                        SELECT
                            d.id,
                            d.restaurant_id,
                            d.name,
                            d.veg_type,
                            d.jain_friendly,
                            d.price
                        FROM dishes d
                        JOIN restaurants r
                            ON r.id = d.restaurant_id
                        WHERE LOWER(TRIM(d.name)) = LOWER(TRIM(:dish_name))
                          AND LOWER(r.city) = LOWER(:city)
                          AND r.is_open = TRUE
                          AND (
                              :restaurant_id IS NULL
                              OR d.restaurant_id = :restaurant_id
                          )
                        ORDER BY d.id
                    """),
                    {
                        "dish_name": dish_name,
                        "city": address["city"],
                        "restaurant_id": restaurant_id
                    }
                ).mappings().all()

                if not matches:
                    raise ValueError(
                        f"No matching dish named '{dish_name}' "
                        f"was found in {address['city']}."
                    )

                if len(matches) > 1:
                    choices = [
                        f"{item['name']} (ID: {item['id']}, "
                        f"Restaurant ID: {item['restaurant_id']})"
                        for item in matches
                    ]

                    raise ValueError(
                        "Multiple dishes have this name. "
                        "Please specify the restaurant. Matches: "
                        + "; ".join(choices)
                    )

                dish = matches[0]
                dish_id = dish["id"]


            if not dish:
                raise ValueError("Dish not found")

            if (
                restaurant_id is not None
                and str(restaurant_id).strip().upper()
                != str(dish["restaurant_id"]).strip().upper()
            ):
                raise ValueError(
                    "Dish does not belong to the requested restaurant"
                )

            # 2. Check restaurant availability.
            restaurant = db.execute(
                text("""
                    SELECT name, is_open, city
                    FROM restaurants
                    WHERE id = :restaurant_id
                """),
                {"restaurant_id": dish["restaurant_id"]}
            ).mappings().first()

            if not restaurant or not restaurant["is_open"]:
                raise ValueError("Restaurant is currently closed")

            # Verify the restaurant is in the user's saved delivery city.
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
                raise ValueError("No default delivery city found")

            if (
                str(restaurant["city"]).strip().lower()
                != str(address["city"]).strip().lower()
            ):
                raise ValueError(
                    f"This dish is not available in your delivery city "
                    f"({address['city']})."
                )

            # 3. Retrieve the user's food profile.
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
            # 4.Enforce the user's saved per-dish budget.
            if (
                profile["default_budget"] is not None
                and float(dish["price"]) > float(profile["default_budget"])
            ):
                raise ValueError(
                    "This dish exceeds your saved budget."
                )
            
            # 5. Enforce dietary restrictions.
            diet = (profile["diet"] or "").strip().lower()
            veg_type = (dish["veg_type"] or "").strip().lower()

            if diet == "veg" and veg_type != "veg":
                raise ValueError(
                    "This dish does not match your vegetarian diet"
                )

            if diet == "jain":
                if veg_type != "veg" or not dish["jain_friendly"]:
                    raise ValueError(
                        "This dish does not match your Jain diet"
                    )

            if diet == "eggetarian" and veg_type not in ("veg", "egg"):
                raise ValueError(
                    "This dish does not match your eggetarian diet"
                )

            if diet == "nonveg" and veg_type not in ("veg", "egg", "nonveg"):
                raise ValueError(
                    "This dish has an unverified dietary classification"
                )

            if diet not in ("veg", "jain", "eggetarian", "nonveg"):
                raise ValueError(
                    "Invalid dietary profile. Please update your profile."
                )


            # 6. Check the user's allergens.
            user_allergens = {
                str(a).strip().lower()
                for a in db.execute(
                    text("""
                        SELECT a.allergen_name
                        FROM user_allergens ua
                        JOIN allergens a ON a.id = ua.allergen_id
                        WHERE ua.user_id = :user_id
                    """),
                    {"user_id": user_id}
                ).scalars().all()
            }

            dish_allergens = {
                str(a).strip().lower()
                for a in db.execute(
                    text("""
                        SELECT a.allergen_name
                        FROM dish_allergens da
                        JOIN allergens a ON a.id = da.allergen_id
                        WHERE da.dish_id = :dish_id
                    """),
                    {"dish_id": dish_id}
                ).scalars().all()
            }

            conflicting = user_allergens & dish_allergens

            if conflicting:
                raise ValueError(
                    "Dish contains your restricted allergens: "
                    + ", ".join(sorted(conflicting))
                )

            # 7 . Find or create the user's active cart.
            cart = db.execute(
                text("""
                    SELECT cart_id, restaurant_id
                    FROM carts
                    WHERE user_id = :user_id
                      AND status = 'active'
                    LIMIT 1
                    FOR UPDATE
                """),
                {"user_id": user_id}
            ).mappings().first()

            if not cart:
                result = db.execute(
                    text("""
                        INSERT INTO carts
                            (user_id, restaurant_id, status)
                        VALUES
                            (:user_id, :restaurant_id, 'active')
                    """),
                    {
                        "user_id": user_id,
                        "restaurant_id": dish["restaurant_id"]
                    }
                )
                cart_id = result.lastrowid

            else:
                cart_id = cart["cart_id"]

                # 8 . Enforce one restaurant per cart.
                if cart["restaurant_id"] is not None:
                    if cart["restaurant_id"] != dish["restaurant_id"]:

                        item_count = db.execute(
                            text("""
                                SELECT COUNT(*)
                                FROM cart_items
                                WHERE cart_id = :cart_id
                            """),
                            {"cart_id": cart_id}
                        ).scalar()

                        if item_count > 0:
                            raise ValueError(
                                "Your cart already contains items "
                                "from another restaurant"
                            )

                        db.execute(
                            text("""
                                UPDATE carts
                                SET restaurant_id = :restaurant_id
                                WHERE cart_id = :cart_id
                            """),
                            {
                                "restaurant_id": dish["restaurant_id"],
                                "cart_id": cart_id
                            }
                        )

                else:
                    db.execute(
                        text("""
                            UPDATE carts
                            SET restaurant_id = :restaurant_id
                            WHERE cart_id = :cart_id
                        """),
                        {
                            "restaurant_id": dish["restaurant_id"],
                            "cart_id": cart_id
                        }
                    )

            # 9. Add the dish or increase its existing quantity.
            db.execute(
                text("""
                    INSERT INTO cart_items
                        (cart_id, dish_id, quantity, unit_price)
                    VALUES
                        (:cart_id, :dish_id, :quantity, :unit_price)
                    ON DUPLICATE KEY UPDATE
                        quantity = quantity + VALUES(quantity),
                        unit_price = VALUES(unit_price)
                """),
                {
                    "cart_id": cart_id,
                    "dish_id": dish_id,
                    "quantity": quantity,
                    "unit_price": dish["price"]
                }
            )

            db.commit()

            return {
                "message": "Dish added to cart successfully",
                "cart_id": cart_id,
                "dish_id": dish_id,
                "dish_name": dish["name"],
                "restaurant_name": restaurant["name"],
                "quantity_added": quantity,
                "unit_price": float(dish["price"])
            }

        except Exception:
            db.rollback()
            raise


def view_cart(ctx: Context) -> dict:
    """View the authenticated user's active shopping cart."""

    user_id = get_authenticated_user_id(ctx)

    with SessionLocal() as db:
        cart = db.execute(
            text("""
                SELECT
                    c.cart_id,
                    c.restaurant_id,
                    r.name AS restaurant_name
                FROM carts c
                LEFT JOIN restaurants r
                    ON r.id = c.restaurant_id
                WHERE c.user_id = :user_id
                  AND c.status = 'active'
                LIMIT 1
            """),
            {"user_id": user_id}
        ).mappings().first()

        if not cart:
            return {
                "message": "Your cart is empty",
                "items": [],
                "total_amount": 0
            }

        items = db.execute(
            text("""
                SELECT
                    d.id AS dish_id,
                    d.name AS dish_name,
                    ci.quantity,
                    ci.unit_price,
                    (ci.quantity * ci.unit_price) AS subtotal
                FROM cart_items ci
                JOIN dishes d ON d.id = ci.dish_id
                WHERE ci.cart_id = :cart_id
            """),
            {"cart_id": cart["cart_id"]}
        ).mappings().all()

        total = sum(float(item["subtotal"]) for item in items)

        return {
            "cart_id": cart["cart_id"],
            "restaurant_id": cart["restaurant_id"],
            "restaurant_name": cart["restaurant_name"],
            "items": [
                {
                    **dict(item),
                    "unit_price": float(item["unit_price"]),
                    "subtotal": float(item["subtotal"])
                }
                for item in items
            ],
            "total_amount": round(total, 2)
        }


def register_cart_tools(mcp):
    """Register cart tools with the MCP server."""

    mcp.tool()(add_to_cart)
    mcp.tool()(view_cart)
