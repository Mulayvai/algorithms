"""Generate a sample Excel template for migration configuration."""

from __future__ import annotations

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment


def generate_template(output_path: str) -> None:
    """Create a sample Excel workbook with all three sheets pre-populated."""
    wb = openpyxl.Workbook()

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")

    def _style_headers(ws, headers: list[str]) -> None:
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
            ws.column_dimensions[cell.column_letter].width = max(len(header) + 4, 15)

    # --- Sheet 1: Field Mappings ---
    ws_mappings = wb.active
    ws_mappings.title = "Field Mappings"
    mapping_headers = [
        "Source Object", "Source Field", "Destination Object", "Destination Field",
        "Transform Type", "Transform Params", "Required", "Default Value", "Notes",
    ]
    _style_headers(ws_mappings, mapping_headers)

    sample_mappings = [
        ["Account", "Name", "Account", "Name", "direct_copy", "", "Yes", "", "Account name"],
        ["Account", "Phone", "Account", "Phone", "trim", "", "No", "", ""],
        ["Account", "BillingStreet", "Account", "BillingAddress__c", "concatenate",
         '{"fields": ["BillingStreet", "BillingCity", "BillingState"], "separator": ", "}',
         "No", "", "Combine address fields"],
        ["Account", "Type", "Account", "Account_Type__c", "map_values",
         '{"mapping": {"Customer": "Client", "Prospect": "Lead"}, "default": "Other"}',
         "Yes", "Other", "Map picklist values"],
        ["Account", "CreatedDate", "Account", "Legacy_Created_Date__c", "format_date",
         '{"output_format": "%Y-%m-%d"}', "No", "", "Reformat date"],
        ["Contact", "FirstName", "Contact", "FirstName", "direct_copy", "", "Yes", "", ""],
        ["Contact", "LastName", "Contact", "LastName", "uppercase", "", "Yes", "", ""],
        ["Contact", "Email", "Contact", "Email", "lowercase", "", "Yes", "", "Normalize email"],
        ["Contact", "AccountId", "Contact", "AccountId", "direct_copy", "", "Yes", "", "Will be auto-remapped"],
    ]
    for row_idx, row_data in enumerate(sample_mappings, 2):
        for col_idx, value in enumerate(row_data, 1):
            ws_mappings.cell(row=row_idx, column=col_idx, value=value)

    # --- Sheet 2: Validation Rules ---
    ws_validation = wb.create_sheet("Validation Rules")
    validation_headers = [
        "Object Name", "Field Name", "Validation Type", "Params", "Error Message",
    ]
    _style_headers(ws_validation, validation_headers)

    sample_validations = [
        ["Account", "Name", "required", "", "Account Name is required"],
        ["Account", "Name", "max_length", '{"max": 255}', "Account Name too long"],
        ["Account", "Phone", "regex", '{"pattern": "^[\\\\d\\\\s\\\\-\\\\+\\\\(\\\\)]+$"}', "Invalid phone format"],
        ["Account", "Account_Type__c", "picklist", '{"values": ["Client", "Lead", "Other"]}', "Invalid account type"],
        ["Contact", "Email", "data_type", '{"type": "email"}', "Invalid email format"],
        ["Contact", "LastName", "required", "", "Last Name is required"],
        ["Contact", "FirstName", "min_length", '{"min": 2}', "First name too short"],
    ]
    for row_idx, row_data in enumerate(sample_validations, 2):
        for col_idx, value in enumerate(row_data, 1):
            ws_validation.cell(row=row_idx, column=col_idx, value=value)

    # --- Sheet 3: Transformation Rules ---
    ws_transforms = wb.create_sheet("Transformation Rules")
    transform_headers = [
        "Source Object", "Source Fields", "Destination Object", "Destination Field",
        "Transform Type", "Params", "Description",
    ]
    _style_headers(ws_transforms, transform_headers)

    sample_transforms = [
        ["Account", "BillingStreet, BillingCity, BillingState, BillingPostalCode",
         "Account", "Full_Address__c", "concatenate",
         '{"separator": ", "}', "Combine all address parts"],
        ["Contact", "FirstName, LastName", "Contact", "Full_Name__c", "concatenate",
         '{"separator": " "}', "Create full name field"],
    ]
    for row_idx, row_data in enumerate(sample_transforms, 2):
        for col_idx, value in enumerate(row_data, 1):
            ws_transforms.cell(row=row_idx, column=col_idx, value=value)

    wb.save(output_path)
