"""Migration orchestrator — coordinates the full ETL pipeline."""

from __future__ import annotations

import logging
from typing import Any

from sf_migration.config import MigrationSettings
from sf_migration.connectors.salesforce_client import SalesforceClient
from sf_migration.engines.transformer import TransformationEngine
from sf_migration.engines.validator import ValidationEngine
from sf_migration.models import (
    FieldMapping,
    MigrationConfig,
    MigrationRecord,
    MigrationResult,
    ValidationRule,
    TransformRule,
)
from sf_migration.utils.logger import (
    export_error_report,
    export_id_mapping,
    print_summary,
)

logger = logging.getLogger(__name__)


class MigrationOrchestrator:
    """Coordinates extraction, transformation, validation, and loading."""

    def __init__(
        self,
        config: MigrationConfig,
        settings: MigrationSettings,
    ) -> None:
        self.config = config
        self.settings = settings
        self.transformer = TransformationEngine()
        self.validator = ValidationEngine()
        self.source_client = SalesforceClient(settings.source, label="source")
        self.dest_client = SalesforceClient(settings.destination, label="destination")
        self._global_id_map: dict[str, str] = {}  # cross-object ID mapping

    def run(self) -> dict[str, MigrationResult]:
        """Execute the full migration pipeline.

        Returns a dict of object_name -> MigrationResult.
        """
        results: dict[str, MigrationResult] = {}

        if not self.settings.dry_run:
            logger.info("Connecting to Salesforce environments...")
            self.source_client.connect()
            self.dest_client.connect()
        else:
            logger.info("DRY RUN mode — skipping Salesforce connections")

        # Determine migration order
        object_pairs = self._ordered_pairs()
        logger.info(f"Migration order: {[f'{s}->{d}' for s, d in object_pairs]}")

        for source_obj, dest_obj in object_pairs:
            logger.info(f"\n{'='*60}")
            logger.info(f"Migrating: {source_obj} -> {dest_obj}")
            logger.info(f"{'='*60}")

            result = self._migrate_object(source_obj, dest_obj)
            results[dest_obj] = result
            print_summary(result, dest_obj)

            if result.failed > 0 and not self.settings.continue_on_error:
                logger.error(
                    f"Stopping migration due to errors in {dest_obj} "
                    f"(continue_on_error=False)"
                )
                break

        return results

    def _ordered_pairs(self) -> list[tuple[str, str]]:
        """Get object pairs in the configured order."""
        pairs = self.config.object_pairs
        if not self.settings.object_order:
            return pairs

        ordered = []
        pair_map = {src: (src, dst) for src, dst in pairs}
        for obj_name in self.settings.object_order:
            if obj_name in pair_map:
                ordered.append(pair_map.pop(obj_name))
        # Append any remaining pairs not in the explicit order
        ordered.extend(pair_map.values())
        return ordered

    def _get_mappings_for_object(
        self, source_obj: str, dest_obj: str
    ) -> list[FieldMapping]:
        return [
            m
            for m in self.config.field_mappings
            if m.source_object == source_obj and m.destination_object == dest_obj
        ]

    def _get_validations_for_object(self, dest_obj: str) -> list[ValidationRule]:
        return [r for r in self.config.validation_rules if r.object_name == dest_obj]

    def _get_transforms_for_object(
        self, source_obj: str, dest_obj: str
    ) -> list[TransformRule]:
        return [
            r
            for r in self.config.transform_rules
            if r.source_object == source_obj and r.destination_object == dest_obj
        ]

    def _migrate_object(
        self, source_obj: str, dest_obj: str
    ) -> MigrationResult:
        """Migrate all records for a single object pair."""
        result = MigrationResult()
        mappings = self._get_mappings_for_object(source_obj, dest_obj)
        validations = self._get_validations_for_object(dest_obj)
        transforms = self._get_transforms_for_object(source_obj, dest_obj)

        if not mappings:
            logger.warning(f"No field mappings found for {source_obj} -> {dest_obj}")
            return result

        # --- EXTRACT ---
        source_fields = list({m.source_field for m in mappings})
        # Also include fields referenced by transform rules
        for tr in transforms:
            source_fields.extend(tr.source_fields)
        source_fields = list(set(source_fields))

        if not self.settings.dry_run:
            # Always include Id for tracking
            if "Id" not in source_fields:
                source_fields.insert(0, "Id")
            source_records = self.source_client.query_all_fields(
                source_obj, source_fields
            )
        else:
            logger.info(f"DRY RUN: Would query {source_obj} fields: {source_fields}")
            source_records = []

        result.total_records = len(source_records)
        logger.info(f"Extracted {result.total_records} records from {source_obj}")

        # --- TRANSFORM & VALIDATE ---
        migration_records: list[MigrationRecord] = []
        self.validator.reset_uniqueness_tracking()

        for src_data in source_records:
            record = MigrationRecord(
                source_id=src_data.get("Id", ""),
                source_object=source_obj,
                source_data=src_data,
                destination_object=dest_obj,
            )

            # Replace any reference IDs with new destination IDs
            self._remap_references(record)

            # Transform
            self.transformer.transform_record(record, mappings, transforms)

            # Validate (only if transform succeeded)
            if record.status != "failed":
                self.validator.validate_record(record, validations)

            migration_records.append(record)

        # --- LOAD ---
        valid_records = [r for r in migration_records if r.status == "validated"]
        failed_records = [r for r in migration_records if r.status == "failed"]

        logger.info(
            f"Transform/Validate complete: {len(valid_records)} valid, "
            f"{len(failed_records)} failed"
        )

        if valid_records and not self.settings.dry_run:
            self._load_records(dest_obj, valid_records, result)
        elif self.settings.dry_run:
            logger.info(f"DRY RUN: Would insert {len(valid_records)} records into {dest_obj}")
            result.successful = len(valid_records)

        result.failed = len(failed_records)
        result.skipped = result.total_records - len(valid_records) - len(failed_records)

        # Export error reports
        if failed_records and self.settings.export_errors:
            err_file = export_error_report(
                migration_records, self.settings.log_dir, dest_obj
            )
            if err_file:
                logger.info(f"Error report: {err_file}")

        # Export ID mapping
        if result.id_mapping:
            id_file = export_id_mapping(
                result.id_mapping, self.settings.log_dir, dest_obj
            )
            logger.info(f"ID mapping: {id_file}")

        # Collect error samples for the result
        for rec in failed_records[:50]:
            result.errors.append({
                "source_id": rec.source_id,
                "errors": rec.errors,
                "warnings": rec.warnings,
            })

        return result

    def _load_records(
        self,
        dest_obj: str,
        records: list[MigrationRecord],
        result: MigrationResult,
    ) -> None:
        """Load validated records into the destination org."""
        batch_data = [r.transformed_data for r in records]
        batch_size = self.settings.batch_size

        if self.settings.upsert_external_id_field:
            api_results = self.dest_client.upsert_records(
                dest_obj,
                batch_data,
                self.settings.upsert_external_id_field,
                batch_size,
            )
        else:
            api_results = self.dest_client.insert_records(
                dest_obj, batch_data, batch_size
            )

        # Process results
        for i, api_result in enumerate(api_results):
            if i >= len(records):
                break
            record = records[i]
            if isinstance(api_result, dict):
                success = api_result.get("success", api_result.get("Success", False))
                new_id = api_result.get("id", api_result.get("Id", ""))
            else:
                success = getattr(api_result, "success", False)
                new_id = getattr(api_result, "id", "")

            if success:
                record.destination_id = new_id
                record.status = "migrated"
                result.successful += 1
                if record.source_id:
                    result.id_mapping[record.source_id] = new_id
                    self._global_id_map[record.source_id] = new_id
            else:
                record.status = "failed"
                errors = api_result.get("errors", []) if isinstance(api_result, dict) else []
                error_msgs = [str(e) for e in errors]
                record.errors.extend(error_msgs)
                result.failed += 1
                result.errors.append({
                    "source_id": record.source_id,
                    "errors": error_msgs,
                })

    def _remap_references(self, record: MigrationRecord) -> None:
        """Replace source reference IDs with destination IDs (for lookups/master-detail)."""
        for field, value in record.source_data.items():
            if (
                isinstance(value, str)
                and value in self._global_id_map
                and field != "Id"
            ):
                old_val = value
                record.source_data[field] = self._global_id_map[value]
                logger.debug(
                    f"Remapped {field}: {old_val} -> {self._global_id_map[old_val]}"
                )


def run_migration(
    excel_path: str,
    settings: MigrationSettings | None = None,
    config_path: str | None = None,
) -> dict[str, MigrationResult]:
    """High-level entry point to run a migration from an Excel spec."""
    from sf_migration.parsers.excel_parser import parse_excel

    # Load settings
    if settings is None:
        if config_path:
            settings = MigrationSettings.from_file(config_path)
        else:
            settings = MigrationSettings.from_env()

    # Parse Excel
    config = parse_excel(excel_path)

    # Run
    orchestrator = MigrationOrchestrator(config, settings)
    return orchestrator.run()
