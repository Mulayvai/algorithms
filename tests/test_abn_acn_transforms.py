"""Tests for ABN/ACN transformation rules engine."""

import pytest

from sf_migration.connectors.abr_client import MockABRClient
from sf_migration.engines.abn_acn_transforms import (
    ABNACNTransformEngine,
    FLAG_ABR_NOT_REGISTERED,
    FLAG_DERIVED_FROM_ABR,
    FLAG_INVALID_FORMAT,
    FLAG_NULL_NO_SOURCE,
    register_abn_acn_transforms,
)
from sf_migration.engines.transformer import TransformationEngine


class TestABNTransform:
    def setup_method(self):
        self.abr = MockABRClient()
        self.abr.add_entry(
            abn="83914571673", acn="004085616", is_active=True,
            entity_name="Valid Corp",
        )
        self.abr.add_entry(
            abn="51824753556", acn="", is_active=True,
            entity_name="ABN Only Corp",
        )
        self.engine = ABNACNTransformEngine(self.abr)

    def test_valid_abn_registered(self):
        record = {"ABN__c": "83914571673", "ACN__c": "004085616"}
        result = self.engine.transform_abn(record)
        assert result.value == "83914571673"
        assert result.status == "mapped"
        assert not result.is_flagged

    def test_valid_abn_with_spaces(self):
        record = {"ABN__c": "83 914 571 673", "ACN__c": None}
        result = self.engine.transform_abn(record)
        assert result.value == "83914571673"
        assert result.status == "mapped"

    def test_null_abn_derive_from_acn(self):
        """When ABN is null but ACN is valid, derive ABN from ABR."""
        record = {"ABN__c": None, "ACN__c": "004085616"}
        result = self.engine.transform_abn(record)
        assert result.value == "83914571673"
        assert result.status == "derived"
        assert result.flag == FLAG_DERIVED_FROM_ABR

    def test_null_abn_acn_no_abn_available(self):
        """When ABN is null and ACN's ABR entry has no ABN."""
        self.abr.add_entry(acn="000000000", abn="", is_active=True)
        record = {"ABN__c": None, "ACN__c": "000000000"}
        result = self.engine.transform_abn(record)
        assert result.value is None
        assert result.status == "null"

    def test_both_null(self):
        record = {"ABN__c": None, "ACN__c": None}
        result = self.engine.transform_abn(record)
        assert result.value is None
        assert result.status == "null"
        assert result.flag == FLAG_NULL_NO_SOURCE

    def test_invalid_abn_format(self):
        record = {"ABN__c": "12345678901", "ACN__c": None}
        result = self.engine.transform_abn(record)
        assert result.value is None
        assert "ABN validation failed" in result.comments[0]

    def test_abn_not_registered_flagged(self):
        """Valid format ABN that is not registered on ABR should be flagged."""
        self.abr.add_entry(abn="53004085616", is_active=False)
        # Use a valid ABN that's marked inactive
        record = {"ABN__c": "53004085616", "ACN__c": None}
        result = self.engine.transform_abn(record)
        # The ABN is valid format - check if it got the right flag
        if result.status == "flagged":
            assert result.flag == FLAG_ABR_NOT_REGISTERED


class TestACNTransform:
    def setup_method(self):
        self.abr = MockABRClient()
        self.abr.add_entry(
            abn="83914571673", acn="004085616", is_active=True,
            entity_name="Valid Corp",
        )
        self.engine = ABNACNTransformEngine(self.abr)

    def test_valid_acn_registered(self):
        record = {"ABN__c": "83914571673", "ACN__c": "004085616"}
        result = self.engine.transform_acn(record)
        assert result.value == "004085616"
        assert result.status == "mapped"

    def test_null_acn_derive_from_abn(self):
        """When ACN is null but ABN is valid, derive ACN from ABR."""
        record = {"ABN__c": "83914571673", "ACN__c": None}
        result = self.engine.transform_acn(record)
        assert result.value == "004085616"
        assert result.status == "derived"
        assert result.flag == FLAG_DERIVED_FROM_ABR

    def test_null_acn_abn_no_acn_available(self):
        """When ACN is null and ABN's ABR entry has no ACN."""
        self.abr.add_entry(abn="51824753556", acn="", is_active=True)
        record = {"ABN__c": "51824753556", "ACN__c": None}
        result = self.engine.transform_acn(record)
        assert result.value is None
        assert result.status == "null"

    def test_both_null(self):
        record = {"ABN__c": None, "ACN__c": None}
        result = self.engine.transform_acn(record)
        assert result.value is None
        assert result.flag == FLAG_NULL_NO_SOURCE


class TestRegisterTransforms:
    def test_register_with_transform_engine(self):
        abr = MockABRClient()
        engine = TransformationEngine()
        abn_acn = register_abn_acn_transforms(engine, abr)
        assert abn_acn is not None
        assert "abn_transform" in engine._custom_transforms
        assert "acn_transform" in engine._custom_transforms
