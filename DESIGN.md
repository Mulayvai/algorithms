# Salesforce Migration Batch Framework - Design Document

## 1. Overview

This design extends the existing `sf_migration` framework to support a **generic, configuration-driven batch migration** from Salesforce Classic (Blue) to Lightning (Green). The framework reads mapping, validation, and transformation rules from an Excel sheet stored in Salesforce `ContentVersion`, processes records in bulk, and produces a CSV output with per-field failure comments for review.

---

## 2. Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     CLI / Entry Point                        │
│                  (cli.py: migrate command)                    │
└──────────────────────┬──────────────────────────────────────┘
                       │
         ┌─────────────▼──────────────┐
         │   ContentVersionLoader     │
         │  (Download XLS from SF)    │
         └─────────────┬──────────────┘
                       │
         ┌─────────────▼──────────────┐
         │      ExcelParser           │
         │  (Parse mapping sheet)     │
         │  - Field Mappings          │
         │  - Validation Rules        │
         │  - Transformation Rules    │
         └─────────────┬──────────────┘
                       │
         ┌─────────────▼──────────────┐
         │   MigrationBatchRunner     │
         │  (Generic batch processor) │
         │                            │
         │  ┌──────────────────────┐  │
         │  │ 1. Extract (SOQL)    │  │
         │  │ 2. Pre-process       │  │
         │  │    (strip spaces)    │  │
         │  │ 3. Validate          │  │
         │  │    (ABN/ACN/custom)  │  │
         │  │ 4. Transform         │  │
         │  │    (ABR lookup/map)  │  │
         │  │ 5. Post-validate     │  │
         │  │ 6. Generate CSV      │  │
         │  └──────────────────────┘  │
         └─────────────┬──────────────┘
                       │
        ┌──────────────┼──────────────┐
        ▼              ▼              ▼
  ┌──────────┐  ┌───────────┐  ┌──────────┐
  │ ABR      │  │ Validation│  │ CSV      │
  │ Service  │  │ Engine    │  │ Report   │
  │ Client   │  │ (ABN/ACN) │  │ Generator│
  └──────────┘  └───────────┘  └──────────┘
```

---

## 3. Component Design

### 3.1 ContentVersion Loader (`connectors/content_version_loader.py`)

Downloads Excel files from Salesforce ContentVersion.

```
ContentVersionLoader
├── fetch_by_title(title: str) -> bytes
├── fetch_by_id(content_version_id: str) -> bytes
└── fetch_latest(title: str) -> bytes
```

- Queries ContentVersion by Title or Id
- Downloads VersionData (binary)
- Returns bytes for openpyxl to parse

### 3.2 ABN/ACN Validators (`engines/abn_acn_validator.py`)

#### ABN Validation (Modulus 89)
1. Strip spaces, verify 11 digits
2. Subtract 1 from first digit
3. Multiply each digit by weights: [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]
4. Sum products; valid if sum % 89 == 0

#### ACN Validation (Checksum)
1. Strip spaces, verify 9 digits
2. Multiply first 8 digits by weights: [8, 7, 6, 5, 4, 3, 2, 1]
3. Sum products, find remainder (sum % 10)
4. Check digit = (10 - remainder) % 10
5. Valid if check digit == 9th digit

### 3.3 ABR Service Client (`connectors/abr_client.py`)

Integrates with the Australian Business Register (ABR) API.

```
ABRClient
├── __init__(guid: str)
├── lookup_abn(abn: str) -> ABRResult
├── lookup_acn(acn: str) -> ABRResult
├── is_registered(abn: str) -> bool
├── get_abn_for_acn(acn: str) -> Optional[str]
└── get_acn_for_abn(abn: str) -> Optional[str]

ABRResult
├── abn: str
├── acn: Optional[str]
├── is_active: bool
├── entity_name: str
└── status: str
```

- Uses ABR XML API (https://abr.business.gov.au)
- Caches results to minimize API calls during batch
- Returns structured result with registration status

### 3.4 CSV Report Generator (`utils/csv_report.py`)

Generates migration output CSV with per-field failure comments.

```
CSVReportGenerator
├── generate(records: List[MigrationRecord], config: MigrationConfig) -> str
├── _build_header_row(config) -> List[str]
├── _build_data_row(record) -> List[str]
└── _build_comment_column(record) -> str
```

**Output CSV Format:**
```
Source_ABN | Source_ACN | Target_ABN | Target_ACN | ... | __migration_status | __migration_comments
83914571673 | 123456789 | 83914571673 | 123456789 | ... | SUCCESS |
12345678901 | | | | ... | FAILED | ABN: Failed modulus 89 check; ABN: Not registered on ABR
```

Each row includes:
- All source field values
- All target (transformed) field values
- `__migration_status`: SUCCESS / FAILED / WARNING
- `__migration_comments`: Semicolon-separated list of all validation/transformation failures
- `__migration_record_id`: Source record Id for reconciliation

### 3.5 Migration Batch Runner (`engines/batch_runner.py`)

Generic, object-agnostic batch processor.

```
MigrationBatchRunner
├── __init__(sf_client, config, abr_client, batch_size)
├── run(object_name: str, where_clause: str) -> MigrationResult
├── _extract_batch(offset, limit) -> List[dict]
├── _preprocess(record: dict) -> dict
├── _validate_record(record: dict) -> List[ValidationError]
├── _transform_record(record: dict) -> dict
├── _generate_report(records) -> str
└── _ensure_idempotent(records) -> List[dict]
```

**Idempotency (AC04):**
- Uses an external ID field or a `__migration_hash` custom field
- Computes hash of source field values
- Skips records where hash matches (already migrated correctly)
- Prevents duplicates on re-runs

### 3.6 ABN/ACN Transformation Rules (`engines/abn_acn_transforms.py`)

Implements the specific business rules from the mapping table.

```
ABNACNTransformEngine
├── transform_abn(record, abr_client) -> TransformResult
├── transform_acn(record, abr_client) -> TransformResult
├── _strip_spaces(value: str) -> str
└── _flag_unregistered(field, value) -> str

TransformResult
├── value: Optional[str]
├── status: str  (mapped | derived | null | flagged)
├── comments: List[str]
```

**ABN Transformation Logic:**
```
1. Strip spaces from ABN_c
2. IF ABN_c is valid (mod 89) AND registered on ABR:
   → Map ABN_c directly
3. ELIF ABN_c is NULL and ACN_c is NOT NULL:
   a. Validate ACN_c and check ABR
   b. IF ABR has ABN for that ACN → map ABN from ABR
   c. ELSE → map NULL
4. IF ABN not registered on ABR → flag with status code
```

**ACN Transformation Logic:**
```
1. Strip spaces from ACN_c
2. IF ACN_c is valid (checksum) AND registered on ABR:
   → Map ACN_c directly
3. ELIF ACN_c is NULL and ABN_c is NOT NULL:
   a. Validate ABN_c and check ABR
   b. IF ABR has ACN for that ABN → map ACN from ABR
   c. ELSE → map NULL
4. IF ACN not registered on ABR → flag with status code
```

---

## 4. Data Flow

```
Excel (ContentVersion)          Salesforce Source (Blue)
        │                              │
        ▼                              ▼
  Parse Mappings              Extract Records (SOQL)
        │                              │
        └──────────┬───────────────────┘
                   ▼
           Pre-process Records
           (strip spaces, normalize)
                   │
                   ▼
           Validate (ABN mod89, ACN checksum)
                   │
                   ▼
           Transform (ABR lookup, cross-field derivation)
                   │
                   ▼
           Post-validate (required fields, business rules)
                   │
           ┌───────┴────────┐
           ▼                ▼
     CSV Report        Audit Log
     (with comments)   (field-level)
```

---

## 5. Audit & Reconciliation (AC03)

### Audit Log Structure
```
timestamp | record_id | field | action | source_value | target_value | rule | comment
```

- Every transformation logged with before/after values
- Every validation failure logged with rule reference
- Null assignments explicitly logged with reason
- Summary counts: total, success, failed, skipped, flagged

### Reconciliation Support
- Source record count vs processed count
- Field-level comparison between source and target
- Hash-based duplicate detection
- Export reconciliation report as separate CSV

---

## 6. Re-run Safety (AC04)

1. **Hash-based idempotency**: Each record's source fields are hashed; stored in `__migration_hash__c`
2. **Skip-if-unchanged**: On re-run, records with matching hash are skipped
3. **Force mode**: Optional `--force` flag to re-process all records
4. **Audit trail**: Re-run logs show which records were skipped vs reprocessed

---

## 7. Generic Object Support

The framework is fully object-agnostic:
- Object name passed as parameter (`--object Account`)
- Field mappings come entirely from Excel
- Validation/transformation rules are configuration-driven
- Custom validators (ABN/ACN) registered by rule name in Excel
- Any object can use the same batch runner

**Excel Mapping Sheet Example for a different object (Contact):**
```
Source API Name | Target API Name | Transform Type | Validation Rule
FirstName       | FirstName       | DIRECT_COPY    |
Email           | Email__c        | LOWERCASE      | EMAIL_FORMAT
Phone           | Phone__c        | TRIM           | PHONE_FORMAT
```

---

## 8. File Structure (New/Modified)

```
sf_migration/
├── connectors/
│   ├── abr_client.py              [NEW] ABR API integration
│   └── content_version_loader.py  [NEW] ContentVersion downloader
├── engines/
│   ├── abn_acn_validator.py       [NEW] ABN/ACN validation logic
│   ├── abn_acn_transforms.py      [NEW] ABN/ACN transformation rules
│   ├── batch_runner.py            [NEW] Generic batch migration runner
│   ├── validator.py               [MOD] Register ABN/ACN validators
│   └── transformer.py             [MOD] Register ABN/ACN transforms
├── utils/
│   ├── csv_report.py              [NEW] CSV report with comments
│   └── logger.py                  [MOD] Audit log support
├── cli.py                         [MOD] New CLI options
└── models.py                      [MOD] New model classes
tests/
├── test_abn_acn_validator.py      [NEW]
├── test_abr_client.py             [NEW]
├── test_batch_runner.py           [NEW]
└── test_csv_report.py             [NEW]
```

---

## 9. Configuration

### config.json additions
```json
{
  "abr": {
    "guid": "YOUR_ABR_GUID",
    "cache_ttl_seconds": 3600,
    "timeout_seconds": 30
  },
  "content_version": {
    "title": "Account_Migration_Mapping_v1.xlsx",
    "content_version_id": null
  },
  "migration": {
    "object_name": "Account",
    "where_clause": "RecordType.DeveloperName = 'New_Dev'",
    "idempotency_field": "Migration_Hash__c",
    "flag_field": "Migration_Status__c",
    "flag_value_unregistered": "ABR_NOT_REGISTERED",
    "output_dir": "migration_output"
  }
}
```

---

## 10. CLI Usage

```bash
# Run Account migration
sf-migrate migrate \
  --config config.json \
  --object Account \
  --content-version-title "Account_Migration_Mapping.xlsx" \
  --where "RecordType.DeveloperName = 'New_Dev'" \
  --batch-size 200 \
  --output-dir migration_output

# Dry run (validate only, produce CSV report)
sf-migrate migrate \
  --config config.json \
  --object Account \
  --dry-run \
  --content-version-title "Account_Migration_Mapping.xlsx"

# Validate Excel mapping only
sf-migrate validate \
  --config config.json \
  --content-version-title "Account_Migration_Mapping.xlsx"

# Force re-run (reprocess all records)
sf-migrate migrate \
  --config config.json \
  --object Account \
  --force
```
