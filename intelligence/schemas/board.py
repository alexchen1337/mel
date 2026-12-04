from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from nagi.apps.intelligence.schemas.core import IntelligenceMetaAdSchema
from nagi.extensions.core import PaginationInfo


class IntelligenceBoardSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


class GetIntelligenceBoardsResponse(BaseModel):
    boards: list[IntelligenceBoardSchema]


class AssignBrandToBoardsRequest(BaseModel):
    meta_brand_id: UUID
    board_ids: list[UUID]


class AssignBrandToBoardsResponse(BaseModel):
    success: bool
    board_ids: list[UUID]


class AssignAdsToBoardsRequest(BaseModel):
    meta_ad_ids: list[UUID]
    board_ids: list[UUID]


class CreateIntelligenceBoardRequest(BaseModel):
    name: str
    description: str | None = None
    meta_brand_ids: list[UUID] | None = None


class UpdateIntelligenceBoardRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    meta_brand_ids: list[UUID] | None = None
    ad_ids: list[UUID] | None = None


class IntelligenceBoardDetailSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str
    ad_ids: list[UUID]
    brand_ids: list[UUID]
    created_at: datetime
    updated_at: datetime


class RemoveAdsFromBoardRequest(BaseModel):
    ad_ids: list[UUID]


class DeleteBoardsRequest(BaseModel):
    board_ids: list[UUID]


class ShareBoardRequest(BaseModel):
    hostname: str
    expires_at: datetime | None = None


class ShareBoardResponse(BaseModel):
    id: UUID
    shareable_url: str
    expires_at: datetime | None = None


class ShareableIntelligenceBoardSchema(BaseModel):
    type: Literal["intelligence_board_metadata"] = "intelligence_board_metadata"
    board_name: str | None


class ShareableIntelligenceBoardAdsSchema(BaseModel):
    type: Literal["intelligence_board_ads"] = "intelligence_board_ads"
    ads: list[IntelligenceMetaAdSchema]
    pagination: PaginationInfo
