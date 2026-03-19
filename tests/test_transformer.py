"""Tests for the transformation engine."""

import pytest

from sf_migration.engines.transformer import TransformationEngine
from sf_migration.models import FieldMapping, MigrationRecord, TransformType


@pytest.fixture
def engine():
    return TransformationEngine()


@pytest.fixture
def sample_record():
    return MigrationRecord(
        source_id="001ABC",
        source_object="Account",
        source_data={
            "Id": "001ABC",
            "Name": "  Acme Corp  ",
            "Phone": "+1-555-1234",
            "Email": "Contact@Acme.COM",
            "BillingStreet": "123 Main St",
            "BillingCity": "Springfield",
            "BillingState": "IL",
            "Type": "Customer",
            "CreatedDate": "2023-06-15T10:30:00.000+0000",
            "Revenue": "1000000",
        },
        destination_object="Account",
    )


def _mapping(src_field, dst_field, ttype=TransformType.DIRECT_COPY, params=None):
    return FieldMapping(
        source_object="Account",
        source_field=src_field,
        destination_object="Account",
        destination_field=dst_field,
        transform_type=ttype,
        transform_params=params or {},
    )


class TestDirectCopy:
    def test_copies_value(self, engine, sample_record):
        mappings = [_mapping("Name", "Name")]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Name"] == "  Acme Corp  "

    def test_none_value_not_included(self, engine, sample_record):
        mappings = [_mapping("NonExistent", "Target")]
        engine.transform_record(sample_record, mappings)
        assert "Target" not in sample_record.transformed_data


class TestStringTransforms:
    def test_uppercase(self, engine, sample_record):
        mappings = [_mapping("Name", "Name", TransformType.UPPERCASE)]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Name"] == "  ACME CORP  "

    def test_lowercase(self, engine, sample_record):
        mappings = [_mapping("Email", "Email", TransformType.LOWERCASE)]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Email"] == "contact@acme.com"

    def test_trim(self, engine, sample_record):
        mappings = [_mapping("Name", "Name", TransformType.TRIM)]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Name"] == "Acme Corp"


class TestConcatenate:
    def test_concatenate_with_fields(self, engine, sample_record):
        mappings = [
            _mapping(
                "BillingStreet",
                "FullAddress",
                TransformType.CONCATENATE,
                {"fields": ["BillingStreet", "BillingCity", "BillingState"], "separator": ", "},
            )
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["FullAddress"] == "123 Main St, Springfield, IL"


class TestSplit:
    def test_split_first(self, engine, sample_record):
        sample_record.source_data["FullName"] = "John Doe"
        mappings = [
            _mapping("FullName", "FirstName", TransformType.SPLIT, {"separator": " ", "index": 0})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["FirstName"] == "John"

    def test_split_second(self, engine, sample_record):
        sample_record.source_data["FullName"] = "John Doe"
        mappings = [
            _mapping("FullName", "LastName", TransformType.SPLIT, {"separator": " ", "index": 1})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["LastName"] == "Doe"


class TestMapValues:
    def test_maps_known_value(self, engine, sample_record):
        mappings = [
            _mapping(
                "Type", "AccountType",
                TransformType.MAP_VALUES,
                {"mapping": {"Customer": "Client", "Prospect": "Lead"}, "default": "Other"},
            )
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["AccountType"] == "Client"

    def test_maps_unknown_to_default(self, engine, sample_record):
        sample_record.source_data["Type"] = "Unknown"
        mappings = [
            _mapping(
                "Type", "AccountType",
                TransformType.MAP_VALUES,
                {"mapping": {"Customer": "Client"}, "default": "Other"},
            )
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["AccountType"] == "Other"


class TestReplace:
    def test_string_replace(self, engine, sample_record):
        mappings = [
            _mapping("Phone", "Phone", TransformType.REPLACE, {"pattern": "-", "replacement": ""})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Phone"] == "+15551234"


class TestSubstring:
    def test_substring(self, engine, sample_record):
        mappings = [
            _mapping("Phone", "AreaCode", TransformType.SUBSTRING, {"start": 0, "end": 2})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["AreaCode"] == "+1"


class TestDefaultValue:
    def test_uses_default_when_none(self, engine, sample_record):
        mappings = [
            _mapping("Missing", "Target", TransformType.DEFAULT_VALUE, {"value": "N/A"})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Target"] == "N/A"

    def test_keeps_existing_value(self, engine, sample_record):
        mappings = [
            _mapping("Name", "Name", TransformType.DEFAULT_VALUE, {"value": "N/A"})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["Name"] == "  Acme Corp  "


class TestFormatDate:
    def test_format_iso_date(self, engine, sample_record):
        mappings = [
            _mapping(
                "CreatedDate", "LegacyDate",
                TransformType.FORMAT_DATE,
                {"output_format": "%Y-%m-%d"},
            )
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["LegacyDate"] == "2023-06-15"


class TestCustomTransform:
    def test_custom_function(self, engine, sample_record):
        def double_revenue(value, source_data, params):
            return float(value) * 2 if value else 0

        engine.register_custom_transform("double_revenue", double_revenue)
        mappings = [
            _mapping(
                "Revenue", "DoubleRevenue",
                TransformType.CUSTOM,
                {"function": "double_revenue"},
            )
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.transformed_data["DoubleRevenue"] == 2000000.0

    def test_unregistered_custom_errors(self, engine, sample_record):
        mappings = [
            _mapping("Name", "Name", TransformType.CUSTOM, {"function": "nope"})
        ]
        engine.transform_record(sample_record, mappings)
        assert sample_record.status == "failed"
        assert any("not registered" in e for e in sample_record.errors)
