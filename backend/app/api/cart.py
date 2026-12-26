from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.dependencies import get_db, get_current_user
from app.schemas.cart import AddToCartRequest, UpdateCartItemRequest

router = APIRouter(prefix="/api/cart", tags=["Cart"])


@router.post("/items")
def add_to_cart(
    request: AddToCartRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # 1. Find the requested dish.
        dish = db.execute(
            text("""
                SELECT
                    id, restaurant_id, name,
                    veg_type, jain_friendly, price
                FROM dishes
                WHERE id = :dish_id
            """),
            {"dish_id": request.dish_id}
        ).mappings().first()

        if not dish:
            raise HTTPException(404, "Dish not found")

        # 2. Check restaurant availability and delivery city.
        restaurant = db.execute(
            text("""
                SELECT name, is_open, city
                FROM restaurants
                WHERE id = :restaurant_id
            """),
            {"restaurant_id": dish["restaurant_id"]}
        ).mappings().first()

        if not restaurant or not restaurant["is_open"]:
            raise HTTPException(
                400, "Restaurant is currently closed"
            )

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
            raise HTTPException(
                400, "No default delivery city found"
            )

        if (
            str(restaurant["city"]).strip().lower()
            != str(address["city"]).strip().lower()
        ):
            raise HTTPException(
                400,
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
            raise HTTPException(404, "User profile not found")

        # 4. Enforce the user's saved budget.
        if (
            profile["default_budget"] is not None
            and float(dish["price"]) > float(profile["default_budget"])
        ):
            raise HTTPException(
                400, "This dish exceeds your saved budget"
            )

        # 5. Enforce dietary restrictions.
        diet = (profile["diet"] or "").strip().lower()
        veg_type = (dish["veg_type"] or "").strip().lower()

        if diet == "veg" and veg_type != "veg":
            raise HTTPException(
                400, "This dish does not match your vegetarian diet"
            )

        if diet == "jain":
            if veg_type != "veg" or not dish["jain_friendly"]:
                raise HTTPException(
                    400, "This dish does not match your Jain diet"
                )

        if diet == "eggetarian" and veg_type not in ("veg", "egg"):
            raise HTTPException(
                400, "This dish does not match your eggetarian diet"
            )

        if diet == "nonveg" and veg_type not in ("veg", "egg", "nonveg"):
            raise HTTPException(
                400, "This dish has an unverified dietary classification"
            )

        if diet not in ("veg", "jain", "eggetarian", "nonveg"):
            raise HTTPException(
                400, "Invalid dietary profile. Please update your profile."
            )

        # 5. Check the user's allergens.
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
                {"dish_id": request.dish_id}
            ).scalars().all()
        }

        conflicting = user_allergens & dish_allergens

        if conflicting:
            raise HTTPException(
                400,
                f"Dish contains your restricted allergens: {sorted(conflicting)}"
            )

        # 6. Find the user's active cart.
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
                    INSERT INTO carts (user_id, restaurant_id, status)
                    VALUES (:user_id, :restaurant_id, 'active')
                """),
                {
                    "user_id": user_id,
                    "restaurant_id": dish["restaurant_id"]
                }
            )
            cart_id = result.lastrowid

        else:
            cart_id = cart["cart_id"]

            # 7. Enforce one restaurant per cart.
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
                        raise HTTPException(
                            400,
                            "Your cart already contains items from another restaurant"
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

        # 8. Add dish or increase its existing quantity.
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
                "dish_id": request.dish_id,
                "quantity": request.quantity,
                "unit_price": dish["price"]
            }
        )

        db.commit()

        return {
            "message": "Dish added to cart successfully",
            "cart_id": cart_id,
            "dish_id": request.dish_id,
            "dish_name": dish["name"],
            "quantity_added": request.quantity,
            "unit_price": float(dish["price"])
        }

    except Exception:
        db.rollback()
        raise

@router.get("")
def view_cart(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    cart = db.execute(
        text("""
            SELECT c.cart_id, c.restaurant_id, r.name AS restaurant_name
            FROM carts c
            LEFT JOIN restaurants r ON r.id = c.restaurant_id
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
        "items": [dict(item) for item in items],
        "total_amount": round(total, 2)
    }

@router.put("/items/{dish_id}")
def update_cart_item(
    dish_id: str,
    request: UpdateCartItemRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    # Find the user's active cart.
    cart = db.execute(
        text("""
            SELECT cart_id
            FROM carts
            WHERE user_id = :user_id
              AND status = 'active'
            LIMIT 1
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not cart:
        raise HTTPException(404, "Active cart not found")

    # Check whether the dish exists in the cart.
    item = db.execute(
        text("""
            SELECT cart_item_id
            FROM cart_items
            WHERE cart_id = :cart_id
              AND dish_id = :dish_id
        """),
        {
            "cart_id": cart["cart_id"],
            "dish_id": dish_id
        }
    ).mappings().first()

    if not item:
        raise HTTPException(404, "Dish not found in your cart")

    # Update the quantity.
    db.execute(
        text("""
            UPDATE cart_items
            SET quantity = :quantity
            WHERE cart_item_id = :cart_item_id
        """),
        {
            "quantity": request.quantity,
            "cart_item_id": item["cart_item_id"]
        }
    )

    db.commit()

    return {
        "message": "Cart quantity updated successfully",
        "dish_id": dish_id,
        "new_quantity": request.quantity
    }

@router.delete("/items/{dish_id}")
def remove_cart_item(
    dish_id: str,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    # Find the user's active cart.
    cart = db.execute(
        text("""
            SELECT cart_id
            FROM carts
            WHERE user_id = :user_id
              AND status = 'active'
            LIMIT 1
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not cart:
        raise HTTPException(404, "Active cart not found")

    # Check whether the dish exists in the cart.
    item = db.execute(
        text("""
            SELECT cart_item_id
            FROM cart_items
            WHERE cart_id = :cart_id
              AND dish_id = :dish_id
        """),
        {
            "cart_id": cart["cart_id"],
            "dish_id": dish_id
        }
    ).mappings().first()

    if not item:
        raise HTTPException(404, "Dish not found in your cart")

    # Remove the dish.
    db.execute(
        text("""
            DELETE FROM cart_items
            WHERE cart_item_id = :cart_item_id
        """),
        {"cart_item_id": item["cart_item_id"]}
    )

    db.commit()

    return {
        "message": "Dish removed from cart successfully",
        "dish_id": dish_id
    }