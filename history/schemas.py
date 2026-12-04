from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from nagi.apps.campaign.enums import CampaignHistoryEventType
from nagi.apps.damn.enums.history import AssetHistoryEventType


class EventChangeRecord(BaseModel):
    """Generic change record for tracking field changes in history events."""

    field_name: str
    old_value: str | None
    new_value: str | None
    child_entity_name: str | None = None


class BasicUserSchemaForHistoryEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    full_name: str = Field(validation_alias="full_name")
    email: str
    presigned_avatar_url: str | None = Field(validation_alias="generate_avatar_presigned_url")


class HistoryEventSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    created_at: datetime
    event_type: str
    secondary_text: str | None
    acting_user: BasicUserSchemaForHistoryEvent | None = Field(validation_alias="acting_user")
    changes: list[EventChangeRecord] = Field(default_factory=list)

    # TODO: [ENG-678] some changes can be None in the DB right now because explicit None input
    # invalidates the server default. We should fix this in the DB eventually but this is fine for now.
    @field_validator("changes", mode="before")
    @classmethod
    def convert_none_to_empty_list(cls, v: list | None) -> list:
        return v if v is not None else []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def primary_text(self) -> str:
        for enum_class in (
            CampaignHistoryEventType,
            AssetHistoryEventType,
        ):
            try:
                return enum_class(self.event_type).to_event_primary_text
            except ValueError:
                continue
        raise ValueError(f"Unknown event type: {self.event_type}")


class HistorySchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    events: list[HistoryEventSchema]
