"""Inspect DOCX documents for supported template placeholders."""

import re
from collections import defaultdict
from dataclasses import dataclass
from os import PathLike
from typing import BinaryIO, Iterator, Union
import unicodedata
from zipfile import BadZipFile

from docx import Document
from docx.document import Document as DocumentObject
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError


DocxSource = Union[str, PathLike[str], BinaryIO]

PLACEHOLDER_PATTERN = re.compile(r"\{\{([^{}]*)\}\}", re.DOTALL)


def is_valid_placeholder_name(name: str) -> bool:
    """Validate a simple Unicode identifier without rewriting its spelling."""
    if not name:
        return False

    first_category = unicodedata.category(name[0])
    if name[0] != "_" and not first_category.startswith("L"):
        return False

    return all(
        character == "_"
        or unicodedata.category(character).startswith(("L", "M"))
        or unicodedata.category(character) == "Nd"
        for character in name[1:]
    )


class InvalidDocxError(ValueError):
    """Raised when a source cannot be read as a valid DOCX document."""


@dataclass(frozen=True)
class PlaceholderOccurrence:
    """A placeholder's location and character range within a paragraph."""

    location: str
    start: int
    end: int


@dataclass(frozen=True)
class PlaceholderInfo:
    """Unique placeholder information and its occurrences."""

    name: str
    occurrences: tuple[PlaceholderOccurrence, ...]

    @property
    def count(self) -> int:
        return len(self.occurrences)


@dataclass(frozen=True)
class PlaceholderDiagnostic:
    """Actionable information about malformed or unsupported placeholder text."""

    code: str
    message: str
    location: str
    text: str


@dataclass(frozen=True)
class DocumentInspection:
    """Structured results from inspecting one DOCX document."""

    placeholders: tuple[PlaceholderInfo, ...]
    diagnostics: tuple[PlaceholderDiagnostic, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(placeholder.name for placeholder in self.placeholders)


def _iter_table_paragraphs(
    table: Table, location: str, seen_cells: set[object]
) -> Iterator[tuple[str, Paragraph]]:
    """Yield paragraphs from a table and all of its nested tables."""
    for row_number, row in enumerate(table.rows, start=1):
        for cell_number, cell in enumerate(row.cells, start=1):
            cell_element = cell._tc
            if cell_element in seen_cells:
                continue
            seen_cells.add(cell_element)

            cell_location = (
                f"{location}, row {row_number}, cell {cell_number}"
            )
            paragraph_number = 0
            table_number = 0
            for block in cell._tc.iterchildren():
                if isinstance(block, CT_P):
                    paragraph_number += 1
                    yield (
                        f"{cell_location}, paragraph {paragraph_number}",
                        Paragraph(block, cell),
                    )
                elif isinstance(block, CT_Tbl):
                    table_number += 1
                    nested_location = (
                        f"{cell_location}, nested table {table_number}"
                    )
                    yield from _iter_table_paragraphs(
                        Table(block, cell),
                        nested_location,
                        seen_cells,
                    )


def _iter_container_paragraphs(
    container, location: str, seen_cells: set[object]
) -> Iterator[tuple[str, Paragraph]]:
    """Yield paragraphs and nested table paragraphs in XML document order."""
    element = getattr(container, "_element", None)
    if element is None:
        element = container._tc

    paragraph_number = 0
    table_number = 0
    separator = " " if location == "Body" else ", "
    for block in element.iterchildren():
        if isinstance(block, CT_P):
            paragraph_number += 1
            yield (
                f"{location}{separator}paragraph {paragraph_number}",
                Paragraph(block, container),
            )
        elif isinstance(block, CT_Tbl):
            table_number += 1
            yield from _iter_table_paragraphs(
                Table(block, container),
                f"{location}{separator}table {table_number}",
                seen_cells,
            )


def iter_document_paragraphs(
    document: DocumentObject,
) -> Iterator[tuple[str, Paragraph]]:
    """Yield paragraphs across the body, tables, headers, and footers."""
    seen_cells = set()

    yield from _iter_container_paragraphs(
        document._body,
        "Body",
        seen_cells,
    )

    story_types = (
        ("header", "header"),
        ("first-page header", "first_page_header"),
        ("even-page header", "even_page_header"),
        ("footer", "footer"),
        ("first-page footer", "first_page_footer"),
        ("even-page footer", "even_page_footer"),
    )
    seen_parts = set()
    for section_number, section in enumerate(document.sections, start=1):
        for label, attribute in story_types:
            story = getattr(section, attribute)
            if story.is_linked_to_previous:
                continue

            part_name = str(story.part.partname)
            if part_name in seen_parts:
                continue
            seen_parts.add(part_name)
            yield from _iter_container_paragraphs(
                story,
                f"Section {section_number} {label}",
                seen_cells,
            )


def inspect_document(document: DocumentObject) -> DocumentInspection:
    """Inspect a loaded DOCX and return unique names, occurrences, and errors."""
    occurrences = defaultdict(list)
    diagnostics = []

    for location, paragraph in iter_document_paragraphs(document):
        text = paragraph.text
        matches = list(PLACEHOLDER_PATTERN.finditer(text))
        remaining_characters = list(text)
        malformed_boundary = False

        for match in matches:
            raw_name = match.group(1)
            name = raw_name.strip()
            remaining_characters[match.start() : match.end()] = (
                " " * (match.end() - match.start())
            )
            if (
                (match.start() > 0 and text[match.start() - 1] == "{")
                or (match.end() < len(text) and text[match.end()] == "}")
            ):
                malformed_boundary = True

            if not name:
                diagnostics.append(
                    PlaceholderDiagnostic(
                        code="empty_placeholder",
                        message="Add a field name inside the placeholder braces.",
                        location=location,
                        text=match.group(0),
                    )
                )
            elif not is_valid_placeholder_name(name):
                diagnostics.append(
                    PlaceholderDiagnostic(
                        code="unsupported_syntax",
                        message=(
                            "Use a simple identifier such as "
                            "{{ customer_name }}; expressions and filters "
                            "are not supported."
                        ),
                        location=location,
                        text=match.group(0),
                    )
                )
            else:
                occurrences[name].append(
                    PlaceholderOccurrence(
                        location, match.start(), match.end()
                    )
                )

        remaining_text = "".join(remaining_characters)
        if (
            malformed_boundary
            or "{{" in remaining_text
            or "}}" in remaining_text
        ):
            diagnostics.append(
                PlaceholderDiagnostic(
                    code="malformed_braces",
                    message=(
                        "Balance doubled placeholder braces and use the form "
                        "{{ field_name }}. Single braces are treated as "
                        "ordinary document text."
                    ),
                    location=location,
                    text=text,
                )
            )

    placeholders = tuple(
        PlaceholderInfo(name, tuple(locations))
        for name, locations in occurrences.items()
    )
    return DocumentInspection(placeholders, tuple(diagnostics))


def inspect_docx(source: DocxSource) -> DocumentInspection:
    """Load and inspect a DOCX path or binary stream without modifying it."""
    original_position = None
    if hasattr(source, "tell") and hasattr(source, "seek"):
        try:
            original_position = source.tell()
            source.seek(0)
        except (OSError, ValueError) as error:
            raise InvalidDocxError(
                "The DOCX stream must be seekable and readable."
            ) from error

    try:
        document = Document(source)
    except (
        BadZipFile,
        KeyError,
        OSError,
        PackageNotFoundError,
        TypeError,
        ValueError,
        XMLSyntaxError,
    ) as error:
        raise InvalidDocxError(
            "Unable to read the input as a valid DOCX document."
        ) from error
    finally:
        if original_position is not None:
            source.seek(original_position)

    return inspect_document(document)
