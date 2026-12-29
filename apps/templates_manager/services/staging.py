"""Private short-lived storage for template uploads awaiting configuration."""

import re
from pathlib import PurePosixPath
from uuid import uuid4

from django.core.files import File
from django.core.files.uploadedfile import UploadedFile

from apps.templates_manager.models import private_template_storage


_STAGED_NAME_PATTERN = re.compile(r"source(?:_[^/]*)?\.docx\Z")


def stage_template_upload(uploaded_file: UploadedFile) -> str:
    """Save an upload privately until the configuration form is submitted."""
    return private_template_storage.save(
        f"pending_templates/{uuid4().hex}/source.docx",
        uploaded_file,
    )


def _validate_staged_name(storage_name: str) -> None:
    parts = PurePosixPath(storage_name).parts
    if (
        len(parts) != 3
        or parts[0] != "pending_templates"
        or not re.fullmatch(r"[0-9a-f]{32}", parts[1])
        or not _STAGED_NAME_PATTERN.fullmatch(parts[2])
    ):
        raise ValueError("Invalid pending template reference.")


def open_staged_template(
    storage_name: str,
    original_filename: str,
) -> File:
    """Open a session-owned staging file with its original upload name."""
    _validate_staged_name(storage_name)
    return File(
        private_template_storage.open(storage_name, "rb"),
        name=original_filename,
    )


def discard_staged_template(storage_name: str) -> None:
    """Delete only a validated pending-upload path."""
    _validate_staged_name(storage_name)
    private_template_storage.delete(storage_name)
