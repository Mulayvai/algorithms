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


@cli.command()
@click.argument("output_file", type=click.Path(), default="migration_template.xlsx")
def template(output_file: str) -> None:
    """Generate a sample Excel template."""
    from sf_migration.parsers.template_generator import generate_template

    generate_template(output_file)
    click.echo(f"Template generated: {output_file}")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
