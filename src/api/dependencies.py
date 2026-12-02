"""Shared FastAPI dependencies."""

from src.api.job_manager import HPCJobManager


def get_job_manager() -> HPCJobManager:
    """Retrieves the singleton HPCJobManager from FastAPI application state."""
    from src.api.app import app

    return app.state.job_manager
