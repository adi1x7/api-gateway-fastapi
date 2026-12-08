"""Async requests against the real catalog ASGI application."""

import httpx
import pytest
from catalog.main import create_app

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://catalog"
    ) as client:
        yield client


async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "catalog-python"}


async def test_items_have_snake_case_and_internal_fields_for_gateway_masking(client):
    response = await client.get("/items")
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 3
    assert len({item["item_id"] for item in items}) == 3
    for item in items:
        assert set(item) == {
            "item_id",
            "name",
            "description",
            "unit_price",
            "internal_cost_code",
            "supplier_secret",
        }
        assert isinstance(item["unit_price"], (int, float))
        assert item["internal_cost_code"].startswith("DEMO-")
        assert item["supplier_secret"].startswith("demo-")


async def test_item_details_and_decimal_price(client):
    response = await client.get("/items/2")
    assert response.status_code == 200
    assert response.json()["unit_price"] == 799.50
    assert response.json() == (await client.get("/items")).json()[1]


async def test_unknown_item(client):
    assert (await client.get("/items/99999")).status_code == 404


@pytest.mark.parametrize("item_id", ["0", "-1", "abc"])
async def test_invalid_item_ids(client, item_id):
    assert (await client.get(f"/items/{item_id}")).status_code == 422


async def test_search_is_case_insensitive_and_matches_description(client):
    assert [
        item["item_id"]
        for item in (await client.get("/search", params={"q": "  KEYBOARD  "})).json()
    ] == [1]
    assert [
        item["item_id"] for item in (await client.get("/search", params={"q": "hdmi"})).json()
    ] == [3]
    assert len((await client.get("/search", params={"q": "USB"})).json()) == 3
    assert (await client.get("/search", params={"q": "no-such-item"})).json() == []


async def test_search_does_not_match_internal_fields(client):
    assert (await client.get("/search", params={"q": "DEMO-COST"})).json() == []


@pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "  "}, {"q": "x" * 101}])
async def test_invalid_search_query(client, params):
    assert (await client.get("/search", params=params)).status_code == 422


async def test_pagination_is_stable(client):
    assert [
        item["item_id"]
        for item in (await client.get("/items", params={"offset": 1, "limit": 1})).json()
    ] == [2]
    assert (await client.get("/items", params={"offset": 99})).json() == []
    assert [
        item["item_id"]
        for item in (
            await client.get("/search", params={"q": "USB", "offset": 1, "limit": 1})
        ).json()
    ] == [2]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
async def test_invalid_pagination(client, params):
    assert (await client.get("/items", params=params)).status_code == 422


async def test_read_only_service(client):
    assert (await client.post("/items", json={})).status_code == 405
