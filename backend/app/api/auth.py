import logging
from typing import Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import User, UserRole
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class DemoLoginRequest(BaseModel):
    role: Literal["employee", "admin"]


class DemoOptionsResponse(BaseModel):
    employee_enabled: bool
    admin_enabled: bool


@router.get("/demo-options", response_model=DemoOptionsResponse)
def demo_options(settings: Settings = Depends(get_settings)) -> DemoOptionsResponse:
    return DemoOptionsResponse(
        employee_enabled=bool(settings.DEMO_LOGIN_ENABLED),
        admin_enabled=bool(settings.DEMO_ADMIN_LOGIN_ENABLED),
    )


@router.post("/demo-login", response_model=TokenResponse)
def demo_login(
    payload: DemoLoginRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    if payload.role == "employee":
        if not settings.DEMO_LOGIN_ENABLED:
            raise AppError(403, "DEMO_LOGIN_DISABLED", "Employee demo login is disabled.")
        target_email = settings.DEMO_EMPLOYEE_EMAIL.strip().lower()
    else:
        if not settings.DEMO_ADMIN_LOGIN_ENABLED:
            raise AppError(403, "DEMO_LOGIN_DISABLED", "Admin demo login is disabled.")
        target_email = settings.DEMO_ADMIN_EMAIL.strip().lower()
    user = db.scalar(select(User).where(User.email == target_email))
    if user is None or not user.is_active:
        raise AppError(404, "DEMO_USER_NOT_FOUND", "Seeded demo account is not available.")
    token = create_access_token(
        user_id=user.id, email=user.email, role=user.role.value, settings=settings
    )
    return TokenResponse(
        access_token=token, token_type="bearer", user=UserResponse.model_validate(user)
    )


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    normalized_email = str(payload.email).strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))

    if user is None or not user.is_active or not verify_password(
        payload.password, user.hashed_password
    ):
        logger.warning("Failed login attempt", extra={"email": normalized_email})
        raise AppError(401, "INVALID_CREDENTIALS", "Invalid email or password.")

    token = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role.value,
        settings=settings,
    )
    logger.info(
        "User logged in",
        extra={"user_id": str(user.id), "role": user.role.value},
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    if not settings.ALLOW_REGISTRATION:
        raise AppError(403, "REGISTRATION_DISABLED", "Self-registration is disabled.")

    normalized_email = str(payload.email).strip().lower()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise AppError(409, "EMAIL_EXISTS", "An account with this email already exists.")

    user = User(
        email=normalized_email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role=UserRole.EMPLOYEE,
        department=payload.department.strip() if payload.department else None,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role.value,
        settings=settings,
    )
    logger.info("User registered", extra={"user_id": str(user.id)})
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )
