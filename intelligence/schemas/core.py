from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nagi.apps.intelligence.daos.meta_query_builder import IntelligenceQueryBuilder
from nagi.apps.intelligence.enums.core import (
    BrandNiche,
    MetaAdCardCreativeType,
    MetaAdCtaButtonText,
    MetaPlatformType,
)
from nagi.extensions.core import PaginatedRequestBaseModel, PaginatedResponseBaseModel


class MetaBrandSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    page_id: str
    page_name: str
    facebook_profile_uri: str
    facebook_like_count: int | None
    instagram_username: str | None
    instagram_follower_count: int | None
    profile_picture_presigned_url: str | None = Field(
        validation_alias="profile_picture_presigned_url"
    )


class MetaBrandWithAdCountSchema(MetaBrandSchema):
    number_of_ads: int


class IntelligenceMetaAdCardSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    creative_type: MetaAdCardCreativeType
    body_copy: str
    cta_copy: str
    cta_link_url: str

    # We will only cast this schema on cards that have succeeded
    # in downloading and uploading media
    preview_height: int
    preview_width: int
    mime_type: str | None = None

    presigned_url: str = Field(validation_alias="presigned_url")
    presigned_preview_url: str | None = Field(validation_alias="presigned_preview_url")


class IntelligenceMetaAdSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    meta_ad_id: str = Field(validation_alias="ad_id")
    transcription_id: UUID | None = None
    start_date: datetime
    end_date: datetime | None
    is_active: bool
    platforms: list[MetaPlatformType]

    brand: MetaBrandSchema = Field(validation_alias="meta_brand")
    ad_cards: list[IntelligenceMetaAdCardSchema] = Field(validation_alias="meta_ad_cards")
    partner_brands: list[MetaBrandSchema]


class IntelligenceAdCardDownloadMetadata(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ad_id: str
    brand_name: str
    s3_bucket: str
    s3_key: str
    mime_type: str | None
    creative_type: str


class GetMetaAdsPaginatedRequest(PaginatedRequestBaseModel):
    is_homepage: bool = Field(default=False)
    brand_ids: list[UUID] | None = Field(default=None)
    board_id: UUID | None = Field(default=None)
    ad_ids: list[UUID] | None = Field(default=None)
    platforms: list[MetaPlatformType] | None = Field(default=None)
    creative_type: MetaAdCardCreativeType | None = Field(default=None)
    is_carousel: bool | None = Field(default=None)
    cta_button_texts: list[MetaAdCtaButtonText] | None = Field(default=None)
    niches: list[BrandNiche] | None = Field(default=None)
    start_after: datetime | None = Field(default=None)
    start_before: datetime | None = Field(default=None)
    is_active: bool | None = Field(default=None)
    active_duration_min_days: int | None = Field(default=None)
    active_duration_max_days: int | None = Field(default=None)
    search_query: str | None = Field(default=None)
    sort_by: str = Field(default="start_date")
    sort_desc: bool = Field(default=True)

    @field_validator("sort_by")
    @classmethod
    def validate_sort_by(cls, v: str) -> str:
        if v not in IntelligenceQueryBuilder.sort_by_columns:
            raise ValueError(
                f"Invalid sort_by value. Must be one of {list(IntelligenceQueryBuilder.sort_by_columns.keys())}"
            )
        return v


class GetMetaAdsPaginatedResponse(PaginatedResponseBaseModel):
    ads: list[IntelligenceMetaAdSchema]


class PostMetaBrandsPaginatedRequest(PaginatedRequestBaseModel):
    search_query: str | None = Field(default=None)
    sort_by: str = Field(default="number_of_ads")
    sort_desc: bool = Field(default=True)

    @field_validator("sort_by")
    @classmethod
    def validate_sort_by(cls, v: str) -> str:
        if v != "number_of_ads":
            raise ValueError("Invalid sort_by value. Must be 'number_of_ads'")
        return v


class PostMetaBrandsPaginatedResponse(PaginatedResponseBaseModel):
    brands: list[MetaBrandWithAdCountSchema]


class IntelligenceBrandIndividualRequestSchema(BaseModel):
    page_id: str
    brand_name: str | None = None


class RequestIntelligenceBrandsSchema(BaseModel):
    requests: list[IntelligenceBrandIndividualRequestSchema]


class RequestIntelligenceBrandsResponse(BaseModel):
    queued_page_ids: list[str]
    already_tracked_page_ids: list[str]


class SearchAPIMetaBrandSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    page_id: str
    page_name: str
    already_tracked: bool
    is_verified: bool
    category: str | None
    facebook_profile_uri: str
    facebook_profile_photo_url: str | None
    facebook_like_count: int | None
    instagram_username: str | None
    instagram_follower_count: int | None


class PostSearchAPIMetaBrandsFindRequest(BaseModel):
    query: str


class PostSearchAPIMetaBrandsFindResponse(BaseModel):
    brands: list[SearchAPIMetaBrandSchema]


class DownloadIntelligenceAdsRequest(BaseModel):
    ad_ids: list[UUID]
