from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, require_admin
from app.config import Settings
from app.core.errors import AppError, register_exception_handlers
from app.core.security import (
    JWT_ALGORITHM,
    JWT_ISSUER,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.models import User, UserRole


def _test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "SECRET_KEY": "unit-test-secret-key-at-least-16-chars",
        "ACCESS_TOKEN_EXPIRE_MINUTES": 720,
        "DATABASE_URL": "postgresql+psycopg://atlas:atlas@localhost:5432/atlas",
        "REDIS_URL": "redis://localhost:6379/0",
        "CORS_ORIGINS": "http://localhost:3000, https://atlas.acme-demo.com",
        "PII_ENTITIES": "PERSON,EMAIL_ADDRESS,EMPLOYEE_ID",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_password_hash_and_verify() -> None:
    raw = "Demo@12345"
    hashed = hash_password(raw)
    assert hashed != raw
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    assert verify_password("", hashed) is False


def test_jwt_roundtrip() -> None:
    settings = _test_settings()
    uid = uuid4()
    token = create_access_token(
        user_id=uid,
        email="employee1@acme-demo.com",
        role=UserRole.EMPLOYEE.value,
        settings=settings,
    )
    payload = decode_access_token(token, settings)
    assert payload["sub"] == str(uid)
    assert payload["email"] == "employee1@acme-demo.com"
    assert payload["role"] == "employee"
    assert payload["type"] == "access"
    assert payload["iss"] == JWT_ISSUER


def test_jwt_expired_rejected() -> None:
    settings = _test_settings()
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": str(uuid4()),
            "type": "access",
            "iss": JWT_ISSUER,
            "iat": int((now - timedelta(hours=13)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
        },
        settings.SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(AppError) as exc_info:
        decode_access_token(expired, settings)
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "TOKEN_EXPIRED"


def test_jwt_invalid_signature_rejected() -> None:
    settings = _test_settings()
    other_settings = _test_settings(SECRET_KEY="different-secret-key-for-tamper-test")
    token = create_access_token(
        user_id=uuid4(),
        email="employee1@acme-demo.com",
        role=UserRole.EMPLOYEE.value,
        settings=other_settings,
    )
    with pytest.raises(AppError) as exc_info:
        decode_access_token(token, settings)
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "INVALID_TOKEN"


def test_rbac_admin_guard() -> None:
    probe_app = FastAPI()
    register_exception_handlers(probe_app)

    @probe_app.get("/admin-only")
    def admin_only(user: User = Depends(require_admin)) -> dict[str, str]:
        return {"role": user.role.value}

    employee = User(
        id=uuid4(),
        email="e@acme-demo.com",
        hashed_password="x",
        full_name="Emp",
        role=UserRole.EMPLOYEE,
        is_active=True,
    )
    admin = User(
        id=uuid4(),
        email="a@acme-demo.com",
        hashed_password="x",
        full_name="Adm",
        role=UserRole.ADMIN,
        is_active=True,
    )

    with TestClient(probe_app) as tc:
        probe_app.dependency_overrides[get_current_user] = lambda: employee
        resp_emp = tc.get("/admin-only")
        assert resp_emp.status_code == 403
        assert resp_emp.json()["error"]["code"] == "FORBIDDEN"

        probe_app.dependency_overrides[get_current_user] = lambda: admin
        resp_adm = tc.get("/admin-only")
        assert resp_adm.status_code == 200
        assert resp_adm.json() == {"role": "admin"}


def test_settings_lists_and_production_secret_guard() -> None:
    settings = _test_settings()
    assert settings.cors_origins_list == ["http://localhost:3000", "https://atlas.acme-demo.com"]
    assert settings.pii_entities_list == ["PERSON", "EMAIL_ADDRESS", "EMPLOYEE_ID"]

    prod_bad = _test_settings(APP_ENV="production", SECRET_KEY="change-me")
    with pytest.raises(ValueError, match="change-me"):
        prod_bad.validate_runtime_security()
