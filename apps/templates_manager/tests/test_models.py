from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.templates_manager.field_types import FieldType
from apps.templates_manager.models import DocumentTemplate, TemplateField


pytestmark = pytest.mark.django_db


def create_template(name="Affidavit", placeholders=None):
    template = DocumentTemplate(
        name=name,
        description="Reusable legal document",
        original_filename="affidavit.docx",
        placeholders=placeholders or [],
    )
    template.file.save("client-upload.docx", ContentFile(b"original docx bytes"))
    return template


def isolated_storage(tmp_path):
    return override_settings(
        MEDIA_ROOT=tmp_path / "public_media",
        PRIVATE_MEDIA_ROOT=tmp_path / "private_media",
    )


def test_document_template_stores_metadata_snapshot_and_private_file(
    tmp_path,
):
    with isolated_storage(tmp_path):
        template = create_template(
            placeholders=[
                {
                    "name": "customer_name",
                    "count": 2,
                    "occurrences": [
                        {"location": "Body paragraph 1", "start": 0, "end": 21}
                    ],
                }
            ]
        )

        assert isinstance(template.pk, UUID)
        assert template.name == "Affidavit"
        assert template.description == "Reusable legal document"
        assert template.original_filename == "affidavit.docx"
        assert template.placeholders[0]["count"] == 2
        assert template.created_at is not None
        assert template.updated_at is not None
        assert template.file.name == (
            f"private_templates/{template.pk}/original.docx"
        )
        stored_path = Path(
            template.file.storage.path(template.file.name)
        ).resolve()
        private_root = (tmp_path / "private_media").resolve()
        public_root = (tmp_path / "public_media").resolve()
        assert stored_path.is_relative_to(private_root)
        assert not stored_path.is_relative_to(public_root)
        with template.file.open("rb") as stored_file:
            assert stored_file.read() == b"original docx bytes"
        with pytest.raises(NotImplementedError, match="private view"):
            template.file.url


def test_private_storage_rejects_a_root_inside_public_media(tmp_path):
    public_root = tmp_path / "public_media"
    with override_settings(
        MEDIA_ROOT=public_root,
        PRIVATE_MEDIA_ROOT=public_root / "private",
    ):
        storage = DocumentTemplate._meta.get_field("file").storage
        with pytest.raises(
            ImproperlyConfigured,
            match="outside MEDIA_ROOT",
        ):
            storage.path("private_templates/example/original.docx")


def test_template_file_is_unchanged_when_template_metadata_changes(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        original_hash = sha256(b"original docx bytes").hexdigest()
        template.name = "Updated title"
        template.save()

        with template.file.open("rb") as stored_file:
            assert sha256(stored_file.read()).hexdigest() == original_hash


def test_template_fields_are_related_ordered_and_support_field_types(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        later = TemplateField.objects.create(
            template=template,
            placeholder="address",
            label="Address",
            field_type=FieldType.TEXTAREA.value,
            required=False,
            display_order=2,
            blank_length=40,
        )
        earlier = TemplateField.objects.create(
            template=template,
            placeholder="age",
            label="Age",
            field_type=FieldType.NUMBER.value,
            required=True,
            default_value=None,
            display_order=0,
        )

        assert list(template.fields.all()) == [earlier, later]
        assert later.blank_length == 40
        assert earlier.default_value is None
        assert earlier.field_type == FieldType.NUMBER.value


def test_new_template_fields_default_to_optional():
    assert TemplateField._meta.get_field("required").default is False


def test_template_field_allows_empty_default_distinct_from_no_default(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        field = TemplateField.objects.create(
            template=template,
            placeholder="note",
            label="Note",
            field_type=FieldType.TEXT.value,
            required=False,
            default_value="",
            display_order=0,
            blank_length=12,
        )

        assert field.default_value == ""


def test_nonempty_default_value_is_not_rewritten(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        default_value = "  Twenty  "
        field = TemplateField.objects.create(
            template=template,
            placeholder="amount",
            label="Amount",
            field_type=FieldType.NUMBER.value,
            required=True,
            default_value=default_value,
            display_order=0,
        )

        assert field.default_value == default_value


@pytest.mark.parametrize("blank_length", [None, 0, -1, True, 1.5, "3"])
def test_optional_template_field_rejects_invalid_blank_length(
    tmp_path, blank_length
):
    with isolated_storage(tmp_path):
        template = create_template()
        field = TemplateField(
            template=template,
            placeholder="optional",
            label="Optional",
            field_type=FieldType.TEXT.value,
            required=False,
            display_order=0,
            blank_length=blank_length,
        )

        with pytest.raises(ValidationError):
            field.full_clean()


def test_required_field_may_omit_blank_length(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        field = TemplateField(
            template=template,
            placeholder="required",
            label="Required",
            field_type=FieldType.TEXT.value,
            required=True,
            display_order=0,
            blank_length=None,
        )

        field.full_clean()


def test_clean_fields_respects_blank_length_exclusion(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        field = TemplateField(
            template=template,
            placeholder="optional",
            label="Optional",
            field_type=FieldType.TEXT.value,
            required=False,
            display_order=0,
            blank_length=None,
        )

        field.clean_fields(exclude={"blank_length"})


def test_display_order_uses_positive_integer_field_validation(tmp_path):
    with isolated_storage(tmp_path):
        template = create_template()
        valid_field = TemplateField(
            template=template,
            placeholder="first",
            label="First",
            field_type=FieldType.TEXT.value,
            required=True,
            display_order=0,
        )
        valid_field.full_clean()

        invalid_field = TemplateField(
            template=template,
            placeholder="negative",
            label="Negative",
            field_type=FieldType.TEXT.value,
            required=True,
            display_order=-1,
        )
        with pytest.raises(ValidationError):
            invalid_field.full_clean()


def test_database_constraints_reject_duplicate_placeholders_and_bad_blank_lengths(
    tmp_path,
):
    with isolated_storage(tmp_path):
        template = create_template()
        TemplateField.objects.create(
            template=template,
            placeholder="name",
            label="Name",
            field_type=FieldType.TEXT.value,
            required=True,
            display_order=0,
        )

        with pytest.raises(IntegrityError), transaction.atomic():
            TemplateField.objects.create(
                template=template,
                placeholder="name",
                label="Duplicate",
                field_type=FieldType.TEXT.value,
                required=True,
                display_order=1,
            )

        with pytest.raises(IntegrityError), transaction.atomic():
            TemplateField.objects.create(
                template=template,
                placeholder="optional",
                label="Optional",
                field_type=FieldType.TEXT.value,
                required=False,
                display_order=0,
                blank_length=None,
            )

        with pytest.raises(IntegrityError), transaction.atomic():
            TemplateField.objects.create(
                template=template,
                placeholder="bad_length",
                label="Bad length",
                field_type=FieldType.TEXT.value,
                required=True,
                display_order=0,
                blank_length=0,
            )
