"""Uvicorn import target. Configuration is read from environment at startup."""
from .service import create_service

app = create_service()
