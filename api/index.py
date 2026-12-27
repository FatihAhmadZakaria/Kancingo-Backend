"""Vercel Serverless ASGI entrypoint exporting the FastAPI `app` instance."""

from app.main import app

__all__ = ["app"]
