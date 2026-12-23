"""Editor settings, respondent-visible fields, and submission receipts."""

import uuid
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from syna.databases.properties import MAX_URL_LENGTH, PropertyType
from syna.sharing.schemas import PublicAppearance

FieldId = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class FormCondition(BaseModel):
    """Shows a field only for some answers to one that comes before it."""

    model_config = ConfigDict(extra="forbid")

    property_id: FieldId = Field(
        description="A select, multi-select, status or checkbox field of the form, before this one."
    )
    values: list[FieldId] = Field(
        min_length=1,
        max_length=200,
        description='Any of these answers shows the field: option ids, or "true" and "false".',
    )


class FormFieldSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    property_id: FieldId
    property_type: PropertyType
    label: str = Field("", max_length=120)
    help_text: str = Field("", max_length=500)
    required: bool = False
    hidden: bool = False
    default: Any = None
    option_ids: list[FieldId] = Field(default_factory=list, max_length=200)
    show_when: FormCondition | None = None


class FormSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    allow_internal: bool = False
    description: str = Field("", max_length=2000)
    fields: list[FormFieldSettings] = Field(default_factory=list, max_length=100)
    confirmation: str = Field("", max_length=1000)
    redirect_url: str | None = Field(None, max_length=MAX_URL_LENGTH)
    notify_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class FormAccepting(BaseModel):
    enabled: bool


class FormEditorState(BaseModel):
    settings: FormSettings
    public_url: str | None
    public_active: bool
    needs_attention: bool


class FormChoice(BaseModel):
    id: str
    name: str


class FormField(BaseModel):
    id: str
    type: PropertyType
    label: str
    help_text: str
    required: bool
    default: Any
    choices: list[FormChoice]
    show_when: FormCondition | None = None


class FormContent(BaseModel):
    title: str
    description: str
    fields: list[FormField]


class PublicForm(FormContent):
    appearance: PublicAppearance


class FormPreview(BaseModel):
    form: FormContent
    digest: str
    level_rank: int


class FormPublish(BaseModel):
    confirm: bool
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class FormSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[FieldId, Any] = Field(max_length=100)


class FormReceipt(BaseModel):
    confirmation: str
    redirect_url: str | None


class InternalFormReceipt(FormReceipt):
    values: dict[str, Any]
