from uuid import UUID

from pydantic import BaseModel, Field


class GenerateImageVariationRequest(BaseModel):
    asset_version_id: UUID
    content_instructions: str | None = Field(default=None, max_length=500)


class GenerateImageVariationResponse(BaseModel):
    batch_id: UUID
    job_id: UUID
    asset_version_id: UUID
    workflow_id: str
    message: str
