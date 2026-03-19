"""Configuration for Salesforce connections and migration settings."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SalesforceEnvConfig:
    """Connection details for a Salesforce environment."""

    username: str = ""
    password: str = ""
    security_token: str = ""
    domain: str = "login"  # "login" for production, "test" for sandbox
    client_id: str = "sf-migration-utility"

    @classmethod
    def from_env(cls, prefix: str) -> SalesforceEnvConfig:
        """Load from environment variables with given prefix (e.g. SF_SOURCE_)."""
        return cls(
            username=os.getenv(f"{prefix}USERNAME", ""),
            password=os.getenv(f"{prefix}PASSWORD", ""),
            security_token=os.getenv(f"{prefix}SECURITY_TOKEN", ""),
            domain=os.getenv(f"{prefix}DOMAIN", "login"),
            client_id=os.getenv(f"{prefix}CLIENT_ID", "sf-migration-utility"),
        )


@dataclass
class MigrationSettings:
    """Global migration settings."""

    batch_size: int = 200
    max_retries: int = 3
    dry_run: bool = False
    continue_on_error: bool = True
    log_dir: str = "migration_logs"
    export_errors: bool = True
    parallel_objects: bool = False
    upsert_external_id_field: str | None = None
    object_order: list[str] = field(default_factory=list)

    source: SalesforceEnvConfig = field(default_factory=SalesforceEnvConfig)
    destination: SalesforceEnvConfig = field(default_factory=SalesforceEnvConfig)

    @classmethod
    def from_file(cls, path: str | Path) -> MigrationSettings:
        """Load settings from a JSON config file."""
        with open(path) as f:
            data = json.load(f)

        settings = cls(
            batch_size=data.get("batch_size", 200),
            max_retries=data.get("max_retries", 3),
            dry_run=data.get("dry_run", False),
            continue_on_error=data.get("continue_on_error", True),
            log_dir=data.get("log_dir", "migration_logs"),
            export_errors=data.get("export_errors", True),
            parallel_objects=data.get("parallel_objects", False),
            upsert_external_id_field=data.get("upsert_external_id_field"),
            object_order=data.get("object_order", []),
        )

        if "source" in data:
            src = data["source"]
            settings.source = SalesforceEnvConfig(
                username=src.get("username", ""),
                password=src.get("password", ""),
                security_token=src.get("security_token", ""),
                domain=src.get("domain", "login"),
            )
        else:
            settings.source = SalesforceEnvConfig.from_env("SF_SOURCE_")

        if "destination" in data:
            dst = data["destination"]
            settings.destination = SalesforceEnvConfig(
                username=dst.get("username", ""),
                password=dst.get("password", ""),
                security_token=dst.get("security_token", ""),
                domain=dst.get("domain", "login"),
            )
        else:
            settings.destination = SalesforceEnvConfig.from_env("SF_DEST_")

        return settings

    @classmethod
    def from_env(cls) -> MigrationSettings:
        """Load settings from environment variables."""
        return cls(
            source=SalesforceEnvConfig.from_env("SF_SOURCE_"),
            destination=SalesforceEnvConfig.from_env("SF_DEST_"),
        )
