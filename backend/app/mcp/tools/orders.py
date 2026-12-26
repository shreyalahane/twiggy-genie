
import hashlib
import json
import math

from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from mcp.server.fastmcp import Context
from sqlalchemy import text

from app.database.connection import SessionLocal
from app.mcp.tools.cart import get_authenticated_user_id
from app.mcp.tools.cart import (
    get_authenticated_user_id,
    validate_cart_dietary_safety
)

def create_cart_snapshot(cart_id, restaurant_id, address_id, items):
    snapshot_data = {
        "cart_id": cart_id,
        "restaurant_id": restaurant_id,
        "address_id": address_id,
        "items": [
            {
                "dish_id": item["dish_id"],
                "quantity": item["quantity"],
                "unit_price": str(item["unit_price"])
            }
            for item in sorted(items, key=lambda x: x["dish_id"])
        ]
    }

    snapshot_json = json.dumps(
        snapshot_data,
        sort_keys=True,
        separators=(",", ":")
    )

    return hashlib.sha256(
        snapshot_json.encode("utf-8")
    ).hexdigest()


def calculate_distance_km(lat1, lon1, lat2, lon2):
    earth_radius_km = 6371

    lat1 = math.radians(float(lat1))
    lon1 = math.radians(float(lon1))
    lat2 = math.radians(float(lat2))
    lon2 = math.radians(float(lon2))

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin(dlon / 2) ** 2
    )

    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return earth_radius_km * c


def preview_order(ctx: Context) -> dict:
    """Preview the customer's cart and generate an order confirmation ID."""

    user_id = get_authenticated_user_id(ctx)
    db = SessionLocal()

    try:
        cart = db.execute(
            text("""
                SELECT cart_id, restaurant_id
                FROM carts
                WHERE user_id = :user_id
                  AND status = 'active'
                LIMIT 1
            """),
            {"user_id": user_id}
        ).mappings().first()

        if not cart:
            raise ValueError("Active cart not found")

        restaurant = db.execute(
            text("""
                SELECT name, city, is_open
                FROM restaurants
                WHERE id = :restaurant_id
            """),
            {"restaurant_id": cart["restaurant_id"]}
        ).mappings().first()

        if not restaurant or not restaurant["is_open"]:
            raise ValueError("Restaurant is currently closed")

        address = db.execute(
            text("""
                SELECT address_id, address_line, city
                FROM user_addresses
                WHERE user_id = :user_id
                ORDER BY is_default DESC, address_id DESC
                LIMIT 1
            """),
            {"user_id": user_id}
        ).mappings().first()

        if not address:
            raise ValueError("Please add a delivery address first")

        if restaurant["city"].strip().lower() != address["city"].strip().lower():
            raise ValueError(
                "Restaurant and delivery address must be in the same city"
            )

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

        if not items:
            raise ValueError("Your cart is empty")

        # Recheck dietary restrictions before generating order preview.
        validate_cart_dietary_safety(
            db,
            user_id,
            cart["cart_id"]
        )

        cart_snapshot = create_cart_snapshot(
            cart["cart_id"],
            cart["restaurant_id"],
            address["address_id"],
            items
        )

        total_amount = sum(float(item["subtotal"]) for item in items)

        confirmation_id = str(uuid4())
        expires_at = datetime.utcnow() + timedelta(minutes=10)

        db.execute(
            text("""
                INSERT INTO order_confirmations
                    (confirmation_id, user_id, cart_id, expires_at, cart_snapshot)
                VALUES
                    (:confirmation_id, :user_id, :cart_id, :expires_at, :cart_snapshot)
            """),
            {
                "confirmation_id": confirmation_id,
                "user_id": user_id,
                "cart_id": cart["cart_id"],
                "expires_at": expires_at,
                "cart_snapshot": cart_snapshot
            }
        )

        db.commit()

        return jsonable_encoder({
            "confirmation_id": confirmation_id,
            "expires_at": expires_at,
            "restaurant_name": restaurant["name"],
            "delivery_address": address["address_line"],
            "city": address["city"],
            "items": [dict(item) for item in items],
            "total_amount": round(total_amount, 2),
            "message": "Review the order details before confirming."
        })

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


def place_order(confirmation_id: str, ctx: Context) -> dict:
    """Place an order using a valid confirmation ID from preview_order."""

    user_id = get_authenticated_user_id(ctx)
    db = SessionLocal()

    try:
        confirmation = db.execute(
            text("""
                SELECT *
                FROM order_confirmations
                WHERE confirmation_id = :confirmation_id
                  AND user_id = :user_id
                FOR UPDATE
            """),
            {
                "confirmation_id": confirmation_id,
                "user_id": user_id
            }
        ).mappings().first()

        if not confirmation:
            raise ValueError("Confirmation not found")

        if confirmation["used_at"] is not None:
            raise ValueError("Confirmation already used")

        if confirmation["expires_at"] <= datetime.utcnow():
            raise ValueError("Confirmation has expired. Preview your order again.")

        cart = db.execute(
            text("""
                SELECT cart_id, restaurant_id
                FROM carts
                WHERE cart_id = :cart_id
                  AND user_id = :user_id
                  AND status = 'active'
                FOR UPDATE
            """),
            {
                "cart_id": confirmation["cart_id"],
                "user_id": user_id
            }
        ).mappings().first()

        if not cart:
            raise ValueError("Active cart not found")

        restaurant = db.execute(
            text("""
                SELECT id, name, city, is_open, latitude, longitude
                FROM restaurants
                WHERE id = :restaurant_id
            """),
            {"restaurant_id": cart["restaurant_id"]}
        ).mappings().first()

        if not restaurant or not restaurant["is_open"]:
            raise ValueError("Restaurant is closed")

        address = db.execute(
            text("""
                SELECT
                    address_id,
                    address_line,
                    city,
                    latitude,
                    longitude
                FROM user_addresses
                WHERE user_id = :user_id
                ORDER BY is_default DESC, address_id DESC
                LIMIT 1
            """),
            {"user_id": user_id}
        ).mappings().first()

        if not address:
            raise ValueError("Delivery address not found")

        if restaurant["city"].strip().lower() != address["city"].strip().lower():
            raise ValueError("Delivery city does not match restaurant city")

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
                FOR UPDATE
            """),
            {"cart_id": cart["cart_id"]}
        ).mappings().all()

        if not items:
            raise ValueError("Your cart is empty")
        
        # Final dietary safety check before placing the order.
        validate_cart_dietary_safety(
            db,
            user_id,
            cart["cart_id"]
        )

        current_snapshot = create_cart_snapshot(
            cart["cart_id"],
            cart["restaurant_id"],
            address["address_id"],
            items
        )

        if current_snapshot != confirmation["cart_snapshot"]:
            raise ValueError(
                "Cart changed after preview. Please preview your order again."
            )

        total_amount = sum(float(item["subtotal"]) for item in items)

        prep_time = db.execute(
            text("""
                SELECT COALESCE(MAX(d.prep_minutes), 20)
                FROM cart_items ci
                JOIN dishes d ON d.id = ci.dish_id
                WHERE ci.cart_id = :cart_id
            """),
            {"cart_id": cart["cart_id"]}
        ).scalar()

        if (
            restaurant["latitude"] is not None
            and restaurant["longitude"] is not None
            and address["latitude"] is not None
            and address["longitude"] is not None
        ):
            distance_km = calculate_distance_km(
                restaurant["latitude"],
                restaurant["longitude"],
                address["latitude"],
                address["longitude"]
            )
            distance_source = "calculated"
        else:
            distance_km = 5.0
            distance_source = "fallback"

        # Delivery ETA = preparation time + distance-based travel time.
        delivery_speed_kmph = 20
        travel_time = math.ceil(
            (distance_km / delivery_speed_kmph) * 60
        )
        estimated_delivery = int(prep_time) + travel_time

        result = db.execute(
            text("""
                INSERT INTO orders
                    (
                        user_id,
                        restaurant_id,
                        address_id,
                        total_amount,
                        status,
                        estimated_delivery_minutes
                    )
                VALUES
                    (
                        :user_id,
                        :restaurant_id,
                        :address_id,
                        :total_amount,
                        'PLACED',
                        :estimated_delivery
                    )
            """),
            {
                "user_id": user_id,
                "restaurant_id": cart["restaurant_id"],
                "address_id": address["address_id"],
                "total_amount": total_amount,
                "estimated_delivery": estimated_delivery
            }
        )

        order_id = result.lastrowid

        for item in items:
            db.execute(
                text("""
                    INSERT INTO order_items
                        (
                            order_id,
                            dish_id,
                            dish_name,
                            quantity,
                            unit_price,
                            subtotal
                        )
                    VALUES
                        (
                            :order_id,
                            :dish_id,
                            :dish_name,
                            :quantity,
                            :unit_price,
                            :subtotal
                        )
                """),
                {
                    "order_id": order_id,
                    "dish_id": item["dish_id"],
                    "dish_name": item["dish_name"],
                    "quantity": item["quantity"],
                    "unit_price": item["unit_price"],
                    "subtotal": item["subtotal"]
                }
            )

        db.execute(
            text("""
                INSERT INTO order_status_history
                    (order_id, previous_status, new_status, changed_at)
                VALUES
                    (:order_id, NULL, 'PLACED', UTC_TIMESTAMP())
            """),
            {"order_id": order_id}
        )

        db.execute(
            text("""
                UPDATE order_confirmations
                SET used_at = UTC_TIMESTAMP()
                WHERE confirmation_id = :confirmation_id
            """),
            {"confirmation_id": confirmation_id}
        )

        db.execute(
            text("""
                DELETE FROM cart_items
                WHERE cart_id = :cart_id
            """),
            {"cart_id": cart["cart_id"]}
        )

        db.commit()

        return {
            "message": "Order placed successfully",
            "order_id": order_id,
            "restaurant_name": restaurant["name"],
            "status": "PLACED",
            "total_amount": round(total_amount, 2),
            "estimated_distance_km": round(distance_km, 2),
            "distance_source": distance_source,
            "estimated_delivery_minutes": estimated_delivery
        }

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


def track_order(order_id: int, ctx: Context) -> dict:
    """Track an order belonging to the authenticated customer."""

    user_id = get_authenticated_user_id(ctx)
    db = SessionLocal()

    try:
        order = db.execute(
            text("""
                SELECT
                    o.order_id,
                    o.restaurant_id,
                    r.name AS restaurant_name,
                    o.address_id,
                    a.address_line,
                    a.city,
                    o.total_amount,
                    o.status,
                    o.estimated_delivery_minutes,
                    o.created_at,
                    o.updated_at
                FROM orders o
                JOIN restaurants r ON r.id = o.restaurant_id
                JOIN user_addresses a ON a.address_id = o.address_id
                WHERE o.order_id = :order_id
                  AND o.user_id = :user_id
            """),
            {
                "order_id": order_id,
                "user_id": user_id
            }
        ).mappings().first()

        if not order:
            raise ValueError("Order not found")

        items = db.execute(
            text("""
                SELECT
                    dish_id,
                    dish_name,
                    quantity,
                    unit_price,
                    subtotal
                FROM order_items
                WHERE order_id = :order_id
            """),
            {"order_id": order_id}
        ).mappings().all()

        history = db.execute(
            text("""
                SELECT previous_status, new_status, changed_at
                FROM order_status_history
                WHERE order_id = :order_id
                ORDER BY changed_at ASC
            """),
            {"order_id": order_id}
        ).mappings().all()

        return jsonable_encoder({
            "order": dict(order),
            "items": [dict(item) for item in items],
            "status_history": [dict(record) for record in history]
        })

    finally:
        db.close()


def cancel_order(order_id: int, ctx: Context) -> dict:
    """Cancel an order if preparation has not started."""

    user_id = get_authenticated_user_id(ctx)
    db = SessionLocal()

    try:
        order = db.execute(
            text("""
                SELECT order_id, status
                FROM orders
                WHERE order_id = :order_id
                  AND user_id = :user_id
                FOR UPDATE
            """),
            {
                "order_id": order_id,
                "user_id": user_id
            }
        ).mappings().first()

        if not order:
            raise ValueError("Order not found")

        current_status = order["status"]

        if current_status not in ("PLACED", "ACCEPTED"):
            raise ValueError(
                f"Order cannot be cancelled because its status is {current_status}"
            )

        db.execute(
            text("""
                UPDATE orders
                SET status = 'CANCELLED',
                    updated_at = UTC_TIMESTAMP()
                WHERE order_id = :order_id
            """),
            {"order_id": order_id}
        )

        db.execute(
            text("""
                INSERT INTO order_status_history
                    (order_id, previous_status, new_status, changed_at)
                VALUES
                    (:order_id, :previous_status, 'CANCELLED', UTC_TIMESTAMP())
            """),
            {
                "order_id": order_id,
                "previous_status": current_status
            }
        )

        db.commit()

        return {
            "message": "Order cancelled successfully",
            "order_id": order_id,
            "previous_status": current_status,
            "current_status": "CANCELLED"
        }

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


def get_usual_order(ctx: Context) -> dict:
    """Return the authenticated user's most frequently ordered dish."""

    user_id = get_authenticated_user_id(ctx)
    db = SessionLocal()

    try:
        row = db.execute(
            text("""
                SELECT
                    oi.dish_id,
                    oi.dish_name,
                    MAX(oi.quantity) AS quantity,
                    o.restaurant_id,
                    r.name AS restaurant_name,
                    COUNT(*) AS order_count
                FROM orders o
                JOIN order_items oi ON oi.order_id = o.order_id
                JOIN restaurants r ON r.id = o.restaurant_id
                WHERE o.user_id = :user_id
                  AND o.status <> 'CANCELLED'
                GROUP BY
                    oi.dish_id,
                    oi.dish_name,
                    o.restaurant_id,
                    r.name
                ORDER BY order_count DESC, MAX(o.created_at) DESC
                LIMIT 1
            """),
            {"user_id": user_id}
        ).mappings().first()

        if not row:
            return {
                "message": "No previous orders found",
                "usual_order": None
            }

        return {
            "message": "Usual order found",
            "usual_order": dict(row)
        }

    finally:
        db.close()


def register_order_tools(mcp):
    mcp.tool()(preview_order)
    mcp.tool()(place_order)
    mcp.tool()(track_order)
    mcp.tool()(cancel_order)
    mcp.tool()(get_usual_order)
