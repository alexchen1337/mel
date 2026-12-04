from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType, MetaPlatformType


class ParsedSearchAPIMetaBrandData(BaseModel):
    page_id: str
    page_name: str
    category: str | None = None
    verification_status: Literal["NOT_VERIFIED", "BLUE_VERIFIED"] = "NOT_VERIFIED"
    facebook_profile_uri: str
    facebook_profile_photo_url: str | None
    facebook_like_count: int | None
    instagram_username: str | None
    instagram_follower_count: int | None


class ParsedSearchAPIMetaAdData(BaseModel):
    ad_id: str
    meta_brand_id: UUID
    start_date: datetime | None
    end_date: datetime | None
    is_active: bool
    platforms: list[MetaPlatformType]
    collation_id: str | None = None


class ParsedSearchAPIMetaAdCardData(BaseModel):
    creative_type: MetaAdCardCreativeType
    body_copy: str
    cta_copy: str
    cta_link_url: str
    media_url: str
    media_preview_url: str | None
