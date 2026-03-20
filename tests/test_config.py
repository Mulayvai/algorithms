"""Tests for configuration loading."""

import json
import tempfile
from pathlib import Path

import pytest

from sf_migration.config import (
    ABRConfig,
    BatchMigrationConfig,
    ContentVersionConfig,
    MigrationSettings,
    SalesforceEnvConfig,
)


class TestSalesforceEnvConfig:
    def test_defaults(self):
        config = SalesforceEnvConfig()
        assert config.domain == "login"
        assert config.client_id == "sf-migration-utility"

    def test_from_env(self, monkeypatch):
        monkeypatch.setenv("TEST_USERNAME", "admin@test.com")
        monkeypatch.setenv("TEST_PASSWORD", "secret")
        monkeypatch.setenv("TEST_SECURITY_TOKEN", "token123")
        monkeypatch.setenv("TEST_DOMAIN", "test")

        config = SalesforceEnvConfig.from_env("TEST_")
        assert config.username == "admin@test.com"
        assert config.password == "secret"
        assert config.domain == "test"


class TestABRConfig:
    def test_defaults(self):
        config = ABRConfig()
        assert config.guid == ""
        assert config.timeout_seconds == 30

    def test_from_env(self, monkeypatch):
        monkeypatch.setenv("ABR_GUID", "test-guid-123")
        config = ABRConfig.from_env()
        assert config.guid == "test-guid-123"


class TestMigrationSettings:
    def test_from_file_with_all_sections(self):
        data = {
            "batch_size": 500,
            "dry_run": True,
            "source": {
                "username": "admin@source.com",
                "password": "pass1",
                "security_token": "tok1",
                "domain": "test",
            },
            "destination": {
                "username": "admin@dest.com",
                "password": "pass2",
                "security_token": "tok2",
                "domain": "test",
            },
            "abr": {
                "guid": "abr-guid-456",
                "timeout_seconds": 60,
            },
            "content_version": {
                "title": "Migration_Mapping.xlsx",
            },
            "migration": {
                "object_name": "Account",
                "where_clause": "Type = 'Customer'",
                "output_dir": "output",
            },
        }

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            f.flush()

            settings = MigrationSettings.from_file(f.name)

        assert settings.batch_size == 500
        assert settings.dry_run is True
        assert settings.source.username == "admin@source.com"
        assert settings.destination.username == "admin@dest.com"
        assert settings.abr.guid == "abr-guid-456"
        assert settings.abr.timeout_seconds == 60
        assert settings.content_version.title == "Migration_Mapping.xlsx"
        assert settings.batch_migration.object_name == "Account"
        assert settings.batch_migration.where_clause == "Type = 'Customer'"

    def test_from_file_without_optional_sections(self):
        data = {
            "batch_size": 100,
            "source": {"username": "admin@source.com", "password": "p", "security_token": "t"},
            "destination": {"username": "admin@dest.com", "password": "p", "security_token": "t"},
        }

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            f.flush()

            settings = MigrationSettings.from_file(f.name)

        assert settings.batch_size == 100
        assert settings.abr.guid == ""  # Default
        assert settings.batch_migration.object_name == "Account"  # Default
