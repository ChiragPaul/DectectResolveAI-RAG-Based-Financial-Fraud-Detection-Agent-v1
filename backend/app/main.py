"""RecoverAI FastAPI application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.evaluation import router as evaluation_router
from app.api.recovery import router as recovery_router
from app.api.transactions import router as transactions_router
from app.database.connection import Base, engine


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Create tables on startup for the dev SQLite/Postgres database."""
    import app.database.models  # noqa: F401 - registers models with Base.metadata

    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="RecoverAI API",
    version="0.1.0",
    description=(
        "Policy-aware failed-payment recovery API. All transaction data served "
        "here originates from a synthetic, simulated dataset and must not be "
        "reported as real merchant revenue."
    ),
    lifespan=lifespan,
)

app.include_router(transactions_router)
app.include_router(recovery_router)
app.include_router(evaluation_router)


def _cors_origins() -> list[str]:
    """Allow the Vite dev server origins (plus any env-provided extras)."""
    import os

    defaults = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ]
    extra = os.getenv("RECOVERAI_CORS_ORIGINS", "")
    return defaults + [origin.strip() for origin in extra.split(",") if origin.strip()]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok", "service": "recoverai-api", "data": "synthetic_simulated"}
