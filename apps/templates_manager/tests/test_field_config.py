from dataclasses import FrozenInstanceError

import pytest

from apps.templates_manager.field_types import FieldType
from apps.templates_manager.services.field_config import (
    FieldConfigurationError,
    FieldValueValidationError,
    TemplateFieldConfig,
    validate_field_values,
)


def test_field_config_has_readable_label_and_is_immutable():
    config = TemplateFieldConfig.for_placeholder(
        "father_name",
        field_type=FieldType.TEXTAREA,
        display_order=2,
    )

    assert config.placeholder == "father_name"
    assert config.label == "Father Name"
    assert config.field_type is FieldType.TEXTAREA
    with pytest.raises(FrozenInstanceError):
        config.label = "Changed"


@pytest.mark.parametrize("field_type", list(FieldType))
def test_field_config_supports_each_declared_type(field_type):
    config = TemplateFieldConfig.for_placeholder(
        "custom_field", field_type=field_type
    )

    assert config.field_type is field_type


def test_required_validation_distinguishes_missing_from_empty_values():
    config = TemplateFieldConfig.for_placeholder(
        "customer_name", field_type=FieldType.TEXT, label="Customer name"
    )

    with pytest.raises(FieldValueValidationError) as missing_error:
        validate_field_values([config], {})
    assert missing_error.value.missing_fields == ("Customer name",)
    assert missing_error.value.empty_fields == ()

    with pytest.raises(FieldValueValidationError) as empty_error:
        validate_field_values([config], {"customer_name": "  "})
    assert empty_error.value.missing_fields == ()
    assert empty_error.value.empty_fields == ("Customer name",)


def test_defaults_apply_only_when_value_is_absent():
    config = TemplateFieldConfig.for_placeholder(
        "age",
        field_type=FieldType.NUMBER,
        default_value="18",
    )

    assert validate_field_values([config], {}) == {"age": "18"}
    with pytest.raises(FieldValueValidationError) as error:
        validate_field_values([config], {"age": ""})
    assert error.value.empty_fields == ("Age",)


def test_optional_missing_values_are_normalized_and_zero_is_not_empty():
    age_config = TemplateFieldConfig.for_placeholder(
        "age", field_type=FieldType.NUMBER, required=True
    )
    note_config = TemplateFieldConfig.for_placeholder(
        "notes",
        field_type=FieldType.TEXTAREA,
        required=False,
        blank_length=8,
    )

    assert validate_field_values(
        [age_config, note_config], {"age": 0}
    ) == {"age": 0, "notes": ""}


def test_rejects_unknown_values_and_duplicate_field_configs():
    config = TemplateFieldConfig.for_placeholder(
        "name", field_type=FieldType.TEXT
    )
    with pytest.raises(FieldValueValidationError) as unknown_error:
        validate_field_values([config], {"name": "Ada", "extra": "value"})
    assert unknown_error.value.unknown_fields == ("extra",)

    with pytest.raises(FieldConfigurationError, match="Duplicate"):
        validate_field_values([config, config], {"name": "Ada"})


def test_field_config_rejects_invalid_names_and_field_types():
    with pytest.raises(FieldConfigurationError, match="placeholder name"):
        TemplateFieldConfig.for_placeholder(
            "bad-name", field_type=FieldType.TEXT
        )

    with pytest.raises(FieldConfigurationError, match="field_type"):
        TemplateFieldConfig(
            placeholder="name",
            label="Name",
            field_type="text",
            required=True,
            default_value=None,
            display_order=0,
        )


@pytest.mark.parametrize(
    "name",
    [
        "customer_name",
        "बैंक",
        "शाखा",
        "खाता_संख्या",
        "मोबाइल_नंबर",
        "नया_मोबाइल_नंबर",
        "दिनांक",
        "हस्ताक्षर",
        "नाम",
        "ग्राहक_नाम",
        "customer_नाम",
        "नाम_१२३",
        "cafe\u0301",
    ],
)
def test_field_config_accepts_unicode_identifiers_exactly(name):
    config = TemplateFieldConfig.for_placeholder(
        name,
        field_type=FieldType.TEXT,
    )

    assert config.placeholder == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "customer name",
        "name|upper",
        "name()",
        "name.value",
        "123name",
        "नाम name",
    ],
)
def test_field_config_rejects_invalid_identifiers(name):
    with pytest.raises(FieldConfigurationError, match="placeholder name"):
        TemplateFieldConfig.for_placeholder(
            name,
            field_type=FieldType.TEXT,
        )


def test_required_field_does_not_need_blank_length():
    config = TemplateFieldConfig.for_placeholder(
        "required_value", field_type=FieldType.TEXT
    )

    assert config.blank_length is None


def test_optional_field_requires_positive_integer_blank_length():
    with pytest.raises(FieldConfigurationError, match="blank_length"):
        TemplateFieldConfig.for_placeholder(
            "optional_value",
            field_type=FieldType.TEXT,
            required=False,
        )


@pytest.mark.parametrize(
    "blank_length",
    [0, -1, True, False, 1.5, "5"],
)
def test_optional_field_rejects_invalid_blank_length(blank_length):
    with pytest.raises(FieldConfigurationError, match="blank_length"):
        TemplateFieldConfig.for_placeholder(
            "optional_value",
            field_type=FieldType.TEXT,
            required=False,
            blank_length=blank_length,
        )
