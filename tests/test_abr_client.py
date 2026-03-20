"""Tests for the ABR client (using MockABRClient)."""

import pytest

from sf_migration.connectors.abr_client import ABRResult, MockABRClient


class TestMockABRClient:
    def setup_method(self):
        self.client = MockABRClient()
        # Add known entries
        self.client.add_entry(
            abn="83914571673",
            acn="004085616",
            is_active=True,
            entity_name="Test Company Pty Ltd",
        )
        self.client.add_entry(
            abn="51824753556",
            acn="",
            is_active=True,
            entity_name="ABN Only Entity",
        )
        self.client.add_entry(
            abn="99999999999",
            acn="999999999",
            is_active=False,
            entity_name="Cancelled Entity",
        )

    def test_lookup_abn_registered(self):
        result = self.client.lookup_abn("83914571673")
        assert result.is_registered is True
        assert result.abn == "83914571673"
        assert result.acn == "004085616"
        assert result.entity_name == "Test Company Pty Ltd"

    def test_lookup_abn_not_found(self):
        result = self.client.lookup_abn("00000000000")
        assert result.is_registered is False
        assert result.abn == ""

    def test_lookup_acn_registered(self):
        result = self.client.lookup_acn("004085616")
        assert result.is_registered is True
        assert result.abn == "83914571673"

    def test_is_registered_true(self):
        assert self.client.is_registered("83914571673") is True

    def test_is_registered_false_cancelled(self):
        assert self.client.is_registered("99999999999") is False

    def test_is_registered_false_not_found(self):
        assert self.client.is_registered("00000000000") is False

    def test_get_abn_for_acn(self):
        abn = self.client.get_abn_for_acn("004085616")
        assert abn == "83914571673"

    def test_get_abn_for_acn_not_found(self):
        abn = self.client.get_abn_for_acn("000000000")
        assert abn is None

    def test_get_acn_for_abn(self):
        acn = self.client.get_acn_for_abn("83914571673")
        assert acn == "004085616"

    def test_get_acn_for_abn_not_available(self):
        # ABN exists but has no ACN
        acn = self.client.get_acn_for_abn("51824753556")
        assert acn is None

    def test_cache_behavior(self):
        # First lookup
        result1 = self.client.lookup_abn("83914571673")
        # Should be cached
        result2 = self.client.lookup_abn("83914571673")
        assert result1.abn == result2.abn

    def test_clear_cache(self):
        self.client.lookup_abn("83914571673")
        self.client.clear_cache()
        # Should still work after cache clear (re-fetches from mock data)
        result = self.client.lookup_abn("83914571673")
        assert result.is_registered is True

    def test_spaces_stripped(self):
        self.client.add_entry(abn="11222333444", is_active=True)
        result = self.client.lookup_abn("11 222 333 444")
        assert result.is_registered is True


class TestABRResult:
    def test_is_registered_active(self):
        result = ABRResult(abn="123", is_active=True, status="Active")
        assert result.is_registered is True

    def test_is_registered_inactive(self):
        result = ABRResult(abn="123", is_active=False, status="Cancelled")
        assert result.is_registered is False

    def test_is_registered_active_wrong_status(self):
        result = ABRResult(abn="123", is_active=True, status="Cancelled")
        assert result.is_registered is False
