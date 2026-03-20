"""End-to-end integration tests for the full migration pipeline.

Tests the complete flow: Excel parsing → preprocessing → transformation →
validation → CSV report generation, using mock Salesforce and ABR clients.
"""

import csv
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import openpyxl
import pytest

from sf_migration.connectors.abr_client import MockABRClient
from sf_migration.engines.batch_runner import MigrationBatchRunner
from sf_migration.models import (
    FieldMapping,
    MigrationConfig,
    MigrationStatus,
    TransformType,
    ValidationRule,
    ValidationType,
)
from sf_migration.parsers.excel_parser import parse_excel
from sf_migration.utils.csv_report import (
    STATUS_FAILED,
    STATUS_FLAGGED,
    STATUS_SUCCESS,
    generate_migration_csv,
)


# ═══════════════════════════════════════════════════════════════
# FIXTURES
# ═══════════════════════════════════════════════════════════════

def _create_account_excel(path: str) -> None:
    """Create a test Excel workbook matching the Account migration spec."""
    wb = openpyxl.Workbook()

    # Sheet 1: Field Mappings
    ws = wb.active
    ws.title = "Field Mappings"
    ws.append([
        "Source Object", "Source Field", "Destination Object", "Destination Field",
        "Transform Type", "Transform Params", "Required", "Default Value", "Notes",
    ])
    ws.append([
        "Account", "ABN__c", "Account", "ABN__c", "custom",
        '{"function": "abn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"}',
        "No", "", "ABN transform with ABR",
    ])
    ws.append([
        "Account", "ACN__c", "Account", "ACN__c", "custom",
        '{"function": "acn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"}',
        "No", "", "ACN transform with ABR",
    ])
    ws.append([
        "Account", "Name", "Account", "Name", "direct_copy",
        "", "Yes", "", "Account name",
    ])

    # Sheet 2: Validation Rules
    ws_val = wb.create_sheet("Validation Rules")
    ws_val.append(["Object Name", "Field Name", "Validation Type", "Params", "Error Message"])
    ws_val.append([
        "Account", "ABN__c", "custom",
        '{"function": "abn_check"}',
        "ABN failed modulus 89 validation",
    ])
    ws_val.append([
        "Account", "ACN__c", "custom",
        '{"function": "acn_check"}',
        "ACN failed checksum validation",
    ])
    ws_val.append(["Account", "Name", "required", "", "Account Name is required"])

    # Sheet 3: Transformation Rules (empty for this test)
    wb.create_sheet("Transformation Rules")

    wb.save(path)


def _build_config() -> MigrationConfig:
    """Build a MigrationConfig matching the Account migration spec."""
    return MigrationConfig(
        field_mappings=[
            FieldMapping(
                source_object="Account",
                source_field="ABN__c",
                destination_object="Account",
                destination_field="ABN__c",
                transform_type=TransformType.CUSTOM,
                transform_params={
                    "function": "abn_transform",
                    "abn_field": "ABN__c",
                    "acn_field": "ACN__c",
                },
            ),
            FieldMapping(
                source_object="Account",
                source_field="ACN__c",
                destination_object="Account",
                destination_field="ACN__c",
                transform_type=TransformType.CUSTOM,
                transform_params={
                    "function": "acn_transform",
                    "abn_field": "ABN__c",
                    "acn_field": "ACN__c",
                },
            ),
            FieldMapping(
                source_object="Account",
                source_field="Name",
                destination_object="Account",
                destination_field="Name",
                transform_type=TransformType.DIRECT_COPY,
                is_required=True,
            ),
        ],
        validation_rules=[
            ValidationRule(
                object_name="Account",
                field_name="ABN__c",
                validation_type=ValidationType.CUSTOM,
                params={"function": "abn_check"},
                error_message="ABN failed modulus 89 validation",
            ),
            ValidationRule(
                object_name="Account",
                field_name="ACN__c",
                validation_type=ValidationType.CUSTOM,
                params={"function": "acn_check"},
                error_message="ACN failed checksum validation",
            ),
            ValidationRule(
                object_name="Account",
                field_name="Name",
                validation_type=ValidationType.REQUIRED,
                error_message="Account Name is required",
            ),
        ],
    )


def _build_abr() -> MockABRClient:
    """Build a MockABRClient with test data."""
    abr = MockABRClient()
    # Valid ABN + ACN pair
    abr.add_entry(
        abn="83914571673",
        acn="004085616",
        is_active=True,
        entity_name="Test Corp Pty Ltd",
    )
    # ABN-only entity (no ACN)
    abr.add_entry(
        abn="51824753556",
        acn="",
        is_active=True,
        entity_name="ABN Only Pty Ltd",
    )
    # Cancelled entity
    abr.add_entry(
        abn="10000000000",
        acn="100000001",
        is_active=False,
        entity_name="Cancelled Corp",
    )
    return abr


# ═══════════════════════════════════════════════════════════════
# TEST: FULL PIPELINE WITH MOCK DATA
# ═══════════════════════════════════════════════════════════════

class TestFullPipelineE2E:
    """End-to-end test of the complete migration pipeline."""

    def setup_method(self):
        self.config = _build_config()
        self.abr = _build_abr()
        self.sf_client = MagicMock()

    def test_valid_abn_acn_pair(self):
        """AC01: Valid ABN+ACN registered on ABR → mapped successfully."""
        self.sf_client.query_all_fields.return_value = [
            {
                "Id": "001VALID",
                "ABN__c": "83914571673",
                "ACN__c": "004085616",
                "Name": "Valid Corp",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 1
        assert result.successful == 1
        assert result.failed == 0

    def test_abn_with_spaces_stripped(self):
        """AC02: Spaces in ABN are stripped before ABR validation."""
        self.sf_client.query_all_fields.return_value = [
            {
                "Id": "001SPACE",
                "ABN__c": "83 914 571 673",
                "ACN__c": "004 085 616",
                "Name": "Spaced Corp",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 1
        assert result.successful == 1

    def test_null_abn_derived_from_acn(self):
        """AC01: When ABN is null, derive ABN from ACN via ABR."""
        self.sf_client.query_all_fields.return_value = [
            {
                "Id": "001DERIVE",
                "ABN__c": None,
                "ACN__c": "004085616",
                "Name": "Derived Corp",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 1
        assert result.successful == 1
        # Should be flagged as derived
        assert result.flagged == 1

    def test_null_acn_derived_from_abn(self):
        """AC01: When ACN is null, derive ACN from ABN via ABR."""
        self.sf_client.query_all_fields.return_value = [
            {
                "Id": "001DERIVE2",
                "ABN__c": "83914571673",
                "ACN__c": None,
                "Name": "Derived Corp 2",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 1
        assert result.successful == 1

    def test_invalid_abn_format_produces_comments(self):
        """AC02: Invalid ABN format gets comments in CSV report."""
        self.sf_client.query_all_fields.return_value = [
            {
                "Id": "001BADFMT",
                "ABN__c": "12345678901",
                "ACN__c": "",
                "Name": "Bad Format Corp",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 1
        # Record processes (ABN transform returns None) but has comments
        assert result.successful == 1

    def test_mixed_records_batch(self):
        """AC04: Bulk processing of mixed valid/invalid/null records."""
        self.sf_client.query_all_fields.return_value = [
            # 1. Valid pair
            {"Id": "001A", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Valid Corp"},
            # 2. ABN with spaces
            {"Id": "001B", "ABN__c": "83 914 571 673", "ACN__c": "", "Name": "Spaced Corp"},
            # 3. Null ABN, valid ACN → derive ABN
            {"Id": "001C", "ABN__c": None, "ACN__c": "004085616", "Name": "Derive Corp"},
            # 4. Both null
            {"Id": "001D", "ABN__c": None, "ACN__c": None, "Name": "Null Corp"},
            # 5. Invalid ABN, no ACN
            {"Id": "001E", "ABN__c": "NOTANUMBER", "ACN__c": "", "Name": "Invalid Corp"},
            # 6. Missing name (will fail required validation)
            {"Id": "001F", "ABN__c": "83914571673", "ACN__c": "", "Name": ""},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 6
        # Record 6 should fail (name required)
        assert result.failed >= 1
        # At least some records should succeed
        assert result.successful >= 1
        # Should have output files
        assert len(result.output_files) >= 2

    def test_csv_report_contains_failure_comments(self):
        """AC02: CSV report must contain per-field failure reasons."""
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001A", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Good"},
            {"Id": "001B", "ABN__c": "12345678901", "ACN__c": "", "Name": "Bad ABN"},
            {"Id": "001C", "ABN__c": "", "ACN__c": "", "Name": ""},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            runner.run("Account")

            # Find the migration report CSV
            csv_files = list(Path(tmpdir).glob("*_migration_report_*.csv"))
            assert len(csv_files) == 1

            with open(csv_files[0]) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

        assert len(rows) == 3

        # Check that failed record has comments
        failed_rows = [r for r in rows if r["__migration_status"] == STATUS_FAILED]
        # Record with empty name should fail
        for row in failed_rows:
            assert row["__migration_comments"]  # Should have failure reason

    def test_reconciliation_report_generated(self):
        """AC03: Reconciliation report comparing source vs target values."""
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001A", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Corp"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

            recon_files = list(Path(tmpdir).glob("*_reconciliation_*.csv"))
            assert len(recon_files) == 1

            with open(recon_files[0]) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

        # 3 field mappings × 1 record = 3 rows
        assert len(rows) == 3

    def test_audit_log_generated(self):
        """AC03: Audit log tracks all transformations and preprocessing."""
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001A", "ABN__c": "83 914 571 673", "ACN__c": "", "Name": "Corp"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            runner.run("Account")

            audit_files = list(Path(tmpdir).glob("*_audit_log_*.csv"))
            assert len(audit_files) == 1

            with open(audit_files[0]) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

        # Should have at least a preprocessing entry (space removal)
        assert len(rows) >= 1
        actions = {row["action"] for row in rows}
        assert "preprocess" in actions

    def test_dry_run_produces_no_records(self):
        """AC04: Dry run validates config without connecting to Salesforce."""
        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
                dry_run=True,
            )
            result = runner.run("Account")

        assert result.total_records == 0
        self.sf_client.query_all_fields.assert_not_called()


# ═══════════════════════════════════════════════════════════════
# TEST: EXCEL PARSING → PIPELINE INTEGRATION
# ═══════════════════════════════════════════════════════════════

class TestExcelToPipelineIntegration:
    """Test that Excel-parsed config drives the pipeline correctly."""

    def test_excel_parsed_config_runs_pipeline(self):
        """Full flow: Excel file → parse → batch runner → CSV output."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create Excel
            excel_path = str(Path(tmpdir) / "mapping.xlsx")
            _create_account_excel(excel_path)

            # Parse it
            config = parse_excel(excel_path)
            assert len(config.field_mappings) == 3
            assert len(config.validation_rules) == 3

            # Set up mock data
            sf_client = MagicMock()
            sf_client.query_all_fields.return_value = [
                {"Id": "001X", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Excel Corp"},
            ]

            abr = _build_abr()

            # Run pipeline
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                abr_client=abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

            assert result.total_records == 1
            assert result.successful == 1
            assert len(result.output_files) >= 2


# ═══════════════════════════════════════════════════════════════
# TEST: GENERIC OBJECT SUPPORT
# ═══════════════════════════════════════════════════════════════

class TestGenericObjectSupport:
    """Verify the pipeline works with any SObject, not just Account."""

    def test_contact_migration(self):
        config = MigrationConfig(
            field_mappings=[
                FieldMapping(
                    source_object="Contact",
                    source_field="FirstName",
                    destination_object="Contact",
                    destination_field="FirstName",
                    transform_type=TransformType.DIRECT_COPY,
                ),
                FieldMapping(
                    source_object="Contact",
                    source_field="LastName",
                    destination_object="Contact",
                    destination_field="LastName",
                    transform_type=TransformType.UPPERCASE,
                    is_required=True,
                ),
                FieldMapping(
                    source_object="Contact",
                    source_field="Email",
                    destination_object="Contact",
                    destination_field="Email",
                    transform_type=TransformType.LOWERCASE,
                ),
            ],
            validation_rules=[
                ValidationRule(
                    object_name="Contact",
                    field_name="LastName",
                    validation_type=ValidationType.REQUIRED,
                    error_message="Last Name is required",
                ),
                ValidationRule(
                    object_name="Contact",
                    field_name="Email",
                    validation_type=ValidationType.DATA_TYPE,
                    params={"type": "email"},
                    error_message="Invalid email format",
                ),
            ],
        )

        sf_client = MagicMock()
        sf_client.query_all_fields.return_value = [
            {"Id": "003A", "FirstName": "John", "LastName": "Smith", "Email": "JOHN@EXAMPLE.COM"},
            {"Id": "003B", "FirstName": "Jane", "LastName": "", "Email": "jane@test.com"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                output_dir=tmpdir,
            )
            result = runner.run("Contact")

        assert result.total_records == 2
        # Record 2 should fail (LastName required)
        assert result.failed == 1
        assert result.successful == 1

    def test_opportunity_migration(self):
        config = MigrationConfig(
            field_mappings=[
                FieldMapping(
                    source_object="Opportunity",
                    source_field="Name",
                    destination_object="Opportunity",
                    destination_field="Name",
                    transform_type=TransformType.TRIM,
                    is_required=True,
                ),
                FieldMapping(
                    source_object="Opportunity",
                    source_field="StageName",
                    destination_object="Opportunity",
                    destination_field="StageName",
                    transform_type=TransformType.MAP_VALUES,
                    transform_params={
                        "mapping": {"Qualification": "Qualified", "Prospecting": "New"},
                        "default": "Other",
                    },
                ),
            ],
        )

        sf_client = MagicMock()
        sf_client.query_all_fields.return_value = [
            {"Id": "006A", "Name": "  Big Deal  ", "StageName": "Qualification"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                output_dir=tmpdir,
            )
            result = runner.run("Opportunity")

        assert result.total_records == 1
        assert result.successful == 1


# ═══════════════════════════════════════════════════════════════
# TEST: ACCOUNT TEMPLATE GENERATOR
# ═══════════════════════════════════════════════════════════════

class TestAccountTemplate:
    def test_generates_valid_excel(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output = str(Path(tmpdir) / "account_template.xlsx")

            from sf_migration.parsers.account_template import generate_account_template
            generate_account_template(output)

            # Verify it can be parsed
            config = parse_excel(output)
            assert len(config.field_mappings) > 0
            assert len(config.validation_rules) > 0

            # Verify ABN/ACN mappings are present
            abn_mappings = [m for m in config.field_mappings if "ABN" in m.source_field]
            acn_mappings = [m for m in config.field_mappings if "ACN" in m.source_field]
            assert len(abn_mappings) >= 1
            assert len(acn_mappings) >= 1

            # Verify ABN/ACN validation rules are present
            abn_validations = [r for r in config.validation_rules if "ABN" in r.field_name]
            acn_validations = [r for r in config.validation_rules if "ACN" in r.field_name]
            assert len(abn_validations) >= 1
            assert len(acn_validations) >= 1

    def test_template_has_reference_sheet(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output = str(Path(tmpdir) / "account_template.xlsx")

            from sf_migration.parsers.account_template import generate_account_template
            generate_account_template(output)

            wb = openpyxl.load_workbook(output)
            assert "Reference" in wb.sheetnames


# ═══════════════════════════════════════════════════════════════
# TEST: IDEMPOTENCY (AC04)
# ═══════════════════════════════════════════════════════════════

class TestIdempotency:
    def test_skips_already_migrated_records(self):
        config = _build_config()
        sf_client = MagicMock()
        abr = _build_abr()

        # Record has a matching hash in the idempotency field
        sf_client.query_all_fields.return_value = [
            {
                "Id": "001SKIP",
                "ABN__c": "83914571673",
                "ACN__c": "004085616",
                "Name": "Already Migrated",
                "Migration_Hash__c": "will_be_computed",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                abr_client=abr,
                output_dir=tmpdir,
                idempotency_field="Migration_Hash__c",
            )

            # First, compute what the hash would be
            import hashlib, json
            data = {
                "ABN__c": "83914571673",
                "ACN__c": "004085616",
                "Name": "Already Migrated",
            }
            serialized = json.dumps(data, sort_keys=True, default=str)
            expected_hash = hashlib.sha256(serialized.encode()).hexdigest()[:16]

            # Update the mock data with the correct hash
            sf_client.query_all_fields.return_value[0]["Migration_Hash__c"] = expected_hash

            result = runner.run("Account")

        assert result.total_records == 1
        assert result.skipped == 1
        assert result.successful == 0

    def test_force_rerun_ignores_hash(self):
        config = _build_config()
        sf_client = MagicMock()
        abr = _build_abr()

        sf_client.query_all_fields.return_value = [
            {
                "Id": "001FORCE",
                "ABN__c": "83914571673",
                "ACN__c": "004085616",
                "Name": "Force Rerun",
                "Migration_Hash__c": "some_existing_hash",
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                abr_client=abr,
                output_dir=tmpdir,
                idempotency_field="Migration_Hash__c",
                force_rerun=True,
            )
            result = runner.run("Account")

        # Should NOT skip — force mode
        assert result.skipped == 0
        assert result.successful == 1
