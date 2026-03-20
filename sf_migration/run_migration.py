"""End-to-end Account migration runner.

This script demonstrates the complete migration workflow:
1. Load configuration (JSON file or environment variables)
2. Optionally download Excel mapping from Salesforce ContentVersion
3. Parse Excel mapping, validation, and transformation rules
4. Connect to source Salesforce org
5. Initialize ABR client for ABN/ACN validation
6. Run the batch migration pipeline
7. Generate CSV output with per-field failure comments
8. Generate reconciliation and audit reports
9. Print summary

Usage:
    python -m sf_migration.run_migration --config config.json
    python -m sf_migration.run_migration --config config.json --dry-run
    python -m sf_migration.run_migration --config config.json --object Contact
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from sf_migration.config import MigrationSettings
from sf_migration.utils.logger import setup_logging


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Salesforce data migration with ABN/ACN validation"
    )
    parser.add_argument("--config", "-c", required=True, help="JSON config file path")
    parser.add_argument("--excel-file", "-e", help="Local Excel mapping file (overrides ContentVersion)")
    parser.add_argument("--object", default=None, help="SObject API name (overrides config)")
    parser.add_argument("--where", default=None, help="SOQL WHERE clause (overrides config)")
    parser.add_argument("--dry-run", action="store_true", help="Validate only, no SF connection")
    parser.add_argument("--force", action="store_true", help="Force re-run, skip idempotency")
    parser.add_argument("--batch-size", type=int, default=None, help="Override batch size")
    parser.add_argument("--output-dir", default=None, help="Override output directory")
    parser.add_argument("--verbose", "-v", action="store_true", help="Debug logging")
    args = parser.parse_args()

    # ─── STEP 1: LOAD CONFIGURATION ─────────────────────────────
    settings = MigrationSettings.from_file(args.config)

    level = logging.DEBUG if args.verbose else logging.INFO
    setup_logging(settings.log_dir, level)
    logger = logging.getLogger(__name__)

    logger.info("=" * 60)
    logger.info("Salesforce Data Migration — Blue → Green")
    logger.info("=" * 60)

    if args.dry_run:
        settings.dry_run = True
    if args.batch_size:
        settings.batch_size = args.batch_size

    object_name = args.object or settings.batch_migration.object_name
    where_clause = args.where or settings.batch_migration.where_clause
    output_dir = args.output_dir or settings.batch_migration.output_dir
    force = args.force or settings.batch_migration.force_rerun
    idempotency_field = settings.batch_migration.idempotency_field or None

    logger.info(f"Object:          {object_name}")
    logger.info(f"WHERE clause:    {where_clause or '(none)'}")
    logger.info(f"Dry run:         {settings.dry_run}")
    logger.info(f"Batch size:      {settings.batch_size}")
    logger.info(f"Output dir:      {output_dir}")

    # ─── STEP 2: RESOLVE EXCEL FILE ─────────────────────────────
    excel_path = args.excel_file
    if not excel_path:
        # Try ContentVersion config
        cv = settings.content_version
        if cv.title or cv.content_version_id:
            logger.info("Downloading Excel from Salesforce ContentVersion...")
            from sf_migration.connectors.content_version_loader import ContentVersionLoader
            from sf_migration.connectors.salesforce_client import SalesforceClient

            sf_source = SalesforceClient(settings.source, label="source")
            sf_source.connect()
            loader = ContentVersionLoader(sf_source)
            tmp_path = loader.download_to_temp(
                title=cv.title or None,
                content_version_id=cv.content_version_id or None,
                file_extension=cv.file_extension,
            )
            excel_path = str(tmp_path)
            logger.info(f"Downloaded Excel to: {excel_path}")
        else:
            logger.error(
                "No Excel file specified. Provide --excel-file or configure "
                "content_version.title in config.json"
            )
            return 1

    logger.info(f"Excel mapping:   {excel_path}")

    # ─── STEP 3: PARSE EXCEL ────────────────────────────────────
    from sf_migration.parsers.excel_parser import parse_excel

    migration_config = parse_excel(excel_path)
    logger.info(
        f"Parsed:          {len(migration_config.field_mappings)} mappings, "
        f"{len(migration_config.validation_rules)} validations, "
        f"{len(migration_config.transform_rules)} transforms"
    )

    # ─── STEP 4: CONNECT TO SALESFORCE ───────────────────────────
    from sf_migration.connectors.salesforce_client import SalesforceClient as SFClient

    sf_client = SFClient(settings.source, label="source")
    if not settings.dry_run:
        logger.info("Connecting to source Salesforce org...")
        sf_client.connect()
    else:
        logger.info("DRY RUN — skipping Salesforce connection")

    # ─── STEP 5: INITIALIZE ABR CLIENT ───────────────────────────
    abr_client = None
    if settings.abr.guid:
        from sf_migration.connectors.abr_client import ABRClient

        abr_client = ABRClient(
            guid=settings.abr.guid,
            timeout=settings.abr.timeout_seconds,
            max_retries=settings.abr.max_retries,
        )
        logger.info("ABR client initialized (GUID configured)")
    else:
        logger.warning(
            "No ABR GUID configured — ABN/ACN ABR lookups will be skipped. "
            "Set abr.guid in config.json or ABR_GUID environment variable."
        )

    # ─── STEP 6: RUN BATCH MIGRATION ────────────────────────────
    from sf_migration.engines.batch_runner import MigrationBatchRunner

    runner = MigrationBatchRunner(
        sf_client=sf_client,
        config=migration_config,
        abr_client=abr_client,
        batch_size=settings.batch_size,
        output_dir=output_dir,
        dry_run=settings.dry_run,
        idempotency_field=idempotency_field,
        force_rerun=force,
        where_clause=where_clause,
    )

    result = runner.run(object_name)

    # ─── STEP 7: FINAL SUMMARY ──────────────────────────────────
    logger.info("=" * 60)
    logger.info("MIGRATION COMPLETE")
    logger.info("=" * 60)
    logger.info(f"  Total:      {result.total_records}")
    logger.info(f"  Successful: {result.successful} ({result.flagged} flagged)")
    logger.info(f"  Failed:     {result.failed}")
    logger.info(f"  Skipped:    {result.skipped}")

    if result.output_files:
        logger.info(f"\nOutput files ({len(result.output_files)}):")
        for f in result.output_files:
            logger.info(f"  → {f}")

    if result.failed > 0:
        logger.warning(f"\n{result.failed} records failed — review the migration report CSV")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
