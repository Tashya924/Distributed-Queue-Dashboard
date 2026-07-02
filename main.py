import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from sqlalchemy import text

from api.routes import router as api_router
from db.redis import close_redis_client, get_redis_client
from db.session import Base, SessionLocal, engine
import models  # noqa: F401

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


def create_app() -> FastAPI:
    app = FastAPI(title="Distributed Queue API")
    app.include_router(api_router, prefix="/api")

    @app.get("/")
    def dashboard() -> FileResponse:
        return FileResponse(BASE_DIR / "templates" / "index.html")

    @app.on_event("startup")
    def on_startup() -> None:
        try:
            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            Base.metadata.create_all(bind=engine)
            logger.info("PostgreSQL initialized successfully")
        except Exception as exc:
            logger.exception("PostgreSQL initialization failed")
            raise RuntimeError("PostgreSQL initialization failed") from exc

        try:
            get_redis_client().ping()
            logger.info("Redis initialized successfully")
        except Exception as exc:
            logger.exception("Redis initialization failed")
            raise RuntimeError("Redis initialization failed") from exc

    @app.on_event("shutdown")
    def on_shutdown() -> None:
        try:
            close_redis_client()
        except Exception:
            pass

    return app


app = create_app()
