"""API router package exports."""

from otcs_form_gen.api.routes.templates import get_orchestrator, router as templates_router

__all__ = ["get_orchestrator", "templates_router"]
