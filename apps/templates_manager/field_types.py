"""Field types shared by the service and persistence layers."""

from enum import Enum


class FieldType(str, Enum):
    """Supported input types for detected template placeholders."""

    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    TELEPHONE = "telephone"
    EMAIL = "email"
    TEXTAREA = "textarea"
