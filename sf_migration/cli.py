"""CLI entry point for the Salesforce migration utility."""

from __future__ import annotations

import logging
import sys

import click

from sf_migration.config import MigrationSettings
from sf_migration.orchestrator import run_migration
from sf_migration.utils.logger import setup_logging


@click.group()
@click.version_option(version="1.0.0")
def cli() -> None:
    """Salesforce Data Migration Utility.

    Migrate data between Salesforce environments using an Excel specification
    that defines field mappings, validation rules, and transformation rules.
    """


@cli.command()
@click.argument("excel_file", type=click.Path(exists=True))
@click.option("--config", "-c", type=click.Path(exists=True), help="JSON config file")
@click.option("--dry-run", is_flag=True, help="Validate without inserting data")
@click.option("--batch-size", type=int, default=200, help="Records per batch")
@click.option("--log-dir", default="migration_logs", help="Log output directory")
@click.option("--continue-on-error", is_flag=True, default=True, help="Continue on object errors")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def migrate(
    excel_file: str,
    config: str | None,
    dry_run: bool,
    batch_size: int,
    log_dir: str,
    continue_on_error: bool,
    verbose: bool,
) -> None:
    """Run data migration from Excel specification.

    EXCEL_FILE: Path to the Excel file with migration mappings.
    """
    level = logging.DEBUG if verbose else logging.INFO
    setup_logging(log_dir, level)
    logger = logging.getLogger(__name__)

    logger.info(f"Starting migration from: {excel_file}")

    # Build settings
    if config:
        settings = MigrationSettings.from_file(config)
    else:
        settings = MigrationSettings.from_env()

    settings.dry_run = dry_run
    settings.batch_size = batch_size
    settings.log_dir = log_dir
    settings.continue_on_error = continue_on_error

    try:
        results = run_migration(excel_file, settings=settings)

        total_success = sum(r.successful for r in results.values())
        total_failed = sum(r.failed for r in results.values())
        total_records = sum(r.total_records for r in results.values())

        logger.info(f"\nOverall: {total_success}/{total_records} migrated, {total_failed} failed")

        if total_failed > 0:
            logger.warning(f"Check {log_dir}/ for error reports")
            sys.exit(1)
    except Exception as e:
        logger.error(f"Migration failed: {e}", exc_info=True)
        sys.exit(2)


@cli.command()
@click.argument("excel_file", type=click.Path(exists=True))
def validate(excel_file: str) -> None:
    """Validate an Excel migration spec without running the migration."""
    setup_logging()
    logger = logging.getLogger(__name__)

    from sf_migration.parsers.excel_parser import parse_excel

    try:
        config = parse_excel(excel_file)
        logger.info(f"Field mappings:       {len(config.field_mappings)}")
        logger.info(f"Validation rules:     {len(config.validation_rules)}")
        logger.info(f"Transformation rules: {len(config.transform_rules)}")
        logger.info(f"Source objects:        {config.source_objects}")
        logger.info(f"Destination objects:   {config.destination_objects}")
        logger.info("Validation passed!")
    except Exception as e:
        logger.error(f"Validation failed: {e}", exc_info=True)
        sys.exit(1)


@cli.command("batch-migrate")
@click.option("--config", "-c", type=click.Path(exists=True), help="JSON config file")
@click.option("--object", "object_name", required=True, help="SObject API name (e.g., Account)")
@click.option("--content-version-title", help="Title of Excel file in ContentVersion")
@click.option("--content-version-id", help="ContentVersion Id to download")
@click.option("--excel-file", type=click.Path(exists=True), help="Local Excel file path")
@click.option("--where", "where_clause", default="", help="SOQL WHERE clause for source records")
@click.option("--abr-guid", envvar="ABR_GUID", help="ABR API GUID (or set ABR_GUID env var)")
@click.option("--batch-size", type=int, default=200, help="Records per batch")
@click.option("--output-dir", default="migration_output", help="Output directory for reports")
@click.option("--dry-run", is_flag=True, help="Validate and generate reports without loading")
@click.option("--force", is_flag=True, help="Force re-run, ignore idempotency checks")
@click.option("--idempotency-field", help="Custom field for hash-based idempotency")
@click.option("--log-dir", default="migration_logs", help="Log output directory")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def batch_migrate(
    config: str | None,
    object_name: str,
    content_version_title: str | None,
    content_version_id: str | None,
    excel_file: str | None,
    where_clause: str,
    abr_guid: str | None,
    batch_size: int,
    output_dir: str,
    dry_run: bool,
    force: bool,
    idempotency_field: str | None,
    log_dir: str,
    verbose: bool,
) -> None:
    """Run batch migration with ABN/ACN support and CSV reporting.

    Reads mapping rules from an Excel file (local or from Salesforce ContentVersion),
    processes records with validation and transformation, and generates a CSV report
    with per-field failure comments.

    Supports any SObject — not limited to Account.
    """
    level = logging.DEBUG if verbose else logging.INFO
    setup_logging(log_dir, level)
    logger = logging.getLogger(__name__)

    logger.info(f"Starting batch migration for: {object_name}")

    # Build settings
    if config:
        settings = MigrationSettings.from_file(config)
    else:
        settings = MigrationSettings.from_env()

    # Resolve Excel file
    resolved_excel = excel_file
    if not resolved_excel and (content_version_title or content_version_id):
        from sf_migration.connectors.content_version_loader import ContentVersionLoader
        from sf_migration.connectors.salesforce_client import SalesforceClient

        sf = SalesforceClient(settings.source, label="source")
        sf.connect()
        loader = ContentVersionLoader(sf)
        tmp_path = loader.download_to_temp(
            title=content_version_title,
            content_version_id=content_version_id,
        )
        resolved_excel = str(tmp_path)
        logger.info(f"Downloaded Excel from ContentVersion: {resolved_excel}")

    if not resolved_excel:
        click.echo("Error: Provide --excel-file, --content-version-title, or --content-version-id")
        sys.exit(1)

    # Parse Excel
    from sf_migration.parsers.excel_parser import parse_excel

    migration_config = parse_excel(resolved_excel)

    # Set up ABR client
    abr_client = None
    if abr_guid:
        from sf_migration.connectors.abr_client import ABRClient

        abr_client = ABRClient(guid=abr_guid)
        logger.info("ABR client initialized")
    else:
        logger.info("No ABR GUID provided — ABR lookups will be skipped")

    # Set up Salesforce client
    from sf_migration.connectors.salesforce_client import SalesforceClient as SFClient

    sf_client = SFClient(settings.source, label="source")
    if not dry_run:
        sf_client.connect()

    # Run batch
    from sf_migration.engines.batch_runner import MigrationBatchRunner

    runner = MigrationBatchRunner(
        sf_client=sf_client,
        config=migration_config,
        abr_client=abr_client,
        batch_size=batch_size,
        output_dir=output_dir,
        dry_run=dry_run,
        idempotency_field=idempotency_field,
        force_rerun=force,
        where_clause=where_clause,
    )

    try:
        result = runner.run(object_name)
        logger.info(
            f"\nBatch migration complete: "
            f"{result.successful}/{result.total_records} successful, "
            f"{result.failed} failed, {result.skipped} skipped"
        )
        if result.failed > 0:
            logger.warning(f"Check {output_dir}/ for CSV report with failure details")
            sys.exit(1)
    except Exception as e:
        logger.error(f"Batch migration failed: {e}", exc_info=True)
        sys.exit(2)


@cli.command()
@click.argument("output_file", type=click.Path(), default="migration_template.xlsx")
def template(output_file: str) -> None:
    """Generate a generic sample Excel template."""
    from sf_migration.parsers.template_generator import generate_template

    generate_template(output_file)
    click.echo(f"Template generated: {output_file}")


@cli.command("account-template")
@click.argument("output_file", type=click.Path(), default="account_migration_template.xlsx")
def account_template(output_file: str) -> None:
    """Generate an Account migration Excel template with ABN/ACN rules.

    Creates a pre-configured Excel workbook with:
    - ABN/ACN field mappings using custom ABR transforms
    - ABN modulus 89 and ACN checksum validation rules
    - Standard Account field mappings
    - Reference sheet with ABN/ACN validation and transform logic
    """
    from sf_migration.parsers.account_template import generate_account_template

    generate_account_template(output_file)
    click.echo(f"Account migration template generated: {output_file}")
    click.echo("Sheets: Field Mappings | Validation Rules | Transformation Rules | Reference")


@cli.command("run")
@click.option("--config", "-c", required=True, type=click.Path(exists=True), help="JSON config file")
@click.option("--excel-file", "-e", type=click.Path(exists=True), help="Local Excel mapping file")
@click.option("--object", "object_name", help="SObject API name (overrides config)")
@click.option("--where", "where_clause", help="SOQL WHERE clause (overrides config)")
@click.option("--dry-run", is_flag=True, help="Validate only, no SF connection")
@click.option("--force", is_flag=True, help="Force re-run, skip idempotency")
@click.option("--batch-size", type=int, help="Override batch size from config")
@click.option("--output-dir", help="Override output directory from config")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def run_cmd(
    config: str,
    excel_file: str | None,
    object_name: str | None,
    where_clause: str | None,
    dry_run: bool,
    force: bool,
    batch_size: int | None,
    output_dir: str | None,
    verbose: bool,
) -> None:
    """Run end-to-end migration using config file (recommended).

    This is the primary command for running migrations. It reads all settings
    from the JSON config file and supports ContentVersion Excel download,
    ABR integration, and full CSV reporting.

    Example:
        sf-migrate run --config config.json --dry-run
        sf-migrate run --config config.json --object Account --where "Type='Customer'"
    """
    from sf_migration.run_migration import main as run_main

    # Build sys.argv for the argparse-based runner
    argv = ["--config", config]
    if excel_file:
        argv.extend(["--excel-file", excel_file])
    if object_name:
        argv.extend(["--object", object_name])
    if where_clause:
        argv.extend(["--where", where_clause])
    if dry_run:
        argv.append("--dry-run")
    if force:
        argv.append("--force")
    if batch_size:
        argv.extend(["--batch-size", str(batch_size)])
    if output_dir:
        argv.extend(["--output-dir", output_dir])
    if verbose:
        argv.append("--verbose")

    import sys as _sys
    original_argv = _sys.argv
    _sys.argv = ["sf-migrate-run"] + argv
    try:
        exit_code = run_main()
        if exit_code:
            _sys.exit(exit_code)
    finally:
        _sys.argv = original_argv


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
