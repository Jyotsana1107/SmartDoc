from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.templates_manager.field_types import FieldType
from apps.templates_manager.models import DocumentTemplate, TemplateField
from apps.templates_manager.services.docx_inspection import (
    DocumentInspection,
    PlaceholderDiagnostic,
    inspect_docx,
)
from apps.templates_manager.services.field_config import (
    FieldConfigurationError,
    TemplateFieldConfig,
)
from apps.templates_manager.services.persistence import (
    PlaceholderConfigurationMismatchError,
    TemplateInspectionError,
    create_template,
    get_template_with_field_configs,
    update_template_field_configs,
)


pytestmark = pytest.mark.django_db

PROJECT_ROOT = Path(__file__).resolve().parents[3]
COMPATIBILITY_PATH = (
    PROJECT_ROOT / "test_documents" / "compatibility_fixture.docx"
)


def _fixture_bytes():
    return COMPATIBILITY_PATH.read_bytes()


def _inspection():
    return inspect_docx(BytesIO(_fixture_bytes()))


def _upload(name="compatibility_fixture.docx"):
    return SimpleUploadedFile(name, _fixture_bytes())


def _configs(names, *, optional=()):
    optional_names = set(optional)
    return tuple(
        TemplateFieldConfig.for_placeholder(
            name,
            field_type=FieldType.TEXT,
            display_order=index,
            required=name not in optional_names,
            blank_length=14 if name in optional_names else None,
        )
        for index, name in enumerate(names)
    )


def _storage_settings(tmp_path):
    return override_settings(
        MEDIA_ROOT=tmp_path / "public",
        PRIVATE_MEDIA_ROOT=tmp_path / "private",
    )


def test_create_template_persists_private_file_snapshot_and_field_configs(
    tmp_path,
):
    inspection = _inspection()
    configs = _configs(
        inspection.names,
        optional=("account_number",),
    )

    with _storage_settings(tmp_path):
        template = create_template(
            uploaded_file=_upload(r"C:\uploads\client.docx"),
            name="Compatibility fixture",
            description="Inspected template",
            inspection=inspection,
            field_configs=configs,
        )

        assert template.original_filename == "client.docx"
        customer_name = next(
            placeholder
            for placeholder in template.placeholders["placeholders"]
            if placeholder["name"] == "customer_name"
        )
        assert customer_name["count"] == 2
        assert template.placeholders["diagnostics"] == []
        stored_path = Path(template.file.path).resolve()
        assert stored_path.is_relative_to((tmp_path / "private").resolve())
        assert not stored_path.is_relative_to((tmp_path / "public").resolve())
        assert Path(template.file.path).read_bytes() == _fixture_bytes()
        assert template.fields.count() == len(inspection.names)
        required_field = template.fields.get(placeholder="customer_name")
        assert required_field.required is True
        assert required_field.blank_length is None
        optional_field = template.fields.get(placeholder="account_number")
        assert optional_field.required is False
        assert optional_field.blank_length == 14


def test_retrieval_returns_field_configs_in_display_order(tmp_path):
    inspection = _inspection()
    configs = tuple(
        TemplateFieldConfig.for_placeholder(
            name,
            field_type=FieldType.NUMBER if name == "account_number" else FieldType.TEXT,
            display_order=len(inspection.names) - index,
        )
        for index, name in enumerate(inspection.names)
    )

    with _storage_settings(tmp_path):
        template = create_template(
            uploaded_file=_upload(),
            name="Ordered fields",
            inspection=inspection,
            field_configs=configs,
        )

        retrieved_template, retrieved_configs = (
            get_template_with_field_configs(template.pk)
        )

    assert retrieved_template.pk == template.pk
    assert [config.display_order for config in retrieved_configs] == sorted(
        config.display_order for config in configs
    )
    number_config = next(
        config
        for config in retrieved_configs
        if config.placeholder == "account_number"
    )
    assert number_config.field_type is FieldType.NUMBER


def test_update_changes_config_only_and_preserves_original_docx(tmp_path):
    inspection = _inspection()
    configs = _configs(inspection.names)

    with _storage_settings(tmp_path):
        template = create_template(
            uploaded_file=_upload(),
            name="Update fields",
            inspection=inspection,
            field_configs=configs,
        )
        original_file_name = template.file.name
        original_hash = sha256(Path(template.file.path).read_bytes()).hexdigest()

        updated = tuple(
            TemplateFieldConfig.for_placeholder(
                config.placeholder,
                label=f"Updated {config.label}",
                field_type=(
                    FieldType.NUMBER
                    if config.placeholder == "account_number"
                    else FieldType.TEXTAREA
                ),
                required=config.placeholder != "account_number",
                default_value=(
                    "  Twenty  "
                    if config.placeholder == "account_number"
                    else None
                ),
                display_order=len(configs) - config.display_order,
                blank_length=18 if config.placeholder == "account_number" else None,
            )
            for config in configs
        )
        _, saved_configs = update_template_field_configs(template.pk, updated)

        template.refresh_from_db()
        assert template.file.name == original_file_name
        assert sha256(Path(template.file.path).read_bytes()).hexdigest() == original_hash

    saved_number = next(
        config
        for config in saved_configs
        if config.placeholder == "account_number"
    )
    assert saved_number.field_type is FieldType.NUMBER
    assert saved_number.required is False
    assert saved_number.blank_length == 18
    assert saved_number.default_value == "  Twenty  "


@pytest.mark.parametrize(
    ("mismatch", "missing", "unknown"),
    [
        ("missing", True, False),
        ("unknown", False, True),
    ],
)
def test_create_rejects_unknown_or_unconfigured_placeholders(
    tmp_path, mismatch, missing, unknown
):
    inspection = _inspection()
    configured_names = (
        inspection.names[:-1]
        if mismatch == "missing"
        else (*inspection.names, "not_inspected")
    )
    field_configs = _configs(configured_names)

    with _storage_settings(tmp_path):
        with pytest.raises(PlaceholderConfigurationMismatchError) as error:
            create_template(
                uploaded_file=_upload(),
                name="Mismatched fields",
                inspection=inspection,
                field_configs=field_configs,
            )

        assert bool(error.value.unconfigured_placeholders) is missing
        assert bool(error.value.unknown_placeholders) is unknown
        assert not DocumentTemplate.objects.exists()
        private_root = tmp_path / "private"
        if private_root.exists():
            assert not list(private_root.rglob("*.docx"))


def test_create_rejects_duplicate_field_configurations(tmp_path):
    inspection = _inspection()
    configs = _configs(inspection.names)
    duplicate_configs = (*configs, configs[0])

    with _storage_settings(tmp_path):
        with pytest.raises(FieldConfigurationError, match="Duplicate"):
            create_template(
                uploaded_file=_upload(),
                name="Duplicate fields",
                inspection=inspection,
                field_configs=duplicate_configs,
            )

        assert not DocumentTemplate.objects.exists()


def test_create_rejects_inspection_diagnostics_before_storing_file(tmp_path):
    inspection = _inspection()
    malformed_inspection = DocumentInspection(
        placeholders=inspection.placeholders,
        diagnostics=(
            PlaceholderDiagnostic(
                code="malformed_braces",
                message="Malformed braces",
                location="Body paragraph 1",
                text="{{ broken }",
            ),
        ),
    )

    with _storage_settings(tmp_path):
        with pytest.raises(TemplateInspectionError):
            create_template(
                uploaded_file=_upload(),
                name="Malformed template",
                inspection=malformed_inspection,
                field_configs=_configs(inspection.names),
            )

        assert not DocumentTemplate.objects.exists()
        assert not (tmp_path / "private").exists()


def test_database_failure_rolls_back_rows_and_removes_new_file(
    tmp_path, monkeypatch
):
    inspection = _inspection()
    configs = _configs(inspection.names)
    original_save = TemplateField.save

    def fail_field_save(field, *args, **kwargs):
        if field.placeholder == configs[1].placeholder:
            raise RuntimeError("simulated database failure")
        return original_save(field, *args, **kwargs)

    monkeypatch.setattr(TemplateField, "save", fail_field_save)

    with _storage_settings(tmp_path):
        with pytest.raises(RuntimeError, match="simulated database failure"):
            create_template(
                uploaded_file=_upload(),
                name="Failed save",
                inspection=inspection,
                field_configs=configs,
            )

        assert not DocumentTemplate.objects.exists()
        assert not list((tmp_path / "private").rglob("*.docx"))
