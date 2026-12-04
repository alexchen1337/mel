from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType
from nagi.apps.intelligence.schemas.meta import (
    MetaAdCardSchema,
    SearchAPIAdStatus,
)
from nagi.apps.transcription.schemas.providers import ElevenLabsTranscriptResponse
from nagi.apps.transcription.schemas.transcriptions import (
    LLMTranscriptAnalysis,
    TranscriptSegment,
)

# Activity Input/Output Schemas


class IntelligenceProcessBrandActivityInput(BaseModel):
    page_info: dict


class IntelligenceParseAndUpsertAdCardsActivityInput(BaseModel):
    brand_id: UUID
    ad_data: dict | None = None
    s3_key: str | None = None
    ad_index: int | None = None


class UpdatePartnerBrandActivityInput(BaseModel):
    brand_id: UUID
    brand_name: str


class ParseAndUpsertAdCardsResult(BaseModel):
    intelligence_meta_ad_id: UUID
    ad_cards: list[MetaAdCardSchema]
    skipped: bool = False
    partner_brand_update: UpdatePartnerBrandActivityInput | None = None


class GetAllBrandPageIdsActivityResult(BaseModel):
    page_ids: list[str]
    total_count: int


# SearchAPI Activity Schemas


class SearchBrandActivityInput(BaseModel):
    page_id: str


class SearchBrandActivityResult(BaseModel):
    success: bool
    page_info: dict | None = None
    page_id: str | None = None
    error_message: str | None = None


class FetchAdsActivityInput(BaseModel):
    page_id: str
    limit: int | None = None
    start_date: str | None = None
    end_date: str | None = None
    active_status: str | None = None
    country_code: str | None = None


class FetchAdsActivityResult(BaseModel):
    ads: list[dict] | None = None
    ad_count: int | None = 0
    s3_key: str | None = None
    native_ad_ids: list[str] | None = None


class CardMediaInfo(BaseModel):
    ad_card_id: UUID
    media_url: str
    preview_url: str | None
    creative_type: MetaAdCardCreativeType


class IntelligenceMetaAdCardFieldsWithMediaInfo(BaseModel):
    """Full card data with media URLs for download/upload activity."""

    card_id: UUID
    meta_ad_id: UUID
    creative_type: MetaAdCardCreativeType
    native_ad_id: str
    page_id: str
    start_date_year: int
    start_date_quarter: int
    start_date_iso: str
    is_active: bool
    media_url: str
    preview_url: str | None


class LoadCardsActivityInput(BaseModel):
    """Input for loading cards from DB by IDs."""

    card_ids: list[UUID]


class DownloadAndUploadMediaActivityInput(BaseModel):
    ad_card_data: list[IntelligenceMetaAdCardFieldsWithMediaInfo]


class MarkCardsIndexedActivityInput(BaseModel):
    card_ids: list[UUID]
    success: bool


class MarkUnseenAdsInactiveActivityInput(BaseModel):
    brand_id: UUID
    seen_native_ad_ids: list[str]


# Workflow Input/Output Schemas


class BatchSyncIntelligenceWorkflowInput(BaseModel):
    """Input for the batch sync orchestrator workflow."""

    page_ids: list[str]
    limit: int | None = None
    country_code: str | None = "US"
    active_status: SearchAPIAdStatus | None = SearchAPIAdStatus.ALL
    start_date: str | None = None  # ISO date YYYY-MM-DD
    end_date: str | None = None  # ISO date YYYY-MM-DD


class IntelligencePerBrandResult(BaseModel):
    """Result for a single brand"""

    page_id: str
    success: bool
    brand_id: UUID | None
    ads_created: int
    cards_created: int
    ads_skipped: int
    failed_ads: list[str]
    error_message: str | None = None


class BatchSyncIntelligenceWorkflowResult(BaseModel):
    """Final result from batch sync orchestrator - aggregated counts."""

    results: list[IntelligencePerBrandResult]
    total_brands_processed: int
    total_ads_created: int
    total_cards_created: int
    total_ads_skipped: int
    failed_page_ids: list[str]


class ProcessSingleBrandWorkflowInput(BaseModel):
    """Input for single brand processing workflow."""

    page_id: str
    limit: int | None = None
    country_code: str | None = "US"
    active_status: SearchAPIAdStatus | None = SearchAPIAdStatus.ALL
    start_date: str | None = None  # ISO date YYYY-MM-DD
    end_date: str | None = None  # ISO date YYYY-MM-DD


class ProcessAdMediaAndEmbeddingsInput(BaseModel):
    intelligence_meta_ad_id: UUID
    cards: list[CardMediaInfo]


class ProcessAdMediaAndEmbeddingsResult(BaseModel):
    success: bool
    intelligence_meta_ad_id: UUID
    cards_processed: int
    cards_indexed: int
    error_message: str | None = None


class TranscribeIntelligenceAdWorkflowInput(BaseModel):
    ad_id: UUID
    poll_interval_seconds: int = 5
    max_poll_interval_seconds: int = 30
    max_poll_attempts: int = 240


class TranscribeIntelligenceAdWorkflowOutput(BaseModel):
    transcription_id: UUID | None = None


class PrepareIntelligenceAdTranscriptionSubmissionActivityInput(BaseModel):
    ad_id: UUID


class PrepareIntelligenceAdTranscriptionSubmissionActivityOutput(BaseModel):
    ad_id: UUID
    ad_card_id: UUID
    cloud_storage_url: str


class SubmitIntelligenceAdTranscriptionActivityInput(BaseModel):
    ad_id: UUID
    ad_card_id: UUID
    cloud_storage_url: str


class SubmitIntelligenceAdTranscriptionActivityOutput(BaseModel):
    ad_id: UUID
    ad_card_id: UUID
    transcription_id: str
    request_id: str | None = None


class PollIntelligenceAdTranscriptionResultActivityInput(BaseModel):
    transcription_id: str


class PollIntelligenceAdTranscriptionResultActivityOutput(BaseModel):
    completed: bool
    provider_response: ElevenLabsTranscriptResponse | None = None


class AnalyzeIntelligenceAdTranscriptionActivityInput(BaseModel):
    ad_id: UUID
    ad_card_id: UUID
    provider_response: ElevenLabsTranscriptResponse


class AnalyzeIntelligenceAdTranscriptionActivityOutput(BaseModel):
    merged_segments: list[TranscriptSegment]
    llm_analysis: LLMTranscriptAnalysis | None = None


class PersistIntelligenceAdTranscriptionActivityInput(BaseModel):
    ad_id: UUID
    ad_card_id: UUID
    provider_response: ElevenLabsTranscriptResponse
    merged_segments: list[TranscriptSegment]
    llm_analysis: LLMTranscriptAnalysis | None = None


class CreatePartnerBrandInput(BaseModel):
    partner_page_id: str
    partner_page_name: str
    partner_page_profile_uri: str


class IntelligenceRefreshWorkflowInput(BaseModel):
    batch_size: int = 10
    limit: int | None = None  # Ads per brand, None = fetch all
    country_code: str = "US"
    extra_page_ids: list[str] | None = None  # Additional page_ids to refresh (deduped against DB)
    active_status: SearchAPIAdStatus = SearchAPIAdStatus.ACTIVE


class IntelligenceRefreshWorkflowResult(BaseModel):
    total_brands: int
    total_batches: int
    successful_batches: int
    failed_batches: int
    total_ads_created: int
    total_cards_created: int
    started_at: datetime
    completed_at: datetime


# Image Variation Workflow Schemas


class ImageVariationWorkflowInput(BaseModel):
    workspace_id: UUID
    job_id: UUID
    batch_id: UUID
    asset_version_id: UUID
    original_ad_image_url: str
    product_asset_image_url: str
    prompt: str
    reference_ad_link: str | None = None
    content_instructions: str | None = None


class GenerateVariationActivityInput(BaseModel):
    workspace_id: UUID
    asset_version_id: UUID
    original_ad_image_url: str
    product_asset_image_url: str
    prompt: str


class GenerateVariationActivityOutput(BaseModel):
    image_url: str


class FinalizeVariationActivityInput(BaseModel):
    workspace_id: UUID
    asset_version_id: UUID
    image_url: str
    reference_ad_link: str | None = None
    content_instructions: str | None = None


# Populate New Brands Workflow Schemas


class PopulateNewBrandsInput(BaseModel):
    batch_size: int = 10
    country_code: str = "US"


class RetrieveBrandPageIdsResult(BaseModel):
    page_ids: list[str]
    remaining: int


class PopulateNewBrandsResult(BaseModel):
    brands_remaining: int
    brands_queued: int
    all_onboarded: bool
