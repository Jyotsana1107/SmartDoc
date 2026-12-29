from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document

from apps.documents.services.docx_rendering import (
    DocxRenderingError,
    InvalidTemplateError,
    MalformedTemplateError,
    UnconfiguredPlaceholderError,
    UnresolvedPlaceholderError,
    render_docx,
)
from apps.templates_manager.services.docx_inspection import (
    inspect_docx,
    iter_document_paragraphs,
)
from apps.templates_manager.field_types import FieldType
from apps.templates_manager.services.field_config import (
    FieldValueValidationError,
    TemplateFieldConfig,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
AFFIDAVIT_PATH = PROJECT_ROOT / "test_documents" / "affidavit_template.docx"
COMPATIBILITY_PATH = (
    PROJECT_ROOT / "test_documents" / "compatibility_fixture.docx"
)


def _field_configs(names, *, required=True, blank_length=None):
    return [
        TemplateFieldConfig.for_placeholder(
            name,
            field_type=FieldType.TEXT,
            required=required,
            blank_length=blank_length,
        )
        for name in names
    ]


def _structure(document):
    return (
        len(document.paragraphs),
        tuple(
            (
                len(table.rows),
                tuple(len(row.cells) for row in table.rows),
            )
            for table in document.tables
        ),
        len(document.sections),
        tuple(
            (
                len(section.header.paragraphs),
                len(section.header.tables),
                len(section.footer.paragraphs),
                len(section.footer.tables),
            )
            for section in document.sections
        ),
    )


def test_renders_fixture_repeated_fields_and_preserves_source(tmp_path):
    source_hash = sha256(COMPATIBILITY_PATH.read_bytes()).hexdigest()
    configs = _field_configs(
        ("customer_name", "split_run_name", "account_number", "document_title")
    )
    values = {
        "customer_name": "Ada <Lovelace> & Ω",
        "split_run_name": "Split & value",
        "account_number": "A-123",
        "document_title": 'Agreement "A&B"',
    }
    destination = tmp_path / "completed.docx"

    rendered = render_docx(
        COMPATIBILITY_PATH, values, configs, destination
    )

    output = Document(str(rendered.path))
    text = "\n".join(
        paragraph.text for _, paragraph in iter_document_paragraphs(output)
    )
    assert rendered.path == destination
    assert rendered.size_bytes == destination.stat().st_size
    assert text.count("Ada <Lovelace> & Ω") == 2
    assert text.count('Agreement "A&B"') == 2
    assert "Split & value" in text
    assert "A-123" in text
    assert "{{" not in text
    assert _structure(output) == _structure(Document(str(COMPATIBILITY_PATH)))
    assert sha256(COMPATIBILITY_PATH.read_bytes()).hexdigest() == source_hash
    with ZipFile(destination) as package:
        assert package.testzip() is None


def test_renders_affidavit_and_preserves_source_hash(tmp_path):
    source_hash = sha256(AFFIDAVIT_PATH.read_bytes()).hexdigest()
    inspection = inspect_docx(AFFIDAVIT_PATH)
    configs = _field_configs(
        inspection.names, required=False, blank_length=10
    )
    values = {name: f"Value for {name}" for name in inspection.names}
    destination = tmp_path / "affidavit-output.docx"

    render_docx(AFFIDAVIT_PATH, values, configs, destination)

    assert sha256(AFFIDAVIT_PATH.read_bytes()).hexdigest() == source_hash
    output_inspection = inspect_docx(destination)
    assert output_inspection.placeholders == ()
    with ZipFile(destination) as package:
        assert package.testzip() is None


def test_renders_hindi_and_mixed_unicode_placeholder_names(tmp_path):
    source = Document()
    source.add_paragraph("बैंक: {{ बैंक }}")
    source.add_paragraph("Account: {{ customer_नाम }}")
    source_path = tmp_path / "hindi-template.docx"
    source.save(source_path)

    names = ("बैंक", "customer_नाम")
    configs = _field_configs(names)
    destination = tmp_path / "hindi-output.docx"

    render_docx(
        source_path,
        {
            "बैंक": "भारतीय स्टेट बैंक",
            "customer_नाम": "ग्राहक का नाम",
        },
        configs,
        destination,
    )

    output = Document(str(destination))
    output_text = "\n".join(paragraph.text for paragraph in output.paragraphs)
    assert output_text == (
        "बैंक: भारतीय स्टेट बैंक\nAccount: ग्राहक का नाम"
    )
    assert inspect_docx(destination).placeholders == ()


def test_preserves_supported_formatting_around_split_run_placeholder(tmp_path):
    config = _field_configs(
        ("customer_name", "split_run_name", "account_number", "document_title")
    )
    output_path = tmp_path / "formatted.docx"
    render_docx(
        COMPATIBILITY_PATH,
        {
            "customer_name": "Ada",
            "split_run_name": "Italic value",
            "account_number": "123",
            "document_title": "Title",
        },
        config,
        output_path,
    )

    document = Document(str(output_path))
    split_paragraph = document.paragraphs[1]
    replacement_run = next(
        run for run in split_paragraph.runs if run.text == "Italic value"
    )
    assert replacement_run.italic is True
    assert document.paragraphs[0].runs[0].bold is True


def test_render_distinguishes_missing_required_and_empty_values(tmp_path):
    source = _save_document(
        tmp_path / "required.docx", ["Required: {{ required_value }}"]
    )
    config = _field_configs(("required_value",))

    with pytest.raises(FieldValueValidationError) as missing_error:
        render_docx(source, {}, config, tmp_path / "missing.docx")
    assert missing_error.value.missing_fields == ("Required Value",)
    assert missing_error.value.empty_fields == ()

    with pytest.raises(FieldValueValidationError) as empty_error:
        render_docx(
            source,
            {"required_value": ""},
            config,
            tmp_path / "empty.docx",
        )
    assert empty_error.value.missing_fields == ()
    assert empty_error.value.empty_fields == ("Required Value",)


def test_preserves_user_values_containing_ordinary_single_braces(tmp_path):
    source = _save_document(
        tmp_path / "ordinary-braces.docx", ["Note: {{ note }}"]
    )
    config = _field_configs(("note",))
    value = "The formula is {x + y}. Set {variable} equal to 10."
    destination = tmp_path / "ordinary-braces-output.docx"

    render_docx(source, {"note": value}, config, destination)

    assert Document(str(destination)).paragraphs[0].text == f"Note: {value}"


def test_optional_blank_field_uses_configured_underscore_length(tmp_path):
    source = _save_document(
        tmp_path / "optional.docx", ["Address: {{ address }}"]
    )
    config = _field_configs(
        ("address",), required=False, blank_length=7
    )
    destination = tmp_path / "optional-output.docx"

    render_docx(source, {}, config, destination)

    assert Document(str(destination)).paragraphs[0].text == "Address: _______"


def test_optional_fields_can_have_different_blank_lengths(tmp_path):
    source = _save_document(
        tmp_path / "different-blanks.docx",
        ["Name: {{ name }} | Note: {{ note }}"],
    )
    configs = [
        TemplateFieldConfig.for_placeholder(
            "name",
            field_type=FieldType.TEXT,
            required=False,
            blank_length=4,
        ),
        TemplateFieldConfig.for_placeholder(
            "note",
            field_type=FieldType.TEXTAREA,
            required=False,
            blank_length=9,
        ),
    ]
    destination = tmp_path / "different-blanks-output.docx"

    render_docx(source, {}, configs, destination)

    assert Document(str(destination)).paragraphs[0].text == (
        "Name: ____ | Note: _________"
    )


def test_non_empty_optional_user_value_is_preserved_unchanged(tmp_path):
    source = _save_document(
        tmp_path / "non-empty-optional.docx", ["Note: {{ note }}"]
    )
    config = _field_configs(
        ("note",), required=False, blank_length=6
    )
    value = "  Keep this text exactly as entered.  "
    destination = tmp_path / "non-empty-optional-output.docx"

    render_docx(source, {"note": value}, config, destination)

    assert Document(str(destination)).paragraphs[0].text == f"Note: {value}"


def test_number_field_preserves_word_value_without_conversion(tmp_path):
    source = _save_document(
        tmp_path / "number-word.docx", ["Count: {{ count }}"]
    )
    config = [
        TemplateFieldConfig.for_placeholder(
            "count", field_type=FieldType.NUMBER
        )
    ]
    destination = tmp_path / "number-word-output.docx"

    render_docx(source, {"count": "Twenty"}, config, destination)

    assert Document(str(destination)).paragraphs[0].text == "Count: Twenty"


def test_repeated_optional_placeholder_uses_same_blank_output(tmp_path):
    source = _save_document(
        tmp_path / "repeated-optional.docx",
        ["First: {{ note }}; second: {{ note }}"],
    )
    config = _field_configs(
        ("note",), required=False, blank_length=5
    )
    destination = tmp_path / "repeated-optional-output.docx"

    render_docx(source, {}, config, destination)

    assert Document(str(destination)).paragraphs[0].text == (
        "First: _____; second: _____"
    )


def test_generated_optional_blank_docx_remains_editable_and_source_is_unchanged(
    tmp_path,
):
    source = _save_document(
        tmp_path / "editable.docx", ["Value: {{ value }}"]
    )
    source_hash = sha256(source.read_bytes()).hexdigest()
    config = _field_configs(
        ("value",), required=False, blank_length=3
    )
    destination = tmp_path / "editable-output.docx"

    render_docx(source, {}, config, destination)
    generated = Document(str(destination))
    generated.paragraphs[0].add_run(" editable")
    generated.save(destination)

    assert Document(str(destination)).paragraphs[0].text == (
        "Value: ___ editable"
    )
    assert sha256(source.read_bytes()).hexdigest() == source_hash


def test_rejects_malformed_template_syntax(tmp_path):
    source = _save_document(
        tmp_path / "malformed.docx", ["Invalid: {{ bad-name }}"]
    )

    with pytest.raises(MalformedTemplateError, match="simple identifier"):
        render_docx(
            source,
            {},
            [],
            tmp_path / "malformed-output.docx",
        )


def test_rejects_missing_field_configuration(tmp_path):
    source = _save_document(
        tmp_path / "unconfigured.docx", ["Name: {{ name }}"]
    )

    with pytest.raises(UnconfiguredPlaceholderError, match="name"):
        render_docx(source, {}, [], tmp_path / "unconfigured-output.docx")


def test_unresolved_scan_covers_body_tables_nested_tables_headers_and_footers(
    tmp_path,
):
    document = Document()
    document.add_paragraph("{{ body_value }}")
    outer_table = document.add_table(rows=1, cols=1)
    outer_table.cell(0, 0).text = "{{ table_value }}"
    nested_table = outer_table.cell(0, 0).add_table(rows=1, cols=1)
    nested_table.cell(0, 0).text = "{{ nested_value }}"
    document.sections[0].header.paragraphs[0].text = (
        "{{ header_value }}"
    )
    document.sections[0].footer.paragraphs[0].text = (
        "{{ footer_value }}"
    )
    source = tmp_path / "unresolved-stories.docx"
    document.save(source)
    inspection = inspect_docx(source)
    configs = _field_configs(inspection.names)
    values = {
        "body_value": "{{ body_leftover }}",
        "table_value": "{{ table_leftover }}",
        "nested_value": "{{ nested_leftover }}",
        "header_value": "{{ header_leftover }}",
        "footer_value": "{{ footer_leftover }}",
    }

    with pytest.raises(UnresolvedPlaceholderError) as error:
        render_docx(
            source,
            values,
            configs,
            tmp_path / "unresolved-output.docx",
        )

    locations = {
        occurrence.location
        for placeholder in error.value.inspection.placeholders
        for occurrence in placeholder.occurrences
    }
    assert any("Body paragraph" in location for location in locations)
    assert any("Body table" in location for location in locations)
    assert any("nested table" in location for location in locations)
    assert any("header" in location for location in locations)
    assert any("footer" in location for location in locations)
    assert not (tmp_path / "unresolved-output.docx").exists()


def test_rejects_invalid_docx_bytes(tmp_path):
    with pytest.raises(InvalidTemplateError, match="valid DOCX"):
        render_docx(
            BytesIO(b"not a DOCX archive"),
            {},
            [],
            tmp_path / "invalid-output.docx",
        )


def test_rejects_output_path_that_would_overwrite_template_or_existing_file(
    tmp_path,
):
    source = _save_document(
        tmp_path / "source.docx", ["Name: {{ name }}"]
    )
    config = _field_configs(("name",))

    with pytest.raises(DocxRenderingError, match="differ"):
        render_docx(source, {"name": "Ada"}, config, source)

    existing = tmp_path / "existing.docx"
    existing.write_bytes(b"keep")
    with pytest.raises(DocxRenderingError, match="already exists"):
        render_docx(source, {"name": "Ada"}, config, existing)
    assert existing.read_bytes() == b"keep"


def test_destination_created_during_render_is_not_overwritten(
    tmp_path, monkeypatch
):
    source = _save_document(
        tmp_path / "source-race.docx", ["Name: {{ name }}"]
    )
    config = _field_configs(("name",))
    destination = tmp_path / "race.docx"
    original_link = os.link

    def create_destination_before_link(source_path, destination_path):
        Path(destination_path).write_bytes(b"created by concurrent process")
        return original_link(source_path, destination_path)

    monkeypatch.setattr(os, "link", create_destination_before_link)

    with pytest.raises(DocxRenderingError, match="already exists"):
        render_docx(source, {"name": "Ada"}, config, destination)

    assert destination.read_bytes() == b"created by concurrent process"
    assert list(tmp_path.glob(".race-*.docx")) == []


def test_renders_seekable_stream_and_restores_its_position(tmp_path):
    stream = BytesIO(COMPATIBILITY_PATH.read_bytes())
    stream.seek(13)
    original_position = stream.tell()
    configs = _field_configs(
        ("customer_name", "split_run_name", "account_number", "document_title")
    )

    render_docx(
        stream,
        {
            "customer_name": "Ada",
            "split_run_name": "Split",
            "account_number": "123",
            "document_title": "Title",
        },
        configs,
        tmp_path / "stream.docx",
    )

    assert stream.tell() == original_position


def _save_document(path, paragraphs):
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(path)
    return path
