from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.dependencies import get_db
from app.schemas.eval import EvalTokenRequest, EvalTokenResponse
from app.services.security import create_access_token


router = APIRouter(prefix="/api/eval", tags=["Evaluation"])


@router.post("/token", response_model=EvalTokenResponse)
def create_eval_token(
    request: EvalTokenRequest,
    db: Session = Depends(get_db)
):
    try:
        # Normalize allergen names.
        requested_allergens = {
            item.strip().lower()
            for item in request.allergens
        }

        # Check requested allergens against the master table.
        available = db.execute(
            text("SELECT id, allergen_name FROM allergens")
        ).mappings().all()

        allergen_map = {
            item["allergen_name"].lower(): item["id"]
            for item in available
        }

        invalid_allergens = requested_allergens - set(allergen_map)

        if invalid_allergens:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid allergens: {sorted(invalid_allergens)}"
            )

        # Create a unique evaluation user.
        email = f"eval-{uuid4().hex}@twiggy-genie.test"

        result = db.execute(
            text("""
                INSERT INTO users (name, email, password_hash)
                VALUES (:name, :email, :password_hash)
            """),
            {
                "name": "Evaluation User",
                "email": email,
                "password_hash": "EVALUATION_ACCOUNT_NO_PASSWORD_LOGIN"
            }
        )

        user_id = result.lastrowid

        # Save the user's food preferences.
        db.execute(
            text("""
                INSERT INTO user_profiles
                    (user_id, diet, default_budget)
                VALUES
                    (:user_id, :diet, :budget)
            """),
            {
                "user_id": user_id,
                "diet": request.diet,
                "budget": request.budget
            }
        )

        # Save allergen restrictions.
        for allergen in requested_allergens:
            db.execute(
                text("""
                    INSERT INTO user_allergens (user_id, allergen_id)
                    VALUES (:user_id, :allergen_id)
                """),
                {
                    "user_id": user_id,
                    "allergen_id": allergen_map[allergen]
                }
            )

        # Create a default delivery address using the supplied city.
        db.execute(
            text("""
                INSERT INTO user_addresses
                    (user_id, address_line, city, is_default)
                VALUES
                    (:user_id, :address_line, :city, TRUE)
            """),
            {
                "user_id": user_id,
                "address_line": "Evaluation delivery address",
                "city": request.city
            }
        )

        db.commit()

        # Generate the authentication token.
        token = create_access_token(user_id)

        return {"token": token}

    except Exception:
        db.rollback()
        raise