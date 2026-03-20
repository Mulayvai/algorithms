"""Generic migration batch runner.

Orchestrates the full migration pipeline for any Salesforce object:
1. Extract source records
2. Pre-process (strip spaces, normalize)
3. Validate (ABN/ACN/custom)
4. Transform (ABR lookup, cross-field derivation)
5. Post-validate
6. Generate CSV output with per-field comments

Supports:
- Safe re-runs via hash-based idempotency
- Bulk processing with configurable batch sizes
- Audit logging at field level
- Any SObject (generic, not Account-specific)
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sf_migration.connectors.salesforce_client import SalesforceClient

from sf_migration.connectors.abr_client import ABRClient
from sf_migration.engines.abn_acn_transforms import (
    ABNACNTransformEngine,
    register_abn_acn_transforms,
)
from sf_migration.engines.abn_acn_validator import abn_validator, acn_validator
from sf_migration.engines.transformer import TransformationEngine
from sf_migration.engines.validator import ValidationEngine
from sf_migration.models import (
    FieldMapping,
    MigrationConfig,
    MigrationRecord,
    MigrationResult,
    TransformRule,
    ValidationRule,
)
from sf_migration.utils.csv_report import (
    generate_audit_csv,
    generate_migration_csv,
    generate_reconciliation_csv,
)

logger = logging.getLogger(__name__)


class MigrationBatchRunner:
    """Generic, object-agnostic batch migration processor."""

    def __init__(
        self,
        sf_client: SalesforceClient,
        config: MigrationConfig,
        abr_client: ABRClient | None = None,
        batch_size: int = 200,
        output_dir: str = "migration_output",
        dry_run: bool = False,
        idempotency_field: str | None = None,
        force_rerun: bool = False,
        where_clause: str = "",
    ) -> None:
        self.sf_client = sf_client
        self.config = config
        self.abr_client = abr_client
        self.batch_size = batch_size
        self.output_dir = output_dir
        self.dry_run = dry_run
        self.idempotency_field = idempotency_field
        self.force_rerun = force_rerun
        self.where_clause = where_clause

        # Initialize engines
        self.transformer = TransformationEngine()
        self.validator = ValidationEngine()
        self.abn_acn_engine: ABNACNTransformEngine | None = None

        # Register ABN/ACN validators and transforms if ABR client is provided
        self.validator.register_custom_validator("abn_check", abn_validator)
        self.validator.register_custom_validator("acn_check", acn_validator)

        if abr_client:
            self.abn_acn_engine = register_abn_acn_transforms(
                self.transformer, abr_client
            )

        # Audit log
        self._audit_log: list[dict[str, Any]] = []

    def run(
        self,
        object_name: str,
        source_object: str | None = None,
        dest_object: str | None = None,
    ) -> MigrationResult:
        """Execute the full batch migration pipeline for a single object.

        Args:
            object_name: The SObject API name (used for both source and dest if not specified).
            source_object: Override source object name (if different from object_name).
            dest_object: Override destination object name.

        Returns:
            MigrationResult with summary statistics.
        """
        src_obj = source_object or object_name
        dst_obj = dest_object or object_name

        logger.info(f"{'='*60}")
        logger.info(f"Migration Batch: {src_obj} -> {dst_obj}")
        logger.info(f"Dry run: {self.dry_run}, Batch size: {self.batch_size}")
        logger.info(f"{'='*60}")

        result = MigrationResult()

        # Get relevant mappings, validations, transforms
        mappings = self._get_mappings(src_obj, dst_obj)
        validations = self._get_validations(dst_obj)
        transforms = self._get_transforms(src_obj, dst_obj)

        if not mappings:
            logger.warning(f"No field mappings found for {src_obj} -> {dst_obj}")
            return result

        # --- EXTRACT ---
        source_fields = self._collect_source_fields(mappings, transforms)
        source_records = self._extract(src_obj, source_fields)
        result.total_records = len(source_records)
        logger.info(f"Extracted {result.total_records} records from {src_obj}")

        if not source_records:
            logger.info("No records to process")
            self._generate_reports([], result, dst_obj)
            return result

        # --- PROCESS RECORDS ---
        migration_records: list[MigrationRecord] = []
        self.validator.reset_uniqueness_tracking()

        for src_data in source_records:
            record = MigrationRecord(
                source_id=src_data.get("Id", ""),
                source_object=src_obj,
                source_data=src_data.copy(),
                destination_object=dst_obj,
            )

            # Check idempotency (skip already-migrated records)
            if not self.force_rerun and self._should_skip(record):
                record.status = "skipped"
                result.skipped += 1
                migration_records.append(record)
                continue

            # Pre-process: strip spaces from ABN/ACN fields
            self._preprocess(record)

            # Transform
            self.transformer.transform_record(record, mappings, transforms)

            # Validate (only if transform didn't fail)
            if record.status != "failed":
                self.validator.validate_record(record, validations)

            # Track results
            if record.status == "failed":
                result.failed += 1
            elif record.status in ("validated", "transformed"):
                result.successful += 1

            migration_records.append(record)

        logger.info(
            f"Processing complete: {result.successful} valid, "
            f"{result.failed} failed, {result.skipped} skipped"
        )

        # --- GENERATE REPORTS ---
        self._generate_reports(migration_records, result, dst_obj)

        # Collect error samples
        for rec in migration_records:
            if rec.status == "failed":
                result.errors.append({
                    "source_id": rec.source_id,
                    "errors": rec.errors,
                    "warnings": rec.warnings,
                })

        return result

    def _get_mappings(self, src_obj: str, dst_obj: str) -> list[FieldMapping]:
        return [
            m for m in self.config.field_mappings
            if m.source_object == src_obj and m.destination_object == dst_obj
        ]

    def _get_validations(self, dst_obj: str) -> list[ValidationRule]:
        return [r for r in self.config.validation_rules if r.object_name == dst_obj]

    def _get_transforms(self, src_obj: str, dst_obj: str) -> list[TransformRule]:
        return [
            r for r in self.config.transform_rules
            if r.source_object == src_obj and r.destination_object == dst_obj
        ]

    def _collect_source_fields(
        self,
        mappings: list[FieldMapping],
        transforms: list[TransformRule],
    ) -> list[str]:
        """Collect all source fields needed for extraction."""
        fields = {"Id"}  # Always include Id
        for m in mappings:
            if m.source_field:
                fields.add(m.source_field)
        for t in transforms:
            fields.update(t.source_fields)
        return sorted(fields)

    def _extract(self, object_name: str, fields: list[str]) -> list[dict[str, Any]]:
        """Extract source records via SOQL."""
        if self.dry_run:
            logger.info(f"DRY RUN: Would query {object_name} fields: {fields}")
            return []

        return self.sf_client.query_all_fields(
            object_name, fields, self.where_clause
        )

    def _preprocess(self, record: MigrationRecord) -> None:
        """Pre-process record: strip spaces from relevant fields."""
        for field_name in list(record.source_data.keys()):
            value = record.source_data[field_name]
            if isinstance(value, str):
                # Strip leading/trailing whitespace
                record.source_data[field_name] = value.strip()

        self._audit("preprocess", record.source_id, "", "strip_whitespace", "", "", "")

    def _should_skip(self, record: MigrationRecord) -> bool:
        """Check if a record should be skipped based on idempotency."""
        if not self.idempotency_field:
            return False

        existing_hash = record.source_data.get(self.idempotency_field)
        if not existing_hash:
            return False

        current_hash = self._compute_record_hash(record.source_data)
        if existing_hash == current_hash:
            self._audit(
                "skip", record.source_id, "", "idempotency",
                "", "", f"Hash match: {current_hash}"
            )
            return True

        return False

    def _compute_record_hash(self, data: dict[str, Any]) -> str:
        """Compute a deterministic hash of record field values for idempotency."""
        # Exclude metadata fields
        filtered = {
            k: v for k, v in sorted(data.items())
            if not k.startswith("__") and k not in ("Id", self.idempotency_field)
        }
        serialized = json.dumps(filtered, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    def _audit(
        self,
        action: str,
        record_id: str,
        field: str,
        rule: str,
        source_value: str,
        target_value: str,
        comment: str,
    ) -> None:
        """Add an entry to the audit log."""
        self._audit_log.append({
            "timestamp": datetime.now().isoformat(),
            "record_id": record_id,
            "field": field,
            "action": action,
            "source_value": str(source_value),
            "target_value": str(target_value),
            "rule": rule,
            "comment": comment,
        })

    def _generate_reports(
        self,
        records: list[MigrationRecord],
        result: MigrationResult,
        object_name: str,
    ) -> None:
        """Generate all output reports."""
        if not records:
            logger.info("No records to report on")
            return

        # Migration CSV with comments
        csv_path = generate_migration_csv(
            records, self.config, self.output_dir, object_name
        )
        logger.info(f"Migration report: {csv_path}")

        # Reconciliation report
        recon_path = generate_reconciliation_csv(
            records, self.config, self.output_dir, object_name
        )
        logger.info(f"Reconciliation report: {recon_path}")

        # Audit log
        if self._audit_log:
            audit_path = generate_audit_csv(
                self._audit_log, self.output_dir, object_name
            )
            logger.info(f"Audit log: {audit_path}")

        # Summary counts
        logger.info(f"\n{'='*60}")
        logger.info(f"Migration Summary for {object_name}")
        logger.info(f"{'='*60}")
        logger.info(f"  Total records:  {result.total_records}")
        logger.info(f"  Successful:     {result.successful}")
        logger.info(f"  Failed:         {result.failed}")
        logger.info(f"  Skipped:        {result.skipped}")
        logger.info(f"{'='*60}\n")
