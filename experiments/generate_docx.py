 """Render sample DOCX files with synthetic values and verify the output."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docxtpl import DocxTemplate

from inspect_docx import (
    DEFAULT_DOCUMENT as DEFAULT_AFFIDAVIT,
    PLACEHOLDER_PATTERN,
    iter_document_paragraphs,
)


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
DEFAULT_FIXTURE = PROJECT_DIR / "test_documents" / "compatibility_fixture.docx"
OUTPUT_DIR = SCRIPT_DIR / "output"

SYNTHETIC_VALUES = {
    "name": "TEST_NAME",
    "father_or_mother_name": "TEST_PARENT_NAME",
    "address": "123 Example Street",
    "class": "TEST_CLASS",
    "college_name": "TEST_COLLEGE",
    "semester_or_year": "TEST_SEMESTER",
    "time_period": "TEST_TIME_PERIOD",
    "number_of_internships": "TEST_NUMBER_OF_INTERNSHIPS",
    "number_of_projects": "TEST_NUMBER_OF_PROJECTS",
    "customer_name": "TEST_CUSTOMER_NAME",
    "account_number": "TEST_ACCOUNT_NUMBER",
    "document_title": "TEST_DOCUMENT_TITLE",
    "split_run_name": "TEST_SPLIT_RUN_VALUE",
}


def paragraph_placeholder_counts(document):
    """Count placeholder names across all paragraphs in a DOCX."""
    counts = Counter()
    for _, paragraph in iter_document_paragraphs(document):
        counts.update(
            match.group(1).strip()
            for match in PLACEHOLDER_PATTERN.finditer(paragraph.text)
        )
    return counts


def split_run_placeholders(document):
    """Return placeholders whose text spans more than one Word run."""
    split_placeholders = []
    for location, paragraph in iter_document_paragraphs(document):
        run_ranges = []
        offset = 0
        for run in paragraph.runs:
            run_ranges.append((offset, offset + len(run.text)))
            offset += len(run.text)

        for match in PLACEHOLDER_PATTERN.finditer(paragraph.text):
            participating_runs = sum(
                1
                for start, end in run_ranges
                if start < match.end() and end > match.start()
            )
            if participating_runs > 1:
                split_placeholders.append((match.group(1).strip(), location))
    return split_placeholders


def paragraph_text_by_location(document):
    """Map each inspected paragraph location to its concatenated text."""
    return {
        location: paragraph.text
        for location, paragraph in iter_document_paragraphs(document)
    }


def generate_and_verify(source_path):
    """Render one DOCX with test values and verify replacements after reopening."""
    source = Document(str(source_path))
    expected_counts = paragraph_placeholder_counts(source)
    split_placeholders = split_run_placeholders(source)

    missing_values = sorted(set(expected_counts) - set(SYNTHETIC_VALUES))
    if missing_values:
        raise ValueError(
            f"No synthetic test value configured for: {', '.join(missing_values)}"
        )

    context = {name: SYNTHETIC_VALUES[name] for name in expected_counts}
    template = DocxTemplate(str(source_path))
    template.render(context, autoescape=True)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output_path = OUTPUT_DIR / f"{source_path.stem}_{timestamp}.docx"
    template.save(str(output_path))

    generated = Document(str(output_path))
    remaining_counts = paragraph_placeholder_counts(generated)
    generated_text = paragraph_text_by_location(generated)
    all_text = "\n".join(generated_text.values())

    print(f"\nSource: {source_path.resolve()}")
    print(f"Generated: {output_path.resolve()}")
    if not expected_counts:
        print("  No source placeholders were found.")

    passed = True
    for name, expected_count in sorted(expected_counts.items()):
        value = context[name]
        actual_count = all_text.count(value)
        replacement_ok = (
            remaining_counts[name] == 0 and actual_count == expected_count
        )
        print(
            f"  {name}: expected {expected_count} replacement(s), "
            f"found {actual_count}; "
            f"{'PASS' if replacement_ok else 'FAIL'}"
        )
        passed = passed and replacement_ok

    for name, location in split_placeholders:
        value = context[name]
        location_text = generated_text.get(location, "")
        split_ok = (
            value in location_text
            and not any(
                match.group(1).strip() == name
                for match in PLACEHOLDER_PATTERN.finditer(location_text)
            )
        )
        print(
            f"  split-run {name} at {location}: "
            f"{'PASS' if split_ok else 'FAIL'}"
        )
        passed = passed and split_ok

    if remaining_counts:
        for name, count in sorted(remaining_counts.items()):
            print(f"  Remaining placeholder {{{{{name}}}}}: {count}")
        passed = False

    print(f"  Overall: {'PASS' if passed else 'FAIL'}")
    return passed


def main():
    """Render the affidavit and compatibility fixture, or supplied DOCX files."""
    parser = argparse.ArgumentParser(
        description="Test DOCX placeholder replacement with synthetic values."
    )
    parser.add_argument(
        "documents",
        nargs="*",
        type=Path,
        help="DOCX files to render (defaults to the affidavit and compatibility fixture)",
    )
    args = parser.parse_args()
    documents = args.documents or [DEFAULT_AFFIDAVIT, DEFAULT_FIXTURE]

    passed = True
    for source_path in documents:
        if not source_path.is_file():
            parser.error(f"DOCX file does not exist: {source_path}")
        passed = generate_and_verify(source_path) and passed

    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()