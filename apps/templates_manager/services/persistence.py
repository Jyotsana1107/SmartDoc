"""Persistence adapter for inspected DOCX templates and field configs."""

from pathlib import PurePosixPath
from typing import Sequence
from uuid import UUID

from django.core.files.uploadedfile import UploadedFile
from django.db import transaction

from apps.templates_manager.field_types import FieldType
from apps.templates_manager.models import DocumentTemplate, TemplateField
from apps.templates_manager.services.docx_inspection import DocumentInspection
from apps.templates_manager.services.field_config import (
    FieldConfigurationError,
    TemplateFieldConfig,
    validate_field_configs,
)


class TemplateInspectionError(ValueError):
    """Raised when inspection results are malformed or unsupported."""


class PlaceholderConfigurationMismatchError(ValueError):
    """Raised when field configs do not exactly match inspected placeholders."""

    def __init__(
        self,
        *,
        unconfigured_placeholders: tuple[str, ...] = (),
        unknown_placeholders: tuple[str, ...] = (),
    ) -> None:
        self.unconfigured_placeholders = unconfigured_placeholders
        self.unknown_placeholders = unknown_placeholders
        details = []
        if unconfigured_placeholders:
            details.append(
                "Missing field configs: "
                + ", ".join(unconfigured_placeholders)
            )
        if unknown_placeholders:
            details.append(
                "Unknown field configs: " + ", ".join(unknown_placeholders)
            )
        super().__init__("; ".join(details))


def _validated_configs(
    field_configs: Sequence[TemplateFieldConfig],
) -> tuple[TemplateFieldConfig, ...]:
    configs = tuple(field_configs)
    if any(not isinstance(config, TemplateFieldConfig) for config in configs):
        raise FieldConfigurationError(
            "Field configurations must be TemplateFieldConfig instances."
        )
    validate_field_configs(configs)
    return configs


def _check_placeholder_match(
    placeholder_names: Sequence[str],
    field_configs: Sequence[TemplateFieldConfig],
) -> None:
    inspected = set(placeholder_names)
    configured = {config.placeholder for config in field_configs}
    missing_configs = tuple(sorted(inspected - configured))
    unknown_configs = tuple(sorted(configured - inspected))
    if missing_configs or unknown_configs:
        raise PlaceholderConfigurationMismatchError(
            unconfigured_placeholders=missing_configs,
            unknown_placeholders=unknown_configs,
        )


def _inspection_snapshot(inspection: DocumentInspection) -> dict[str, object]:
    return {
        "placeholders": [
            {
                "name": placeholder.name,
                "count": placeholder.count,
                "occurrences": [
                    {
                        "location": occurrence.location,
                        "start": occurrence.start,
                        "end": occurrence.end,
                    }
                    for occurrence in placeholder.occurrences
                ],
            }
            for placeholder in inspection.placeholders
        ],
        "diagnostics": [
            {
                "code": diagnostic.code,
                "message": diagnostic.message,
                "location": diagnostic.location,
                "text": diagnostic.text,
            }
            for diagnostic in inspection.diagnostics
        ],
    }


def _field_config_from_model(field: TemplateField) -> TemplateFieldConfig:
    return TemplateFieldConfig(
        placeholder=field.placeholder,
        label=field.label,
        field_type=FieldType(field.field_type),
        required=field.required,
        default_value=field.default_value,
        display_order=field.display_order,
        blank_length=field.blank_length,
    )


def _field_from_config(
    template: DocumentTemplate,
    config: TemplateFieldConfig,
    *,
    instance: TemplateField | None = None,
) -> TemplateField:
    field = instance or TemplateField(template=template)
    field.placeholder = config.placeholder
    field.label = config.label
    field.field_type = config.field_type.value
    field.required = config.required
    field.default_value = config.default_value
    field.display_order = config.display_order
    field.blank_length = config.blank_length
    return field


def _get_original_filename(uploaded_file: UploadedFile) -> str:
    filename = getattr(uploaded_file, "name", None)
    if not isinstance(filename, str) or not filename:
        raise ValueError("The uploaded DOCX must have a filename.")
    basename = PurePosixPath(filename.replace("\\", "/")).name
    if not basename:
        raise ValueError("The uploaded DOCX must have a filename.")
    return basename


def create_template(
    *,
    uploaded_file: UploadedFile,
    name: str,
    inspection: DocumentInspection,
    field_configs: Sequence[TemplateFieldConfig],
    description: str = "",
) -> DocumentTemplate:
    """Persist a private DOCX and its inspection and field configuration."""
    if not isinstance(inspection, DocumentInspection):
        raise TypeError("inspection must be a DocumentInspection.")
    if inspection.diagnostics:
        raise TemplateInspectionError(
            "Templates with malformed or unsupported syntax cannot be saved."
        )

    configs = _validated_configs(field_configs)
    _check_placeholder_match(inspection.names, configs)
    original_filename = _get_original_filename(uploaded_file)
    template = DocumentTemplate(
        name=name,
        description=description,
        original_filename=original_filename,
        placeholders=_inspection_snapshot(inspection),
    )
    saved_file_name = None

    try:
        with transaction.atomic():
            template.file.save(original_filename, uploaded_file, save=False)
            saved_file_name = template.file.name
            template.full_clean()
            template.save(force_insert=True)

            for config in configs:
                field = _field_from_config(template, config)
                field.full_clean()
                field.save(force_insert=True)
    except Exception:
        if saved_file_name is not None:
            template.file.storage.delete(saved_file_name)
        raise

    return template


def get_template_with_field_configs(
    template_id: UUID | str,
) -> tuple[DocumentTemplate, tuple[TemplateFieldConfig, ...]]:
    """Retrieve a template and its field configs in deterministic order."""
    template = DocumentTemplate.objects.get(pk=template_id)
    configs = tuple(
        _field_config_from_model(field)
        for field in template.fields.order_by("display_order", "pk")
    )
    return template, configs


def update_template_field_configs(
    template_id: UUID | str,
    field_configs: Sequence[TemplateFieldConfig],
) -> tuple[DocumentTemplate, tuple[TemplateFieldConfig, ...]]:
    """Replace editable field settings without changing the original file."""
    configs = _validated_configs(field_configs)

    with transaction.atomic():
        template = DocumentTemplate.objects.select_for_update().get(
            pk=template_id
        )
        fields = {
            field.placeholder: field
            for field in template.fields.all()
        }
        _check_placeholder_match(tuple(fields), configs)

        for config in configs:
            field = _field_from_config(
                template,
                config,
                instance=fields[config.placeholder],
            )
            field.full_clean()
            field.save(
                update_fields=[
                    "label",
                    "field_type",
                    "required",
                    "default_value",
                    "display_order",
                    "blank_length",
                ]
            )

    return get_template_with_field_configs(template.pk)
