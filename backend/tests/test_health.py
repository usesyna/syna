import json

from httpx import AsyncClient

from syna.main import app

from .conftest import BACKEND_DIR


async def test_health(anonymous: AsyncClient) -> None:
    response = await anonymous.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_committed_openapi_schema_is_current() -> None:
    committed = json.loads((BACKEND_DIR / "openapi.json").read_text())

    assert committed == app.openapi(), "run `make openapi` and commit backend/openapi.json"
