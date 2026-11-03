import pytest
from fastapi.testclient import TestClient

from .utils import auth_header, bootstrap_admin_and_user, login_user, register_user


def test_user_registration_roles(client: TestClient):
    admin = register_user(client, "admin@example.com", "password123", "Admin")
    user = register_user(client, "user@example.com", "password123", "User")
    assert admin["role"] == "admin"
    assert user["role"] == "user"


def test_admin_can_create_user_who_can_login(client: TestClient):
    register_user(client, "admin@example.com", "password123", "Admin")
    admin_token = login_user(client, "admin@example.com", "password123")
    response = client.post(
        "/api/users",
        headers=auth_header(admin_token),
        json={
            "email": "New.Admin@example.com",
            "display_name": "New Admin",
            "password": "initialpassword123",
            "role": "admin",
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["email"] == "new.admin@example.com"
    assert created["display_name"] == "New Admin"
    assert created["role"] == "admin"
    assert "password" not in created and "password_hash" not in created
    listed = client.get("/api/users", headers=auth_header(admin_token)).json()
    assert created in listed
    new_token = login_user(client, "new.admin@example.com", "initialpassword123")
    assert client.get("/api/auth/me", headers=auth_header(new_token)).json()["id"] == created["id"]
    conversations = client.get("/api/conversations", headers=auth_header(new_token))
    assert conversations.status_code == 200
    assert len(conversations.json()) == 1
    assert client.get("/api/auth/me", headers=auth_header(admin_token)).json()["email"] == "admin@example.com"


def test_admin_can_create_and_delete_default_role_user(client: TestClient):
    register_user(client, "admin@example.com", "password123", "Admin")
    admin_headers = auth_header(login_user(client, "admin@example.com", "password123"))
    created = client.post(
        "/api/users", headers=admin_headers,
        json={"email": "new@example.com", "password": "password123"},
    )
    assert created.status_code == 201
    assert created.json()["role"] == "user"
    user_token = login_user(client, "new@example.com", "password123")
    deleted = client.delete(f"/api/users/{created.json()['id']}", headers=admin_headers)
    assert deleted.status_code == 200
    assert client.get("/api/auth/me", headers=auth_header(user_token)).status_code == 401
    assert client.post("/api/auth/login", json={"email": "new@example.com", "password": "password123"}).status_code == 401
    assert all(user["id"] != created.json()["id"] for user in client.get("/api/users", headers=admin_headers).json())


@pytest.mark.parametrize("authenticated,status", [(False, 401), (True, 403)])
def test_only_admin_can_create_users(client: TestClient, authenticated, status):
    _, _, admin_token, user_token = bootstrap_admin_and_user(client)
    response = client.post(
        "/api/users", headers=auth_header(user_token) if authenticated else {},
        json={"email": "new@example.com", "password": "password123", "role": "admin"},
    )
    assert response.status_code == status
    assert len(client.get("/api/users", headers=auth_header(admin_token)).json()) == 2


def test_admin_create_rejects_duplicate_email_without_changing_existing_account(client: TestClient):
    _, _, admin_token, _ = bootstrap_admin_and_user(client)
    response = client.post(
        "/api/users", headers=auth_header(admin_token),
        json={"email": "USER@example.com", "password": "replacement123", "role": "admin"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Email already registered"
    original_token = login_user(client, "user@example.com", "password123")
    assert client.get("/api/auth/me", headers=auth_header(original_token)).json()["role"] == "user"
    assert len(client.get("/api/users", headers=auth_header(admin_token)).json()) == 2


@pytest.mark.parametrize("changes,status", [
    ({"role": "unknown-role"}, 400),
    ({"password": "short"}, 422),
    ({"password": "密" * 25}, 400),
    ({"email": "invalid-email"}, 422),
])
def test_admin_create_rejects_invalid_input(client: TestClient, changes, status):
    register_user(client, "admin@example.com", "password123", "Admin")
    admin_headers = auth_header(login_user(client, "admin@example.com", "password123"))
    response = client.post(
        "/api/users", headers=admin_headers,
        json={"email": "new@example.com", "password": "password123", **changes},
    )
    assert response.status_code == status
    assert len(client.get("/api/users", headers=admin_headers).json()) == 1


def test_user_login_and_me_endpoint(client: TestClient):
    register_user(client, "admin@example.com", "password123", "Admin")
    login_user(client, "admin@example.com", "password123")
    token = login_user(client, "admin@example.com", "password123")
    resp = client.get("/api/auth/me", headers=auth_header(token))
    assert resp.status_code == 200
    assert resp.json()["email"] == "admin@example.com"


def test_user_permissions_for_listing(client: TestClient):
    _, _, admin_token, user_token = bootstrap_admin_and_user(client)

    resp = client.get("/api/users", headers=auth_header(admin_token))
    assert resp.status_code == 200
    assert len(resp.json()) == 2

    resp = client.get("/api/users", headers=auth_header(user_token))
    assert resp.status_code == 403


def test_user_self_access_and_role_change_limit(client: TestClient):
    _, user, _, user_token = bootstrap_admin_and_user(client)

    resp = client.get(f"/api/users/{user['id']}", headers=auth_header(user_token))
    assert resp.status_code == 200
    assert resp.json()["email"] == "user@example.com"

    resp = client.patch(
        f"/api/users/{user['id']}",
        json={"role": "admin"},
        headers=auth_header(user_token),
    )
    assert resp.status_code == 403


def test_user_update_and_password_reset_flow(client: TestClient):
    _, user, admin_token, _ = bootstrap_admin_and_user(client)

    resp = client.patch(
        f"/api/users/{user['id']}",
        json={"display_name": "User Renamed", "password": "newpassword456"},
        headers=auth_header(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["display_name"] == "User Renamed"

    new_token = login_user(client, "user@example.com", "newpassword456")
    assert new_token


def test_user_deletion_flow(client: TestClient):
    admin, user, admin_token, user_token = bootstrap_admin_and_user(client)

    assert client.delete(f"/api/users/{user['id']}").status_code == 401
    assert client.delete(f"/api/users/{admin['id']}", headers=auth_header(user_token)).status_code == 403

    resp = client.delete(f"/api/users/{admin['id']}", headers=auth_header(admin_token))
    assert resp.status_code == 400

    resp = client.delete(f"/api/users/{user['id']}", headers=auth_header(admin_token))
    assert resp.status_code == 200
    assert resp.json()["detail"] == "User deleted"

    resp = client.get(f"/api/users/{user['id']}", headers=auth_header(admin_token))
    assert resp.status_code == 404
    assert client.delete(f"/api/users/{user['id']}", headers=auth_header(admin_token)).status_code == 404
    assert client.get("/api/auth/me", headers=auth_header(user_token)).status_code == 401
    assert client.post("/api/auth/login", json={"email": "user@example.com", "password": "password123"}).status_code == 401
    assert client.get("/api/auth/me", headers=auth_header(admin_token)).status_code == 200
