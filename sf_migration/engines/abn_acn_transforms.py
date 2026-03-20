"""ABN/ACN transformation rules implementing the business logic from the migration spec.

Transformation Logic for ABN:
1. Strip spaces from ABN__c
2. If ABN__c is valid (mod 89) AND registered on ABR → map ABN__c directly
3. If ABN__c is NULL and ACN__c is NOT NULL:
   a. Validate ACN__c and check ABR registration
   b. If ABR has an ABN for that ACN → map ABN from ABR
   c. Else → map NULL/Blank
4. If ABN not registered on ABR → flag with status code

Transformation Logic for ACN:
1. Strip spaces from ACN__c
2. If ACN__c is valid (checksum) AND registered on ABR → map ACN__c directly
3. If ACN__c is NULL and ABN__c is NOT NULL:
   a. Validate ABN__c and check ABR registration
   b. If ABR has an ACN for that ABN → map ACN from ABR
   c. Else → map NULL/Blank
4. If ACN not registered on ABR → flag with status code
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sf_migration.connectors.abr_client import ABRClient
from sf_migration.engines.abn_acn_validator import (
    strip_spaces,
    validate_abn,
    validate_acn,
)

logger = logging.getLogger(__name__)

# Status codes for flagging unregistered records
FLAG_ABR_NOT_REGISTERED = "ABR_NOT_REGISTERED"
FLAG_INVALID_FORMAT = "INVALID_FORMAT"
FLAG_DERIVED_FROM_ABR = "DERIVED_FROM_ABR"
FLAG_NULL_NO_SOURCE = "NULL_NO_SOURCE"


@dataclass
class TransformResult:
    """Result of an ABN/ACN transformation."""

    value: str | None = None
    status: str = "mapped"  # mapped | derived | null | flagged
    comments: list[str] = field(default_factory=list)
    flag: str = ""  # Flag code if record needs attention

    @property
    def is_flagged(self) -> bool:
        return self.status == "flagged" or bool(self.flag)


class ABNACNTransformEngine:
    """Applies ABN/ACN-specific transformation and cross-reference rules."""

    def __init__(self, abr_client: ABRClient) -> None:
        self.abr = abr_client

    def transform_abn(
        self,
        record: dict[str, Any],
        source_abn_field: str = "ABN__c",
        source_acn_field: str = "ACN__c",
    ) -> TransformResult:
        """Transform ABN according to the business rules.

        Args:
            record: Source record data.
            source_abn_field: API name of the ABN field in source.
            source_acn_field: API name of the ACN field in source.

        Returns:
            TransformResult with the resolved ABN value and audit trail.
        """
        raw_abn = record.get(source_abn_field)
        raw_acn = record.get(source_acn_field)
        abn = strip_spaces(str(raw_abn) if raw_abn is not None else None)
        acn = strip_spaces(str(raw_acn) if raw_acn is not None else None)

        result = TransformResult()

        # Case 1: ABN is present
        if abn:
            is_valid, err = validate_abn(abn)

            if is_valid:
                # Check ABR registration
                try:
                    abr_result = self.abr.lookup_abn(abn)
                    if abr_result.is_registered:
                        result.value = abn
                        result.status = "mapped"
                        result.comments.append(f"ABN {abn} is valid and registered on ABR")
                        return result
                    else:
                        # Valid format but not registered
                        result.value = abn
                        result.status = "flagged"
                        result.flag = FLAG_ABR_NOT_REGISTERED
                        result.comments.append(
                            f"ABN {abn} is valid format but NOT registered on ABR "
                            f"(status: {abr_result.status})"
                        )
                        return result
                except Exception as e:
                    result.comments.append(f"ABR lookup failed for ABN {abn}: {e}")
                    logger.warning(f"ABR lookup failed for ABN {abn}: {e}")
                    # Fall through to try ACN
            else:
                result.comments.append(f"ABN validation failed: {err}")

        # Case 2: ABN is NULL/invalid, ACN is present — derive ABN from ACN via ABR
        if acn:
            is_valid_acn, acn_err = validate_acn(acn)

            if is_valid_acn:
                try:
                    derived_abn = self.abr.get_abn_for_acn(acn)
                    if derived_abn:
                        result.value = derived_abn
                        result.status = "derived"
                        result.flag = FLAG_DERIVED_FROM_ABR
                        result.comments.append(
                            f"ABN derived from ACN {acn} via ABR: {derived_abn}"
                        )
                        return result
                    else:
                        result.value = None
                        result.status = "null"
                        result.comments.append(
                            f"ACN {acn} is registered on ABR but no ABN available"
                        )
                        return result
                except Exception as e:
                    result.comments.append(f"ABR lookup failed for ACN {acn}: {e}")
                    logger.warning(f"ABR lookup failed for ACN {acn}: {e}")
            else:
                result.comments.append(f"ACN validation also failed: {acn_err}")

        # Case 3: Neither ABN nor ACN produced a result
        if abn and not result.comments:
            result.comments.append("ABN is empty and ACN is empty — cannot derive ABN")

        result.value = None
        result.status = "null"
        if not result.flag:
            result.flag = FLAG_NULL_NO_SOURCE if (not abn and not acn) else FLAG_INVALID_FORMAT
        return result

    def transform_acn(
        self,
        record: dict[str, Any],
        source_abn_field: str = "ABN__c",
        source_acn_field: str = "ACN__c",
    ) -> TransformResult:
        """Transform ACN according to the business rules.

        Args:
            record: Source record data.
            source_abn_field: API name of the ABN field in source.
            source_acn_field: API name of the ACN field in source.

        Returns:
            TransformResult with the resolved ACN value and audit trail.
        """
        raw_abn = record.get(source_abn_field)
        raw_acn = record.get(source_acn_field)
        abn = strip_spaces(str(raw_abn) if raw_abn is not None else None)
        acn = strip_spaces(str(raw_acn) if raw_acn is not None else None)

        result = TransformResult()

        # Case 1: ACN is present
        if acn:
            is_valid, err = validate_acn(acn)

            if is_valid:
                try:
                    abr_result = self.abr.lookup_acn(acn)
                    if abr_result.is_registered:
                        result.value = acn
                        result.status = "mapped"
                        result.comments.append(f"ACN {acn} is valid and registered on ABR")
                        return result
                    else:
                        result.value = acn
                        result.status = "flagged"
                        result.flag = FLAG_ABR_NOT_REGISTERED
                        result.comments.append(
                            f"ACN {acn} is valid format but NOT registered on ABR "
                            f"(status: {abr_result.status})"
                        )
                        return result
                except Exception as e:
                    result.comments.append(f"ABR lookup failed for ACN {acn}: {e}")
                    logger.warning(f"ABR lookup failed for ACN {acn}: {e}")
            else:
                result.comments.append(f"ACN validation failed: {err}")

        # Case 2: ACN is NULL/invalid, ABN is present — derive ACN from ABN via ABR
        if abn:
            is_valid_abn, abn_err = validate_abn(abn)

            if is_valid_abn:
                try:
                    derived_acn = self.abr.get_acn_for_abn(abn)
                    if derived_acn:
                        result.value = derived_acn
                        result.status = "derived"
                        result.flag = FLAG_DERIVED_FROM_ABR
                        result.comments.append(
                            f"ACN derived from ABN {abn} via ABR: {derived_acn}"
                        )
                        return result
                    else:
                        result.value = None
                        result.status = "null"
                        result.comments.append(
                            f"ABN {abn} is registered on ABR but no ACN available"
                        )
                        return result
                except Exception as e:
                    result.comments.append(f"ABR lookup failed for ABN {abn}: {e}")
                    logger.warning(f"ABR lookup failed for ABN {abn}: {e}")
            else:
                result.comments.append(f"ABN validation also failed: {abn_err}")

        # Case 3: Neither produced a result
        result.value = None
        result.status = "null"
        if not result.flag:
            result.flag = FLAG_NULL_NO_SOURCE if (not abn and not acn) else FLAG_INVALID_FORMAT
        return result


def register_abn_acn_transforms(
    transform_engine: Any,
    abr_client: ABRClient,
) -> ABNACNTransformEngine:
    """Register ABN/ACN transform functions with the main TransformationEngine.

    This hooks into the existing custom transform mechanism so that
    the Excel config can reference these as custom transforms.

    Args:
        transform_engine: The TransformationEngine instance.
        abr_client: ABR client for registration lookups.

    Returns:
        The ABNACNTransformEngine instance for direct use if needed.
    """
    engine = ABNACNTransformEngine(abr_client)

    def _abn_transform(value: Any, source_data: dict, params: dict) -> Any:
        abn_field = params.get("abn_field", "ABN__c")
        acn_field = params.get("acn_field", "ACN__c")
        result = engine.transform_abn(source_data, abn_field, acn_field)
        # Store comments in source_data for later reporting
        source_data.setdefault("__transform_comments", {})
        source_data["__transform_comments"]["ABN"] = result.comments
        source_data.setdefault("__transform_flags", {})
        source_data["__transform_flags"]["ABN"] = result.flag
        return result.value

    def _acn_transform(value: Any, source_data: dict, params: dict) -> Any:
        abn_field = params.get("abn_field", "ABN__c")
        acn_field = params.get("acn_field", "ACN__c")
        result = engine.transform_acn(source_data, abn_field, acn_field)
        source_data.setdefault("__transform_comments", {})
        source_data["__transform_comments"]["ACN"] = result.comments
        source_data.setdefault("__transform_flags", {})
        source_data["__transform_flags"]["ACN"] = result.flag
        return result.value

    transform_engine.register_custom_transform("abn_transform", _abn_transform)
    transform_engine.register_custom_transform("acn_transform", _acn_transform)

    logger.info("Registered ABN/ACN custom transforms with TransformationEngine")
    return engine
