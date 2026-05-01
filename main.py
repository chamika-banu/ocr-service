from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

import routes.debug as debug
import routes.health as health
import routes.verify as verify
from coordinator import DoBCoordinator
from handlers.exceptions import http_exception_handler, unhandled_exception_handler
from services.paddle_service import PaddleService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
    force=True,
)
logger = logging.getLogger("ocr.app")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load the PaddleOCR model once at container startup; store in app.state."""
    paddle = PaddleService()    
    app.state.service = paddle
    app.state.coordinator = DoBCoordinator(paddle=paddle)
    yield
    logger.info("Shutting down...")

SWAGGER_ENABLED = os.getenv("ENABLE_SWAGGER", "true").lower() == "true"

app = FastAPI(
    lifespan=lifespan,
    title="OCR Coordination Service (CPU Gateway)",
    description=(
        "Extracts Date of Birth using PaddleOCR and escalates to a remote "
        "Florence-2 service when necessary."
    ),
    version="2.1.0",
    docs_url="/docs" if SWAGGER_ENABLED else None,
    redoc_url=None,
    openapi_url="/openapi.json" if SWAGGER_ENABLED else None,
)

# Exception Handlers
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

# Include Routers
app.include_router(health.router)
app.include_router(verify.router)
app.include_router(debug.router)
