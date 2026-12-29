from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from docx import Document

from apps.templates_manager.models import DocumentTemplate
from apps.templates_manager.services.docx_inspection import (
    inspect_docx,
    iter_document_paragraphs,
)


pytestmark = pytest.mark.django_db

PROJECT_ROOT = Path(__file__).resolve().parents[3]
COMPATIBILITY_PATH = (
    PROJECT_ROOT / "test_documents" / "compatibility_fixture.docx"
)


def _upload(name="compatibility_fixture.docx", content=None):
    return SimpleUploadedFile(
        name,
        COMPATIBILITY_PATH.read_bytes() if content is None else content,
        content_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
    )


def _docx_with_unsupported_placeholder():
    document = Document()
    document.add_paragraph("Unsupported: {{ customer.name }}")
    content = BytesIO()
    document.save(content)
    return content.getvalue()


def _csrf_token(client):
    response = client.get(reverse("templates_manager:upload_template"))
    assert response.status_code == 200
    return client.cookies["csrftoken"].value


def _configuration_payload(inspection, csrf_token, *, optional_blank=20):
    payload = {
        "csrfmiddlewaretoken": csrf_token,
        "fields-TOTAL_FORMS": str(len(inspection.names)),
        "fields-INITIAL_FORMS": str(len(inspection.names)),
        "fields-MIN_NUM_FORMS": "0",
        "fields-MAX_NUM_FORMS": "1000",
    }
    for index, placeholder in enumerate(inspection.names):
        prefix = f"fields-{index}-"
        required = placeholder == "customer_name"
        payload.update(
            {
                prefix + "placeholder": placeholder,
                prefix + "label": placeholder.replace("_", " ").title(),
                prefix + "field_type": (
                    "number" if placeholder == "account_number" else "text"
                ),
                prefix + "display_order": str(index),
                prefix + "default_value": (
                    "  Twenty  " if placeholder == "account_number" else ""
                ),
            }
        )
        if placeholder == "account_number":
            payload[prefix + "has_default"] = "on"
        if required:
            payload[prefix + "required"] = "on"
        else:
            if optional_blank is not None:
                payload[prefix + "blank_length"] = str(optional_blank)
    return payload


def test_dashboard_shows_empty_state_and_upload_action(client):
    response = client.get(reverse("templates_manager:dashboard"))

    assert response.status_code == 200
    assert b"SmartDoc" in response.content
    assert b"No templates yet" in response.content
    assert reverse("templates_manager:upload_template").encode() in response.content


def test_upload_rejects_non_docx_and_malformed_docx(client, tmp_path):
    with override_settings(
        MEDIA_ROOT=tmp_path / "public",
        PRIVATE_MEDIA_ROOT=tmp_path / "private",
    ):
        wrong_extension = client.post(
            reverse("templates_manager:upload_template"),
            {
                "name": "Wrong extension",
                "template_file": _upload("template.doc"),
            },
        )
        assert wrong_extension.status_code == 400
        assert b"Choose a .docx file" in wrong_extension.content

        invalid_docx = client.post(
            reverse("templates_manager:upload_template"),
            {
                "name": "Invalid DOCX",
                "template_file": _upload(content=b"not a word document"),
            },
        )
        assert invalid_docx.status_code == 400
        assert b"Unable to read the input as a valid DOCX document" in (
            invalid_docx.content
        )

        unsupported = client.post(
            reverse("templates_manager:upload_template"),
            {
                "name": "Unsupported syntax",
                "template_file": _upload(
                    content=_docx_with_unsupported_placeholder()
                ),
            },
        )
        assert unsupported.status_code == 400
        assert b"Use a simple identifier" in unsupported.content
        assert not DocumentTemplate.objects.exists()


def test_csrf_is_required_for_template_upload():
    client = Client(enforce_csrf_checks=True)
    response = client.post(
        reverse("templates_manager:upload_template"),
        {
            "name": "No CSRF",
            "template_file": _upload(),
        },
    )

    assert response.status_code == 403
    assert not DocumentTemplate.objects.exists()


def test_complete_upload_configure_reopen_generate_download_workflow(
    client, tmp_path
):
    source_bytes = COMPATIBILITY_PATH.read_bytes()
    source_hash = sha256(source_bytes).hexdigest()
    inspection = inspect_docx(BytesIO(source_bytes))
    csrf_token = _csrf_token(client)

    with override_settings(
        MEDIA_ROOT=tmp_path / "public",
        PRIVATE_MEDIA_ROOT=tmp_path / "private",
    ):
        upload_response = client.post(
            reverse("templates_manager:upload_template"),
            {
                "csrfmiddlewaretoken": csrf_token,
                "name": "Client agreement",
                "description": "Agreement template for the client.",
                "template_file": _upload(),
            },
        )
        assert upload_response.status_code == 302
        assert upload_response["Location"] == reverse(
            "templates_manager:configure_template"
        )

        configure_url = reverse("templates_manager:configure_template")
        configure_page = client.get(configure_url)
        assert configure_page.status_code == 200
        for placeholder in inspection.names:
            assert placeholder.encode() in configure_page.content
        assert configure_page.context["formset"].forms
        assert all(
            form.fields["required"].initial is False
            for form in configure_page.context["formset"].forms
        )
        assert all(
            form.initial["blank_length"] == 20
            for form in configure_page.context["formset"].forms
        )

        invalid_configuration = _configuration_payload(
            inspection, csrf_token
        )
        optional_index = inspection.names.index("document_title")
        invalid_configuration.pop(
            f"fields-{optional_index}-blank_length"
        )
        invalid_response = client.post(configure_url, invalid_configuration)
        assert invalid_response.status_code == 400
        assert b"Optional fields require a positive integer blank_length" in (
            invalid_response.content
        )
        assert not DocumentTemplate.objects.exists()

        saved_response = client.post(
            configure_url,
            _configuration_payload(inspection, csrf_token),
        )
        assert saved_response.status_code == 302
        template = DocumentTemplate.objects.get(name="Client agreement")
        assert saved_response["Location"] == reverse(
            "templates_manager:generate_document",
            kwargs={"template_id": template.pk},
        )
        assert template.fields.count() == len(inspection.names)
        configured_required = {
            field.placeholder: field.required
            for field in template.fields.all()
        }
        assert configured_required == {
            placeholder: placeholder == "customer_name"
            for placeholder in inspection.names
        }
        assert all(
            field.blank_length == 20
            for field in template.fields.exclude(required=True)
        )
        saved_order = tuple(
            template.fields.order_by("display_order", "pk").values_list(
                "placeholder",
                flat=True,
            )
        )
        assert saved_order == inspection.names

        fill_url = reverse(
            "templates_manager:generate_document",
            kwargs={"template_id": template.pk},
        )
        fill_page = client.get(fill_url)
        assert fill_page.status_code == 200
        assert b"Generate and download DOCX" in fill_page.content
        assert b'name="account_number"' in fill_page.content
        value_form = fill_page.context["form"]
        assert tuple(value_form.fields) == inspection.names
        assert value_form.fields["customer_name"].required is True
        assert value_form.fields["account_number"].required is False

        empty_required_response = client.post(
            fill_url,
            {
                "csrfmiddlewaretoken": csrf_token,
                "customer_name": "",
                "split_run_name": "",
                "account_number": "",
                "document_title": "",
            },
        )
        assert empty_required_response.status_code == 400
        assert b"Customer Name" in empty_required_response.content

        values = {
            "csrfmiddlewaretoken": csrf_token,
            "customer_name": "  Jane <&> Doe  ",
            "split_run_name": "",
            "account_number": "Twenty",
            "document_title": "",
        }
        download_response = client.post(fill_url, values)
        assert download_response.status_code == 200
        assert download_response["Content-Disposition"].endswith(
            'filename="client-agreement_completed.docx"'
        )
        generated_bytes = b"".join(download_response.streaming_content)
        download_response.close()

        generated = Document(BytesIO(generated_bytes))
        document_text = "\n".join(
            paragraph.text
            for _, paragraph in iter_document_paragraphs(generated)
        )
        assert document_text.count("  Jane <&> Doe  ") == 2
        assert "Twenty" in document_text
        assert document_text.count("_" * 20) == 3
        assert "{{" not in document_text
        assert inspect_docx(BytesIO(generated_bytes)).placeholders == ()

        with template.file.open("rb") as original_file:
            assert sha256(original_file.read()).hexdigest() == source_hash
        with pytest.raises(NotImplementedError):
            template.file.url


def test_complete_hindi_and_mixed_unicode_template_workflow(client, tmp_path):
    source = Document()
    source.add_paragraph("बैंक: {{ बैंक }}")
    source.add_paragraph("Customer: {{ customer_नाम }}")
    source_bytes = BytesIO()
    source.save(source_bytes)
    source_bytes.seek(0)
    inspection = inspect_docx(source_bytes)
    assert inspection.names == ("बैंक", "customer_नाम")

    csrf_token = _csrf_token(client)
    with override_settings(
        MEDIA_ROOT=tmp_path / "public",
        PRIVATE_MEDIA_ROOT=tmp_path / "private",
    ):
        upload_response = client.post(
            reverse("templates_manager:upload_template"),
            {
                "csrfmiddlewaretoken": csrf_token,
                "name": "हिंदी बैंक फॉर्म",
                "template_file": _upload(
                    "hindi-template.docx",
                    source_bytes.getvalue(),
                ),
            },
        )
        assert upload_response.status_code == 302

        configure_response = client.get(
            reverse("templates_manager:configure_template")
        )
        assert configure_response.status_code == 200
        formset = configure_response.context["formset"]
        assert tuple(
            form.initial["placeholder"] for form in formset.forms
        ) == inspection.names

        configure_payload = {
            "csrfmiddlewaretoken": csrf_token,
            "fields-TOTAL_FORMS": "2",
            "fields-INITIAL_FORMS": "2",
            "fields-MIN_NUM_FORMS": "0",
            "fields-MAX_NUM_FORMS": "1000",
            "fields-0-placeholder": "बैंक",
            "fields-0-label": "बैंक",
            "fields-0-field_type": "text",
            "fields-0-required": "on",
            "fields-0-has_default": "",
            "fields-0-default_value": "",
            "fields-0-display_order": "0",
            "fields-0-blank_length": "",
            "fields-1-placeholder": "customer_नाम",
            "fields-1-label": "ग्राहक का नाम",
            "fields-1-field_type": "text",
            "fields-1-has_default": "",
            "fields-1-default_value": "",
            "fields-1-display_order": "1",
            "fields-1-blank_length": "20",
        }
        saved_response = client.post(
            reverse("templates_manager:configure_template"),
            configure_payload,
        )
        assert saved_response.status_code == 302

        template = DocumentTemplate.objects.get(name="हिंदी बैंक फॉर्म")
        assert tuple(
            template.fields.order_by("display_order").values_list(
                "placeholder",
                flat=True,
            )
        ) == inspection.names
        assert template.fields.get(placeholder="बैंक").required is True
        assert template.fields.get(
            placeholder="customer_नाम"
        ).required is False

        generation_url = reverse(
            "templates_manager:generate_document",
            kwargs={"template_id": template.pk},
        )
        generation_page = client.get(generation_url)
        assert generation_page.status_code == 200
        assert tuple(generation_page.context["form"].fields) == inspection.names

        download_response = client.post(
            generation_url,
            {
                "csrfmiddlewaretoken": csrf_token,
                "बैंक": "भारतीय स्टेट बैंक",
                "customer_नाम": "",
            },
        )
        assert download_response.status_code == 200
        generated_bytes = b"".join(download_response.streaming_content)
        download_response.close()

    output = Document(BytesIO(generated_bytes))
    assert output.paragraphs[0].text == "बैंक: भारतीय स्टेट बैंक"
    assert output.paragraphs[1].text == (
        "Customer: " + "_" * 20
    )
    assert inspect_docx(BytesIO(generated_bytes)).placeholders == ()
