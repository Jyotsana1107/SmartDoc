"""Immutable field configuration and value validation for DOCX templates."""

from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Sequence

from apps.templates_manager.field_types import FieldType

from .docx_inspection import is_valid_placeholder_name


class FieldConfigurationError(ValueError):
    """Raised when a field definition is invalid or duplicated."""


class FieldValueValidationError(ValueError):
    """Validation failure with separate missing, empty, and unknown values."""

    def __init__(
        self,
        *,
        missing_fields: tuple[str, ...] = (),
        empty_fields: tuple[str, ...] = (),
        unknown_fields: tuple[str, ...] = (),
    ) -> None:
        self.missing_fields = missing_fields
        self.empty_fields = empty_fields
        self.unknown_fields = unknown_fields

        messages = []
        if missing_fields:
            messages.append(
                "Missing required values: " + ", ".join(missing_fields)
            )
        if empty_fields:
            messages.append(
                "Required values cannot be empty: " + ", ".join(empty_fields)
            )
        if unknown_fields:
            messages.append(
                "Values supplied for unknown fields: "
                + ", ".join(unknown_fields)
            )
        super().__init__("; ".join(messages))


@dataclass(frozen=True)
class TemplateFieldConfig:
    """Form-facing configuration for one placeholder, independent of storage."""

    placeholder: str
    label: str
    field_type: FieldType
    required: bool
    default_value: str | None
    display_order: int
    blank_length: int | None = None

    def __post_init__(self) -> None:
        if not is_valid_placeholder_name(self.placeholder):
            raise FieldConfigurationError(
                f"Invalid placeholder name: {self.placeholder!r}."
            )
        if not isinstance(self.label, str) or not self.label.strip():
            raise FieldConfigurationError(
                "A non-empty display label is required."
            )
        if not isinstance(self.field_type, FieldType):
            raise FieldConfigurationError(
                "field_type must be a supported FieldType value."
            )
        if not isinstance(self.required, bool):
            raise FieldConfigurationError("required must be a boolean.")
        if self.default_value is not None and not isinstance(
            self.default_value, str
        ):
            raise FieldConfigurationError(
                "default_value must be text or None."
            )
        if (
            not isinstance(self.display_order, int)
            or isinstance(self.display_order, bool)
            or self.display_order < 0
        ):
            raise FieldConfigurationError(
                "display_order must be a non-negative integer."
            )
        if self.blank_length is None:
            if not self.required:
                raise FieldConfigurationError(
                    "Optional fields require a positive integer blank_length."
                )
        elif type(self.blank_length) is not int or self.blank_length <= 0:
            raise FieldConfigurationError(
                "blank_length must be a positive integer."
            )

    @classmethod
    def for_placeholder(
        cls,
        placeholder: str,
        *,
        field_type: FieldType,
        required: bool = True,
        default_value: str | None = None,
        display_order: int = 0,
        blank_length: int | None = None,
        label: str | None = None,
    ) -> "TemplateFieldConfig":
        """Create a field definition with a readable default label."""
        display_label = (
            placeholder.replace("_", " ").strip().title()
            if label is None
            else label
        )
        return cls(
            placeholder=placeholder,
            label=display_label,
            field_type=field_type,
            required=required,
            default_value=default_value,
            display_order=display_order,
            blank_length=blank_length,
        )


def validate_field_configs(
    field_configs: Sequence[TemplateFieldConfig],
) -> None:
    """Reject repeated placeholder definitions before using field configs."""
    configured_names = [field.placeholder for field in field_configs]
    duplicates = sorted(
        name
        for name, count in Counter(configured_names).items()
        if count > 1
    )
    if duplicates:
        raise FieldConfigurationError(
            "Duplicate field configurations: " + ", ".join(duplicates)
        )


def validate_field_values(
    field_configs: Sequence[TemplateFieldConfig],
    values: Mapping[str, object],
) -> dict[str, object]:
    """Apply defaults and validate required, empty, and unknown values."""
    validate_field_configs(field_configs)

    configured_names = {field.placeholder for field in field_configs}
    unknown_fields = tuple(sorted(set(values) - configured_names))
    missing_fields = []
    empty_fields = []
    normalized_values: dict[str, object] = {}

    for field in field_configs:
        name = field.placeholder
        if name in values:
            value = values[name]
        elif field.default_value is not None:
            value = field.default_value
        elif field.required:
            missing_fields.append(field.label)
            continue
        else:
            value = ""

        if field.required and (
            value is None
            or (isinstance(value, str) and not value.strip())
        ):
            empty_fields.append(field.label)
            continue

        normalized_values[name] = "" if value is None else value

    if missing_fields or empty_fields or unknown_fields:
        raise FieldValueValidationError(
            missing_fields=tuple(missing_fields),
            empty_fields=tuple(empty_fields),
            unknown_fields=unknown_fields,
        )

    return normalized_values
