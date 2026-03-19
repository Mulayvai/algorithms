# Salesforce Data Migration Batch Design — Blue (Classic) to Green (Lightning)

## 1. Overview

A **generic, metadata-driven Apex Batch framework** that migrates Account data from the Blue (Classic) system to the Green (Lightning) system. The batch reads mapping, validation, and transformation rules from a **Custom Metadata / Custom Setting** (originally sourced from an XLS sheet) and processes records in bulk with full audit, reconciliation, and safe re-run support.

---

## 2. Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────┐
│                        XLS Mapping Sheet                            │
│  (Field Mapping · Validation Rules · Transformation Rules)          │
└──────────────────────────┬──────────────────────────────────────────┘
                           │  One-time import via
                           │  Data Loader / CSV Import
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│               Custom Metadata Types (Config Layer)                  │
│                                                                     │
│  Migration_Field_Mapping__mdt    — source → target field map        │
│  Migration_Validation_Rule__mdt  — validation rules (ABR, null etc) │
│  Migration_Transform_Rule__mdt   — transformation/derivation rules  │
└──────────────────────────┬──────────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                  GenericMigrationBatch (Batchable)                   │
│                                                                     │
│  start()  → Query Blue Accounts (New Dev specific only)             │
│  execute()→ For each chunk:                                         │
│             1. Load mappings & rules from metadata                  │
│             2. Validate each record (MigrationValidator)            │
│             3. Transform each record (MigrationTransformer)         │
│             4. Map source→target fields (MigrationFieldMapper)      │
│             5. Upsert to Green using External Id (idempotent)       │
│             6. Log results to Migration_Log__c                      │
│  finish() → Write summary to Migration_Run__c, send notification    │
└──────────────────────────┬──────────────────────────────────────────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
     Migration_Log__c  Migration_Run__c  Email/Platform Event
     (per-record)      (per-batch-run)   (notification)
```

---

## 3. Custom Metadata Types (XLS → Metadata)

The XLS sheet is imported once into three Custom Metadata Types. This makes the batch fully config-driven — no code changes needed when mappings change.

### 3.1 Migration_Field_Mapping__mdt

| Field                  | Type     | Description                                      |
|------------------------|----------|--------------------------------------------------|
| Object_Name__c         | Text     | e.g. `Account`                                   |
| Source_Field__c        | Text     | Blue field API name e.g. `ABN_Number__c`         |
| Target_Field__c        | Text     | Green field API name e.g. `ABN__c`               |
| Is_Required__c         | Checkbox | Whether the target field is mandatory             |
| Default_Value__c       | Text     | Default value if source is null                   |
| Is_Active__c           | Checkbox | Toggle mapping on/off without code change         |
| Sequence__c            | Number   | Processing order                                  |

### 3.2 Migration_Validation_Rule__mdt

| Field                  | Type     | Description                                       |
|------------------------|----------|---------------------------------------------------|
| Object_Name__c         | Text     | e.g. `Account`                                    |
| Field_Name__c          | Text     | Field to validate e.g. `ABN__c`                   |
| Validation_Type__c     | Picklist | `ABN_CHECK`, `ACN_CHECK`, `REGEX`, `NOT_NULL`, `PICKLIST_CHECK`, `LENGTH_CHECK` |
| Validation_Param__c    | Text     | Regex pattern, picklist values (CSV), max length   |
| Error_Message__c       | Text     | Human-readable error message                       |
| Is_Blocking__c         | Checkbox | If true, record is flagged & skipped; if false, warning only |
| Is_Active__c           | Checkbox | Toggle rule on/off                                 |

### 3.3 Migration_Transform_Rule__mdt

| Field                   | Type     | Description                                       |
|-------------------------|----------|---------------------------------------------------|
| Object_Name__c          | Text     | e.g. `Account`                                    |
| Source_Field__c         | Text     | Input field(s) — can be comma-separated           |
| Target_Field__c         | Text     | Output field on Green                              |
| Transform_Type__c       | Picklist | `VALUE_MAP`, `CONCATENATE`, `UPPERCASE`, `TRIM`, `DATE_FORMAT`, `LOOKUP`, `FORMULA`, `CONDITIONAL` |
| Transform_Param__c      | LongText | JSON config e.g. `{"OldVal":"NewVal"}` or formula  |
| Condition__c            | Text     | Optional condition e.g. `RecordType='Business'`    |
| Null_Handling__c        | Picklist | `SKIP`, `DEFAULT`, `ERROR`                         |
| Is_Active__c            | Checkbox | Toggle rule on/off                                 |

---

## 4. Custom Objects (Logging & Audit)

### 4.1 Migration_Run__c (One record per batch execution)

| Field                    | Type      | Description                               |
|--------------------------|-----------|-------------------------------------------|
| Run_Id__c                | Text(Ext) | Unique run identifier (External Id)       |
| Object_Name__c           | Text      | `Account`                                 |
| Status__c                | Picklist  | `Running`, `Completed`, `Failed`          |
| Total_Records__c         | Number    | Total records queried                     |
| Success_Count__c         | Number    | Records successfully migrated             |
| Error_Count__c           | Number    | Records that failed validation            |
| Warning_Count__c         | Number    | Records with non-blocking warnings        |
| Skip_Count__c            | Number    | Records skipped (already migrated)        |
| Started_At__c            | DateTime  | Batch start time                          |
| Completed_At__c          | DateTime  | Batch end time                            |
| Executed_By__c           | Lookup    | User who triggered the run                |

### 4.2 Migration_Log__c (One record per source record processed)

| Field                    | Type      | Description                                |
|--------------------------|-----------|--------------------------------------------|
| Migration_Run__c         | Lookup    | Parent run record                          |
| Source_Record_Id__c      | Text      | Blue record Id                             |
| Target_Record_Id__c      | Text      | Green record Id (after upsert)             |
| Status__c                | Picklist  | `Success`, `Error`, `Warning`, `Skipped`   |
| Validation_Errors__c     | LongText  | JSON array of validation failures          |
| Transform_Log__c         | LongText  | JSON array of transformations applied      |
| Null_Assignments__c      | LongText  | Fields set to null due to rule conditions  |
| Field_Snapshot_Source__c | LongText  | JSON of source field values (for reconciliation) |
| Field_Snapshot_Target__c | LongText  | JSON of target field values (for reconciliation) |

---

## 5. Apex Class Design

### 5.1 Class Diagram

```
┌──────────────────────────────────┐
│   GenericMigrationBatch          │  implements Database.Batchable<SObject>,
│──────────────────────────────────│               Database.Stateful
│  - objectName : String           │
│  - runId : String                │
│  - successCount : Integer        │
│  - errorCount : Integer          │
│  - totalCount : Integer          │
│──────────────────────────────────│
│  + start(BC) : QueryLocator      │
│  + execute(BC, List<SObject>)    │
│  + finish(BC)                    │
└──────────┬───────────────────────┘
           │ delegates to
           ▼
┌────────────────────────┐  ┌──────────────────────────┐  ┌───────────────────────────┐
│  MigrationFieldMapper  │  │  MigrationValidator      │  │  MigrationTransformer     │
│────────────────────────│  │──────────────────────────│  │───────────────────────────│
│  + mapFields(          │  │  + validate(             │  │  + transform(             │
│      SObject,          │  │      SObject,            │  │      SObject,             │
│      List<Mapping>)    │  │      List<Rule>)         │  │      List<Rule>)          │
│    : SObject           │  │    : ValidationResult    │  │    : TransformResult      │
└────────────────────────┘  └──────────────────────────┘  └───────────────────────────┘

┌─────────────────────────┐  ┌──────────────────────────┐
│  MigrationConfigLoader  │  │  MigrationLogger         │
│─────────────────────────│  │──────────────────────────│
│  + getFieldMappings()   │  │  + logRecord(...)        │
│  + getValidationRules() │  │  + logRunSummary(...)    │
│  + getTransformRules()  │  │  + sendNotification(...) │
└─────────────────────────┘  └──────────────────────────┘

┌─────────────────────────┐
│  ABRValidationService   │  (ABN/ACN specific validation)
│─────────────────────────│
│  + isValidABN(String)   │
│  + isValidACN(String)   │
└─────────────────────────┘
```

### 5.2 Execution Flow (per execute() chunk)

```
For each SObject record in chunk:
  │
  ├─ 1. Check if already migrated (Migration_Log__c with Status=Success exists)
  │     └─ YES → mark as Skipped, continue
  │
  ├─ 2. Run MigrationValidator.validate(record, validationRules)
  │     ├─ Blocking error → flag record, log errors, increment errorCount, continue
  │     └─ Non-blocking warning → log warning, continue processing
  │
  ├─ 3. Run MigrationTransformer.transform(record, transformRules)
  │     └─ Apply VALUE_MAP, CONCATENATE, LOOKUP, CONDITIONAL etc.
  │     └─ Log null assignments when condition causes null
  │
  ├─ 4. Run MigrationFieldMapper.mapFields(record, fieldMappings)
  │     └─ Build target SObject with mapped field values
  │
  ├─ 5. Capture Field_Snapshot_Source (JSON of source values)
  │
  └─ Collect mapped target record for bulk upsert

After loop:
  │
  ├─ 6. Database.upsert(targetRecords, externalIdField, false)  ← allOrNone=false
  │     └─ Process SaveResults → log success/failure per record
  │
  ├─ 7. Capture Field_Snapshot_Target (JSON of target values post-upsert)
  │
  └─ 8. Insert Migration_Log__c records (bulk)
```

---

## 6. Key Apex Classes — Responsibility & Signatures

### 6.1 GenericMigrationBatch

```
Purpose  : Main batch orchestrator. Config-driven, stateful for counters.
Scope    : Queries only "New Dev" specific Accounts from Blue.
Idempotent: Uses External Id upsert + skip-already-migrated logic.

Constructor Parameters:
  - objectName   (String)  : 'Account'
  - filterClause (String)  : 'Record_Source__c = \'New_Dev\'' (New Dev specific)
  - batchSize    (Integer) : default 200
  - dryRun       (Boolean) : if true, validate & transform but skip DML

start() Query:
  SELECT {dynamicFieldList from mappings}
  FROM Account
  WHERE Record_Source__c = 'New_Dev'
    AND IsActive__c = true
```

### 6.2 MigrationConfigLoader

```
Purpose: Load all active metadata records for a given object, cache in batch scope.

Methods:
  + getFieldMappings(objectName)    → List<Migration_Field_Mapping__mdt>
  + getValidationRules(objectName)  → List<Migration_Validation_Rule__mdt>
  + getTransformRules(objectName)   → List<Migration_Transform_Rule__mdt>
```

### 6.3 MigrationValidator

```
Purpose: Validate a source record against all active validation rules.

Methods:
  + validate(SObject record, List<Migration_Validation_Rule__mdt> rules)
      → MigrationValidator.ValidationResult

ValidationResult:
  - isValid        : Boolean (true if no blocking errors)
  - errors         : List<String>  (blocking validation failures)
  - warnings       : List<String>  (non-blocking warnings)

Supported Validation Types:
  - NOT_NULL      : Field must not be blank
  - ABN_CHECK     : 11-digit ABN with modulus 89 check (via ABRValidationService)
  - ACN_CHECK     : 9-digit ACN with modulus check (via ABRValidationService)
  - REGEX         : Match against Validation_Param__c pattern
  - PICKLIST_CHECK: Value must be in allowed CSV list
  - LENGTH_CHECK  : String length ≤ Validation_Param__c
```

### 6.4 ABRValidationService

```
Purpose: Dedicated ABN/ACN validation per Australian Business Register rules.

Methods:
  + isValidABN(String abn) → Boolean
      - Strip spaces, must be exactly 11 digits
      - Apply ABN weighting algorithm (subtract 1 from first digit,
        multiply by weights [10,1,3,5,7,9,11,13,15,17,19], sum mod 89 == 0)

  + isValidACN(String acn) → Boolean
      - Strip spaces, must be exactly 9 digits
      - Apply ACN weighting algorithm (weights [8,7,6,5,4,3,2,1],
        sum mod 10 complement check)
```

### 6.5 MigrationTransformer

```
Purpose: Apply transformation rules to derive target field values.

Methods:
  + transform(SObject record, List<Migration_Transform_Rule__mdt> rules)
      → MigrationTransformer.TransformResult

TransformResult:
  - transformedValues : Map<String, Object>  (field → new value)
  - transformLog      : List<String>         (what was transformed and why)
  - nullAssignments   : List<String>         (fields set to null due to conditions)

Supported Transform Types:
  - VALUE_MAP    : JSON map {"OldValue":"NewValue"} — e.g. status code mapping
  - CONCATENATE  : Join multiple source fields with separator
  - UPPERCASE    : Convert to uppercase
  - TRIM         : Trim whitespace
  - DATE_FORMAT  : Reformat date string
  - LOOKUP       : Query related object to resolve reference
  - CONDITIONAL  : If condition met → apply value, else null (logged)
  - FORMULA      : Evaluate simple expression from Transform_Param__c
```

### 6.6 MigrationFieldMapper

```
Purpose: Map validated+transformed source fields to target SObject fields.

Methods:
  + mapFields(SObject sourceRecord,
              Map<String,Object> transformedValues,
              List<Migration_Field_Mapping__mdt> mappings)
      → SObject (target record with all mapped fields populated)

Logic:
  For each active mapping (ordered by Sequence__c):
    1. Check if transformedValues has a value for this field → use it
    2. Else get value from sourceRecord.get(Source_Field__c)
    3. If null and Default_Value__c is set → use default
    4. Set on target SObject via Target_Field__c
```

### 6.7 MigrationLogger

```
Purpose: Persist audit logs and run summaries.

Methods:
  + createRunRecord(objectName, executedBy) → Migration_Run__c (insert)
  + logRecords(List<Migration_Log__c> logs)  → void (bulk insert)
  + finalizeRun(runId, successCount, errorCount, warningCount, skipCount) → void (update)
  + sendNotification(runId) → void (email or platform event)
```

---

## 7. Acceptance Criteria Traceability

| AC   | Requirement                                    | How It's Addressed                                                      |
|------|------------------------------------------------|-------------------------------------------------------------------------|
| AC01 | Only mapped attributes                         | `Migration_Field_Mapping__mdt` drives which fields are processed        |
| AC01 | Only New Dev specific Accounts                 | `start()` WHERE clause filters `Record_Source__c = 'New_Dev'`           |
| AC01 | Source from Classic, follow business rules      | Query from Blue org, transform via `Migration_Transform_Rule__mdt`      |
| AC01 | Outcome reflected in extracted file             | `Migration_Log__c` with source/target snapshots; exportable via report  |
| AC02 | ABR validation (ABN/ACN)                       | `ABRValidationService` with modulus algorithms; blocking flag           |
| AC02 | Logs: validation failures                      | `Migration_Log__c.Validation_Errors__c` (JSON)                         |
| AC02 | Logs: transformation outcomes                  | `Migration_Log__c.Transform_Log__c` (JSON)                             |
| AC02 | Logs: null assignments                         | `Migration_Log__c.Null_Assignments__c` (JSON)                          |
| AC03 | Source vs target reconciliation                | `Field_Snapshot_Source__c` and `Field_Snapshot_Target__c` on each log   |
| AC03 | Record counts verifiable                       | `Migration_Run__c` with Total/Success/Error/Warning/Skip counts        |
| AC03 | Audit logs for transformed/derived values      | `Transform_Log__c` captures every transformation applied                |
| AC04 | Safe re-runs, no duplicates                    | `Database.upsert` with External Id + skip-already-migrated check       |
| AC04 | Previously migrated records not overwritten     | Check `Migration_Log__c` Status=Success before processing               |
| AC04 | Bulk processing                                | `Database.Batchable` with configurable batch size (default 200)         |

---

## 8. Re-run / Idempotency Strategy

```
┌─ Record already in Migration_Log__c with Status = 'Success'?
│    YES → Skip (increment skipCount)
│    NO  → Process normally
│
├─ Record previously failed (Status = 'Error')?
│    YES → Re-process (allows data remediation re-runs)
│    NO  → First-time processing
│
└─ Upsert uses External Id field (e.g. Blue_Account_Id__c on Green Account)
     → Ensures no duplicate creation even if log check is bypassed
```

---

## 9. Dry Run Mode

When `dryRun = true`:
- All validation and transformation logic runs normally
- All logs are created (Migration_Log__c) with status indicators
- **No DML** is performed on Account (upsert is skipped)
- Allows pre-migration review of what *would* happen

---

## 10. Invocation

```apex
// Standard run
Id jobId = Database.executeBatch(
    new GenericMigrationBatch('Account', 'Record_Source__c = \'New_Dev\'', 200, false),
    200
);

// Dry run (no DML on target)
Id jobId = Database.executeBatch(
    new GenericMigrationBatch('Account', 'Record_Source__c = \'New_Dev\'', 200, true),
    200
);
```

---

## 11. File / Class Inventory

| # | Class Name               | Type          | Description                              |
|---|--------------------------|---------------|------------------------------------------|
| 1 | GenericMigrationBatch    | Batch Class   | Main orchestrator                        |
| 2 | MigrationConfigLoader    | Utility       | Loads metadata config                    |
| 3 | MigrationValidator       | Service       | Validates records against rules          |
| 4 | ABRValidationService     | Service       | ABN/ACN specific validation              |
| 5 | MigrationTransformer     | Service       | Applies transformation rules             |
| 6 | MigrationFieldMapper     | Service       | Maps source→target fields                |
| 7 | MigrationLogger          | Service       | Writes logs and run summaries            |
| 8 | MigrationTestDataFactory | Test Utility  | Creates test metadata and records        |
| 9 | GenericMigrationBatchTest| Test Class    | Unit tests for batch and all services    |

---

## 12. XLS Sheet Format (Reference)

The XLS sheet that feeds the metadata should have three tabs:

**Tab 1: Field Mapping**
| Source Object | Source Field | Target Field | Required | Default Value | Active | Sequence |

**Tab 2: Validation Rules**
| Object | Field | Type | Parameter | Error Message | Blocking | Active |

**Tab 3: Transformation Rules**
| Object | Source Field(s) | Target Field | Type | Parameter (JSON) | Condition | Null Handling | Active |

Import process: Export each tab as CSV → use Metadata API or SFDX to deploy as Custom Metadata records.

---

## 13. Assumptions & Constraints

1. Migration runs within a **single Salesforce org** (Blue and Green are distinguished by record attributes, not separate orgs)
2. If cross-org, a middleware (MuleSoft/Informatica) handles extraction; this batch handles the Green-side load
3. External Id field (e.g. `Blue_Account_Id__c`) exists on Green Account for upsert
4. Governor limits: batch size of 200 stays within 10,000 DML rows per transaction
5. Custom Metadata records are deployed via change set / SFDX (not runtime-editable)
6. ABN/ACN validation follows the standard Australian Business Register algorithm
