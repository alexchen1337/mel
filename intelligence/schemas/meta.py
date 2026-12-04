from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, field_validator

from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType


class SearchAPIAdStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    ALL = "all"


class SearchAPIPageSearchInput(BaseModel):
    brand_name: str
    country_code: str | None = "US"

    def to_params(self) -> dict[str, Any]:
        """Convert to SearchAPI query parameters."""
        params: dict[str, Any] = {"q": self.brand_name}
        if self.country_code is not None:
            params["country"] = self.country_code
        return params


class SearchAPIPageInfoInput(BaseModel):
    page_id: str

    def to_params(self) -> dict[str, Any]:
        """Convert to SearchAPI query parameters."""
        return {"page_id": self.page_id}


class SearchAPIMetaAdLibraryInput(BaseModel):
    page_id: str
    country_code: str | None = "US"
    active_status: SearchAPIAdStatus | None = SearchAPIAdStatus.ACTIVE
    start_date: str | None = None
    end_date: str | None = None

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_date_format(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValueError("Date must be in YYYY-MM-DD format")
        return v

    def to_params(self) -> dict[str, Any]:
        """Convert to SearchAPI query parameters."""
        params: dict[str, Any] = {"page_id": self.page_id}
        if self.country_code is not None:
            params["country"] = self.country_code
        if self.active_status is not None:
            params["active_status"] = self.active_status.value
        if self.start_date is not None:
            params["start_date"] = self.start_date
        if self.end_date is not None:
            params["end_date"] = self.end_date
        return params


class MetaAdCardSchema(BaseModel):
    """Card data to pass between activities"""

    intelligence_meta_ad_id: UUID
    ad_card_id: UUID
    media_url: str
    preview_url: str | None
    creative_type: MetaAdCardCreativeType
    native_meta_ad_id: str
    page_id: str
    start_date: datetime
    is_active: bool


class AdCardMediaMetadata(BaseModel):
    ad_card_id: UUID
    s3_bucket: str
    s3_key: str
    preview_image_key: str | None
    file_size_in_kb: int
    creative_type: MetaAdCardCreativeType
    preview_height: int
    preview_width: int
    mime_type: str


class AdCardEmbedding(BaseModel):
    ad_card_id: UUID
    embedding: list[float]
