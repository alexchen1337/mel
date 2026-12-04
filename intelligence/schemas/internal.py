from datetime import datetime

from pydantic import BaseModel, Field


class DeleteTurbopufferNamespacesRequest(BaseModel):
    namespaces: list[str] = Field(min_length=1, description="List of namespace names to delete")


class DeleteTurbopufferNamespacesResponse(BaseModel):
    deleted: list[str]
    failed: list[str]


class ListTurbopufferNamespacesResponse(BaseModel):
    namespaces: list[str]
    count: int


class ClearAdIntelligenceBucketResponse(BaseModel):
    deleted_count: int
    dry_run: bool


class StartIntelligenceWorkflowRequest(BaseModel):
    page_ids: list[str] = Field(min_length=1, max_length=10)
    country_code: str = Field(min_length=2, max_length=2, default="US")
    limit: int | None = None


class StartIntelligenceWorkflowResponse(BaseModel):
    timestamp: datetime
