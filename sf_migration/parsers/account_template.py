"""Generate Account-specific migration Excel template with ABN/ACN rules.

Creates a ready-to-use Excel workbook that demonstrates the full ABN/ACN
migration configuration for Account objects, including:
- Field mappings with custom ABN/ACN transform types
- Validation rules with ABN modulus 89 and ACN checksum checks
- Transformation rules for cross-field ABN/ACN derivation
"""

from __future__ import annotations

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


def generate_account_template(output_path: str) -> None:
    """Create an Account migration Excel workbook with ABN/ACN rules pre-configured."""
    wb = openpyxl.Workbook()

    # Styles
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill(start_color="2F5496", end_color="2F5496", fill_type="solid")
    section_fill = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")
    section_font = Font(bold=True, color="2F5496", size=10)
    thin_border = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin"),
    )

    def _style_headers(ws, headers: list[str]) -> None:
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
            cell.border = thin_border
            ws.column_dimensions[cell.column_letter].width = max(len(header) + 6, 18)

    def _add_row(ws, row_idx: int, data: list, fill=None) -> None:
        for col_idx, value in enumerate(data, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.border = thin_border
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if fill:
                cell.fill = fill
                cell.font = section_font

    # ═══════════════════════════════════════════════════════════
    # Sheet 1: Field Mappings
    # ═══════════════════════════════════════════════════════════
    ws_mappings = wb.active
    ws_mappings.title = "Field Mappings"
    mapping_headers = [
        "Source Object",
        "Source Field",
        "Destination Object",
        "Destination Field",
        "Transform Type",
        "Transform Params",
        "Required",
        "Default Value",
        "Notes",
    ]
    _style_headers(ws_mappings, mapping_headers)

    # ABN/ACN fields with custom transforms
    mappings_data = [
        # --- ABN/ACN (custom transform with ABR integration) ---
        [
            "Account", "ABN__c", "Account", "ABN__c", "custom",
            '{"function": "abn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"}',
            "No", "",
            "ABN: Validate mod89, check ABR. If null, derive from ACN via ABR. Flag if not registered.",
        ],
        [
            "Account", "ACN__c", "Account", "ACN__c", "custom",
            '{"function": "acn_transform", "abn_field": "ABN__c", "acn_field": "ACN__c"}',
            "No", "",
            "ACN: Validate checksum, check ABR. If null, derive from ABN via ABR. Flag if not registered.",
        ],
        # --- Standard Account fields ---
        ["Account", "Name", "Account", "Name", "direct_copy", "", "Yes", "", "Account name (required)"],
        ["Account", "Phone", "Account", "Phone", "trim", "", "No", "", "Trim whitespace"],
        ["Account", "Website", "Account", "Website", "lowercase", "", "No", "", "Normalize URL casing"],
        ["Account", "Industry", "Account", "Industry", "direct_copy", "", "No", "", "Industry picklist"],
        ["Account", "BillingStreet", "Account", "BillingStreet", "trim", "", "No", "", ""],
        ["Account", "BillingCity", "Account", "BillingCity", "trim", "", "No", "", ""],
        ["Account", "BillingState", "Account", "BillingState", "uppercase", "", "No", "", "State code"],
        ["Account", "BillingPostalCode", "Account", "BillingPostalCode", "trim", "", "No", "", ""],
        ["Account", "Type", "Account", "Type", "map_values",
         '{"mapping": {"Customer - Direct": "Client", "Customer - Channel": "Client", "Prospect": "Lead"}, "default": "Other"}',
         "No", "Other", "Map Classic picklist → Lightning values"],
    ]

    for row_idx, row_data in enumerate(mappings_data, 2):
        _add_row(ws_mappings, row_idx, row_data)

    # Highlight ABN/ACN rows
    for row_idx in [2, 3]:
        for col in range(1, len(mapping_headers) + 1):
            ws_mappings.cell(row=row_idx, column=col).fill = PatternFill(
                start_color="FFF2CC", end_color="FFF2CC", fill_type="solid"
            )

    # ═══════════════════════════════════════════════════════════
    # Sheet 2: Validation Rules
    # ═══════════════════════════════════════════════════════════
    ws_validation = wb.create_sheet("Validation Rules")
    validation_headers = [
        "Object Name",
        "Field Name",
        "Validation Type",
        "Params",
        "Error Message",
    ]
    _style_headers(ws_validation, validation_headers)

    validations_data = [
        # ABN validation
        [
            "Account", "ABN__c", "custom",
            '{"function": "abn_check"}',
            "ABN failed modulus 89 validation (must be 11 digits, weighted sum divisible by 89)",
        ],
        # ACN validation
        [
            "Account", "ACN__c", "custom",
            '{"function": "acn_check"}',
            "ACN failed checksum validation (must be 9 digits, check digit must match)",
        ],
        # Standard validations
        ["Account", "Name", "required", "", "Account Name is required"],
        ["Account", "Name", "max_length", '{"max": 255}', "Account Name exceeds 255 characters"],
        [
            "Account", "Phone", "regex",
            '{"pattern": "^[\\\\d\\\\s\\\\-\\\\+\\\\(\\\\)\\\\.]+$"}',
            "Phone contains invalid characters",
        ],
        [
            "Account", "Website", "regex",
            '{"pattern": "^https?://.*"}',
            "Website must start with http:// or https://",
        ],
        [
            "Account", "BillingPostalCode", "regex",
            '{"pattern": "^\\\\d{4}$"}',
            "Australian postcode must be exactly 4 digits",
        ],
        [
            "Account", "Type", "picklist",
            '{"values": ["Client", "Lead", "Other"]}',
            "Account Type must be Client, Lead, or Other",
        ],
    ]

    for row_idx, row_data in enumerate(validations_data, 2):
        _add_row(ws_validation, row_idx, row_data)

    # Highlight ABN/ACN rows
    for row_idx in [2, 3]:
        for col in range(1, len(validation_headers) + 1):
            ws_validation.cell(row=row_idx, column=col).fill = PatternFill(
                start_color="FFF2CC", end_color="FFF2CC", fill_type="solid"
            )

    # ═══════════════════════════════════════════════════════════
    # Sheet 3: Transformation Rules
    # ═══════════════════════════════════════════════════════════
    ws_transforms = wb.create_sheet("Transformation Rules")
    transform_headers = [
        "Source Object",
        "Source Fields",
        "Destination Object",
        "Destination Field",
        "Transform Type",
        "Params",
        "Description",
    ]
    _style_headers(ws_transforms, transform_headers)

    transforms_data = [
        [
            "Account",
            "BillingStreet, BillingCity, BillingState, BillingPostalCode",
            "Account",
            "Full_Billing_Address__c",
            "concatenate",
            '{"separator": ", "}',
            "Combine billing address fields into single field",
        ],
    ]

    for row_idx, row_data in enumerate(transforms_data, 2):
        _add_row(ws_transforms, row_idx, row_data)

    # ═══════════════════════════════════════════════════════════
    # Sheet 4: Reference / Instructions
    # ═══════════════════════════════════════════════════════════
    ws_ref = wb.create_sheet("Reference")
    ws_ref.column_dimensions["A"].width = 30
    ws_ref.column_dimensions["B"].width = 80

    ref_data = [
        ("ABN Validation (Modulus 89)", ""),
        ("Step 1", "Must be exactly 11 digits, no spaces"),
        ("Step 2", "Subtract 1 from the first digit"),
        ("Step 3", "Multiply each digit by weight: [10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19]"),
        ("Step 4", "Sum all products"),
        ("Step 5", "Valid if sum mod 89 == 0"),
        ("Example", "83914571673 → valid (weighted sum divisible by 89)"),
        ("", ""),
        ("ACN Validation (Checksum)", ""),
        ("Step 1", "Must be exactly 9 digits, no spaces"),
        ("Step 2", "Take first 8 digits, multiply by weights [8, 7, 6, 5, 4, 3, 2, 1]"),
        ("Step 3", "Sum products, find remainder (sum % 10)"),
        ("Step 4", "Check digit = (10 - remainder) % 10"),
        ("Step 5", "Valid if check digit equals the 9th digit"),
        ("", ""),
        ("ABN Transform Logic", ""),
        ("Rule 1", "If ABN valid + registered on ABR → map ABN directly"),
        ("Rule 2", "If ABN null, ACN not null → validate ACN, lookup ABN from ABR for that ACN"),
        ("Rule 2.1", "If ABR has ABN for ACN → map derived ABN"),
        ("Rule 2.2", "Else → map NULL/Blank"),
        ("Rule 3", "If ABN not registered on ABR → flag with ABR_NOT_REGISTERED"),
        ("Rule 4", "Strip all spaces before ABR validation"),
        ("", ""),
        ("ACN Transform Logic", ""),
        ("Rule 1", "If ACN valid + registered on ABR → map ACN directly"),
        ("Rule 2", "If ACN null, ABN not null → validate ABN, lookup ACN from ABR for that ABN"),
        ("Rule 2.1", "If ABR has ACN for ABN → map derived ACN"),
        ("Rule 2.2", "Else → map NULL/Blank"),
        ("Rule 3", "If ACN not registered on ABR → flag with ABR_NOT_REGISTERED"),
        ("Rule 4", "Strip all spaces before ABR validation"),
        ("", ""),
        ("Flag Codes", ""),
        ("ABR_NOT_REGISTERED", "Valid format but entity not active on ABR"),
        ("DERIVED_FROM_ABR", "Value was cross-referenced from the other field via ABR"),
        ("INVALID_FORMAT", "Failed format validation (mod89/checksum)"),
        ("NULL_NO_SOURCE", "Both ABN and ACN are null — cannot derive"),
    ]

    for row_idx, (label, desc) in enumerate(ref_data, 1):
        cell_a = ws_ref.cell(row=row_idx, column=1, value=label)
        cell_b = ws_ref.cell(row=row_idx, column=2, value=desc)
        if not desc:  # Section header
            cell_a.font = Font(bold=True, size=11, color="2F5496")
            cell_a.fill = section_fill
            cell_b.fill = section_fill
        cell_a.alignment = Alignment(wrap_text=True)
        cell_b.alignment = Alignment(wrap_text=True)

    wb.save(output_path)
