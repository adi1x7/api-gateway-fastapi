"""Deterministic demo catalog. Internal fields are intentionally exposed upstream."""

from decimal import Decimal
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, field_serializer


class Item(BaseModel):
    model_config = ConfigDict(frozen=True)

    item_id: int
    name: str
    description: str
    unit_price: Decimal
    internal_cost_code: str
    supplier_secret: str

    @field_serializer("unit_price")
    def serialize_price(self, value: Decimal) -> float:
        # Preserve the numeric JSON contract; stored values use exact decimals.
        return float(value)


ITEMS = (
    Item(
        item_id=1,
        name="Mechanical Keyboard",
        description="USB keyboard with tactile switches",
        unit_price=Decimal("2499.00"),
        internal_cost_code="DEMO-COST-KB-01",
        supplier_secret="demo-supplier-keyboard",
    ),
    Item(
        item_id=2,
        name="Wireless Mouse",
        description="Compact mouse with a USB receiver",
        unit_price=Decimal("799.50"),
        internal_cost_code="DEMO-COST-MS-02",
        supplier_secret="demo-supplier-mouse",
    ),
    Item(
        item_id=3,
        name="USB-C Hub",
        description="Four-port USB hub with HDMI output",
        unit_price=Decimal("1599.00"),
        internal_cost_code="DEMO-COST-HB-03",
        supplier_secret="demo-supplier-hub",
    ),
)
ITEMS_BY_ID = {item.item_id: item for item in ITEMS}


def create_app() -> FastAPI:
    app = FastAPI(title="Catalog Service", version="1.0.0")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "catalog-python"}

    @app.get("/items", response_model=list[Item])
    async def items(
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Item]:
        return list(ITEMS[offset : offset + limit])

    @app.get("/items/{item_id}", response_model=Item)
    async def item(item_id: Annotated[int, Path(gt=0)]) -> Item:
        result = ITEMS_BY_ID.get(item_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Item not found")
        return result

    @app.get("/search", response_model=list[Item])
    async def search(
        q: Annotated[str, Query(min_length=1, max_length=100)],
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[Item]:
        term = q.strip().casefold()
        if not term:
            raise HTTPException(status_code=422, detail="Search query must not be blank")
        # Search public fields only, not the internal masking-demo values.
        matches = [
            entry for entry in ITEMS if term in f"{entry.name} {entry.description}".casefold()
        ]
        return matches[offset : offset + limit]

    return app


app = create_app()
