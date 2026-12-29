from pathlib import Path

import pytest
from docx import Document

from apps.templates_manager.services.docx_inspection import (
    inspect_document,
    inspect_docx,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
AFFIDAVIT_PATH = PROJECT_ROOT / "test_documents" / "affidavit_template.docx"
COMPATIBILITY_PATH = (
    PROJECT_ROOT / "test_documents" / "compatibility_fixture.docx"
)


def _placeholder_map(inspection):
    return {
        placeholder.name: placeholder
        for placeholder in inspection.placeholders
    }


def test_inspects_affidavit_body_placeholders():
    inspection = inspect_docx(AFFIDAVIT_PATH)
    placeholders = _placeholder_map(inspection)

    assert set(placeholders) == {
        "name",
        "father_or_mother_name",
        "address",
        "class",
        "college_name",
        "semester_or_year",
        "time_period",
        "number_of_internships",
        "number_of_projects",
    }
    assert all(placeholder.count == 1 for placeholder in placeholders.values())
    assert inspection.diagnostics == ()


def test_inspects_repeated_table_header_footer_and_split_run_placeholders():
    inspection = inspect_docx(COMPATIBILITY_PATH)
    placeholders = _placeholder_map(inspection)

    assert placeholders["customer_name"].count == 2
    assert placeholders["document_title"].count == 2
    assert placeholders["split_run_name"].count == 1
    assert placeholders["account_number"].count == 1
    assert any(
        "Body table" in occurrence.location
        for occurrence in placeholders["account_number"].occurrences
    )
    title_locations = {
        occurrence.location
        for occurrence in placeholders["document_title"].occurrences
    }
    assert any("header" in location for location in title_locations)
    assert any("footer" in location for location in title_locations)
    assert inspection.diagnostics == ()


def test_inspects_nested_table_placeholders():
    document = Document()
    outer_table = document.add_table(rows=1, cols=1)
    nested_table = outer_table.cell(0, 0).add_table(rows=1, cols=1)
    nested_table.cell(0, 0).text = "Nested: {{ nested_value }}"

    inspection = inspect_document(document)
    placeholders = _placeholder_map(inspection)

    assert placeholders["nested_value"].count == 1
    assert "nested table" in placeholders["nested_value"].occurrences[0].location


def test_reports_empty_unsupported_and_unmatched_placeholder_syntax():
    document = Document()
    document.add_paragraph("Empty: {{ }}")
    document.add_paragraph("Unsupported: {{ customer.name }}")
    document.add_paragraph("Unmatched: {{ customer_name }")
    document.add_paragraph("Extra brace: {{{ customer_name }}}")

    inspection = inspect_document(document)
    diagnostic_codes = [diagnostic.code for diagnostic in inspection.diagnostics]

    assert diagnostic_codes == [
        "empty_placeholder",
        "unsupported_syntax",
        "malformed_braces",
        "malformed_braces",
    ]
    assert inspection.names == ("customer_name",)
    assert all(
        diagnostic.message and diagnostic.location
        for diagnostic in inspection.diagnostics
    )


def test_ordinary_single_braces_are_not_malformed_template_syntax():
    document = Document()
    document.add_paragraph("The formula is {x + y}.")
    document.add_paragraph("Set {variable} equal to 10.")
    document.add_paragraph("Customer: {{ customer_name }}")

    inspection = inspect_document(document)

    assert inspection.names == ("customer_name",)
    assert inspection.diagnostics == ()


def test_placeholder_names_follow_first_document_occurrence_and_deduplicate():
    document = Document()
    document.add_paragraph(
        "First {{ second }}; next {{ first }}; repeated {{ second }}"
    )
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Third {{ third }}; repeat {{ first }}"
    document.add_paragraph("Fourth {{ fourth }}")

    inspection = inspect_document(document)

    assert inspection.names == ("second", "first", "third", "fourth")
    assert {
        placeholder.name: placeholder.count
        for placeholder in inspection.placeholders
    } == {
        "second": 2,
        "first": 2,
        "third": 1,
        "fourth": 1,
    }


@pytest.mark.parametrize(
    "name",
    [
        "customer_name",
        "बैंक",
        "शाखा",
        "खाता_संख्या",
        "मोबाइल_नंबर",
        "नया_मोबाइल_नंबर",
        "दिनांक",
        "हस्ताक्षर",
        "नाम",
        "ग्राहक_नाम",
        "customer_नाम",
        "नाम_१२३",
        "cafe\u0301",
    ],
)
def test_inspects_unicode_placeholder_identifiers_without_rewriting(name):
    document = Document()
    document.add_paragraph(f"Value: {{{{ {name} }}}}")

    inspection = inspect_document(document)

    assert inspection.names == (name,)
    assert inspection.diagnostics == ()


@pytest.mark.parametrize(
    "placeholder",
    [
        "{{ }}",
        "{{ customer name }}",
        "{{ customer_name | upper }}",
        "{{ customer_name + other }}",
        "{{ customer_name() }}",
        "{{ customer_name.value }}",
        "{{ 123name }}",
    ],
)
def test_rejects_invalid_unicode_placeholder_syntax(placeholder):
    document = Document()
    document.add_paragraph(f"Invalid: {placeholder}")

    inspection = inspect_document(document)

    assert inspection.placeholders == ()
    assert inspection.diagnostics


def test_malformed_unicode_placeholder_is_reported():
    document = Document()
    document.add_paragraph("Malformed: {{ ग्राहक_नाम }")

    inspection = inspect_document(document)

    assert inspection.placeholders == ()
    assert [item.code for item in inspection.diagnostics] == [
        "malformed_braces"
    ]
