"""Tests for ABN and ACN validation logic."""

import pytest

from sf_migration.engines.abn_acn_validator import (
    strip_spaces,
    validate_abn,
    validate_acn,
    abn_validator,
    acn_validator,
)


class TestStripSpaces:
    def test_strips_all_spaces(self):
        assert strip_spaces("83 914 571 673") == "83914571673"

    def test_handles_none(self):
        assert strip_spaces(None) == ""

    def test_handles_no_spaces(self):
        assert strip_spaces("83914571673") == "83914571673"

    def test_handles_leading_trailing(self):
        assert strip_spaces("  83914571673  ") == "83914571673"


class TestValidateABN:
    """Test ABN validation using the modulus 89 rule."""

    def test_valid_abn(self):
        # 83914571673 is the example from the spec
        is_valid, err = validate_abn("83914571673")
        assert is_valid is True
        assert err == ""

    def test_valid_abn_with_spaces(self):
        is_valid, err = validate_abn("83 914 571 673")
        assert is_valid is True

    def test_valid_abn_another(self):
        # 51824753556 is another known valid ABN
        is_valid, err = validate_abn("51824753556")
        assert is_valid is True

    def test_invalid_abn_wrong_checksum(self):
        is_valid, err = validate_abn("12345678901")
        assert is_valid is False
        assert "modulus 89" in err

    def test_invalid_abn_too_short(self):
        is_valid, err = validate_abn("1234567890")
        assert is_valid is False
        assert "11 digits" in err

    def test_invalid_abn_too_long(self):
        is_valid, err = validate_abn("123456789012")
        assert is_valid is False
        assert "11 digits" in err

    def test_invalid_abn_non_numeric(self):
        is_valid, err = validate_abn("8391457167A")
        assert is_valid is False
        assert "non-digit" in err

    def test_empty_abn(self):
        is_valid, err = validate_abn("")
        assert is_valid is False
        assert "empty" in err

    def test_none_abn(self):
        is_valid, err = validate_abn(None)
        assert is_valid is False


class TestValidateACN:
    """Test ACN validation using the checksum rule."""

    def test_valid_acn(self):
        # 000000019 — check: weights sum to 140, 140%10=0, check digit = (10-0)%10 = 0... let's compute
        # Actually let's use a well-known valid ACN: 004085616 (BHP)
        # Digits: 0,0,4,0,8,5,6,1,6
        # Weights: 8,7,6,5,4,3,2,1
        # Products: 0,0,24,0,32,15,12,1 = 84
        # 84 % 10 = 4
        # check digit = (10 - 4) % 10 = 6
        # 9th digit = 6 ✓
        is_valid, err = validate_acn("004085616")
        assert is_valid is True
        assert err == ""

    def test_valid_acn_with_spaces(self):
        is_valid, err = validate_acn("004 085 616")
        assert is_valid is True

    def test_invalid_acn_wrong_checksum(self):
        is_valid, err = validate_acn("123456789")
        assert is_valid is False
        assert "checksum" in err

    def test_invalid_acn_too_short(self):
        is_valid, err = validate_acn("12345678")
        assert is_valid is False
        assert "9 digits" in err

    def test_invalid_acn_too_long(self):
        is_valid, err = validate_acn("1234567890")
        assert is_valid is False
        assert "9 digits" in err

    def test_invalid_acn_non_numeric(self):
        is_valid, err = validate_acn("12345678A")
        assert is_valid is False
        assert "non-digit" in err

    def test_empty_acn(self):
        is_valid, err = validate_acn("")
        assert is_valid is False

    def test_none_acn(self):
        is_valid, err = validate_acn(None)
        assert is_valid is False

    def test_valid_acn_check_digit_zero(self):
        # ACN where check digit is 0
        # Need: weighted sum % 10 == 0, so check digit = (10-0)%10 = 0
        # Digits: 0,0,0,0,0,0,0,0,0
        # sum = 0, 0%10=0, check=(10-0)%10=0, 9th digit=0 ✓
        is_valid, err = validate_acn("000000000")
        assert is_valid is True


class TestValidatorFunctions:
    """Test the validator wrapper functions for ValidationEngine integration."""

    def test_abn_validator_valid(self):
        is_valid, err = abn_validator("83914571673", {}, {})
        assert is_valid is True

    def test_abn_validator_invalid(self):
        is_valid, err = abn_validator("12345678901", {}, {})
        assert is_valid is False

    def test_abn_validator_none(self):
        # None should pass (handled by required validator)
        is_valid, err = abn_validator(None, {}, {})
        assert is_valid is True

    def test_acn_validator_valid(self):
        is_valid, err = acn_validator("004085616", {}, {})
        assert is_valid is True

    def test_acn_validator_invalid(self):
        is_valid, err = acn_validator("123456789", {}, {})
        assert is_valid is False

    def test_acn_validator_none(self):
        is_valid, err = acn_validator(None, {}, {})
        assert is_valid is True
