"""Data models for migration configuration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class TransformType(str, Enum):
    """Supported transformation types."""

    DIRECT_COPY = "direct_copy"
    CONCATENATE = "concatenate"
    SPLIT = "split"
    LOOKUP = "lookup"
    DEFAULT_VALUE = "default_value"
    FORMAT_DATE = "format_date"
    UPPERCASE = "uppercase"
    LOWERCASE = "lowercase"
    TRIM = "trim"
    REPLACE = "replace"
    SUBSTRING = "substring"
    CUSTOM = "custom"
    MAP_VALUES = "map_values"
    FORMULA = "formula"


class ValidationType(str, Enum):
    """Supported validation types."""

    REQUIRED = "required"
    DATA_TYPE = "data_type"
    MAX_LENGTH = "max_length"
    MIN_LENGTH = "min_length"
    REGEX = "regex"
    PICKLIST = "picklist"
    UNIQUE = "unique"
    RANGE = "range"
    CUSTOM = "custom"
    CROSS_FIELD = "cross_field"


class MigrationStatus(str, Enum):
    """Status of a migration record through the pipeline."""

    PENDING = "pending"
    PREPROCESSED = "preprocessed"
    TRANSFORMED = "transformed"
    VALIDATED = "validated"
    MIGRATED = "migrated"
    FAILED = "failed"
    SKIPPED = "skipped"
    FLAGGED = "flagged"


@dataclass
class FieldMapping:
    """Represents a source-to-destination field mapping."""

    source_object: str
    source_field: str
    destination_object: str
    destination_field: str
    transform_type: TransformType = TransformType.DIRECT_COPY
    transform_params: dict[str, Any] = field(default_factory=dict)
    is_required: bool = False
    default_value: Any = None
    notes: str = ""


@dataclass
class ValidationRule:
    """Represents a validation rule for a field."""

    object_name: str
    field_name: str
    validation_type: ValidationType
    params: dict[str, Any] = field(default_factory=dict)
    error_message: str = ""


@dataclass
class TransformRule:
    """Represents a transformation rule."""

    source_object: str
    source_fields: list[str]
    destination_object: str
    destination_field: str
    transform_type: TransformType
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass
class MigrationConfig:
    """Complete migration configuration parsed from Excel."""

    field_mappings: list[FieldMapping] = field(default_factory=list)
    validation_rules: list[ValidationRule] = field(default_factory=list)
    transform_rules: list[TransformRule] = field(default_factory=list)

    @property
    def source_objects(self) -> set[str]:
        return {m.source_object for m in self.field_mappings}

    @property
    def destination_objects(self) -> set[str]:
        return {m.destination_object for m in self.field_mappings}

    @property
    def object_pairs(self) -> list[tuple[str, str]]:
        """Unique (source_object, dest_object) pairs preserving order."""
        seen = set()
        pairs = []
        for m in self.field_mappings:
            key = (m.source_object, m.destination_object)
            if key not in seen:
                seen.add(key)
                pairs.append(key)
        return pairs


@dataclass
class AuditEntry:
    """A single audit log entry tracking a field-level action during migration."""

    timestamp: str = ""
    record_id: str = ""
    field: str = ""
    action: str = ""  # preprocess | validate | transform | flag | skip | null_assign
    source_value: str = ""
    target_value: str = ""
    rule: str = ""
    comment: str = ""

    def __post_init__(self) -> None:
        if not self.timestamp:
            self.timestamp = datetime.now().isoformat()

    def to_dict(self) -> dict[str, str]:
        return {
            "timestamp": self.timestamp,
            "record_id": self.record_id,
            "field": self.field,
            "action": self.action,
            "source_value": self.source_value,
            "target_value": self.target_value,
            "rule": self.rule,
            "comment": self.comment,
        }


@dataclass
class MigrationRecord:
    """A single record being migrated, with tracking metadata."""

    source_id: str
    source_object: str
    source_data: dict[str, Any]
    destination_object: str
    transformed_data: dict[str, Any] = field(default_factory=dict)
    destination_id: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    status: str = "pending"  # pending | transformed | validated | migrated | failed
    field_comments: dict[str, list[str]] = field(default_factory=dict)
    field_flags: dict[str, str] = field(default_factory=dict)
    migration_hash: str = ""

    def add_field_comment(self, field_name: str, comment: str) -> None:
        """Add a per-field comment for the CSV report."""
        self.field_comments.setdefault(field_name, []).append(comment)

    def set_field_flag(self, field_name: str, flag: str) -> None:
        """Set a flag code on a specific field."""
        self.field_flags[field_name] = flag

    @property
    def all_comments(self) -> str:
        """Combine all errors, warnings, and field comments into a single string."""
        parts = []
        parts.extend(self.errors)
        parts.extend([f"WARNING: {w}" for w in self.warnings])
        for fname, comments in self.field_comments.items():
            for c in comments:
                parts.append(f"{fname}: {c}")
        return "; ".join(parts)

    @property
    def all_flags(self) -> str:
        """Combine all field flags into a single string."""
        return "; ".join(f"{k}={v}" for k, v in self.field_flags.items() if v)


@dataclass
class MigrationResult:
    """Result summary for a migration run."""

    total_records: int = 0
    successful: int = 0
    failed: int = 0
    skipped: int = 0
    flagged: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    id_mapping: dict[str, str] = field(default_factory=dict)  # source_id -> dest_id
    output_files: list[str] = field(default_factory=list)
