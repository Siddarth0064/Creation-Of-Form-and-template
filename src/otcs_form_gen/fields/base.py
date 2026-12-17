"""Base field handler abstraction, shared OTCS form serialization, and plugin registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from otcs_form_gen.audit import audit_function
from otcs_form_gen.client.exceptions import ConfigValidationError, UnsupportedFieldTypeError
from otcs_form_gen.config.models import BaseAttributeConfig
from otcs_form_gen.fields.registry_catalog import OTCS_ATTR_TYPE_CATALOG
from otcs_form_gen.parsers.attr_form_parser import ParsedAttrCreateForm


def apply_checkbox(
    payload: dict[str, str],
    form: ParsedAttrCreateForm,
    control_name: str,
    enabled: bool,
    *,
    default_value: str = "on",
) -> None:
    """Apply HTML checkbox semantics: include value only if checked, omit when False."""
    if not enabled:
        payload.pop(control_name, None)
        return
    checkbox = form.checkboxes.get(control_name)
    payload[control_name] = checkbox.checked_value if checkbox else default_value


def resolve_select_value(
    form: ParsedAttrCreateForm,
    control_name: str,
    desired: str,
    *,
    aliases: dict[str, str] | None = None,
) -> str:
    """Resolve and validate a <select> value against live options in CreateAttrForm."""
    candidate = desired.strip()
    if aliases:
        candidate = aliases.get(candidate.lower(), candidate)

    select = form.selects.get(control_name)
    if select is None:
        return candidate

    resolved = select.find_by_text_or_value(candidate)
    if resolved is not None:
        return resolved

    available = ", ".join(f"{opt.value} ({opt.text})" for opt in select.options)
    raise ConfigValidationError(
        f"Invalid value '{desired}' for '{control_name}'. Allowed options: {available}"
    )


class BaseFieldHandler(ABC):
    """Strategy interface implemented by every OTCS attribute/set type plugin."""

    type_key: ClassVar[str]
    attr_type_code: ClassVar[int]
    display_label: ClassVar[str]
    options_model: ClassVar[type[BaseModel]]

    def validate_options(self, attr_cfg: BaseAttributeConfig) -> BaseModel:
        """Validate attribute-specific options during pre-flight checks."""
        try:
            return self.options_model.model_validate(attr_cfg.options)
        except ValidationError as exc:
            raise ConfigValidationError(
                f"Invalid options for '{attr_cfg.name}' (type='{attr_cfg.type}'): {exc}"
            ) from exc

    @audit_function(
        "FieldHandler.build_attrcreate2_payload",
        params_extractor=lambda self, attr_cfg, form, *, next_url: {
            "type_key": self.type_key,
            "attr_type_code": self.attr_type_code,
            "attribute": attr_cfg,
            "cache_id": form.cache_id,
            "next_url": next_url,
        },
        response_extractor=lambda payload: {"attrcreate2_payload": payload},
    )
    def build_attrcreate2_payload(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
        *,
        next_url: str,
    ) -> dict[str, str]:
        """Build complete attrcreate2 form payload from CreateAttrForm hidden values + config."""
        payload = self.build_common_fields(attr_cfg, form, next_url=next_url)
        specific = self.build_specific_fields(attr_cfg, form)
        payload.update(specific)
        return payload

    def build_common_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
        *,
        next_url: str,
    ) -> dict[str, str]:
        """Serialize hidden form state and shared OTCS attribute properties."""
        payload = dict(form.hidden_inputs)
        payload["nextURL"] = next_url
        payload["AttrDisplayName"] = attr_cfg.name
        payload["AttrComment"] = attr_cfg.comment

        if "AttrFixedRows" in form.checkboxes or attr_cfg.fixed_rows:
            apply_checkbox(payload, form, "AttrFixedRows", attr_cfg.fixed_rows, default_value="1")

        if "AttrMaxRows" in form.selects:
            payload["AttrMaxRows"] = resolve_select_value(
                form, "AttrMaxRows", str(attr_cfg.max_rows)
            )
        else:
            payload["AttrMaxRows"] = str(attr_cfg.max_rows)

        if "AttrNumRows" in form.selects:
            payload["AttrNumRows"] = resolve_select_value(
                form, "AttrNumRows", str(attr_cfg.num_rows)
            )
        else:
            payload["AttrNumRows"] = str(attr_cfg.num_rows)

        payload["AttrOrderSel"] = self._resolve_order_sel(attr_cfg, form)

        if "AttrShowInSearch" in form.checkboxes:
            apply_checkbox(
                payload, form, "AttrShowInSearch", attr_cfg.show_in_search, default_value="on"
            )
        if "AttrRequired" in form.checkboxes:
            apply_checkbox(
                payload, form, "AttrRequired", attr_cfg.required, default_value="on"
            )
        return payload

    def _resolve_order_sel(
        self, attr_cfg: BaseAttributeConfig, form: ParsedAttrCreateForm
    ) -> str:
        order_sel = form.selects.get("AttrOrderSel")
        if attr_cfg.order_after is None:
            if order_sel and order_sel.selected_value is not None:
                return order_sel.selected_value
            return "0"

        target = attr_cfg.order_after.strip()
        if target.lower() in ("0", "<none>", "none", "__first__", "first"):
            return "0"

        if order_sel is None:
            return target

        resolved = order_sel.find_by_text_or_value(target)
        if resolved is None:
            available = ", ".join(f"{o.value}={o.text}" for o in order_sel.options)
            raise ConfigValidationError(
                f"Attribute '{attr_cfg.name}': order_after='{attr_cfg.order_after}' "
                f"not found in AttrOrderSel options ({available})."
            )
        return resolved

    @abstractmethod
    def build_specific_fields(
        self,
        attr_cfg: BaseAttributeConfig,
        form: ParsedAttrCreateForm,
    ) -> dict[str, str]:
        """Build type-specific fields for attrcreate2."""


class FieldRegistry:
    """Central plugin registry mapping param field type keys to handlers."""

    _handlers: ClassVar[dict[str, BaseFieldHandler]] = {}

    @classmethod
    def register(
        cls, type_key: str
    ) -> Callable[[type[BaseFieldHandler]], type[BaseFieldHandler]]:
        """Decorator registering a BaseFieldHandler subclass for a type key."""

        def _decorator(handler_cls: type[BaseFieldHandler]) -> type[BaseFieldHandler]:
            cls._handlers[type_key] = handler_cls()
            return handler_cls

        return _decorator

    @classmethod
    def get(cls, type_key: str) -> BaseFieldHandler:
        """Retrieve active handler for type_key or raise UnsupportedFieldTypeError."""
        handler = cls._handlers.get(type_key)
        if handler is not None:
            return handler

        spec = OTCS_ATTR_TYPE_CATALOG.get(type_key)
        supported = ", ".join(sorted(cls._handlers))
        if spec is not None:
            raise UnsupportedFieldTypeError(
                f"Field type '{type_key}' (OTCS '{spec.otcs_label}', "
                f"AttrType={spec.attr_type_code}) is planned in the catalog but has no "
                f"implemented handler yet. Active handlers: [{supported}]."
            )
        raise UnsupportedFieldTypeError(
            f"Unknown field type '{type_key}'. Active handlers: [{supported}]."
        )

    @classmethod
    def is_supported(cls, type_key: str) -> bool:
        """Return True when type_key has an implemented handler."""
        return type_key in cls._handlers

    @classmethod
    def active_handlers(cls) -> dict[str, BaseFieldHandler]:
        """Return a copy of active registered handlers."""
        return dict(cls._handlers)
