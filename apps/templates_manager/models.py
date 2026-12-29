"""Database models for reusable DOCX templates and their configured fields."""

import os
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q
from django.utils.deconstruct import deconstructible
from django.utils.functional import cached_property

from apps.templates_manager.field_types import FieldType


FIELD_TYPE_CHOICES = tuple(
    (field_type.value, field_type.name.replace("_", " ").title())
    for field_type in FieldType
)


@deconstructible
class PrivateTemplateStorage(FileSystemStorage):
    """Store original templates locally without generating public URLs."""

    def __init__(self, location=None) -> None:
        super().__init__(location=location)

    @cached_property
    def base_location(self) -> str:
        private_root = Path(
            os.fsdecode(self._location or settings.PRIVATE_MEDIA_ROOT)
        ).resolve()
        media_root = Path(settings.MEDIA_ROOT).resolve()
        if private_root.is_relative_to(media_root):
            raise ImproperlyConfigured(
                "PRIVATE_MEDIA_ROOT must be outside MEDIA_ROOT."
            )
        return str(private_root)

    def _clear_cached_properties(self, setting, **kwargs) -> None:
        super()._clear_cached_properties(setting, **kwargs)
        if setting == "PRIVATE_MEDIA_ROOT":
            self.__dict__.pop("base_location", None)
            self.__dict__.pop("location", None)

    def url(self, _name: str) -> str:
        del _name
        raise NotImplementedError(
            "Original templates must be downloaded through a private view."
        )


private_template_storage = PrivateTemplateStorage()


def template_upload_path(
    instance: "DocumentTemplate", _filename: str
) -> str:
    """Use a server-generated, per-template key rather than an upload name."""
    del _filename
    return f"private_templates/{instance.pk}/original.docx"


class DocumentTemplate(models.Model):
    """An immutable uploaded DOCX template and its inspection snapshot."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid4,
        editable=False,
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    original_filename = models.CharField(max_length=255)
    file = models.FileField(
        upload_to=template_upload_path,
        storage=private_template_storage,
    )
    placeholders = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "pk")

    def __str__(self) -> str:
        return self.name


class TemplateField(models.Model):
    """Editable form configuration associated with one template placeholder."""

    template = models.ForeignKey(
        DocumentTemplate,
        on_delete=models.CASCADE,
        related_name="fields",
    )
    placeholder = models.CharField(max_length=255)
    label = models.CharField(max_length=255)
    field_type = models.CharField(max_length=20, choices=FIELD_TYPE_CHOICES)
    required = models.BooleanField(default=False)
    default_value = models.TextField(null=True, blank=True, default=None)
    display_order = models.PositiveIntegerField(default=0)
    blank_length = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("display_order", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("template", "placeholder"),
                name="unique_template_placeholder",
            ),
            models.CheckConstraint(
                condition=Q(display_order__gte=0),
                name="template_field_nonnegative_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(blank_length__isnull=True)
                    | Q(blank_length__gt=0)
                ),
                name="template_field_blank_length_positive",
            ),
            models.CheckConstraint(
                condition=Q(required=True) | Q(blank_length__isnull=False),
                name="optional_template_field_has_blank_length",
            ),
        ]

    def clean_fields(self, exclude=None) -> None:
        raw_blank_length = self.blank_length
        validate_blank_length = exclude is None or "blank_length" not in exclude
        super().clean_fields(exclude=exclude)
        if not validate_blank_length:
            return

        if raw_blank_length is None:
            if not self.required:
                raise ValidationError(
                    {
                        "blank_length": (
                            "Optional fields require a positive blank length."
                        )
                    }
                )
        elif (
            type(raw_blank_length) is not int
            or raw_blank_length <= 0
        ):
            raise ValidationError(
                {
                    "blank_length": (
                        "Blank length must be a positive integer."
                    )
                }
            )

    def __str__(self) -> str:
        return f"{self.template}: {self.placeholder}"
