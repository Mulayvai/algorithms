"""Tests for the Excel parser."""

import pytest
import pandas as pd

from sf_migration.parsers.excel_parser import (
    parse_field_mappings,
    parse_validation_rules,
    parse_transform_rules,
)
from sf_migration.models import TransformType, ValidationType


class TestParseFieldMappings:
    def test_basic_mapping(self):
        df = pd.DataFrame({
            "Source Object": ["Account", "Account"],
            "Source Field": ["Name", "Phone"],
            "Destination Object": ["Account", "Account"],
            "Destination Field": ["Name", "Phone__c"],
            "Transform Type": ["direct_copy", "trim"],
            "Required": ["Yes", "No"],
        })
        mappings = parse_field_mappings(df)
        assert len(mappings) == 2
        assert mappings[0].source_field == "Name"
        assert mappings[0].destination_field == "Name"
        assert mappings[0].transform_type == TransformType.DIRECT_COPY
        assert mappings[0].is_required is True
        assert mappings[1].transform_type == TransformType.TRIM
        assert mappings[1].is_required is False

    def test_skips_empty_rows(self):
        df = pd.DataFrame({
            "Source Object": ["Account", None, "Contact"],
            "Source Field": ["Name", None, "Email"],
            "Destination Object": ["Account", None, "Contact"],
            "Destination Field": ["Name", None, "Email"],
        })
        mappings = parse_field_mappings(df)
        assert len(mappings) == 2

    def test_parses_json_params(self):
        df = pd.DataFrame({
            "Source Object": ["Account"],
            "Source Field": ["Type"],
            "Destination Object": ["Account"],
            "Destination Field": ["Type__c"],
            "Transform Type": ["map_values"],
            "Transform Params": ['{"mapping": {"A": "B"}}'],
        })
        mappings = parse_field_mappings(df)
        assert mappings[0].transform_params == {"mapping": {"A": "B"}}


class TestParseValidationRules:
    def test_basic_rules(self):
        df = pd.DataFrame({
            "Object Name": ["Account", "Account"],
            "Field Name": ["Name", "Phone"],
            "Validation Type": ["required", "max_length"],
            "Params": ["", '{"max": 40}'],
            "Error Message": ["Name required", ""],
        })
        rules = parse_validation_rules(df)
        assert len(rules) == 2
        assert rules[0].validation_type == ValidationType.REQUIRED
        assert rules[1].params == {"max": 40}


class TestParseTransformRules:
    def test_multi_field_transform(self):
        df = pd.DataFrame({
            "Source Object": ["Contact"],
            "Source Fields": ["FirstName, LastName"],
            "Destination Object": ["Contact"],
            "Destination Field": ["FullName__c"],
            "Transform Type": ["concatenate"],
            "Params": ['{"separator": " "}'],
        })
        rules = parse_transform_rules(df)
        assert len(rules) == 1
        assert rules[0].source_fields == ["FirstName", "LastName"]
        assert rules[0].transform_type == TransformType.CONCATENATE
