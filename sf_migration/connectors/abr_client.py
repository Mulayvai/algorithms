"""Australian Business Register (ABR) API client.

Provides lookup capabilities for ABN/ACN registration status and cross-referencing.
Uses the ABR public XML API: https://abr.business.gov.au/abrxmlsearch/AbrXmlSearch.asmx

A GUID (API key) is required — register at https://abr.business.gov.au/Tools/WebServices
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree

import requests

logger = logging.getLogger(__name__)

ABR_BASE_URL = "https://abr.business.gov.au/abrxmlsearch/AbrXmlSearch.asmx"
ABR_NS = "http://abr.business.gov.au/ABRXMLSearch/"


@dataclass
class ABRResult:
    """Result from an ABR lookup."""

    abn: str = ""
    acn: str = ""
    is_active: bool = False
    entity_name: str = ""
    entity_type: str = ""
    status: str = ""  # Active, Cancelled, etc.
    state: str = ""
    postcode: str = ""
    raw_xml: str = ""

    @property
    def is_registered(self) -> bool:
        return self.is_active and self.status.lower() == "active"


class ABRClient:
    """Client for querying the Australian Business Register."""

    def __init__(
        self,
        guid: str,
        timeout: int = 30,
        max_retries: int = 3,
        cache_enabled: bool = True,
    ) -> None:
        self.guid = guid
        self.timeout = timeout
        self.max_retries = max_retries
        self._cache: dict[str, ABRResult] = {}
        self._cache_enabled = cache_enabled

    def lookup_abn(self, abn: str) -> ABRResult:
        """Look up an ABN on the Australian Business Register.

        Args:
            abn: The 11-digit ABN (spaces are stripped automatically).

        Returns:
            ABRResult with registration details.
        """
        cleaned = abn.replace(" ", "").strip()
        cache_key = f"abn:{cleaned}"

        if self._cache_enabled and cache_key in self._cache:
            logger.debug(f"ABR cache hit for ABN {cleaned}")
            return self._cache[cache_key]

        params = {
            "searchString": cleaned,
            "includeHistoricalDetails": "N",
            "authenticationGuid": self.guid,
        }

        xml_text = self._call_api("SearchByABNv202001", params)
        result = self._parse_abn_response(xml_text)

        if self._cache_enabled:
            self._cache[cache_key] = result
        return result

    def lookup_acn(self, acn: str) -> ABRResult:
        """Look up an ACN on the Australian Business Register.

        Args:
            acn: The 9-digit ACN (spaces are stripped automatically).

        Returns:
            ABRResult with registration details including the corresponding ABN.
        """
        cleaned = acn.replace(" ", "").strip()
        cache_key = f"acn:{cleaned}"

        if self._cache_enabled and cache_key in self._cache:
            logger.debug(f"ABR cache hit for ACN {cleaned}")
            return self._cache[cache_key]

        params = {
            "searchString": cleaned,
            "includeHistoricalDetails": "N",
            "authenticationGuid": self.guid,
        }

        xml_text = self._call_api("SearchByASICv201408", params)
        result = self._parse_abn_response(xml_text)

        if self._cache_enabled:
            self._cache[cache_key] = result
        return result

    def is_registered(self, abn: str) -> bool:
        """Check if an ABN is actively registered."""
        result = self.lookup_abn(abn)
        return result.is_registered

    def get_abn_for_acn(self, acn: str) -> str | None:
        """Get the ABN associated with an ACN, if available."""
        result = self.lookup_acn(acn)
        if result.is_registered and result.abn:
            return result.abn
        return None

    def get_acn_for_abn(self, abn: str) -> str | None:
        """Get the ACN associated with an ABN, if available."""
        result = self.lookup_abn(abn)
        if result.is_registered and result.acn:
            return result.acn
        return None

    def clear_cache(self) -> None:
        """Clear the lookup cache."""
        self._cache.clear()

    def _call_api(self, method: str, params: dict[str, str]) -> str:
        """Make an HTTP GET request to the ABR API with retry logic."""
        url = f"{ABR_BASE_URL}/{method}"

        for attempt in range(self.max_retries):
            try:
                response = requests.get(url, params=params, timeout=self.timeout)
                response.raise_for_status()
                return response.text
            except requests.RequestException as e:
                if attempt == self.max_retries - 1:
                    logger.error(f"ABR API call failed after {self.max_retries} attempts: {e}")
                    raise
                wait = 2 ** (attempt + 1)
                logger.warning(f"ABR API call failed (attempt {attempt + 1}), retrying in {wait}s: {e}")
                time.sleep(wait)

        return ""  # unreachable but satisfies type checker

    def _parse_abn_response(self, xml_text: str) -> ABRResult:
        """Parse ABR XML response into an ABRResult."""
        result = ABRResult(raw_xml=xml_text)

        try:
            root = ElementTree.fromstring(xml_text)
        except ElementTree.ParseError as e:
            logger.error(f"Failed to parse ABR XML response: {e}")
            return result

        # Find the business entity element (handles namespaced XML)
        ns = {"abr": ABR_NS}

        # Try to find ABN
        abn_elem = root.find(".//abr:ABN/abr:identifierValue", ns)
        if abn_elem is None:
            abn_elem = root.find(".//{%s}ABN/{%s}identifierValue" % (ABR_NS, ABR_NS))
        if abn_elem is not None and abn_elem.text:
            result.abn = abn_elem.text.strip()

        # Try to find ABN status
        status_elem = root.find(".//abr:ABN/abr:identifierStatus", ns)
        if status_elem is None:
            status_elem = root.find(".//{%s}ABN/{%s}identifierStatus" % (ABR_NS, ABR_NS))
        if status_elem is not None and status_elem.text:
            result.status = status_elem.text.strip()
            result.is_active = result.status.lower() == "active"

        # Try to find ACN (ASIC number)
        asic_elem = root.find(".//abr:ASICNumber", ns)
        if asic_elem is None:
            asic_elem = root.find(".//{%s}ASICNumber" % ABR_NS)
        if asic_elem is not None and asic_elem.text:
            result.acn = asic_elem.text.strip()

        # Try to find entity name
        for name_tag in ["mainName", "businessName", "mainTradingName"]:
            name_elem = root.find(f".//{{{ABR_NS}}}{name_tag}/{{{ABR_NS}}}organisationName")
            if name_elem is not None and name_elem.text:
                result.entity_name = name_elem.text.strip()
                break

        # Entity type
        type_elem = root.find(f".//{{{ABR_NS}}}entityType/{{{ABR_NS}}}entityDescription")
        if type_elem is not None and type_elem.text:
            result.entity_type = type_elem.text.strip()

        # State and postcode from main business address
        state_elem = root.find(f".//{{{ABR_NS}}}mainBusinessPhysicalAddress/{{{ABR_NS}}}stateCode")
        if state_elem is not None and state_elem.text:
            result.state = state_elem.text.strip()

        postcode_elem = root.find(f".//{{{ABR_NS}}}mainBusinessPhysicalAddress/{{{ABR_NS}}}postcode")
        if postcode_elem is not None and postcode_elem.text:
            result.postcode = postcode_elem.text.strip()

        return result


class MockABRClient(ABRClient):
    """Mock ABR client for testing and dry-run scenarios.

    Pre-load known ABN/ACN pairs via add_entry() for deterministic testing.
    """

    def __init__(self) -> None:
        super().__init__(guid="MOCK", cache_enabled=True)
        self._mock_data: dict[str, ABRResult] = {}

    def add_entry(
        self,
        abn: str = "",
        acn: str = "",
        is_active: bool = True,
        entity_name: str = "Mock Entity",
    ) -> None:
        """Add a mock ABR entry for testing."""
        result = ABRResult(
            abn=abn.replace(" ", ""),
            acn=acn.replace(" ", ""),
            is_active=is_active,
            entity_name=entity_name,
            status="Active" if is_active else "Cancelled",
        )
        if abn:
            self._mock_data[f"abn:{abn.replace(' ', '')}"] = result
        if acn:
            self._mock_data[f"acn:{acn.replace(' ', '')}"] = result

    def _call_api(self, method: str, params: dict[str, str]) -> str:
        """Override to return mock data instead of calling the real API."""
        search_string = params.get("searchString", "")

        # Check ABN lookup
        key = f"abn:{search_string}"
        if key in self._mock_data:
            return self._build_mock_xml(self._mock_data[key])

        # Check ACN lookup
        key = f"acn:{search_string}"
        if key in self._mock_data:
            return self._build_mock_xml(self._mock_data[key])

        # Return empty/not-found response
        return self._build_mock_xml(ABRResult())

    def _build_mock_xml(self, result: ABRResult) -> str:
        """Build a minimal ABR XML response for parsing."""
        status = result.status or "Cancelled"
        return f"""<?xml version="1.0" encoding="utf-8"?>
<ABRPayloadSearchResults xmlns="{ABR_NS}">
  <response>
    <businessEntity>
      <ABN>
        <identifierValue>{result.abn}</identifierValue>
        <identifierStatus>{status}</identifierStatus>
      </ABN>
      <ASICNumber>{result.acn}</ASICNumber>
      <mainName>
        <organisationName>{result.entity_name}</organisationName>
      </mainName>
      <entityType>
        <entityDescription>{result.entity_type}</entityDescription>
      </entityType>
    </businessEntity>
  </response>
</ABRPayloadSearchResults>"""
