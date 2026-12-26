import asyncio
import hashlib
import json
import math

from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal
from app.database.dependencies import get_db, get_current_user
from app.mcp.tools.cart import validate_cart_dietary_safety
from app.schemas.order import OrderPreviewResponse, PlaceOrderRequest
from app.services.order_simulator import advance_order_statuses

router = APIRouter(prefix="/api/orders", tags=["Orders"])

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

@router.post("/preview", response_model=OrderPreviewResponse)
def preview_order(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # 1. Find the user's active cart.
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
            raise HTTPException(404, "Active cart not found")

        # 2. Find the restaurant.
        restaurant = db.execute(
            text("""
                SELECT name, city, is_open
                FROM restaurants
                WHERE id = :restaurant_id
            """),
            {"restaurant_id": cart["restaurant_id"]}
        ).mappings().first()

        if not restaurant or not restaurant["is_open"]:
            raise HTTPException(400, "Restaurant is currently closed")

        # 3. Find the user's default delivery address.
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
            raise HTTPException(400, "Please add a delivery address first")

        # 4. Check restaurant and delivery city.
        if restaurant["city"].strip().lower() != address["city"].strip().lower():
            raise HTTPException(
                400,
                "Restaurant and delivery address must be in the same city"
            )

        # 5. Retrieve cart items.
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
            raise HTTPException(400, "Your cart is empty")

        # Recheck dietary and allergen safety against the current profile.
        try:
            validate_cart_dietary_safety(db, user_id, cart["cart_id"])
        except ValueError as error:
            raise HTTPException(400, str(error))

        # Create a fingerprint of the cart and delivery address.
        cart_snapshot = create_cart_snapshot(
            cart["cart_id"],
            cart["restaurant_id"],
            address["address_id"],
            items
        )
        # 6. Calculate the final cart amount.
        total_amount = sum(
            float(item["subtotal"]) for item in items
        )

        # 7. Generate a unique confirmation ID.
        confirmation_id = str(uuid4())

        # Confirmation expires after 10 minutes.
        expires_at = datetime.utcnow() + timedelta(minutes=10)

        # 8. Save confirmation details in MySQL.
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

        return {
            "confirmation_id": confirmation_id,
            "expires_at": expires_at,
            "restaurant_name": restaurant["name"],
            "delivery_address": address["address_line"],
            "city": address["city"],
            "items": [dict(item) for item in items],
            "total_amount": round(total_amount, 2)
        }

    except Exception:
        db.rollback()
        raise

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

@router.post("/place")
def place_order(
    request: PlaceOrderRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # 1. Find and lock the confirmation.
        confirmation = db.execute(
            text("""
                SELECT *
                FROM order_confirmations
                WHERE confirmation_id = :confirmation_id
                  AND user_id = :user_id
                FOR UPDATE
            """),
            {
                "confirmation_id": request.confirmation_id,
                "user_id": user_id
            }
        ).mappings().first()

        if not confirmation:
            raise HTTPException(404, "Confirmation not found")

        if confirmation["used_at"] is not None:
            raise HTTPException(400, "Confirmation already used")

        if confirmation["expires_at"] <= datetime.utcnow():
            raise HTTPException(400, "Confirmation has expired")

        # 2. Lock the active cart.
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
            raise HTTPException(400, "Active cart not found")

        # 3. Check restaurant availability.
        restaurant = db.execute(
    text("""
        SELECT id, name, city, is_open, latitude, longitude
        FROM restaurants
        WHERE id = :restaurant_id
    """),
    {"restaurant_id": cart["restaurant_id"]}
).mappings().first()

        if not restaurant or not restaurant["is_open"]:
            raise HTTPException(400, "Restaurant is closed")

        # 4. Get the current delivery address.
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
            raise HTTPException(400, "Delivery address not found")

        if restaurant["city"].strip().lower() != address["city"].strip().lower():
            raise HTTPException(400, "Delivery city does not match restaurant city")

        # 5. Retrieve current cart items.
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
            raise HTTPException(400, "Your cart is empty")

        # Recheck dietary and allergen safety before placing the order.
        try:
            validate_cart_dietary_safety(db, user_id, cart["cart_id"])
        except ValueError as error:
            raise HTTPException(400, str(error))

        # 6. Compare the current cart with the preview snapshot.
        current_snapshot = create_cart_snapshot(
            cart["cart_id"],
            cart["restaurant_id"],
            address["address_id"],
            items
        )

        if current_snapshot != confirmation["cart_snapshot"]:
            raise HTTPException(
                400,
                "Cart changed after preview. Please preview your order again."
            )

        # 7. Calculate the order total and estimated preparation time.
        total_amount = sum(float(item["subtotal"]) for item in items)

        # Get the maximum preparation time of the dishes.
        prep_time = db.execute(
            text("""
                SELECT COALESCE(MAX(d.prep_minutes), 20)
                FROM cart_items ci
                JOIN dishes d ON d.id = ci.dish_id
                WHERE ci.cart_id = :cart_id
            """),
            {"cart_id": cart["cart_id"]}
        ).scalar()

        # Calculate distance using coordinates.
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

        # 8. Create the order.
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

        # 9. Save an order-item snapshot.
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

        # 10. Record the initial order status.
        db.execute(
            text("""
                INSERT INTO order_status_history
                    (order_id, previous_status, new_status, changed_at)
                VALUES
                    (:order_id, NULL, 'PLACED', UTC_TIMESTAMP())
            """),
            {"order_id": order_id}
        )

        # 11. Mark the confirmation as used.
        db.execute(
            text("""
                UPDATE order_confirmations
                SET used_at = UTC_TIMESTAMP()
                WHERE confirmation_id = :confirmation_id
            """),
            {"confirmation_id": request.confirmation_id}
        )

        # 12. Empty the cart after successful order placement.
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

@router.post("/simulate-status")
def simulate_order_status(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    advance_order_statuses()

    return {
        "message": "Order statuses updated successfully"
    }


@router.get("/{order_id}/stream")
async def stream_order_status(
    order_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    """Push order status changes as Server-Sent Events."""

    order = db.execute(
        text("""
            SELECT order_id
            FROM orders
            WHERE order_id = :order_id
              AND user_id = :user_id
        """),
        {"order_id": order_id, "user_id": user_id}
    ).first()

    if not order:
        raise HTTPException(404, "Order not found")

    async def event_generator():
        last_status = None

        for _ in range(180):
            poll_db = SessionLocal()
            try:
                row = poll_db.execute(
                    text("""
                        SELECT
                            order_id,
                            status,
                            estimated_delivery_minutes,
                            updated_at
                        FROM orders
                        WHERE order_id = :order_id
                          AND user_id = :user_id
                    """),
                    {"order_id": order_id, "user_id": user_id}
                ).mappings().first()
            finally:
                poll_db.close()

            if not row:
                yield (
                    "event: error\n"
                    'data: {"detail": "Order not found"}\n\n'
                )
                break

            status = row["status"]

            if status != last_status:
                payload = {
                    "order_id": row["order_id"],
                    "status": status,
                    "estimated_delivery_minutes": row["estimated_delivery_minutes"],
                    "updated_at": str(row["updated_at"]) if row["updated_at"] else None
                }
                yield (
                    "event: status\n"
                    f"data: {json.dumps(payload)}\n\n"
                )
                last_status = status

            if status in ("DELIVERED", "CANCELLED"):
                break

            await asyncio.sleep(2)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )


@router.get("/{order_id}")
def track_order(
    order_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    # Find an order belonging to the logged-in customer.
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
        raise HTTPException(404, "Order not found")

    # Retrieve the ordered dishes.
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

    # Retrieve the order status history.
    history = db.execute(
        text("""
            SELECT previous_status, new_status, changed_at
            FROM order_status_history
            WHERE order_id = :order_id
            ORDER BY changed_at ASC
        """),
        {"order_id": order_id}
    ).mappings().all()

    return {
        "order": dict(order),
        "items": [dict(item) for item in items],
        "status_history": [dict(record) for record in history]
    }


@router.post("/{order_id}/cancel")
def cancel_order(
    order_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # Lock the order while checking and changing its status.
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
            raise HTTPException(404, "Order not found")

        current_status = order["status"]

        # Cancellation is allowed only before preparation starts.
        if current_status not in ("PLACED", "ACCEPTED"):
            raise HTTPException(
                400,
                f"Order cannot be cancelled because its status is {current_status}"
            )

        # Update the order status.
        db.execute(
            text("""
                UPDATE orders
                SET status = 'CANCELLED',
                    updated_at = UTC_TIMESTAMP()
                WHERE order_id = :order_id
            """),
            {"order_id": order_id}
        )

        # Record the status change.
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



@router.get("/")
def get_order_history(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    orders = db.execute(
        text("""
            SELECT
                o.order_id,
                r.name AS restaurant_name,
                o.total_amount,
                o.status,
                o.estimated_delivery_minutes,
                o.created_at
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.user_id = :user_id
            ORDER BY o.created_at DESC
        """),
        {"user_id": user_id}
    ).mappings().all()

    return {
        "total_orders": len(orders),
        "orders": [dict(order) for order in orders]
    }
