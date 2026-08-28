"""
main.py
-------
FastAPI application entry point.

HOW TO START THE SERVER
-----------------------
1. Install dependencies:
       pip install fastapi uvicorn

2. Run the development server (auto-reloads on file changes):
       uvicorn main:app --reload --host 0.0.0.0 --port 8000

3. Open interactive API docs in your browser:
       http://localhost:8000/docs          ← Swagger UI
       http://localhost:8000/redoc         ← ReDoc

4. Run with multiple workers (production-like, disables auto-reload):
       uvicorn main:app --workers 4 --host 0.0.0.0 --port 8000

NOTE: The in-memory store is per-process. With >1 worker, use a
      shared backend like Redis or a database instead.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import os

from router import router


# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan events (startup / shutdown)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Code before `yield` runs at startup.
    Code after `yield` runs at shutdown.

    Use this hook to:
    - Open DB connection pools
    - Load ML models into memory
    - Start background tasks (e.g., periodic data pruning)
    """
    logger.info("🚌 Transit Tracker API starting up …")
    yield
    logger.info("🛑 Transit Tracker API shutting down.")


# ---------------------------------------------------------------------------
# FastAPI app instance
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Crowdsourced Public Transit Tracker",
    description=(
        "A backend that ingests BLE beacon pings from passenger smartphones "
        "to track bus locations and estimate passenger counts in real time."
    ),
    version="1.0.0",
    contact={"name": "Transit Tracker Team"},
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Include routers
# ---------------------------------------------------------------------------

# All routes defined in router.py are mounted here.
# Adding a new feature group? Create another router and include it below.
app.include_router(router)


# ---------------------------------------------------------------------------
# Mount Static Web Dashboard
# ---------------------------------------------------------------------------
static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    # Mount everything in /static at the root
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

# ---------------------------------------------------------------------------
# Global exception handler
# ---------------------------------------------------------------------------

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Catch-all handler so unhandled exceptions return a clean JSON error
    instead of a raw 500 HTML page.
    """
    logger.exception("Unhandled exception on %s %s", request.method, request.url)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc)},
    )


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@app.get("/health", tags=["Meta"], summary="Server health check")
async def health_check():
    """Lightweight liveness probe — returns 200 OK if the server is running."""
    return {"status": "healthy", "service": "transit-tracker"}


# ---------------------------------------------------------------------------
# Dev entrypoint (python main.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    # Equivalent to: uvicorn main:app --reload --host 0.0.0.0 --port 8000
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
