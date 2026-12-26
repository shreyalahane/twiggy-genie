
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.dependencies import get_db, get_current_user
from app.schemas.profile import (
    ProfileResponse,
    ProfileUpdateRequest,
    AddressCreateRequest
)
router = APIRouter(prefix="/api/profile", tags=["User Profile"])


@router.get("", response_model=ProfileResponse)
def get_profile(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    profile = db.execute(
        text("""
            SELECT user_id, diet, default_budget
            FROM user_profiles
            WHERE user_id = :user_id
        """),
        {"user_id": user_id}
    ).mappings().first()

    if not profile:
        return None

    allergens = db.execute(
        text("""
            SELECT a.allergen_name
            FROM user_allergens ua
            JOIN allergens a ON a.id = ua.allergen_id
            WHERE ua.user_id = :user_id
            ORDER BY a.allergen_name
        """),
        {"user_id": user_id}
    ).scalars().all()

    addresses = db.execute(
        text("""
            SELECT address_id, address_line, city, state,
                   pincode, is_default
            FROM user_addresses
            WHERE user_id = :user_id
            ORDER BY is_default DESC, address_id DESC
        """),
        {"user_id": user_id}
    ).mappings().all()

    return {
        "user_id": profile["user_id"],
        "diet": profile["diet"],
        "default_budget": float(profile["default_budget"]),
        "allergens": list(allergens),
        "addresses": [dict(address) for address in addresses]
    }


@router.put("", response_model=ProfileResponse)
def update_profile(
    profile_data: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # Check whether the user profile exists.
        profile = db.execute(
            text("""
                SELECT user_id
                FROM user_profiles
                WHERE user_id = :user_id
            """),
            {"user_id": user_id}
        ).first()

        if not profile:
            raise HTTPException(
                status_code=404,
                detail="User profile not found"
            )

        # Validate allergen names against the master table.
        allergen_rows = db.execute(
            text("SELECT id, allergen_name FROM allergens")
        ).mappings().all()

        allergen_map = {
            row["allergen_name"].lower(): row["id"]
            for row in allergen_rows
        }

        requested_allergens = {
            name.strip().lower()
            for name in profile_data.allergens
            if name.strip()
        }

        invalid_allergens = requested_allergens - set(allergen_map)

        if invalid_allergens:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid allergens: {sorted(invalid_allergens)}"
            )

        # Update diet and budget.
        db.execute(
            text("""
                UPDATE user_profiles
                SET diet = :diet,
                    default_budget = :budget
                WHERE user_id = :user_id
            """),
            {
                "diet": profile_data.diet,
                "budget": profile_data.default_budget,
                "user_id": user_id
            }
        )

        # Replace existing allergen restrictions.
        db.execute(
            text("""
                DELETE FROM user_allergens
                WHERE user_id = :user_id
            """),
            {"user_id": user_id}
        )

        for allergen_name in sorted(requested_allergens):
            db.execute(
                text("""
                    INSERT INTO user_allergens (user_id, allergen_id)
                    VALUES (:user_id, :allergen_id)
                """),
                {
                    "user_id": user_id,
                    "allergen_id": allergen_map[allergen_name]
                }
            )

        db.commit()

        return get_profile(db, user_id)

    except Exception:
        db.rollback()
        raise


@router.post("/addresses", status_code=201)
def add_address(
    address: AddressCreateRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    try:
        # Check whether the user already has an address.
        existing = db.execute(
            text("""
                SELECT COUNT(*)
                FROM user_addresses
                WHERE user_id = :user_id
            """),
            {"user_id": user_id}
        ).scalar()

        # First address automatically becomes the default.
        make_default = address.is_default or existing == 0

        # If this is the default address, unset the previous default.
        if make_default:
            db.execute(
                text("""
                    UPDATE user_addresses
                    SET is_default = FALSE
                    WHERE user_id = :user_id
                """),
                {"user_id": user_id}
            )

        # Insert the new address.
        result = db.execute(
            text("""
                INSERT INTO user_addresses (
                    user_id, address_line, city, state,
                    pincode, latitude, longitude, is_default
                )
                VALUES (
                    :user_id, :address_line, :city, :state,
                    :pincode, :latitude, :longitude, :is_default
                )
            """),
            {
                "user_id": user_id,
                "address_line": address.address_line,
                "city": address.city,
                "state": address.state,
                "pincode": address.pincode,
                "latitude": address.latitude,
                "longitude": address.longitude,
                "is_default": make_default
            }
        )

        address_id = result.lastrowid
        db.commit()

        return {
            "message": "Address added successfully",
            "address_id": address_id,
            "is_default": make_default
        }

    except Exception:
        db.rollback()
        raise



@router.get("/addresses")
def get_addresses(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user)
):
    addresses = db.execute(
        text("""
            SELECT
                address_id,
                address_line,
                city,
                state,
                pincode,
                latitude,
                longitude,
                is_default
            FROM user_addresses
            WHERE user_id = :user_id
            ORDER BY is_default DESC, address_id DESC
        """),
        {"user_id": user_id}
    ).mappings().all()

    return [dict(address) for address in addresses]
