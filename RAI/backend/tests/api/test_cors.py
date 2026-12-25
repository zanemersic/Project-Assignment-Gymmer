import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("http://localhost:5173", True),
        ("http://192.168.1.5:5173", True),
        ("http://10.0.0.5:5173", True),
        ("http://172.31.0.5:5173", True),
        ("http://172.32.0.5:5173", False),
        ("http://192.168.1.5:5174", False),
        ("http://192.168.1.5.example.com:5173", False),
        ("https://example.com", False),
    ],
)
async def test_cors_allows_only_local_network_origins(origin, allowed):
    # No lifespan: a preflight request needs no database.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.options(
            "/health",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )

    assert (response.headers.get("access-control-allow-origin") == origin) is allowed
