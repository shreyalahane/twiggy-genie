
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.dependencies import get_db
from app.schemas.auth import (
    SignupRequest,
    LoginRequest,
    TokenResponse,
    UserResponse
)
from app.services.security import (
    hash_password,
    verify_password,
    create_access_token
)

router = APIRouter(
    prefix="/api/auth",
    tags=["Authentication"]
)


@router.post("/signup", response_model=UserResponse, status_code=201)
def signup(
    user: SignupRequest,
    db: Session = Depends(get_db)
):
    existing_user = db.execute(
        text("SELECT user_id FROM users WHERE email = :email"),
        {"email": user.email}
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Email is already registered"
        )

    try:
        result = db.execute(
            text("""
                INSERT INTO users (name, email, password_hash)
                VALUES (:name, :email, :password_hash)
            """),
            {
                "name": user.name,
                "email": user.email,
                "password_hash": hash_password(user.password)
            }
        )

        user_id = result.lastrowid

        db.execute(
            text("""
                INSERT INTO user_profiles
                    (user_id, diet, default_budget)
                VALUES
                    (:user_id, 'veg', 500.00)
            """),
            {"user_id": user_id}
        )

        db.commit()

        return {
            "user_id": user_id,
            "name": user.name,
            "email": user.email
        }

    except Exception:
        db.rollback()
        raise


@router.post("/login", response_model=TokenResponse)
def login(
    credentials: LoginRequest,
    db: Session = Depends(get_db)
):
    user = db.execute(
        text("""
            SELECT user_id, password_hash
            FROM users
            WHERE email = :email
        """),
        {"email": credentials.email}
    ).mappings().first()

    if not user or not verify_password(
        credentials.password,
        user["password_hash"]
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password"
        )

    token = create_access_token(user["user_id"])

    return {
        "access_token": token,
        "token_type": "bearer"
    }
