"""Transformation engine — applies field-level transforms to source data."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Callable

from sf_migration.models import (
    FieldMapping,
    MigrationRecord,
    TransformRule,
    TransformType,
)

logger = logging.getLogger(__name__)


class TransformationEngine:
    """Applies transformations defined in field mappings and transform rules."""

    def __init__(self) -> None:
        self._custom_transforms: dict[str, Callable] = {}
        self._handlers: dict[TransformType, Callable] = {
            TransformType.DIRECT_COPY: self._direct_copy,
            TransformType.CONCATENATE: self._concatenate,
            TransformType.SPLIT: self._split,
            TransformType.LOOKUP: self._lookup,
            TransformType.DEFAULT_VALUE: self._default_value,
            TransformType.FORMAT_DATE: self._format_date,
            TransformType.UPPERCASE: self._uppercase,
            TransformType.LOWERCASE: self._lowercase,
            TransformType.TRIM: self._trim,
            TransformType.REPLACE: self._replace,
            TransformType.SUBSTRING: self._substring,
            TransformType.MAP_VALUES: self._map_values,
            TransformType.FORMULA: self._formula,
            TransformType.CUSTOM: self._custom,
        }
        self._lookup_cache: dict[str, dict[str, Any]] = {}

    def register_custom_transform(self, name: str, func: Callable) -> None:
        """Register a custom transformation function.

        The function signature should be:
            func(value: Any, source_data: dict, params: dict) -> Any
        """
        self._custom_transforms[name] = func

    def set_lookup_data(self, key: str, data: dict[str, Any]) -> None:
        """Pre-load lookup data for lookup transforms."""
        self._lookup_cache[key] = data

    def transform_record(
        self,
        record: MigrationRecord,
        mappings: list[FieldMapping],
        transform_rules: list[TransformRule] | None = None,
    ) -> MigrationRecord:
        """Apply all mappings and transforms to a single record."""
        source = record.source_data
        result: dict[str, Any] = {}

        # Apply field mappings
        for mapping in mappings:
            try:
                value = source.get(mapping.source_field)
                transformed = self._apply_transform(
                    value=value,
                    transform_type=mapping.transform_type,
                    params=mapping.transform_params,
                    source_data=source,
                    source_field=mapping.source_field,
                )
                if transformed is None and mapping.default_value is not None:
                    transformed = mapping.default_value
                if transformed is not None or mapping.is_required:
                    result[mapping.destination_field] = transformed
            except Exception as e:
                msg = (
                    f"Transform error on {mapping.source_field} -> "
                    f"{mapping.destination_field}: {e}"
                )
                record.errors.append(msg)
                logger.error(msg)

        # Apply additional transform rules (multi-field transforms, etc.)
        if transform_rules:
            for rule in transform_rules:
                try:
                    values = [source.get(f) for f in rule.source_fields]
                    transformed = self._apply_transform(
                        value=values if len(values) > 1 else values[0] if values else None,
                        transform_type=rule.transform_type,
                        params=rule.params,
                        source_data=source,
                        source_field=",".join(rule.source_fields),
                    )
                    if transformed is not None:
                        result[rule.destination_field] = transformed
                except Exception as e:
                    msg = (
                        f"Transform rule error ({rule.description or rule.destination_field}): {e}"
                    )
                    record.errors.append(msg)
                    logger.error(msg)

        record.transformed_data = result
        record.status = "transformed" if not record.errors else "failed"
        return record

    def _apply_transform(
        self,
        value: Any,
        transform_type: TransformType,
        params: dict[str, Any],
        source_data: dict[str, Any],
        source_field: str,
    ) -> Any:
        handler = self._handlers.get(transform_type)
        if handler is None:
            raise ValueError(f"No handler for transform type: {transform_type}")
        return handler(value, source_data, params)

    # --- Transform handlers ---

    def _direct_copy(self, value: Any, source_data: dict, params: dict) -> Any:
        return value

    def _concatenate(self, value: Any, source_data: dict, params: dict) -> str | None:
        fields = params.get("fields", [])
        separator = params.get("separator", " ")
        if fields:
            parts = [str(source_data.get(f, "")) for f in fields if source_data.get(f)]
        elif isinstance(value, list):
            parts = [str(v) for v in value if v]
        else:
            return str(value) if value else None
        return separator.join(parts) if parts else None

    def _split(self, value: Any, source_data: dict, params: dict) -> str | None:
        if value is None:
            return None
        separator = params.get("separator", " ")
        index = int(params.get("index", 0))
        parts = str(value).split(separator)
        return parts[index] if index < len(parts) else None

    def _lookup(self, value: Any, source_data: dict, params: dict) -> Any:
        lookup_key = params.get("lookup_key", "")
        lookup_field = params.get("lookup_field", "")
        cache = self._lookup_cache.get(lookup_key, {})
        if value is not None and str(value) in cache:
            record = cache[str(value)]
            return record.get(lookup_field, record) if lookup_field else record
        return params.get("default")

    def _default_value(self, value: Any, source_data: dict, params: dict) -> Any:
        if value is not None and value != "":
            return value
        return params.get("value")

    def _format_date(self, value: Any, source_data: dict, params: dict) -> str | None:
        if value is None:
            return None
        input_format = params.get("input_format", "%Y-%m-%dT%H:%M:%S.%f%z")
        output_format = params.get("output_format", "%Y-%m-%d")
        try:
            if isinstance(value, str):
                dt = datetime.strptime(value, input_format)
            elif isinstance(value, datetime):
                dt = value
            else:
                return str(value)
            return dt.strftime(output_format)
        except ValueError:
            # Try ISO format as fallback
            try:
                dt = datetime.fromisoformat(str(value))
                return dt.strftime(output_format)
            except ValueError:
                return str(value)

    def _uppercase(self, value: Any, source_data: dict, params: dict) -> str | None:
        return str(value).upper() if value is not None else None

    def _lowercase(self, value: Any, source_data: dict, params: dict) -> str | None:
        return str(value).lower() if value is not None else None

    def _trim(self, value: Any, source_data: dict, params: dict) -> str | None:
        return str(value).strip() if value is not None else None

    def _replace(self, value: Any, source_data: dict, params: dict) -> str | None:
        if value is None:
            return None
        pattern = params.get("pattern", "")
        replacement = params.get("replacement", "")
        use_regex = params.get("regex", False)
        s = str(value)
        if use_regex:
            return re.sub(pattern, replacement, s)
        return s.replace(pattern, replacement)

    def _substring(self, value: Any, source_data: dict, params: dict) -> str | None:
        if value is None:
            return None
        start = int(params.get("start", 0))
        end = params.get("end")
        s = str(value)
        if end is not None:
            return s[start : int(end)]
        return s[start:]

    def _map_values(self, value: Any, source_data: dict, params: dict) -> Any:
        mapping = params.get("mapping", {})
        default = params.get("default", value)
        return mapping.get(str(value), default) if value is not None else default

    def _formula(self, value: Any, source_data: dict, params: dict) -> Any:
        expression = params.get("expression", "")
        if not expression:
            return value
        # Build a safe evaluation context with source fields
        context = {k: v for k, v in source_data.items() if isinstance(k, str)}
        context["value"] = value
        try:
            return eval(expression, {"__builtins__": {}}, context)  # noqa: S307
        except Exception as e:
            logger.warning(f"Formula evaluation error: {e}")
            return None

    def _custom(self, value: Any, source_data: dict, params: dict) -> Any:
        func_name = params.get("function", "")
        if func_name in self._custom_transforms:
            return self._custom_transforms[func_name](value, source_data, params)
        raise ValueError(f"Custom transform '{func_name}' not registered")
