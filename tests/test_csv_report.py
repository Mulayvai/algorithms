"""Tests for CSV report generation."""

import csv
import tempfile
from pathlib import Path

import pytest

from sf_migration.models import FieldMapping, MigrationConfig, MigrationRecord
from sf_migration.utils.csv_report import (
    generate_migration_csv,
    generate_reconciliation_csv,
    generate_audit_csv,
    STATUS_SUCCESS,
    STATUS_FAILED,
    STATUS_FLAGGED,
)


def _make_config():
    return MigrationConfig(
        field_mappings=[
            FieldMapping(
                source_object="Account",
                source_field="ABN__c",
                destination_object="Account",
                destination_field="ABN__c",
            ),
            FieldMapping(
                source_object="Account",
                source_field="ACN__c",
                destination_object="Account",
                destination_field="ACN__c",
            ),
            FieldMapping(
                source_object="Account",
                source_field="Name",
                destination_object="Account",
                destination_field="Name",
            ),
        ],
    )


def _make_records():
    success_rec = MigrationRecord(
        source_id="001ABC",
        source_object="Account",
        source_data={"Id": "001ABC", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Corp A"},
        destination_object="Account",
        transformed_data={"ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Corp A"},
        status="validated",
    )

    failed_rec = MigrationRecord(
        source_id="001DEF",
        source_object="Account",
        source_data={"Id": "001DEF", "ABN__c": "invalid", "ACN__c": "", "Name": "Corp B"},
        destination_object="Account",
        transformed_data={},
        status="failed",
        errors=["ABN: Failed modulus 89 check"],
    )

    return [success_rec, failed_rec]


class TestMigrationCSV:
    def test_generates_csv_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_migration_csv(records, config, tmpdir, "Account")
            assert path.exists()
            assert path.suffix == ".csv"

    def test_csv_has_correct_headers(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_migration_csv(records, config, tmpdir, "Account")

            with open(path) as f:
                reader = csv.reader(f)
                headers = next(reader)

            assert "__record_id" in headers
            assert "Source_ABN__c" in headers
            assert "Target_ABN__c" in headers
            assert "__migration_status" in headers
            assert "__migration_comments" in headers

    def test_csv_has_correct_row_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_migration_csv(records, config, tmpdir, "Account")

            with open(path) as f:
                reader = csv.reader(f)
                rows = list(reader)

            # 1 header + 2 data rows
            assert len(rows) == 3

    def test_failed_record_has_comments(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_migration_csv(records, config, tmpdir, "Account")

            with open(path) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            failed_row = [r for r in rows if r["__migration_status"] == STATUS_FAILED]
            assert len(failed_row) == 1
            assert "modulus 89" in failed_row[0]["__migration_comments"]

    def test_flagged_record_status(self):
        """Records with field_flags should get FLAGGED status."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            flagged_rec = MigrationRecord(
                source_id="001FLAG",
                source_object="Account",
                source_data={"Id": "001FLAG", "ABN__c": "83914571673", "ACN__c": "", "Name": "Flagged"},
                destination_object="Account",
                transformed_data={"ABN__c": "83914571673", "ACN__c": None, "Name": "Flagged"},
                status="validated",
            )
            flagged_rec.set_field_flag("ABN", "ABR_NOT_REGISTERED")
            flagged_rec.add_field_comment("ABN", "Not registered on ABR")

            path = generate_migration_csv([flagged_rec], config, tmpdir, "Account")

            with open(path) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert len(rows) == 1
            assert rows[0]["__migration_status"] == STATUS_FLAGGED
            assert "ABR_NOT_REGISTERED" in rows[0]["__migration_flags"]
            assert "Not registered" in rows[0]["__migration_comments"]


class TestReconciliationCSV:
    def test_generates_reconciliation_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_reconciliation_csv(records, config, tmpdir, "Account")
            assert path.exists()

    def test_reconciliation_has_field_comparisons(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = _make_config()
            records = _make_records()
            path = generate_reconciliation_csv(records, config, tmpdir, "Account")

            with open(path) as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            # 3 fields * 2 records = 6 rows
            assert len(rows) == 6


class TestAuditCSV:
    def test_generates_audit_log(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            entries = [
                {
                    "timestamp": "2024-01-01T00:00:00",
                    "record_id": "001ABC",
                    "field": "ABN__c",
                    "action": "preprocess",
                    "source_value": "83 914 571 673",
                    "target_value": "83914571673",
                    "rule": "strip_all_spaces",
                    "comment": "Removed spaces from ABN__c before ABR validation",
                },
            ]
            path = generate_audit_csv(entries, tmpdir, "Account")
            assert path.exists()

            with open(path) as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            assert len(rows) == 1
            assert rows[0]["field"] == "ABN__c"
            assert rows[0]["action"] == "preprocess"
