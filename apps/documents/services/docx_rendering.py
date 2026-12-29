"""Render validated field values into a new DOCX document."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
from os import PathLike
from pathlib import Path
import tempfile
from typing import Generator, Mapping, Sequence, Union
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docxtpl import DocxTemplate
from jinja2 import TemplateError
from lxml.etree import XMLSyntaxError

from apps.templates_manager.services.docx_inspection import (
    DocxSource,
    DocumentInspection,
    InvalidDocxError,
    inspect_docx,
)
from apps.templates_manager.services.field_config import (
    TemplateFieldConfig,
    validate_field_values,
)


DocxDestination = Union[str, PathLike[str]]


class DocxRenderingError(ValueError):
    """Base error for failures while preparing or rendering a DOCX."""


class InvalidTemplateError(DocxRenderingError):
    """Raised when the source template is not a readable DOCX file."""


class MalformedTemplateError(DocxRenderingError):
    """Raised when a template contains malformed or unsupported placeholders."""

    def __init__(self, inspection: DocumentInspection) -> None:
        self.inspection = inspection
        details = "; ".join(
            f"{item.location}: {item.message} (found {item.text!r})"
            for item in inspection.diagnostics
        )
        super().__init__("Malformed or unsupported template syntax: " + details)


class UnconfiguredPlaceholderError(DocxRenderingError):
    """Raised when a detected placeholder has no corresponding field config."""

    def __init__(self, placeholders: tuple[str, ...]) -> None:
        self.placeholders = placeholders
        super().__init__(
            "Configure fields for these template placeholders: "
            + ", ".join(placeholders)
        )


class GeneratedDocxValidationError(DocxRenderingError):
    """Raised when the rendered file is not a valid DOCX package."""


class UnresolvedPlaceholderError(DocxRenderingError):
    """Raised when template syntax remains after rendering."""

    def __init__(self, inspection: DocumentInspection) -> None:
        self.inspection = inspection
        unresolved = [
            f"{{{{ {placeholder.name} }}}} at {occurrence.location}"
            for placeholder in inspection.placeholders
            for occurrence in placeholder.occurrences
        ]
        unresolved.extend(
            f"{diagnostic.text!r} at {diagnostic.location}"
            for diagnostic in inspection.diagnostics
        )
        super().__init__(
            "Unresolved template syntax remains after rendering: "
            + "; ".join(unresolved)
        )


@dataclass(frozen=True)
class RenderedDocument:
    """Validated output document and its destination."""

    path: Path
    size_bytes: int


def _is_blank_value(value: object) -> bool:
    return value is None or value == ""


def _prepare_render_context(
    field_configs: Sequence[TemplateFieldConfig],
    values: Mapping[str, object],
) -> dict[str, object]:
    """Apply optional blank-writing spaces without changing validated values."""
    context = {}
    for field in field_configs:
        value = values[field.placeholder]
        if not field.required and _is_blank_value(value):
            if field.blank_length is None:
                raise DocxRenderingError(
                    f"Optional field {field.placeholder!r} has no blank length."
                )
            context[field.placeholder] = "_" * field.blank_length
        else:
            context[field.placeholder] = value
    return context


@contextmanager
def _source_at_start(
    source: DocxSource,
) -> Generator[DocxSource, None, None]:
    """Temporarily rewind a binary source stream without changing its position."""
    if isinstance(source, (str, PathLike)):
        yield source
        return

    try:
        original_position = source.tell()
        source.seek(0)
    except (OSError, ValueError) as error:
        raise InvalidTemplateError(
            "The DOCX stream must be seekable and readable."
        ) from error

    try:
        yield source
    finally:
        source.seek(original_position)


def _ensure_destination_is_new(
    source: DocxSource, destination: Path
) -> None:
    if isinstance(source, (str, PathLike)):
        source_path = Path(source).resolve()
        if source_path == destination.resolve():
            raise DocxRenderingError(
                "The output path must differ from the original template path."
            )
    if destination.exists():
        raise DocxRenderingError(
            f"The output file already exists: {destination}"
        )
    if not destination.parent.is_dir():
        raise DocxRenderingError(
            f"The output directory does not exist: {destination.parent}"
        )


def _validate_generated_file(path: Path) -> DocumentInspection:
    try:
        with ZipFile(path) as package:
            corrupt_member = package.testzip()
            if corrupt_member is not None:
                raise GeneratedDocxValidationError(
                    f"The generated DOCX contains a corrupt ZIP member: "
                    f"{corrupt_member}"
                )
        Document(str(path))
    except GeneratedDocxValidationError:
        raise
    except (
        BadZipFile,
        KeyError,
        OSError,
        PackageNotFoundError,
        ValueError,
        XMLSyntaxError,
    ) as error:
        raise GeneratedDocxValidationError(
            "The generated file is not a valid, readable DOCX document."
        ) from error

    try:
        return inspect_docx(path)
    except InvalidDocxError as error:
        raise GeneratedDocxValidationError(
            "The generated file is not a valid, readable DOCX document."
        ) from error


def render_docx(
    source: DocxSource,
    values: Mapping[str, object],
    field_configs: Sequence[TemplateFieldConfig],
    destination: DocxDestination,
) -> RenderedDocument:
    """Render a DOCX without modifying its source and validate the output."""
    destination_path = Path(destination)
    _ensure_destination_is_new(source, destination_path)

    try:
        with _source_at_start(source) as template_source:
            source_inspection = inspect_docx(template_source)
            if source_inspection.diagnostics:
                raise MalformedTemplateError(source_inspection)

            normalized_values = validate_field_values(field_configs, values)
            configured_names = {field.placeholder for field in field_configs}
            missing_configs = tuple(
                sorted(set(source_inspection.names) - configured_names)
            )
            unused_configs = tuple(
                sorted(configured_names - set(source_inspection.names))
            )
            if missing_configs:
                raise UnconfiguredPlaceholderError(missing_configs)
            if unused_configs:
                raise DocxRenderingError(
                    "Field configurations do not match template placeholders: "
                    + ", ".join(unused_configs)
                )
            render_context = _prepare_render_context(
                field_configs, normalized_values
            )

            temporary_path = None
            try:
                file_descriptor, temporary_name = tempfile.mkstemp(
                    prefix=f".{destination_path.stem}-",
                    suffix=".docx",
                    dir=destination_path.parent,
                )
                os.close(file_descriptor)
                temporary_path = Path(temporary_name)

                template = DocxTemplate(template_source)
                template.render(render_context, autoescape=True)
                template.save(str(temporary_path))

                output_inspection = _validate_generated_file(temporary_path)
                if output_inspection.placeholders or output_inspection.diagnostics:
                    raise UnresolvedPlaceholderError(output_inspection)

                try:
                    os.link(temporary_path, destination_path)
                except FileExistsError as error:
                    raise DocxRenderingError(
                        f"The output file already exists: {destination_path}"
                    ) from error
                return RenderedDocument(
                    path=destination_path,
                    size_bytes=destination_path.stat().st_size,
                )
            except (
                BadZipFile,
                KeyError,
                OSError,
                PackageNotFoundError,
                TemplateError,
                TypeError,
                ValueError,
                XMLSyntaxError,
            ) as error:
                if isinstance(error, DocxRenderingError):
                    raise
                raise DocxRenderingError(
                    "Unable to render the DOCX template with the supplied "
                    "values."
                ) from error
            finally:
                if temporary_path is not None and temporary_path.exists():
                    temporary_path.unlink()
    except InvalidDocxError as error:
        raise InvalidTemplateError(str(error)) from error
