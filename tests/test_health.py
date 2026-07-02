from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router as api_router


def create_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(api_router, prefix="/api")
    return app


client = TestClient(create_test_app())


def test_health_endpoint_returns_ok() -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "services" in payload
