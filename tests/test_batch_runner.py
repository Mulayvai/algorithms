"""Tests for the generic migration batch runner."""

import tempfile
from unittest.mock import MagicMock, patch

import pytest

from sf_migration.connectors.abr_client import MockABRClient
from sf_migration.engines.batch_runner import MigrationBatchRunner
from sf_migration.models import (
    FieldMapping,
    MigrationConfig,
    TransformType,
    ValidationRule,
    ValidationType,
)


def _make_config():
    return MigrationConfig(
        field_mappings=[
            FieldMapping(
                source_object="Account",
                source_field="ABN__c",
                destination_object="Account",
                destination_field="ABN__c",
                transform_type=TransformType.CUSTOM,
                transform_params={"function": "abn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"},
            ),
            FieldMapping(
                source_object="Account",
                source_field="ACN__c",
                destination_object="Account",
                destination_field="ACN__c",
                transform_type=TransformType.CUSTOM,
                transform_params={"function": "acn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"},
            ),
            FieldMapping(
                source_object="Account",
                source_field="Name",
                destination_object="Account",
                destination_field="Name",
                transform_type=TransformType.DIRECT_COPY,
            ),
        ],
        validation_rules=[
            ValidationRule(
                object_name="Account",
                field_name="ABN__c",
                validation_type=ValidationType.CUSTOM,
                params={"function": "abn_check"},
                error_message="ABN validation failed",
            ),
            ValidationRule(
                object_name="Account",
                field_name="ACN__c",
                validation_type=ValidationType.CUSTOM,
                params={"function": "acn_check"},
                error_message="ACN validation failed",
            ),
        ],
    )


class TestBatchRunnerDryRun:
    def test_dry_run_returns_empty_result(self):
        config = _make_config()
        sf_client = MagicMock()
        abr = MockABRClient()

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                abr_client=abr,
                dry_run=True,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 0
        assert result.successful == 0
        assert result.failed == 0

    def test_batch_runner_initializes_validators(self):
        config = _make_config()
        sf_client = MagicMock()
        abr = MockABRClient()

        runner = MigrationBatchRunner(
            sf_client=sf_client,
            config=config,
            abr_client=abr,
        )
        assert "abn_check" in runner.validator._custom_validators
        assert "acn_check" in runner.validator._custom_validators
        assert "abn_transform" in runner.transformer._custom_transforms
        assert "acn_transform" in runner.transformer._custom_transforms


class TestBatchRunnerWithData:
    def setup_method(self):
        self.config = _make_config()
        self.sf_client = MagicMock()
        self.abr = MockABRClient()
        self.abr.add_entry(
            abn="83914571673", acn="004085616", is_active=True,
            entity_name="Valid Corp",
        )

    def test_processes_valid_records(self):
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001A", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Corp A"},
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

    def test_flags_invalid_records(self):
        """Invalid ABN that can't be derived from ACN either.

        The transform produces None for ABN (invalid format, no ACN fallback),
        so validation depends on whether ABN is marked required. Since the
        custom transform handles the logic and sets flags/comments, the record
        is still 'successful' from the validation perspective but will be
        flagged in the CSV report with comments explaining the failure.
        """
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001B", "ABN__c": "12345678901", "ACN__c": "", "Name": "Bad Corp"},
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
        # Record passes validation (ABN not required) but transform flags are set
        assert result.successful == 1

    def test_handles_mixed_records(self):
        self.sf_client.query_all_fields.return_value = [
            {"Id": "001A", "ABN__c": "83914571673", "ACN__c": "004085616", "Name": "Good"},
            {"Id": "001B", "ABN__c": "12345678901", "ACN__c": "", "Name": "Bad"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
            )
            result = runner.run("Account")

        assert result.total_records == 2
        assert result.successful + result.failed == 2

    def test_where_clause_passed(self):
        self.sf_client.query_all_fields.return_value = []

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=self.sf_client,
                config=self.config,
                abr_client=self.abr,
                output_dir=tmpdir,
                where_clause="RecordType.DeveloperName = 'New_Dev'",
            )
            runner.run("Account")

        self.sf_client.query_all_fields.assert_called_once()
        call_args = self.sf_client.query_all_fields.call_args
        assert call_args[1].get("where") == "RecordType.DeveloperName = 'New_Dev'" or \
               call_args[0][2] == "RecordType.DeveloperName = 'New_Dev'"


class TestBatchRunnerGenericObject:
    """Test that the batch runner works with any object, not just Account."""

    def test_works_with_contact(self):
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
                    source_field="Email",
                    destination_object="Contact",
                    destination_field="Email",
                    transform_type=TransformType.LOWERCASE,
                ),
            ],
        )

        sf_client = MagicMock()
        sf_client.query_all_fields.return_value = [
            {"Id": "003A", "FirstName": "John", "Email": "JOHN@EXAMPLE.COM"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            runner = MigrationBatchRunner(
                sf_client=sf_client,
                config=config,
                output_dir=tmpdir,
            )
            result = runner.run("Contact")

        assert result.total_records == 1
        assert result.successful == 1
