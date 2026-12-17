"""API router package exports."""

from otcs_form_gen.api.routes.forms import router as forms_router
from otcs_form_gen.api.routes.template_form import router as template_form_router
from otcs_form_gen.api.routes.templates import get_orchestrator, router as templates_router
from otcs_form_gen.api.routes.webreports import router as webreports_router

__all__ = [
    "forms_router",
    "get_orchestrator",
    "template_form_router",
    "templates_router",
    "webreports_router",
]
