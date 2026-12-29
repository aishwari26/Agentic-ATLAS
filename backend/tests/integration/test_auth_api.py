from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.security import hash_password
from app.db.models import User, UserRole


def _create_user(
    db: Session,
    *,
    role: UserRole = UserRole.EMPLOYEE,
    is_active: bool = True,
    password: str = "Demo@12345",
) -> tuple[User, str]:
    email = f"test-{uuid4().hex[:10]}@acme-demo.com"
    user = User(
        email=email,
        hashed_password=hash_password(password),
        full_name="Test User",
        role=role,
        department="engineering",
        is_active=is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, password


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": True, "redis": True, "vector": True}
    assert "X-Request-ID" in response.headers


def test_login_and_me_success(client: TestClient, db_session: Session) -> None:
    user, password = _create_user(db_session, role=UserRole.EMPLOYEE)

    login_resp = client.post(
        "/api/auth/login",
        json={"email": user.email, "password": password},
    )
    assert login_resp.status_code == 200
    data = login_resp.json()
    assert data["token_type"] == "bearer"
    assert isinstance(data["access_token"], str)
    assert data["user"] == {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": "employee",
    }

    me_resp = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json() == data["user"]


def test_login_invalid_and_inactive(client: TestClient, db_session: Session) -> None:
    user, password = _create_user(db_session)
    wrong_pw = client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"

    unknown = client.post(
        "/api/auth/login",
        json={"email": "nobody@acme-demo.com", "password": "Password123"},
    )
    assert unknown.status_code == 401
    assert "error" in unknown.json()

    inactive_user, _ = _create_user(db_session, is_active=False, password=password)
    inactive_resp = client.post(
        "/api/auth/login",
        json={"email": inactive_user.email, "password": password},
    )
    assert inactive_resp.status_code == 401
    assert inactive_resp.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_me_requires_valid_token(client: TestClient) -> None:
    missing = client.get("/api/auth/me")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED"

    invalid = client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "INVALID_TOKEN"


def test_register_gated_and_forces_employee_role(
    client: TestClient, db_session: Session
) -> None:
    base_settings = get_settings()
    disabled_settings = base_settings.model_copy(update={"ALLOW_REGISTRATION": False})
    client.app.dependency_overrides[get_settings] = lambda: disabled_settings  # type: ignore[union-attr]
    try:
        resp_off = client.post(
            "/api/auth/register",
            json={
                "email": f"reg-{uuid4().hex[:8]}@acme-demo.com",
                "password": "StrongPassword123",
                "full_name": "New Hire",
            },
        )
        assert resp_off.status_code == 403
        assert resp_off.json()["error"]["code"] == "REGISTRATION_DISABLED"

        enabled_settings = base_settings.model_copy(update={"ALLOW_REGISTRATION": True})
        client.app.dependency_overrides[get_settings] = lambda: enabled_settings  # type: ignore[union-attr]
        email = f"reg-{uuid4().hex[:8]}@acme-demo.com"
        resp_on = client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "StrongPassword123",
                "full_name": "New Hire",
                "department": "hr",
            },
        )
        assert resp_on.status_code == 201
        assert resp_on.json()["user"]["role"] == "employee"

        resp_dup = client.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "StrongPassword123",
                "full_name": "New Hire",
            },
        )
        assert resp_dup.status_code == 409
        assert resp_dup.json()["error"]["code"] == "EMAIL_EXISTS"
    finally:
        client.app.dependency_overrides.pop(get_settings, None)  # type: ignore[union-attr]


def test_uniform_error_shape_on_404_and_422(client: TestClient) -> None:
    not_found = client.get("/api/nonexistent-route")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "NOT_FOUND"

    bad_payload = client.post("/api/auth/login", json={"email": "not-an-email"})
    assert bad_payload.status_code == 422
    assert bad_payload.json()["error"]["code"] == "VALIDATION_ERROR"
