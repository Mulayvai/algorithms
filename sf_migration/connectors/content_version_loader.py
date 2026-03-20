"""Load Excel files from Salesforce ContentVersion.

Downloads migration specification files stored as Salesforce Content (Files)
and returns them as bytes or writes them to a temporary file for parsing.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

from sf_migration.connectors.salesforce_client import SalesforceClient

logger = logging.getLogger(__name__)


class ContentVersionLoader:
    """Download Excel files from Salesforce ContentVersion records."""

    def __init__(self, sf_client: SalesforceClient) -> None:
        self.client = sf_client

    def fetch_by_id(self, content_version_id: str) -> bytes:
        """Download file content by ContentVersion Id.

        Args:
            content_version_id: The Salesforce Id of the ContentVersion record.

        Returns:
            Raw file bytes.
        """
        logger.info(f"Fetching ContentVersion by Id: {content_version_id}")
        url = f"sobjects/ContentVersion/{content_version_id}/VersionData"
        response = self.client.sf.restful(url, method="GET")

        if isinstance(response, bytes):
            logger.info(f"Downloaded {len(response)} bytes from ContentVersion {content_version_id}")
            return response

        # simple-salesforce may return the raw response
        raise RuntimeError(
            f"Unexpected response type from ContentVersion download: {type(response)}"
        )

    def fetch_by_title(self, title: str, file_extension: str = "xlsx") -> bytes:
        """Download the latest version of a file by its title.

        Args:
            title: The Title of the ContentDocument.
            file_extension: Expected file extension (default: xlsx).

        Returns:
            Raw file bytes.
        """
        logger.info(f"Searching for ContentVersion with title: '{title}'")

        soql = (
            "SELECT Id, Title, FileExtension, ContentSize, CreatedDate "
            "FROM ContentVersion "
            f"WHERE Title = '{title}' "
            f"AND FileExtension = '{file_extension}' "
            "AND IsLatest = true "
            "ORDER BY CreatedDate DESC "
            "LIMIT 1"
        )
        records = self.client.query(soql)

        if not records:
            raise FileNotFoundError(
                f"No ContentVersion found with title '{title}' and extension '{file_extension}'"
            )

        cv = records[0]
        logger.info(
            f"Found ContentVersion: {cv['Id']} "
            f"(Title={cv['Title']}, Size={cv.get('ContentSize', 'N/A')} bytes)"
        )
        return self.fetch_by_id(cv["Id"])

    def fetch_latest(self, title_pattern: str, file_extension: str = "xlsx") -> bytes:
        """Download the latest version matching a title pattern (LIKE query).

        Args:
            title_pattern: A SOQL LIKE pattern (e.g., 'Account_Migration%').
            file_extension: Expected file extension.

        Returns:
            Raw file bytes.
        """
        logger.info(f"Searching for ContentVersion matching: '{title_pattern}'")

        soql = (
            "SELECT Id, Title, FileExtension, ContentSize, CreatedDate "
            "FROM ContentVersion "
            f"WHERE Title LIKE '{title_pattern}' "
            f"AND FileExtension = '{file_extension}' "
            "AND IsLatest = true "
            "ORDER BY CreatedDate DESC "
            "LIMIT 1"
        )
        records = self.client.query(soql)

        if not records:
            raise FileNotFoundError(
                f"No ContentVersion found matching '{title_pattern}'"
            )

        cv = records[0]
        logger.info(f"Found ContentVersion: {cv['Id']} (Title={cv['Title']})")
        return self.fetch_by_id(cv["Id"])

    def download_to_temp(
        self,
        title: str | None = None,
        content_version_id: str | None = None,
        file_extension: str = "xlsx",
    ) -> Path:
        """Download a ContentVersion to a temporary file and return the path.

        Provide either title or content_version_id.

        Returns:
            Path to the temporary file.
        """
        if content_version_id:
            data = self.fetch_by_id(content_version_id)
        elif title:
            data = self.fetch_by_title(title, file_extension)
        else:
            raise ValueError("Either 'title' or 'content_version_id' must be provided")

        suffix = f".{file_extension}"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)

        logger.info(f"ContentVersion saved to temp file: {tmp_path}")
        return tmp_path
