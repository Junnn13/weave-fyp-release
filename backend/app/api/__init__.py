"""Local-only HTTP interface for Weave."""

from app.api.application import app, create_app

__all__ = ["app", "create_app"]
