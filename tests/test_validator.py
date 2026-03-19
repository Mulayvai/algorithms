"""Tests for the validation engine."""

import pytest

from sf_migration.engines.validator import ValidationEngine
from sf_migration.models import MigrationRecord, ValidationRule, ValidationType


@pytest.fixture
def engine():
    return ValidationEngine()


@pytest.fixture
def record():
    return MigrationRecord(
        source_id="001",
        source_object="Account",
        source_data={},
        destination_object="Account",
        transformed_data={
            "Name": "Acme Corp",
            "Phone": "+1-555-1234",
            "Email": "test@acme.com",
            "Revenue": 50000,
            "Type": "Client",
        },
        status="transformed",
    )


def _rule(field, vtype, params=None, msg=""):
    return ValidationRule(
        object_name="Account",
        field_name=field,
        validation_type=vtype,
        params=params or {},
        error_message=msg,
    )


class TestRequired:
    def test_passes_when_present(self, engine, record):
        rules = [_rule("Name", ValidationType.REQUIRED)]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_fails_when_missing(self, engine, record):
        rules = [_rule("Missing", ValidationType.REQUIRED)]
        engine.validate_record(record, rules)
        assert record.status == "failed"

    def test_fails_when_empty_string(self, engine, record):
        record.transformed_data["Empty"] = ""
        rules = [_rule("Empty", ValidationType.REQUIRED)]
        engine.validate_record(record, rules)
        assert record.status == "failed"


class TestMaxLength:
    def test_passes(self, engine, record):
        rules = [_rule("Name", ValidationType.MAX_LENGTH, {"max": 255})]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_fails(self, engine, record):
        rules = [_rule("Name", ValidationType.MAX_LENGTH, {"max": 3})]
        engine.validate_record(record, rules)
        assert record.status == "failed"


class TestRegex:
    def test_passes(self, engine, record):
        rules = [_rule("Phone", ValidationType.REGEX, {"pattern": r"^\+[\d\-]+$"})]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_fails(self, engine, record):
        rules = [_rule("Name", ValidationType.REGEX, {"pattern": r"^\d+$"})]
        engine.validate_record(record, rules)
        assert record.status == "failed"


class TestPicklist:
    def test_passes(self, engine, record):
        rules = [_rule("Type", ValidationType.PICKLIST, {"values": ["Client", "Lead", "Other"]})]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_fails(self, engine, record):
        rules = [_rule("Type", ValidationType.PICKLIST, {"values": ["A", "B"]})]
        engine.validate_record(record, rules)
        assert record.status == "failed"


class TestUnique:
    def test_first_value_passes(self, engine, record):
        rules = [_rule("Name", ValidationType.UNIQUE)]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_duplicate_fails(self, engine, record):
        rules = [_rule("Name", ValidationType.UNIQUE)]
        engine.validate_record(record, rules)

        record2 = MigrationRecord(
            source_id="002", source_object="Account", source_data={},
            destination_object="Account",
            transformed_data={"Name": "Acme Corp"},
            status="transformed",
        )
        engine.validate_record(record2, rules)
        assert record2.status == "failed"


class TestRange:
    def test_in_range(self, engine, record):
        rules = [_rule("Revenue", ValidationType.RANGE, {"min": 0, "max": 100000})]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_below_range(self, engine, record):
        rules = [_rule("Revenue", ValidationType.RANGE, {"min": 100000})]
        engine.validate_record(record, rules)
        assert record.status == "failed"


class TestDataType:
    def test_email_valid(self, engine, record):
        rules = [_rule("Email", ValidationType.DATA_TYPE, {"type": "email"})]
        engine.validate_record(record, rules)
        assert record.status == "validated"

    def test_email_invalid(self, engine, record):
        record.transformed_data["Email"] = "not-an-email"
        rules = [_rule("Email", ValidationType.DATA_TYPE, {"type": "email"})]
        engine.validate_record(record, rules)
        assert record.status == "failed"
