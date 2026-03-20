"""CSV report generator for migration output.

Generates three types of CSV reports:
1. Migration report — source/target data with per-field failure comments (AC01, AC02)
2. Reconciliation report — field-level source vs target comparison (AC03)
3. Audit log — every field-level action during migration (AC03)
"""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from sf_migration.models import MigrationConfig, MigrationRecord

logger = logging.getLogger(__name__)

# Status values for the migration status column
STATUS_SUCCESS = "SUCCESS"
STATUS_FAILED = "FAILED"
STATUS_WARNING = "WARNING"
STATUS_FLAGGED = "FLAGGED"
STATUS_SKIPPED = "SKIPPED"


def generate_migration_csv(
    records: list[MigrationRecord],
    config: MigrationConfig,
    output_dir: str | Path = "migration_output",
    object_name: str = "migration",
) -> Path:
    """Generate a CSV report with source/target data and failure comments.

    Output CSV columns:
    ┌────────────────────────────────────────────────────────────────┐
    │ __record_id                                                     │
    │ Source_<field1>, Source_<field2>, ...    (all source fields)     │
    │ Target_<field1>, Target_<field2>, ...    (all target fields)     │
    │ __migration_status      SUCCESS | FAILED | FLAGGED | WARNING   │
    │ __migration_comments    Semicolon-separated failure reasons     │
    │ __migration_flags       Field flag codes (e.g. ABR_NOT_REG..)  │
    └────────────────────────────────────────────────────────────────┘

    Args:
        records: All MigrationRecord objects (every status).
        config: MigrationConfig with field mapping definitions.
        output_dir: Directory for the output file.
        object_name: Used in the filename.

    Returns:
        Path to the generated CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_migration_report_{timestamp}.csv"

    source_fields = _get_ordered_source_fields(records, config)
    target_fields = _get_ordered_target_fields(config)

    headers = (
        ["__record_id"]
        + [f"Source_{f}" for f in source_fields]
        + [f"Target_{f}" for f in target_fields]
        + ["__migration_status", "__migration_comments", "__migration_flags"]
    )

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for record in records:
            writer.writerow(_build_row(record, source_fields, target_fields))

    logger.info(f"Migration CSV report written: {csv_file} ({len(records)} records)")
    return csv_file


def generate_reconciliation_csv(
    records: list[MigrationRecord],
    config: MigrationConfig,
    output_dir: str | Path = "migration_output",
    object_name: str = "migration",
) -> Path:
    """Generate a reconciliation report comparing source and target values (AC03).

    For each record and each mapped field, outputs whether the source and target
    values match. Mismatches are annotated with the reason (derived, lost, changed).

    Returns:
        Path to the reconciliation CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_reconciliation_{timestamp}.csv"

    field_map = {}
    for mapping in config.field_mappings:
        field_map[mapping.source_field] = mapping.destination_field

    headers = ["record_id", "field_name", "source_value", "target_value", "match", "notes"]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)

        for record in records:
            for src_field, tgt_field in field_map.items():
                src_val = record.source_data.get(src_field)
                tgt_val = record.transformed_data.get(tgt_field)

                src_str = _normalize_value(src_val)
                tgt_str = _normalize_value(tgt_val)
                is_match = src_str == tgt_str

                notes = ""
                if not is_match:
                    if src_val is None and tgt_val is not None:
                        notes = "Derived/transformed value"
                    elif src_val is not None and tgt_val is None:
                        notes = "Value lost in transformation"
                    else:
                        notes = "Value changed during transformation"

                    # Add field-specific comments if available
                    field_comments = record.field_comments.get(
                        tgt_field, record.field_comments.get(src_field, [])
                    )
                    if field_comments:
                        notes += f" | {'; '.join(field_comments)}"

                writer.writerow([
                    record.source_id,
                    f"{src_field} -> {tgt_field}",
                    src_str,
                    tgt_str,
                    is_match,
                    notes,
                ])

    logger.info(f"Reconciliation report written: {csv_file}")
    return csv_file


def generate_audit_csv(
    audit_entries: list[dict[str, Any]],
    output_dir: str | Path = "migration_output",
    object_name: str = "migration",
) -> Path:
    """Generate an audit log CSV (AC03).

    Each entry tracks a field-level action:
    timestamp | record_id | field | action | source_value | target_value | rule | comment

    Returns:
        Path to the audit CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_audit_log_{timestamp}.csv"

    headers = [
        "timestamp", "record_id", "field", "action",
        "source_value", "target_value", "rule", "comment",
    ]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for entry in audit_entries:
            writer.writerow(entry)

    logger.info(f"Audit log written: {csv_file} ({len(audit_entries)} entries)")
    return csv_file


# ─── INTERNAL HELPERS ────────────────────────────────────────────

def _get_ordered_source_fields(
    records: list[MigrationRecord], config: MigrationConfig
) -> list[str]:
    """Get ordered list of source field names."""
    fields = [m.source_field for m in config.field_mappings]
    seen = set(fields)
    for record in records[:1]:
        for key in record.source_data:
            if key not in seen and not key.startswith("__"):
                fields.append(key)
                seen.add(key)
    return fields


def _get_ordered_target_fields(config: MigrationConfig) -> list[str]:
    """Get ordered list of target field names from mappings."""
    seen: set[str] = set()
    fields: list[str] = []
    for m in config.field_mappings:
        if m.destination_field not in seen:
            fields.append(m.destination_field)
            seen.add(m.destination_field)
    return fields


def _build_row(
    record: MigrationRecord,
    source_fields: list[str],
    target_fields: list[str],
) -> list[str]:
    """Build a CSV row for a single MigrationRecord."""
    row = [record.source_id]

    # Source values
    for fld in source_fields:
        row.append(_format_value(record.source_data.get(fld)))

    # Target values
    for fld in target_fields:
        row.append(_format_value(record.transformed_data.get(fld)))

    # Status
    row.append(_determine_status(record))

    # Comments — use the record's built-in aggregation
    row.append(record.all_comments)

    # Flags — use the record's built-in aggregation
    row.append(record.all_flags)

    return row


def _determine_status(record: MigrationRecord) -> str:
    """Determine the migration status label for a record."""
    if record.status == "failed":
        return STATUS_FAILED
    if record.status == "skipped":
        return STATUS_SKIPPED
    if record.field_flags:
        return STATUS_FLAGGED
    if record.warnings:
        return STATUS_WARNING
    return STATUS_SUCCESS


def _format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return json.dumps(value, default=str)
    return str(value)


def _normalize_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()
