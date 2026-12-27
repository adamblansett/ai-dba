from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import app, create_app


@pytest.mark.asyncio
async def test_health_and_readiness_endpoints() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for path in ("/api/v1/health", "/api/v1/health/live", "/api/v1/health/ready"):
            response = await client.get(path)
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ok"
            assert data["service"] == "ai-dba"
            assert data["app_name"] == "AI Database Administrator"
            assert data["version"] == "1.2.0"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "DENY"


def test_production_security_validation_rejects_default_secret() -> None:
    insecure = Settings(app_env="production")
    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        create_app(insecure)


@pytest.mark.asyncio
async def test_static_spa_serving_and_api_404_separation(tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "index.html").write_text(
        "<!doctype html><html><body><div id='root'></div></body></html>",
        encoding="utf-8",
    )
    (assets_dir / "app.js").write_text("console.log('demo');", encoding="utf-8")

    db_file = tmp_path / "spa_test.db"
    test_app = create_app(
        Settings(
            database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
            auto_seed_demo_data=False,
            static_dir=str(tmp_path),
        )
    )
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        root_res = await client.get("/")
        assert root_res.status_code == 200
        assert "<div id='root'></div>" in root_res.text

        spa_res = await client.get("/some-route")
        assert spa_res.status_code == 200
        assert "<div id='root'></div>" in spa_res.text

        asset_res = await client.get("/assets/app.js")
        assert asset_res.status_code == 200
        assert "console.log('demo');" in asset_res.text

        health_res = await client.get("/api/v1/health")
        assert health_res.status_code == 200
        assert health_res.json()["status"] == "ok"

        missing_api = await client.get("/api/v1/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.json()["detail"] == "Not Found"
