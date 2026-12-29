"""Forms for uploading templates, configuring fields, and entering values."""

from django import forms
from django.forms import formset_factory

from apps.templates_manager.field_types import FieldType
from apps.templates_manager.services.field_config import (
    FieldConfigurationError,
    TemplateFieldConfig,
)


FIELD_TYPE_CHOICES = tuple(
    (field_type.value, field_type.name.replace("_", " ").title())
    for field_type in FieldType
)


class TemplateUploadForm(forms.Form):
    name = forms.CharField(max_length=200)
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    template_file = forms.FileField(label="DOCX template")

    def clean_template_file(self):
        uploaded_file = self.cleaned_data["template_file"]
        if not uploaded_file.name.lower().endswith(".docx"):
            raise forms.ValidationError("Choose a .docx file.")
        return uploaded_file


class TemplateFieldConfigForm(forms.Form):
    placeholder = forms.CharField(widget=forms.HiddenInput)
    label = forms.CharField(max_length=255)
    field_type = forms.ChoiceField(choices=FIELD_TYPE_CHOICES)
    required = forms.BooleanField(required=False, initial=False)
    has_default = forms.BooleanField(
        required=False,
        label="Use a default value",
    )
    default_value = forms.CharField(
        required=False,
        strip=False,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    display_order = forms.IntegerField(
        min_value=0,
        widget=forms.NumberInput(attrs={"min": 0}),
    )
    blank_length = forms.IntegerField(
        required=False,
        min_value=1,
        widget=forms.NumberInput(attrs={"min": 1}),
    )

    def clean(self):
        cleaned_data = super().clean()
        required_fields = (
            "placeholder",
            "label",
            "field_type",
            "required",
            "has_default",
            "default_value",
            "display_order",
            "blank_length",
        )
        if any(field not in cleaned_data for field in required_fields):
            return cleaned_data

        try:
            self.validated_config = TemplateFieldConfig.for_placeholder(
                cleaned_data["placeholder"],
                label=cleaned_data["label"],
                field_type=FieldType(cleaned_data["field_type"]),
                required=cleaned_data["required"],
                default_value=(
                    cleaned_data["default_value"]
                    if cleaned_data["has_default"]
                    else None
                ),
                display_order=cleaned_data["display_order"],
                blank_length=cleaned_data["blank_length"],
            )
        except FieldConfigurationError as error:
            self.add_error(None, str(error))
        return cleaned_data


TemplateFieldConfigFormSet = formset_factory(
    TemplateFieldConfigForm,
    extra=0,
)


def build_document_values_form(
    field_configs,
    *,
    data=None,
):
    """Create a value form whose controls preserve entered text verbatim."""

    class DocumentValuesForm(forms.Form):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for config in field_configs:
                widget = forms.TextInput()
                if config.field_type is FieldType.TEXTAREA:
                    widget = forms.Textarea(attrs={"rows": 4})
                elif config.field_type is FieldType.DATE:
                    widget = forms.DateInput(attrs={"type": "date"})
                elif config.field_type is FieldType.NUMBER:
                    widget = forms.TextInput(
                        attrs={"inputmode": "decimal"}
                    )
                elif config.field_type is FieldType.TELEPHONE:
                    widget = forms.TextInput(attrs={"inputmode": "tel"})
                elif config.field_type is FieldType.EMAIL:
                    widget = forms.TextInput(attrs={"inputmode": "email"})

                self.fields[config.placeholder] = forms.CharField(
                    label=config.label,
                    required=config.required,
                    strip=False,
                    initial=config.default_value,
                    widget=widget,
                )

    return DocumentValuesForm(data=data)
