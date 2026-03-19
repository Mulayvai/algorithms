"""Parse Excel migration specification into structured configuration."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from sf_migration.models import (
    FieldMapping,
    MigrationConfig,
    TransformRule,
    TransformType,
    ValidationRule,
    ValidationType,
)

logger = logging.getLogger(__name__)

# Expected column names (case-insensitive matching applied during parsing)
FIELD_MAPPING_COLUMNS = {
    "source_object": ["source_object", "source object", "src_object", "src object"],
    "source_field": ["source_field", "source field", "src_field", "src field"],
    "destination_object": [
        "destination_object",
        "destination object",
        "dest_object",
        "dest object",
        "target_object",
        "target object",
    ],
    "destination_field": [
        "destination_field",
        "destination field",
        "dest_field",
        "dest field",
        "target_field",
        "target field",
    ],
    "transform_type": [
        "transform_type",
        "transformation",
        "transform",
        "transformation_type",
    ],
    "transform_params": [
        "transform_params",
        "transformation_params",
        "transform_parameters",
        "params",
    ],
    "is_required": ["is_required", "required", "mandatory"],
    "default_value": ["default_value", "default"],
    "notes": ["notes", "comments", "description"],
}

VALIDATION_COLUMNS = {
    "object_name": ["object_name", "object", "sobject"],
    "field_name": ["field_name", "field"],
    "validation_type": ["validation_type", "type", "rule_type"],
    "params": ["params", "parameters", "rule_params"],
    "error_message": ["error_message", "message", "error"],
}

TRANSFORM_COLUMNS = {
    "source_object": ["source_object", "source object", "src_object"],
    "source_fields": ["source_fields", "source field(s)", "src_fields"],
    "destination_object": [
        "destination_object",
        "destination object",
        "dest_object",
        "target_object",
    ],
    "destination_field": [
        "destination_field",
        "destination field",
        "dest_field",
        "target_field",
    ],
    "transform_type": ["transform_type", "transformation", "transform"],
    "params": ["params", "parameters", "transform_params"],
    "description": ["description", "notes", "comments"],
}


def _normalize_columns(df: pd.DataFrame) -> dict[str, str]:
    """Build a mapping from normalized column names to actual column names."""
    actual_cols = {col.strip().lower().replace(" ", "_"): col for col in df.columns}
    return actual_cols


def _find_column(
    actual_cols: dict[str, str], candidates: list[str]
) -> str | None:
    """Find the first matching column name from candidates."""
    for candidate in candidates:
        normalized = candidate.strip().lower().replace(" ", "_")
        if normalized in actual_cols:
            return actual_cols[normalized]
    return None


def _resolve_columns(
    df: pd.DataFrame, column_spec: dict[str, list[str]]
) -> dict[str, str | None]:
    """Resolve logical column names to actual DataFrame column names."""
    actual_cols = _normalize_columns(df)
    resolved = {}
    for logical_name, candidates in column_spec.items():
        resolved[logical_name] = _find_column(actual_cols, candidates)
    return resolved


def _safe_str(value: Any) -> str:
    if pd.isna(value) or value is None:
        return ""
    return str(value).strip()


def _parse_transform_type(value: str) -> TransformType:
    """Parse a transform type string to enum, defaulting to DIRECT_COPY."""
    if not value:
        return TransformType.DIRECT_COPY
    normalized = value.strip().lower().replace(" ", "_")
    try:
        return TransformType(normalized)
    except ValueError:
        logger.warning(f"Unknown transform type '{value}', defaulting to direct_copy")
        return TransformType.DIRECT_COPY


def _parse_validation_type(value: str) -> ValidationType:
    """Parse a validation type string to enum."""
    normalized = value.strip().lower().replace(" ", "_")
    try:
        return ValidationType(normalized)
    except ValueError:
        logger.warning(f"Unknown validation type '{value}', defaulting to custom")
        return ValidationType.CUSTOM


def _parse_json_params(value: str) -> dict[str, Any]:
    """Parse a JSON-like params string into a dict."""
    import json

    if not value:
        return {}
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        # Try key=value format: "sep=;, format=%Y-%m-%d"
        params = {}
        for part in value.split(","):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                params[k.strip()] = v.strip()
        return params


def parse_field_mappings(df: pd.DataFrame) -> list[FieldMapping]:
    """Parse the field mappings sheet."""
    cols = _resolve_columns(df, FIELD_MAPPING_COLUMNS)
    mappings = []

    for _, row in df.iterrows():
        src_obj = _safe_str(row.get(cols["source_object"], ""))
        src_field = _safe_str(row.get(cols["source_field"], ""))
        dst_obj = _safe_str(row.get(cols["destination_object"], ""))
        dst_field = _safe_str(row.get(cols["destination_field"], ""))

        if not src_obj or not dst_obj or not dst_field:
            continue

        transform_raw = _safe_str(row.get(cols.get("transform_type"), ""))
        params_raw = _safe_str(row.get(cols.get("transform_params"), ""))
        required_raw = row.get(cols.get("is_required"), False)
        default_raw = row.get(cols.get("default_value"))
        notes_raw = _safe_str(row.get(cols.get("notes"), ""))

        is_required = False
        if isinstance(required_raw, bool):
            is_required = required_raw
        elif isinstance(required_raw, str):
            is_required = required_raw.lower() in ("yes", "true", "1", "y")

        default_value = None if pd.isna(default_raw) else default_raw

        mappings.append(
            FieldMapping(
                source_object=src_obj,
                source_field=src_field or dst_field,
                destination_object=dst_obj,
                destination_field=dst_field,
                transform_type=_parse_transform_type(transform_raw),
                transform_params=_parse_json_params(params_raw),
                is_required=is_required,
                default_value=default_value,
                notes=notes_raw,
            )
        )

    logger.info(f"Parsed {len(mappings)} field mappings")
    return mappings


def parse_validation_rules(df: pd.DataFrame) -> list[ValidationRule]:
    """Parse the validation rules sheet."""
    cols = _resolve_columns(df, VALIDATION_COLUMNS)
    rules = []

    for _, row in df.iterrows():
        obj = _safe_str(row.get(cols["object_name"], ""))
        fld = _safe_str(row.get(cols["field_name"], ""))
        vtype = _safe_str(row.get(cols["validation_type"], ""))

        if not obj or not fld or not vtype:
            continue

        params_raw = _safe_str(row.get(cols.get("params"), ""))
        msg = _safe_str(row.get(cols.get("error_message"), ""))

        rules.append(
            ValidationRule(
                object_name=obj,
                field_name=fld,
                validation_type=_parse_validation_type(vtype),
                params=_parse_json_params(params_raw),
                error_message=msg or f"Validation failed for {obj}.{fld}",
            )
        )

    logger.info(f"Parsed {len(rules)} validation rules")
    return rules


def parse_transform_rules(df: pd.DataFrame) -> list[TransformRule]:
    """Parse the transformation rules sheet."""
    cols = _resolve_columns(df, TRANSFORM_COLUMNS)
    rules = []

    for _, row in df.iterrows():
        src_obj = _safe_str(row.get(cols["source_object"], ""))
        src_fields_raw = _safe_str(row.get(cols["source_fields"], ""))
        dst_obj = _safe_str(row.get(cols["destination_object"], ""))
        dst_field = _safe_str(row.get(cols["destination_field"], ""))
        ttype = _safe_str(row.get(cols["transform_type"], ""))

        if not src_obj or not dst_field or not ttype:
            continue

        src_fields = [f.strip() for f in src_fields_raw.split(",") if f.strip()]
        params_raw = _safe_str(row.get(cols.get("params"), ""))
        desc = _safe_str(row.get(cols.get("description"), ""))

        rules.append(
            TransformRule(
                source_object=src_obj,
                source_fields=src_fields,
                destination_object=dst_obj or src_obj,
                destination_field=dst_field,
                transform_type=_parse_transform_type(ttype),
                params=_parse_json_params(params_raw),
                description=desc,
            )
        )

    logger.info(f"Parsed {len(rules)} transform rules")
    return rules


def parse_excel(
    file_path: str | Path,
    field_mapping_sheet: str = "Field Mappings",
    validation_sheet: str = "Validation Rules",
    transform_sheet: str = "Transformation Rules",
) -> MigrationConfig:
    """Parse an Excel workbook into a complete MigrationConfig.

    Args:
        file_path: Path to the Excel file.
        field_mapping_sheet: Name of the sheet containing field mappings.
        validation_sheet: Name of the sheet containing validation rules.
        transform_sheet: Name of the sheet containing transformation rules.

    Returns:
        A fully populated MigrationConfig.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Excel file not found: {path}")

    xl = pd.ExcelFile(path)
    available_sheets = {s.lower(): s for s in xl.sheet_names}

    config = MigrationConfig()

    # Parse field mappings (required)
    fm_key = field_mapping_sheet.lower()
    if fm_key in available_sheets:
        df = pd.read_excel(xl, sheet_name=available_sheets[fm_key])
        config.field_mappings = parse_field_mappings(df)
    else:
        # Try the first sheet as fallback
        logger.warning(
            f"Sheet '{field_mapping_sheet}' not found, using first sheet for field mappings"
        )
        df = pd.read_excel(xl, sheet_name=0)
        config.field_mappings = parse_field_mappings(df)

    # Parse validation rules (optional)
    vr_key = validation_sheet.lower()
    if vr_key in available_sheets:
        df = pd.read_excel(xl, sheet_name=available_sheets[vr_key])
        config.validation_rules = parse_validation_rules(df)
    else:
        logger.info(f"Sheet '{validation_sheet}' not found, skipping validation rules")

    # Parse transformation rules (optional)
    tr_key = transform_sheet.lower()
    if tr_key in available_sheets:
        df = pd.read_excel(xl, sheet_name=available_sheets[tr_key])
        config.transform_rules = parse_transform_rules(df)
    else:
        logger.info(
            f"Sheet '{transform_sheet}' not found, skipping transformation rules"
        )

    logger.info(
        f"Migration config loaded: {len(config.field_mappings)} mappings, "
        f"{len(config.validation_rules)} validations, "
        f"{len(config.transform_rules)} transforms"
    )
    return config
