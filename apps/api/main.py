from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from apps.api.errors import register_exception_handlers
from apps.api.routes import (
    documents_router,
    monitoring_router,
    portfolio_router,
    reports_router,
    research_router,
    review_router,
    system_router,
    workflows_router,
)
from apps.api.state import api_clock
from libraries.config import get_settings
from libraries.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)

app = FastAPI(
    title=settings.project_name,
    version=settings.app_version,
    description=(
        "Inspection API for the local Nexus Tensor Alpha research operating system, including "
        "artifact-backed review, monitoring, reporting, and workflow coordination surfaces."
    ),
)

register_exception_handlers(app, now_provider=api_clock.now)
app.include_router(system_router)
app.include_router(monitoring_router)
app.include_router(documents_router)
app.include_router(research_router)
app.include_router(portfolio_router)
app.include_router(review_router)
app.include_router(reports_router)
app.include_router(workflows_router)

RESEARCH_CONSOLE_DIR = Path(__file__).resolve().parents[1] / "research_console" / "static"


@app.get("/console", include_in_schema=False)
def research_console_redirect() -> RedirectResponse:
    """Redirect to the trailing-slash console path so relative asset URLs resolve."""

    return RedirectResponse(url="/console/")


# Read-only research console: static files that only call the GET routes above.
app.mount(
    "/console/",
    StaticFiles(directory=RESEARCH_CONSOLE_DIR, html=True),
    name="research_console",
)
