
from sqlalchemy import text

from app.database.connection import SessionLocal


ORDER_STATUSES = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED"
]


def advance_order_statuses():
    db = SessionLocal()

    try:
        # Find orders that are not yet completed or cancelled.
        orders = db.execute(
            text("""
                SELECT order_id, status
                FROM orders
                WHERE status NOT IN ('DELIVERED', 'CANCELLED')
            """)
        ).mappings().all()

        for order in orders:
            current_status = order["status"]

            if current_status not in ORDER_STATUSES:
                continue

            current_index = ORDER_STATUSES.index(current_status)

            if current_index >= len(ORDER_STATUSES) - 1:
                continue

            next_status = ORDER_STATUSES[current_index + 1]

            # Update the order.
            db.execute(
                text("""
                    UPDATE orders
                    SET status = :next_status,
                        updated_at = UTC_TIMESTAMP()
                    WHERE order_id = :order_id
                      AND status = :current_status
                """),
                {
                    "next_status": next_status,
                    "order_id": order["order_id"],
                    "current_status": current_status
                }
            )

            # Save the status transition.
            db.execute(
                text("""
                    INSERT INTO order_status_history
                        (order_id, previous_status, new_status, changed_at)
                    VALUES
                        (:order_id, :previous_status, :next_status, UTC_TIMESTAMP())
                """),
                {
                    "order_id": order["order_id"],
                    "previous_status": current_status,
                    "next_status": next_status
                }
            )

        db.commit()

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()
