"""ABN and ACN validation logic per Australian government rules.

ABN: Australian Business Number (11 digits, modulus 89 check)
ACN: Australian Company Number (9 digits, checksum check)
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def strip_spaces(value: str | None) -> str:
    """Remove all spaces from a value."""
    if value is None:
        return ""
    return str(value).replace(" ", "").strip()


def validate_abn(value: str | None) -> tuple[bool, str]:
    """Validate an ABN using the modulus 89 rule.

    Steps:
    1. Must be exactly 11 digits (after stripping spaces).
    2. Subtract 1 from the first digit.
    3. Multiply each digit by weights [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19].
    4. Sum all products.
    5. Valid if sum % 89 == 0.

    Returns:
        (is_valid, error_message)
    """
    cleaned = strip_spaces(value)

    if not cleaned:
        return False, "ABN is empty"

    if not cleaned.isdigit():
        return False, f"ABN contains non-digit characters: '{cleaned}'"

    if len(cleaned) != 11:
        return False, f"ABN must be exactly 11 digits, got {len(cleaned)}: '{cleaned}'"

    digits = [int(d) for d in cleaned]

    # Step 2: Subtract 1 from the first digit
    digits[0] -= 1

    # Step 3: Multiply by weights
    weights = [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]
    weighted_sum = sum(d * w for d, w in zip(digits, weights))

    # Step 4-5: Check modulus 89
    if weighted_sum % 89 != 0:
        return False, f"ABN failed modulus 89 check (weighted sum={weighted_sum}, remainder={weighted_sum % 89})"

    return True, ""


def validate_acn(value: str | None) -> tuple[bool, str]:
    """Validate an ACN using the checksum rule.

    Steps:
    1. Must be exactly 9 digits (after stripping spaces).
    2. Take first 8 digits.
    3. Multiply by weights [8, 7, 6, 5, 4, 3, 2, 1].
    4. Sum products, find remainder when divided by 10.
    5. Check digit = (10 - remainder) % 10.
    6. Valid if check digit equals the 9th digit.

    Returns:
        (is_valid, error_message)
    """
    cleaned = strip_spaces(value)

    if not cleaned:
        return False, "ACN is empty"

    if not cleaned.isdigit():
        return False, f"ACN contains non-digit characters: '{cleaned}'"

    if len(cleaned) != 9:
        return False, f"ACN must be exactly 9 digits, got {len(cleaned)}: '{cleaned}'"

    digits = [int(d) for d in cleaned]

    # Steps 2-3: Multiply first 8 digits by weights
    weights = [8, 7, 6, 5, 4, 3, 2, 1]
    weighted_sum = sum(d * w for d, w in zip(digits[:8], weights))

    # Step 4: Remainder
    remainder = weighted_sum % 10

    # Step 5: Check digit
    check_digit = (10 - remainder) % 10

    # Step 6: Compare with 9th digit
    if check_digit != digits[8]:
        return False, (
            f"ACN checksum failed: expected check digit {check_digit}, "
            f"got {digits[8]} (weighted sum={weighted_sum})"
        )

    return True, ""


def abn_validator(value: Any, record_data: dict, params: dict) -> tuple[bool, str]:
    """Custom validator function compatible with ValidationEngine.register_custom_validator."""
    cleaned = strip_spaces(str(value) if value is not None else None)
    if not cleaned:
        # Allow empty — handled by 'required' validator if needed
        return True, ""
    return validate_abn(cleaned)


def acn_validator(value: Any, record_data: dict, params: dict) -> tuple[bool, str]:
    """Custom validator function compatible with ValidationEngine.register_custom_validator."""
    cleaned = strip_spaces(str(value) if value is not None else None)
    if not cleaned:
        return True, ""
    return validate_acn(cleaned)
