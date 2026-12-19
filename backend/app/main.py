from typing import Annotated, Literal

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db import get_engine
from app.routers import analysis, games, puzzles, settings, stats


def _operation_id(route: APIRoute) -> str:
    # Clean operationIds (e.g. "getHealth") for the generated TS client.
    return route.name


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["connected", "unavailable"]


def create_app() -> FastAPI:
    app = FastAPI(title="Blunder Trainer API", generate_unique_id_function=_operation_id)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health", response_model=HealthResponse, name="getHealth", tags=["health"])
    def get_health(engine: Annotated[Engine, Depends(get_engine)]) -> HealthResponse:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            database = "connected"
        except SQLAlchemyError:
            database = "unavailable"
        return HealthResponse(status="ok", database=database)

    app.include_router(settings.router)
    app.include_router(games.router)
    app.include_router(analysis.router)
    app.include_router(puzzles.router)
    app.include_router(stats.router)
    return app


app = create_app()
