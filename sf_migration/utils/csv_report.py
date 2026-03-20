"""CSV report generator for migration output.

Generates CSV files with source data, target data, migration status,
and per-field failure comments for review and analysis.
"""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime
from io import StringIO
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

    Output columns:
    - Source field columns (prefixed with 'Source_')
    - Target field columns (prefixed with 'Target_')
    - __record_id: Source record Id
    - __migration_status: SUCCESS / FAILED / WARNING / FLAGGED
    - __migration_comments: Semicolon-separated failure/warning reasons
    - __migration_flags: Any flag codes (e.g., ABR_NOT_REGISTERED)

    Args:
        records: List of MigrationRecord objects (all statuses).
        config: The MigrationConfig with field mapping info.
        output_dir: Directory to write the CSV file.
        object_name: Used in the filename.

    Returns:
        Path to the generated CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_migration_report_{timestamp}.csv"

    # Determine column headers from field mappings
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
            row = _build_row(record, source_fields, target_fields)
            writer.writerow(row)

    logger.info(f"Migration CSV report written: {csv_file} ({len(records)} records)")
    return csv_file


def generate_reconciliation_csv(
    records: list[MigrationRecord],
    config: MigrationConfig,
    output_dir: str | Path = "migration_output",
    object_name: str = "migration",
) -> Path:
    """Generate a reconciliation report comparing source and target values.

    Output columns:
    - record_id
    - field_name
    - source_value
    - target_value
    - match (True/False)
    - notes

    Args:
        records: List of processed MigrationRecord objects.
        config: The MigrationConfig with field mapping info.
        output_dir: Directory to write the CSV file.
        object_name: Used in the filename.

    Returns:
        Path to the reconciliation CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_reconciliation_{timestamp}.csv"

    # Build source->target field map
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

                # Normalize for comparison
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
    """Generate an audit log CSV.

    Each entry should have:
        timestamp, record_id, field, action, source_value, target_value, rule, comment

    Args:
        audit_entries: List of audit log dicts.
        output_dir: Output directory.
        object_name: Used in filename.

    Returns:
        Path to the audit CSV file.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = output_path / f"{object_name}_audit_log_{timestamp}.csv"

    headers = ["timestamp", "record_id", "field", "action", "source_value", "target_value", "rule", "comment"]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for entry in audit_entries:
            writer.writerow(entry)

    logger.info(f"Audit log written: {csv_file} ({len(audit_entries)} entries)")
    return csv_file


def _get_ordered_source_fields(
    records: list[MigrationRecord], config: MigrationConfig
) -> list[str]:
    """Get ordered list of source field names."""
    # Start with fields from mappings
    fields = [m.source_field for m in config.field_mappings]
    # Add any extra fields found in records (preserving order, deduplicating)
    seen = set(fields)
    for record in records[:1]:  # Just check first record for extra fields
        for key in record.source_data:
            if key not in seen and not key.startswith("__"):
                fields.append(key)
                seen.add(key)
    return fields


def _get_ordered_target_fields(config: MigrationConfig) -> list[str]:
    """Get ordered list of target field names from mappings."""
    seen = set()
    fields = []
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
    # Record ID
    row = [record.source_id]

    # Source values
    for field in source_fields:
        val = record.source_data.get(field)
        row.append(_format_value(val))

    # Target values
    for field in target_fields:
        val = record.transformed_data.get(field)
        row.append(_format_value(val))

    # Status
    status = _determine_status(record)
    row.append(status)

    # Comments (combine errors + warnings + transform comments)
    comments = []
    comments.extend(record.errors)
    comments.extend([f"WARNING: {w}" for w in record.warnings])

    # Include any transform-specific comments stored in source_data
    transform_comments = record.source_data.get("__transform_comments", {})
    for field_name, field_comments in transform_comments.items():
        for comment in field_comments:
            comments.append(f"{field_name}: {comment}")

    row.append("; ".join(comments))

    # Flags
    transform_flags = record.source_data.get("__transform_flags", {})
    flags = [f"{k}={v}" for k, v in transform_flags.items() if v]
    row.append("; ".join(flags))

    return row


def _determine_status(record: MigrationRecord) -> str:
    """Determine the migration status label for a record."""
    if record.status == "failed":
        return STATUS_FAILED
    if record.status == "skipped":
        return STATUS_SKIPPED

    # Check for flags
    flags = record.source_data.get("__transform_flags", {})
    if any(v for v in flags.values()):
        if record.warnings:
            return STATUS_WARNING
        return STATUS_FLAGGED

    if record.warnings:
        return STATUS_WARNING

    return STATUS_SUCCESS


def _format_value(value: Any) -> str:
    """Format a value for CSV output."""
    if value is None:
        return ""
    if isinstance(value, dict):
        return json.dumps(value, default=str)
    return str(value)


def _normalize_value(value: Any) -> str:
    """Normalize a value for comparison."""
    if value is None:
        return ""
    return str(value).strip()
