from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import get_db
from app.models import Base, Entity, Permission, Users
from app.router import auth
from app.services import auth_service
from app.services.auth_service import bcrypt_context, get_current_user

COOKIE_NAME = auth_service.DEFAULT_AUTH_COOKIE_NAME


@pytest.fixture
def auth_app(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 64)
    monkeypatch.delenv("AUTH_COOKIE_NAME", raising=False)
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("AUTH_COOKIE_SAMESITE", raising=False)
    monkeypatch.delenv("AUTH_COOKIE_DOMAIN", raising=False)

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    db = session_factory()
    permission = Permission(level="admin", hierarchy=100)
    entity = Entity(name="Entidad", mail="entidad@example.com", status="enabled")
    db.add_all([permission, entity])
    db.flush()
    db.add(
        Users(
            first_name="Usuario",
            last_name="Interno",
            email="usuario@example.com",
            hashed_password=bcrypt_context.hash("clave-usuario"),
            perm_id=permission.id,
            entity_id=entity.id,
            enabled=True,
        )
    )
    db.commit()

    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(auth.router)

    @app.get("/whoami")
    async def whoami(user: Annotated[dict, Depends(get_current_user)]):
        return {"id": user["id"]}

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)

    db.close()
    engine.dispose()


def _login(client):
    return client.post(
        "/auth/token",
        data={"username": "usuario@example.com", "password": "clave-usuario"},
    )


def _token_from(response):
    return response.cookies.get(COOKIE_NAME) or _cookie_value(response)


def _cookie_value(response):
    header = response.headers["set-cookie"]
    return header.split(";", 1)[0].split("=", 1)[1]


def test_login_sets_http_only_secure_strict_cookie_and_hides_token(auth_app):
    response = _login(auth_app)

    assert response.status_code == 200
    body = response.json()
    assert "access_token" not in body
    assert body == {"user_level": "admin", "expires_in": 8 * 60 * 60}

    set_cookie = response.headers["set-cookie"].lower()
    assert set_cookie.startswith(f"{COOKIE_NAME}=")
    assert "httponly" in set_cookie
    assert "secure" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "max-age=28800" in set_cookie
    assert "path=/" in set_cookie


def test_cookie_authenticates_requests(auth_app):
    token = _cookie_value(_login(auth_app))
    auth_app.cookies.clear()

    response = auth_app.get("/whoami", headers={"Cookie": f"{COOKIE_NAME}={token}"})

    assert response.status_code == 200


def test_bearer_header_still_authenticates_requests(auth_app):
    token = _cookie_value(_login(auth_app))
    auth_app.cookies.clear()

    response = auth_app.get("/whoami", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200


def test_request_without_token_is_rejected(auth_app):
    auth_app.cookies.clear()

    response = auth_app.get("/whoami")

    assert response.status_code == 401


def test_logout_clears_cookie(auth_app):
    response = auth_app.post("/auth/logout")

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"].lower()
    assert set_cookie.startswith(f'{COOKIE_NAME}=""') or set_cookie.startswith(f"{COOKIE_NAME}=;")
    assert "max-age=0" in set_cookie
    assert "httponly" in set_cookie


def test_cookie_settings_can_be_relaxed_for_local_http(monkeypatch):
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "lax")

    settings = auth_service.get_auth_cookie_settings()

    assert settings["secure"] is False
    assert settings["samesite"] == "lax"
    assert settings["httponly"] is True


def test_samesite_none_requires_secure(monkeypatch):
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "none")

    with pytest.raises(RuntimeError):
        auth_service.get_auth_cookie_settings()


def test_secret_key_has_no_fallback(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.setenv("SECRET_KEY", "y" * 64)

    with pytest.raises(RuntimeError):
        auth_service.get_secret_key()


def test_short_secret_key_is_rejected_outside_dev(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret")
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(RuntimeError):
        auth_service.get_secret_key()

    monkeypatch.setenv("JWT_SECRET_KEY", "z" * 64)
    assert auth_service.get_secret_key() == "z" * 64
