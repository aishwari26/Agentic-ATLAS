from collections.abc import Callable, Generator
from uuid import UUID

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import decode_access_token
from app.db.models import User, UserRole
from app.db.session import SessionLocal

_bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError(401, "UNAUTHORIZED", "Missing or invalid Authorization header.")

    payload = decode_access_token(credentials.credentials, settings)
    user_id = UUID(str(payload["sub"]))

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError(401, "UNAUTHORIZED", "User account not found or inactive.")
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[..., User]:
    allowed = frozenset(allowed_roles)

    def _role_guard(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed:
            raise AppError(403, "FORBIDDEN", "Insufficient permissions for this action.")
        return current_user

    return _role_guard


require_admin = require_roles(UserRole.ADMIN)
