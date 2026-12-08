import pytest

pytestmark = pytest.mark.asyncio


async def test_profile_returns_only_current_user_public_fields(client, developer):
    response = await client.get("/portal/me", headers=developer["headers"])
    assert response.status_code == 200
    assert response.json()["id"] == developer["id"]
    assert response.json()["role"] == "DEVELOPER"
    assert set(response.json()) == {"id", "email", "role", "created_at"}
    assert response.headers["cache-control"] == "no-store"
    assert (await client.get("/portal/me")).status_code == 401


async def test_profile_returns_database_admin_role(client, admin_headers):
    response = await client.get("/portal/me", headers=admin_headers)
    assert response.status_code == 200 and response.json()["role"] == "ADMIN"
