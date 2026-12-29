"""Browser workflow for uploading, configuring, and generating DOCX files."""

import tempfile
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods, require_POST

from apps.documents.services.docx_rendering import (
    DocxRenderingError,
    render_docx,
)
from apps.templates_manager.forms import (
    TemplateFieldConfigFormSet,
    TemplateUploadForm,
    build_document_values_form,
)
from apps.templates_manager.models import DocumentTemplate
from apps.templates_manager.field_types import FieldType
from apps.templates_manager.services.docx_inspection import (
    DocumentInspection,
    InvalidDocxError,
    inspect_docx,
)
from apps.templates_manager.services.field_config import (
    FieldConfigurationError,
    FieldValueValidationError,
    TemplateFieldConfig,
    validate_field_values,
)
from apps.templates_manager.services.persistence import (
    PlaceholderConfigurationMismatchError,
    TemplateInspectionError,
    create_template,
    get_template_with_field_configs,
)
from apps.templates_manager.services.staging import (
    discard_staged_template,
    open_staged_template,
    stage_template_upload,
)


PENDING_UPLOAD_SESSION_KEY = "smartdoc_pending_template"


class _TemporaryDownload:
    """Keep a generated file available until its streaming response closes."""

    def __init__(self, path: Path, temporary_directory) -> None:
        self._file = path.open("rb")
        self._temporary_directory = temporary_directory
        self.name = path.name

    def read(self, size=-1):
        return self._file.read(size)

    def seek(self, offset, whence=0):
        return self._file.seek(offset, whence)

    def tell(self):
        return self._file.tell()

    def seekable(self):
        return self._file.seekable()

    def close(self):
        try:
            self._file.close()
        finally:
            self._temporary_directory.cleanup()


def dashboard(request: HttpRequest) -> HttpResponse:
    templates = DocumentTemplate.objects.prefetch_related("fields").order_by(
        "-created_at",
        "pk",
    )
    return render(request, "templates_manager/dashboard.html", {
        "templates": templates,
    })


@require_http_methods(["GET", "POST"])
def upload_template(request: HttpRequest) -> HttpResponse:
    form = TemplateUploadForm(request.POST or None, request.FILES or None)
    diagnostics = ()

    if request.method == "POST" and form.is_valid():
        uploaded_file = form.cleaned_data["template_file"]
        try:
            inspection = inspect_docx(uploaded_file)
        except InvalidDocxError as error:
            form.add_error("template_file", str(error))
        else:
            if inspection.diagnostics:
                diagnostics = inspection.diagnostics
            else:
                try:
                    storage_name = stage_template_upload(uploaded_file)
                except OSError as error:
                    form.add_error(
                        None,
                        f"Unable to store this template privately: {error}",
                    )
                else:
                    previous = request.session.get(
                        PENDING_UPLOAD_SESSION_KEY
                    )
                    request.session[PENDING_UPLOAD_SESSION_KEY] = {
                        "storage_name": storage_name,
                        "original_filename": uploaded_file.name,
                        "name": form.cleaned_data["name"],
                        "description": form.cleaned_data["description"],
                    }
                    if previous:
                        discard_staged_template(previous["storage_name"])
                    return redirect("templates_manager:configure_template")

    return render(
        request,
        "templates_manager/upload.html",
        {"form": form, "diagnostics": diagnostics},
        status=400 if request.method == "POST" else 200,
    )


def _configuration_initial(inspection: DocumentInspection):
    return [
        {
            "placeholder": name,
            "label": name.replace("_", " ").strip().title(),
            "field_type": FieldType.TEXT.value,
            "required": False,
            "has_default": False,
            "default_value": "",
            "display_order": index,
            "blank_length": 20,
        }
        for index, name in enumerate(inspection.names)
    ]


def _pending_upload(request: HttpRequest):
    pending = request.session.get(PENDING_UPLOAD_SESSION_KEY)
    required_keys = {
        "storage_name",
        "original_filename",
        "name",
        "description",
    }
    if not isinstance(pending, dict) or not required_keys.issubset(pending):
        return None
    return pending


def _inspect_pending_upload(pending) -> DocumentInspection:
    with open_staged_template(
        pending["storage_name"],
        pending["original_filename"],
    ) as staged_file:
        return inspect_docx(staged_file)


def _discard_pending_upload(request: HttpRequest, pending) -> None:
    request.session.pop(PENDING_UPLOAD_SESSION_KEY, None)
    try:
        discard_staged_template(pending["storage_name"])
    except OSError:
        messages.warning(
            request,
            "Temporary upload cleanup failed. The file remains in private "
            "storage.",
        )


@require_http_methods(["GET", "POST"])
def configure_template(request: HttpRequest) -> HttpResponse:
    pending = _pending_upload(request)
    if pending is None:
        messages.error(request, "Upload a DOCX template before configuring it.")
        return redirect("templates_manager:upload_template")

    try:
        inspection = _inspect_pending_upload(pending)
    except (InvalidDocxError, OSError, ValueError) as error:
        messages.error(request, f"The pending upload is no longer available: {error}")
        _discard_pending_upload(request, pending)
        return redirect("templates_manager:upload_template")

    if inspection.diagnostics:
        messages.error(
            request,
            "The document contains malformed or unsupported placeholder syntax.",
        )
        _discard_pending_upload(request, pending)
        return redirect("templates_manager:upload_template")

    formset = TemplateFieldConfigFormSet(
        request.POST or None,
        initial=_configuration_initial(inspection),
        prefix="fields",
    )
    service_error = None

    if request.method == "POST" and formset.is_valid():
        configs = tuple(form.validated_config for form in formset.forms)
        try:
            with open_staged_template(
                pending["storage_name"],
                pending["original_filename"],
            ) as staged_file:
                template = create_template(
                    uploaded_file=staged_file,
                    name=pending["name"],
                    description=pending["description"],
                    inspection=inspection,
                    field_configs=configs,
                )
        except (
            FieldConfigurationError,
            PlaceholderConfigurationMismatchError,
            TemplateInspectionError,
            ValidationError,
            OSError,
            ValueError,
        ) as error:
            service_error = str(error)
        else:
            request.session.pop(PENDING_UPLOAD_SESSION_KEY, None)
            try:
                discard_staged_template(pending["storage_name"])
            except OSError:
                messages.warning(
                    request,
                    "The template was saved, but temporary upload cleanup "
                    "failed.",
                )
            messages.success(request, "Template saved and ready to use.")
            return redirect(
                "templates_manager:generate_document",
                template_id=template.pk,
            )

    return render(
        request,
        "templates_manager/configure.html",
        {
            "formset": formset,
            "inspection": inspection,
            "pending": pending,
            "service_error": service_error,
        },
        status=400 if request.method == "POST" else 200,
    )


@require_POST
def cancel_template_upload(request: HttpRequest) -> HttpResponse:
    pending = request.session.pop(PENDING_UPLOAD_SESSION_KEY, None)
    if pending:
        discard_staged_template(pending["storage_name"])
    messages.info(request, "Pending template upload cancelled.")
    return redirect("templates_manager:dashboard")


def _template_configs(template_id):
    try:
        return get_template_with_field_configs(template_id)
    except DocumentTemplate.DoesNotExist as error:
        raise Http404("Template not found.") from error


@require_http_methods(["GET", "POST"])
def generate_document(
    request: HttpRequest,
    template_id,
) -> HttpResponse:
    template, field_configs = _template_configs(template_id)
    form = build_document_values_form(
        field_configs,
        data=request.POST if request.method == "POST" else None,
    )

    if request.method == "POST" and form.is_valid():
        try:
            values = validate_field_values(field_configs, form.cleaned_data)
        except FieldValueValidationError as error:
            form.add_error(None, str(error))
        else:
            temporary_directory = tempfile.TemporaryDirectory(
                prefix="smartdoc-generated-"
            )
            destination = Path(temporary_directory.name) / "completed.docx"
            try:
                render_docx(
                    template.file.path,
                    values,
                    field_configs,
                    destination,
                )
                download = _TemporaryDownload(
                    destination,
                    temporary_directory,
                )
            except (DocxRenderingError, OSError) as error:
                temporary_directory.cleanup()
                form.add_error(None, str(error))
            else:
                safe_name = slugify(template.name) or "smartdoc-document"
                return FileResponse(
                    download,
                    as_attachment=True,
                    filename=f"{safe_name}_completed.docx",
                    content_type=(
                        "application/vnd.openxmlformats-officedocument."
                        "wordprocessingml.document"
                    ),
                )

    return render(
        request,
        "templates_manager/generate.html",
        {"template": template, "form": form},
        status=400 if request.method == "POST" else 200,
    )
