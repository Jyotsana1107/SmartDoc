"""Report DOCX placeholders and their locations across common document areas."""

import argparse
import re
from collections import defaultdict
from pathlib import Path

from docx import Document


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DOCUMENT = SCRIPT_DIR.parent / "test_documents" / "affidavit_template.docx"
PLACEHOLDER_PATTERN = re.compile(r"\{\{([^{}]*)\}\}", re.DOTALL)
VALID_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def iter_table_paragraphs(table, location, seen_cells):
    """Yield table paragraphs, including nested tables, with readable locations."""
    for row_number, row in enumerate(table.rows, start=1):
        for cell_number, cell in enumerate(row.cells, start=1):
            cell_element = cell._tc
            if cell_element in seen_cells:
                continue
            seen_cells.add(cell_element)

            cell_location = (
                f"{location}, row {row_number}, cell {cell_number}"
            )
            for paragraph_number, paragraph in enumerate(
                cell.paragraphs, start=1
            ):
                yield (
                    f"{cell_location}, paragraph {paragraph_number}",
                    paragraph,
                )

            for table_number, nested_table in enumerate(cell.tables, start=1):
                nested_location = (
                    f"{cell_location}, nested table {table_number}"
                )
                yield from iter_table_paragraphs(
                    nested_table, nested_location, seen_cells
                )


def iter_story_paragraphs(story, location, seen_cells):
    """Yield paragraphs and table-cell paragraphs from a document story."""
    for paragraph_number, paragraph in enumerate(story.paragraphs, start=1):
        yield f"{location}, paragraph {paragraph_number}", paragraph

    for table_number, table in enumerate(story.tables, start=1):
        table_location = f"{location}, table {table_number}"
        yield from iter_table_paragraphs(table, table_location, seen_cells)


def iter_document_paragraphs(document):
    """Yield paragraphs from the body, tables, and each distinct header/footer."""
    seen_cells = set()

    for paragraph_number, paragraph in enumerate(document.paragraphs, start=1):
        yield f"Body paragraph {paragraph_number}", paragraph

    for table_number, table in enumerate(document.tables, start=1):
        yield from iter_table_paragraphs(
            table, f"Body table {table_number}", seen_cells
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
            location = f"Section {section_number} {label}"
            yield from iter_story_paragraphs(story, location, seen_cells)


def inspect_document(document):
    """Collect placeholder occurrences and malformed-brace diagnostics."""
    occurrences = defaultdict(list)
    diagnostics = []

    for location, paragraph in iter_document_paragraphs(document):
        text = paragraph.text
        matches = list(PLACEHOLDER_PATTERN.finditer(text))
        remaining_characters = list(text)

        for match in matches:
            name = match.group(1).strip()
            occurrences[name].append(location)
            remaining_characters[match.start() : match.end()] = (
                " " * (match.end() - match.start())
            )
            if not VALID_NAME_PATTERN.fullmatch(name):
                diagnostics.append(
                    f"Unsupported or empty placeholder name at {location}: "
                    f"{{{{{name}}}}}"
                )

        remaining_text = "".join(remaining_characters)
        if "{" in remaining_text or "}" in remaining_text:
            diagnostics.append(
                f"Unmatched or malformed braces at {location}: {text!r}"
            )

    return occurrences, diagnostics


def main():
    """Parse the input path and print a placeholder report."""
    parser = argparse.ArgumentParser(
        description="Inspect placeholders in DOCX paragraphs, tables, headers, and footers."
    )
    parser.add_argument(
        "document",
        nargs="?",
        type=Path,
        default=DEFAULT_DOCUMENT,
        help=f"DOCX to inspect (default: {DEFAULT_DOCUMENT})",
    )
    args = parser.parse_args()

    if not args.document.is_file():
        parser.error(f"DOCX file does not exist: {args.document}")

    document = Document(str(args.document))
    occurrences, diagnostics = inspect_document(document)

    print(f"Document: {args.document.resolve()}")
    print("\nPlaceholders:")
    if not occurrences:
        print("  None found.")
    for name in sorted(occurrences):
        locations = occurrences[name]
        display_name = f"{{{{{name}}}}}"
        print(f"  {display_name}: {len(locations)} occurrence(s)")
        for location in locations:
            print(f"    - {location}")

    print("\nMalformed or unsupported placeholder syntax:")
    if diagnostics:
        for diagnostic in diagnostics:
            print(f"  - {diagnostic}")
    else:
        print("  None detected.")


if __name__ == "__main__":
    main()