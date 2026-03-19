"""Salesforce API connector wrapping simple-salesforce."""

from __future__ import annotations

import logging
import time
from typing import Any

from simple_salesforce import Salesforce, SalesforceError

from sf_migration.config import SalesforceEnvConfig

logger = logging.getLogger(__name__)


class SalesforceClient:
    """Wrapper around simple-salesforce with batch operations and retry logic."""

    def __init__(self, config: SalesforceEnvConfig, label: str = "salesforce"):
        self.config = config
        self.label = label
        self._sf: Salesforce | None = None

    def connect(self) -> None:
        """Establish connection to Salesforce."""
        logger.info(f"[{self.label}] Connecting as {self.config.username}...")
        self._sf = Salesforce(
            username=self.config.username,
            password=self.config.password,
            security_token=self.config.security_token,
            domain=self.config.domain,
            client_id=self.config.client_id,
        )
        logger.info(f"[{self.label}] Connected successfully")

    @property
    def sf(self) -> Salesforce:
        if self._sf is None:
            raise RuntimeError(f"[{self.label}] Not connected. Call connect() first.")
        return self._sf

    def query(self, soql: str) -> list[dict[str, Any]]:
        """Execute a SOQL query, handling pagination automatically."""
        logger.debug(f"[{self.label}] Query: {soql}")
        result = self.sf.query(soql)
        records = result["records"]

        while not result["done"]:
            result = self.sf.query_more(result["nextRecordsUrl"], identifier_is_url=True)
            records.extend(result["records"])

        # Strip Salesforce metadata attributes from records
        for record in records:
            record.pop("attributes", None)

        logger.info(f"[{self.label}] Query returned {len(records)} records")
        return records

    def query_all_fields(self, object_name: str, fields: list[str], where: str = "") -> list[dict[str, Any]]:
        """Query specific fields from an object."""
        field_list = ", ".join(fields)
        soql = f"SELECT {field_list} FROM {object_name}"
        if where:
            soql += f" WHERE {where}"
        return self.query(soql)

    def describe_object(self, object_name: str) -> dict[str, Any]:
        """Get object metadata/describe info."""
        return getattr(self.sf, object_name).describe()

    def insert_records(
        self, object_name: str, records: list[dict[str, Any]], batch_size: int = 200
    ) -> list[dict[str, Any]]:
        """Insert records in batches using Bulk API."""
        all_results = []
        for i in range(0, len(records), batch_size):
            batch = records[i : i + batch_size]
            logger.info(
                f"[{self.label}] Inserting batch {i // batch_size + 1} "
                f"({len(batch)} records) into {object_name}"
            )
            results = self._retry_operation(
                lambda b=batch: getattr(self.sf, object_name).insert(b)
                if len(b) == 1
                else self.sf.bulk.__getattr__(object_name).insert(b)
            )
            if isinstance(results, dict):
                results = [results]
            all_results.extend(results)
        return all_results

    def update_records(
        self, object_name: str, records: list[dict[str, Any]], batch_size: int = 200
    ) -> list[dict[str, Any]]:
        """Update records in batches using Bulk API."""
        all_results = []
        for i in range(0, len(records), batch_size):
            batch = records[i : i + batch_size]
            logger.info(
                f"[{self.label}] Updating batch {i // batch_size + 1} "
                f"({len(batch)} records) in {object_name}"
            )
            results = self._retry_operation(
                lambda b=batch: self.sf.bulk.__getattr__(object_name).update(b)
            )
            all_results.extend(results)
        return all_results

    def upsert_records(
        self,
        object_name: str,
        records: list[dict[str, Any]],
        external_id_field: str,
        batch_size: int = 200,
    ) -> list[dict[str, Any]]:
        """Upsert records using an external ID field."""
        all_results = []
        for i in range(0, len(records), batch_size):
            batch = records[i : i + batch_size]
            logger.info(
                f"[{self.label}] Upserting batch {i // batch_size + 1} "
                f"({len(batch)} records) into {object_name}"
            )
            results = self._retry_operation(
                lambda b=batch: self.sf.bulk.__getattr__(object_name).upsert(
                    b, external_id_field
                )
            )
            all_results.extend(results)
        return all_results

    def delete_records(
        self, object_name: str, record_ids: list[str], batch_size: int = 200
    ) -> list[dict[str, Any]]:
        """Delete records by ID in batches."""
        records = [{"Id": rid} for rid in record_ids]
        all_results = []
        for i in range(0, len(records), batch_size):
            batch = records[i : i + batch_size]
            logger.info(
                f"[{self.label}] Deleting batch {i // batch_size + 1} "
                f"({len(batch)} records) from {object_name}"
            )
            results = self._retry_operation(
                lambda b=batch: self.sf.bulk.__getattr__(object_name).delete(b)
            )
            all_results.extend(results)
        return all_results

    def _retry_operation(self, operation, max_retries: int = 3) -> Any:
        """Retry a Salesforce operation with exponential backoff."""
        for attempt in range(max_retries):
            try:
                return operation()
            except SalesforceError as e:
                if attempt == max_retries - 1:
                    raise
                wait_time = 2 ** (attempt + 1)
                logger.warning(
                    f"[{self.label}] Operation failed (attempt {attempt + 1}), "
                    f"retrying in {wait_time}s: {e}"
                )
                time.sleep(wait_time)

    def count(self, object_name: str, where: str = "") -> int:
        """Count records in an object."""
        soql = f"SELECT COUNT() FROM {object_name}"
        if where:
            soql += f" WHERE {where}"
        result = self.sf.query(soql)
        return result["totalSize"]
