"""Generic migration batch runner.

Orchestrates the full migration pipeline for any Salesforce object:
1. Extract source records via SOQL
2. Pre-process (strip spaces from ABN/ACN fields before ABR validation)
3. Transform (ABR lookup, cross-field derivation, custom rules)
4. Validate (ABN mod89, ACN checksum, required, custom)
5. Generate CSV output with per-field comments and flags
6. Generate reconciliation and audit reports

Supports:
- Safe re-runs via hash-based idempotency (AC04)
- Bulk processing with configurable batch sizes (AC04)
- Field-level audit logging (AC03)
- Per-field failure comments in output CSV (AC02)
- Any SObject — generic, not Account-specific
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
from sf_migration.engines.abn_acn_validator import (
    abn_validator,
    acn_validator,
    strip_spaces,
)
from sf_migration.engines.transformer import TransformationEngine
from sf_migration.engines.validator import ValidationEngine
from sf_migration.models import (
    AuditEntry,
    FieldMapping,
    MigrationConfig,
    MigrationRecord,
    MigrationResult,
    MigrationStatus,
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
    """Generic, object-agnostic batch migration processor.

    Implements all acceptance criteria:
    - AC01: Migration scope, source extraction, transformation, CSV outcome
    - AC02: ABR validation flagging, per-field failure comments, null assignment logging
    - AC03: Reconciliation reports, field-level audit, record counts
    - AC04: Hash-based idempotency, safe re-runs, bulk processing
    """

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

        # Register ABN/ACN custom validators (always available)
        self.validator.register_custom_validator("abn_check", abn_validator)
        self.validator.register_custom_validator("acn_check", acn_validator)

        # Register ABN/ACN custom transforms if ABR client is provided
        if abr_client:
            self.abn_acn_engine = register_abn_acn_transforms(
                self.transformer, abr_client
            )

        # Audit log collects every field-level action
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
            MigrationResult with summary statistics and output file paths.
        """
        src_obj = source_object or object_name
        dst_obj = dest_object or object_name

        logger.info(f"{'='*60}")
        logger.info(f"Migration Batch: {src_obj} -> {dst_obj}")
        logger.info(f"Dry run: {self.dry_run} | Batch size: {self.batch_size}")
        if self.where_clause:
            logger.info(f"WHERE: {self.where_clause}")
        logger.info(f"{'='*60}")

        result = MigrationResult()

        # Resolve configuration for this object pair
        mappings = self._get_mappings(src_obj, dst_obj)
        validations = self._get_validations(dst_obj)
        transforms = self._get_transforms(src_obj, dst_obj)

        if not mappings:
            logger.warning(f"No field mappings found for {src_obj} -> {dst_obj}")
            return result

        logger.info(
            f"Config loaded: {len(mappings)} mappings, "
            f"{len(validations)} validations, {len(transforms)} transforms"
        )

        # ─── PHASE 1: EXTRACT ───────────────────────────────────
        source_fields = self._collect_source_fields(mappings, transforms)
        source_records = self._extract(src_obj, source_fields)
        result.total_records = len(source_records)
        logger.info(f"Extracted {result.total_records} records from {src_obj}")

        if not source_records:
            logger.info("No records to process")
            self._generate_reports([], result, dst_obj)
            return result

        # ─── PHASE 2: PROCESS RECORDS ────────────────────────────
        migration_records: list[MigrationRecord] = []
        self.validator.reset_uniqueness_tracking()

        for idx, src_data in enumerate(source_records):
            record = MigrationRecord(
                source_id=src_data.get("Id", f"row_{idx}"),
                source_object=src_obj,
                source_data=src_data.copy(),
                destination_object=dst_obj,
            )

            # Step 2a: Idempotency check — skip already-migrated records (AC04)
            if not self.force_rerun and self._should_skip(record):
                record.status = MigrationStatus.SKIPPED.value
                result.skipped += 1
                migration_records.append(record)
                continue

            # Step 2b: Pre-process — strip spaces from ABN/ACN before ABR validation (AC02)
            self._preprocess(record)

            # Step 2c: Transform — apply field mappings and custom transforms
            self.transformer.transform_record(record, mappings, transforms)

            # Step 2d: Copy transform comments/flags from source_data to record model
            self._collect_transform_metadata(record)

            # Step 2e: Validate — only if transform didn't fail
            if record.status != MigrationStatus.FAILED.value:
                self.validator.validate_record(record, validations)

            # Step 2f: Categorize result
            if record.status == MigrationStatus.FAILED.value:
                result.failed += 1
            elif record.field_flags:
                # Has flags (e.g., ABR_NOT_REGISTERED) — still valid but needs attention
                result.flagged += 1
                result.successful += 1
            elif record.status in (
                MigrationStatus.VALIDATED.value,
                MigrationStatus.TRANSFORMED.value,
            ):
                result.successful += 1

            migration_records.append(record)

            # Log progress every 1000 records
            if (idx + 1) % 1000 == 0:
                logger.info(f"  Processed {idx + 1}/{result.total_records} records...")

        logger.info(
            f"Processing complete: {result.successful} valid "
            f"({result.flagged} flagged), {result.failed} failed, "
            f"{result.skipped} skipped"
        )

        # ─── PHASE 3: GENERATE REPORTS ───────────────────────────
        self._generate_reports(migration_records, result, dst_obj)

        # Collect error details for result
        for rec in migration_records:
            if rec.status == MigrationStatus.FAILED.value:
                result.errors.append({
                    "source_id": rec.source_id,
                    "errors": rec.errors,
                    "warnings": rec.warnings,
                    "field_comments": rec.field_comments,
                    "field_flags": rec.field_flags,
                })

        return result

    # ─── CONFIGURATION HELPERS ───────────────────────────────────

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
        """Collect all source fields needed for SOQL extraction."""
        fields = {"Id"}
        for m in mappings:
            if m.source_field:
                fields.add(m.source_field)
        for t in transforms:
            fields.update(t.source_fields)
        return sorted(fields)

    # ─── PHASE 1: EXTRACT ────────────────────────────────────────

    def _extract(self, object_name: str, fields: list[str]) -> list[dict[str, Any]]:
        """Extract source records via SOQL query."""
        if self.dry_run:
            logger.info(f"DRY RUN: Would query {object_name} fields: {fields}")
            return []

        return self.sf_client.query_all_fields(
            object_name, fields, self.where_clause
        )

    # ─── PHASE 2a: IDEMPOTENCY ──────────────────────────────────

    def _should_skip(self, record: MigrationRecord) -> bool:
        """Check if a record should be skipped based on hash-based idempotency (AC04)."""
        if not self.idempotency_field:
            return False

        existing_hash = record.source_data.get(self.idempotency_field)
        if not existing_hash:
            return False

        current_hash = self._compute_record_hash(record.source_data)
        record.migration_hash = current_hash

        if existing_hash == current_hash:
            self._audit(
                record_id=record.source_id,
                field="",
                action="skip",
                rule="idempotency",
                comment=f"Hash match: {current_hash} — record already migrated",
            )
            return True

        return False

    def _compute_record_hash(self, data: dict[str, Any]) -> str:
        """Compute a deterministic hash of record field values."""
        filtered = {
            k: v for k, v in sorted(data.items())
            if not k.startswith("__") and k not in ("Id", self.idempotency_field)
        }
        serialized = json.dumps(filtered, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    # ─── PHASE 2b: PRE-PROCESS ──────────────────────────────────

    def _preprocess(self, record: MigrationRecord) -> None:
        """Pre-process record before transformation.

        Per the spec: 'remove any spaces that are found in the values at source
        before ABR validation is initiated'

        This strips ALL internal spaces from ABN/ACN fields specifically,
        and trims whitespace from all other string fields.
        """
        abn_acn_fields = {"ABN__c", "ABN_c", "ACN__c", "ACN_c"}

        for field_name in list(record.source_data.keys()):
            value = record.source_data[field_name]
            if not isinstance(value, str):
                continue

            original = value

            if field_name in abn_acn_fields:
                # Strip ALL spaces (internal + surrounding) per spec requirement
                cleaned = strip_spaces(value)
                record.source_data[field_name] = cleaned
                if cleaned != original:
                    self._audit(
                        record_id=record.source_id,
                        field=field_name,
                        action="preprocess",
                        source_value=original,
                        target_value=cleaned,
                        rule="strip_all_spaces",
                        comment=f"Removed spaces from {field_name} before ABR validation",
                    )
            else:
                # Trim leading/trailing whitespace only for other fields
                trimmed = value.strip()
                record.source_data[field_name] = trimmed
                if trimmed != original:
                    self._audit(
                        record_id=record.source_id,
                        field=field_name,
                        action="preprocess",
                        source_value=original,
                        target_value=trimmed,
                        rule="trim_whitespace",
                    )

        record.status = MigrationStatus.PREPROCESSED.value

    # ─── PHASE 2d: COLLECT TRANSFORM METADATA ────────────────────

    def _collect_transform_metadata(self, record: MigrationRecord) -> None:
        """Move transform comments and flags from source_data into record model fields.

        The ABN/ACN custom transforms store metadata in source_data under
        __transform_comments and __transform_flags. We move these to the
        proper MigrationRecord fields for cleaner reporting.
        """
        transform_comments = record.source_data.pop("__transform_comments", {})
        for field_name, comments in transform_comments.items():
            for comment in comments:
                record.add_field_comment(field_name, comment)
                # Also audit each transform outcome
                self._audit(
                    record_id=record.source_id,
                    field=field_name,
                    action="transform",
                    rule="abn_acn_transform",
                    comment=comment,
                )

        transform_flags = record.source_data.pop("__transform_flags", {})
        for field_name, flag in transform_flags.items():
            if flag:
                record.set_field_flag(field_name, flag)
                self._audit(
                    record_id=record.source_id,
                    field=field_name,
                    action="flag",
                    rule=flag,
                    comment=f"Field {field_name} flagged: {flag}",
                )

        # Audit null assignments (AC02 requirement)
        for mapping in self.config.field_mappings:
            tgt_field = mapping.destination_field
            if tgt_field in record.transformed_data:
                if record.transformed_data[tgt_field] is None:
                    self._audit(
                        record_id=record.source_id,
                        field=tgt_field,
                        action="null_assign",
                        source_value=str(record.source_data.get(mapping.source_field, "")),
                        target_value="NULL",
                        rule="transformation",
                        comment=f"Null assigned to {tgt_field} due to rule conditions",
                    )

    # ─── AUDIT LOG ───────────────────────────────────────────────

    def _audit(
        self,
        record_id: str = "",
        field: str = "",
        action: str = "",
        source_value: str = "",
        target_value: str = "",
        rule: str = "",
        comment: str = "",
    ) -> None:
        """Add an entry to the audit log (AC03)."""
        entry = AuditEntry(
            record_id=record_id,
            field=field,
            action=action,
            source_value=str(source_value),
            target_value=str(target_value),
            rule=rule,
            comment=comment,
        )
        self._audit_log.append(entry.to_dict())

    # ─── PHASE 3: REPORTS ────────────────────────────────────────

    def _generate_reports(
        self,
        records: list[MigrationRecord],
        result: MigrationResult,
        object_name: str,
    ) -> None:
        """Generate all output reports (AC01, AC02, AC03)."""
        if not records:
            logger.info("No records to report on")
            return

        # 1. Migration CSV with per-field comments (AC01, AC02)
        csv_path = generate_migration_csv(
            records, self.config, self.output_dir, object_name
        )
        result.output_files.append(str(csv_path))
        logger.info(f"Migration report:       {csv_path}")

        # 2. Reconciliation report — source vs target field comparison (AC03)
        recon_path = generate_reconciliation_csv(
            records, self.config, self.output_dir, object_name
        )
        result.output_files.append(str(recon_path))
        logger.info(f"Reconciliation report:  {recon_path}")

        # 3. Audit log — field-level actions (AC03)
        if self._audit_log:
            audit_path = generate_audit_csv(
                self._audit_log, self.output_dir, object_name
            )
            result.output_files.append(str(audit_path))
            logger.info(f"Audit log:              {audit_path}")

        # 4. Summary (AC03)
        logger.info(f"\n{'='*60}")
        logger.info(f"Migration Summary for {object_name}")
        logger.info(f"{'='*60}")
        logger.info(f"  Total records:  {result.total_records}")
        logger.info(f"  Successful:     {result.successful}")
        logger.info(f"  Flagged:        {result.flagged} (within successful)")
        logger.info(f"  Failed:         {result.failed}")
        logger.info(f"  Skipped:        {result.skipped}")
        logger.info(f"  Output files:   {len(result.output_files)}")
        logger.info(f"{'='*60}\n")
