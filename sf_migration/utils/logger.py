"""Logging and reporting utilities for migration runs."""

from __future__ import annotations

import csv
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from sf_migration.models import MigrationRecord, MigrationResult


def setup_logging(log_dir: str = "migration_logs", level: int = logging.INFO) -> Path:
    """Configure logging with both console and file output."""
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = log_path / f"migration_{timestamp}.log"

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file),
            logging.StreamHandler(),
        ],
    )
    return log_path


def export_error_report(
    records: list[MigrationRecord],
    output_dir: str | Path,
    object_name: str = "all",
) -> str | None:
    """Export failed records to a CSV for review."""
    failed = [r for r in records if r.status == "failed"]
    if not failed:
        return None

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"errors_{object_name}_{timestamp}.csv"

    with open(filename, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "Source ID",
            "Source Object",
            "Destination Object",
            "Status",
            "Errors",
            "Warnings",
            "Source Data",
        ])
        for record in failed:
            writer.writerow([
                record.source_id,
                record.source_object,
                record.destination_object,
                record.status,
                "; ".join(record.errors),
                "; ".join(record.warnings),
                json.dumps(record.source_data, default=str),
            ])

    return str(filename)


def export_id_mapping(
    id_map: dict[str, str],
    output_dir: str | Path,
    object_name: str = "all",
) -> str:
    """Export source-to-destination ID mapping for reference."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = output_path / f"id_mapping_{object_name}_{timestamp}.csv"

    with open(filename, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Source ID", "Destination ID"])
        for src_id, dst_id in id_map.items():
            writer.writerow([src_id, dst_id])

    return str(filename)


def print_summary(result: MigrationResult, object_name: str = "") -> None:
    """Print a formatted migration summary."""
    label = f" for {object_name}" if object_name else ""
    logger = logging.getLogger(__name__)
    logger.info(f"\n{'='*60}")
    logger.info(f"Migration Summary{label}")
    logger.info(f"{'='*60}")
    logger.info(f"  Total records:  {result.total_records}")
    logger.info(f"  Successful:     {result.successful}")
    logger.info(f"  Failed:         {result.failed}")
    logger.info(f"  Skipped:        {result.skipped}")
    if result.errors:
        logger.info(f"  Error samples:  {len(result.errors)} (see error report)")
    logger.info(f"{'='*60}\n")
