"""Validation engine — validates transformed data before loading into destination."""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from sf_migration.models import MigrationRecord, ValidationRule, ValidationType

logger = logging.getLogger(__name__)


class ValidationEngine:
    """Applies validation rules to transformed records before insertion."""

    def __init__(self) -> None:
        self._custom_validators: dict[str, Callable] = {}
        self._seen_values: dict[str, set] = {}  # for uniqueness checks
        self._handlers: dict[ValidationType, Callable] = {
            ValidationType.REQUIRED: self._validate_required,
            ValidationType.DATA_TYPE: self._validate_data_type,
            ValidationType.MAX_LENGTH: self._validate_max_length,
            ValidationType.MIN_LENGTH: self._validate_min_length,
            ValidationType.REGEX: self._validate_regex,
            ValidationType.PICKLIST: self._validate_picklist,
            ValidationType.UNIQUE: self._validate_unique,
            ValidationType.RANGE: self._validate_range,
            ValidationType.CROSS_FIELD: self._validate_cross_field,
            ValidationType.CUSTOM: self._validate_custom,
        }

    def register_custom_validator(self, name: str, func: Callable) -> None:
        """Register a custom validation function.

        Signature: func(value, record_data, params) -> (bool, str)
        Returns (is_valid, error_message).
        """
        self._custom_validators[name] = func

    def reset_uniqueness_tracking(self) -> None:
        """Reset unique value tracking between migration runs."""
        self._seen_values.clear()

    def validate_record(
        self,
        record: MigrationRecord,
        rules: list[ValidationRule],
    ) -> MigrationRecord:
        """Validate a transformed record against all applicable rules."""
        data = record.transformed_data

        for rule in rules:
            if rule.object_name != record.destination_object:
                continue

            value = data.get(rule.field_name)
            handler = self._handlers.get(rule.validation_type)

            if handler is None:
                record.warnings.append(
                    f"Unknown validation type: {rule.validation_type}"
                )
                continue

            is_valid, error_msg = handler(value, data, rule)
            if not is_valid:
                msg = rule.error_message or error_msg
                record.errors.append(msg)

        record.status = "validated" if not record.errors else "failed"
        return record

    # --- Validation handlers ---

    def _validate_required(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return False, f"{rule.field_name} is required but missing or empty"
        return True, ""

    def _validate_data_type(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""  # None values handled by required check
        expected = rule.params.get("type", "string").lower()
        type_checks = {
            "string": lambda v: isinstance(v, str),
            "integer": lambda v: isinstance(v, int) or (isinstance(v, str) and v.isdigit()),
            "float": lambda v: isinstance(v, (int, float)) or _is_numeric(v),
            "boolean": lambda v: isinstance(v, bool) or str(v).lower() in ("true", "false", "1", "0"),
            "date": lambda v: _is_date(v),
            "email": lambda v: bool(re.match(r"^[^@]+@[^@]+\.[^@]+$", str(v))),
            "phone": lambda v: bool(re.match(r"^[\d\s\-\+\(\)\.]+$", str(v))),
        }
        checker = type_checks.get(expected, lambda v: True)
        if not checker(value):
            return False, f"{rule.field_name} expected type '{expected}', got '{type(value).__name__}'"
        return True, ""

    def _validate_max_length(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        max_len = int(rule.params.get("max", rule.params.get("length", 255)))
        if len(str(value)) > max_len:
            return False, f"{rule.field_name} exceeds max length {max_len} (actual: {len(str(value))})"
        return True, ""

    def _validate_min_length(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        min_len = int(rule.params.get("min", rule.params.get("length", 0)))
        if len(str(value)) < min_len:
            return False, f"{rule.field_name} below min length {min_len} (actual: {len(str(value))})"
        return True, ""

    def _validate_regex(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        pattern = rule.params.get("pattern", "")
        if not pattern:
            return True, ""
        if not re.match(pattern, str(value)):
            return False, f"{rule.field_name} does not match pattern '{pattern}'"
        return True, ""

    def _validate_picklist(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        allowed = rule.params.get("values", [])
        if isinstance(allowed, str):
            allowed = [v.strip() for v in allowed.split(",")]
        if str(value) not in allowed:
            return False, f"{rule.field_name} value '{value}' not in allowed values: {allowed}"
        return True, ""

    def _validate_unique(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        key = f"{rule.object_name}.{rule.field_name}"
        if key not in self._seen_values:
            self._seen_values[key] = set()
        str_val = str(value)
        if str_val in self._seen_values[key]:
            return False, f"{rule.field_name} value '{value}' is not unique"
        self._seen_values[key].add(str_val)
        return True, ""

    def _validate_range(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        if value is None:
            return True, ""
        try:
            num_val = float(value)
        except (ValueError, TypeError):
            return False, f"{rule.field_name} is not numeric for range check"

        min_val = rule.params.get("min")
        max_val = rule.params.get("max")
        if min_val is not None and num_val < float(min_val):
            return False, f"{rule.field_name} value {num_val} below minimum {min_val}"
        if max_val is not None and num_val > float(max_val):
            return False, f"{rule.field_name} value {num_val} above maximum {max_val}"
        return True, ""

    def _validate_cross_field(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        """Validate relationships between fields."""
        condition = rule.params.get("condition", "")
        if not condition:
            return True, ""
        try:
            result = eval(condition, {"__builtins__": {}}, data)  # noqa: S307
            if not result:
                return False, f"Cross-field validation failed: {condition}"
        except Exception as e:
            return False, f"Cross-field validation error: {e}"
        return True, ""

    def _validate_custom(
        self, value: Any, data: dict, rule: ValidationRule
    ) -> tuple[bool, str]:
        func_name = rule.params.get("function", "")
        if func_name in self._custom_validators:
            return self._custom_validators[func_name](value, data, rule.params)
        return False, f"Custom validator '{func_name}' not registered"


def _is_numeric(value: Any) -> bool:
    try:
        float(str(value))
        return True
    except (ValueError, TypeError):
        return False


def _is_date(value: Any) -> bool:
    from datetime import datetime as dt

    if isinstance(value, dt):
        return True
    date_formats = ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"]
    for fmt in date_formats:
        try:
            dt.strptime(str(value), fmt)
            return True
        except ValueError:
            continue
    return False
