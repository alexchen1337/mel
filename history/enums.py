from enum import StrEnum
from typing import assert_never


class HistoryEntity(StrEnum):
    ASSET = "ASSET"
    CAMPAIGN = "CAMPAIGN"

    @property
    def display_name(self) -> str:
        match self:
            case HistoryEntity.ASSET:
                return "Asset"
            case HistoryEntity.CAMPAIGN:
                return "Campaign"
            case _:
                assert_never(self)


class BaseHistoryEventType(StrEnum):
    @property
    def to_event_primary_text(self) -> str:
        raise NotImplementedError
