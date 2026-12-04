import logging
from datetime import timedelta
from typing import TypedDict
from uuid import UUID

from sqlalchemy.orm import selectinload
from temporalio import activity, workflow
from temporalio.common import RetryPolicy

from nagi.apps.intelligence.daos.meta import (
    get_meta_ad_cards_by_ids,
    update_meta_ad_card_media_fields,
    update_meta_ad_cards_media_processing_status,
)
from nagi.apps.intelligence.enums.core import AdCardMediaProcessingStep, MetaAdCardCreativeType
from nagi.apps.intelligence.models.meta import IntelligenceMetaAdCard
from nagi.apps.intelligence.schemas.meta import AdCardMediaMetadata
from nagi.apps.intelligence.schemas.turbopuffer import MetaAdCardAttributes
from nagi.apps.intelligence.schemas.workflows import (
    CardMediaInfo,
    DownloadAndUploadMediaActivityInput,
    IntelligenceMetaAdCardFieldsWithMediaInfo,
    LoadCardsActivityInput,
    ProcessAdMediaAndEmbeddingsInput,
    ProcessAdMediaAndEmbeddingsResult,
    TranscribeIntelligenceAdWorkflowInput,
)
from nagi.apps.intelligence.services.meta_media import (
    download_and_upload_meta_ad_media,
    generate_image_embedding,
    generate_video_embedding,
)
from nagi.apps.intelligence.services.turbopuffer import (
    batch_upsert_ad_card_metadata_and_embeddings_to_turbopuffer,
)
from nagi.apps.intelligence.tasks.workflows.transcription import TranscribeIntelligenceAdWorkflow
from nagi.apps.workspace.enums.feature_flags import StatsigFeatureFlag
from nagi.extensions.clients.statsig.core import is_feature_flag_enabled_for_workspace
from nagi.extensions.clients.temporal import temporal_registry
from nagi.extensions.clients.temporal.utils import raise_if_temporal_cancellation
from nagi.extensions.database import managed_session, managed_transaction
from nagi.extensions.tracing import trace_temporal_activity, trace_temporal_workflow_run
from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)
_SYSTEM_STATSIG_WORKSPACE_ID = UUID("00000000-0000-0000-0000-000000000000")


class _CardDataForEmbedding(TypedDict):
    card_id: UUID
    creative_type: MetaAdCardCreativeType
    s3_bucket: str
    s3_key: str
    preview_image_key: str | None
    meta_ad_id: UUID
    native_ad_id: str
    page_id: str
    start_date_year: int
    start_date_quarter: int
    start_date_iso: str
    is_active: bool


@activity.defn
@trace_temporal_activity()
async def is_media_analysis_enabled_activity() -> bool:
    return is_feature_flag_enabled_for_workspace(
        workspace_id=_SYSTEM_STATSIG_WORKSPACE_ID,
        feature_flag=StatsigFeatureFlag.INTELLIGENCE_MEDIA_ANALYSIS_ENABLED,
    )


@activity.defn
@trace_temporal_activity()
@managed_transaction
async def load_cards_by_ids_activity(
    activity_input: LoadCardsActivityInput,
) -> list[dict]:
    """Load card data from DB by IDs."""
    card_ids = activity_input.card_ids

    ad_cards = get_meta_ad_cards_by_ids(
        card_ids=card_ids,
        load_options=[
            selectinload(IntelligenceMetaAdCard.meta_ad),
            selectinload(IntelligenceMetaAdCard.meta_brand),
        ],
    )

    result = []
    for card in ad_cards:
        ad = card.meta_ad
        brand = card.meta_brand

        result.append(
            {
                "card_id": str(card.id),
                "meta_ad_id": str(card.meta_ad_id),
                "creative_type": card.creative_type.value,
                "native_ad_id": ad.ad_id,
                "page_id": brand.page_id,
                "start_date_year": ad.start_date.year,
                "start_date_quarter": (ad.start_date.month - 1) // 3 + 1,
                "start_date_iso": ad.start_date.isoformat(),
                "is_active": ad.is_active,
            }
        )

    return result


@activity.defn
@trace_temporal_activity()
async def download_and_upload_media_activity(
    activity_input: DownloadAndUploadMediaActivityInput,
) -> list[dict]:
    """Download media and upload to S3 for all cards.

    Uses managed_session for short-lived DB transactions to avoid holding
    connections open during long-running media downloads.
    """
    cards_data = activity_input.ad_card_data

    if cards_data is None or len(cards_data) == 0:
        logger.info("No cards provided for media processing")
        return []

    card_id_to_data = {card_data.card_id: card_data for card_data in cards_data}

    # Load cards from DB - short transaction
    with managed_session():
        ad_cards = get_meta_ad_cards_by_ids(
            card_ids=list(card_id_to_data.keys()),
            load_options=[
                selectinload(IntelligenceMetaAdCard.meta_ad),
                selectinload(IntelligenceMetaAdCard.meta_brand),
            ],
            additional_conditions=[
                IntelligenceMetaAdCard.media_processing_status.is_(None),
            ],
        )

        if not ad_cards:
            return []

        # Extract needed data before session closes (as tuples: id, meta_ad_id, creative_type)
        cards_to_process: list[tuple[UUID, UUID, MetaAdCardCreativeType]] = [
            (ad_card.id, ad_card.meta_ad_id, ad_card.creative_type) for ad_card in ad_cards
        ]

    successful_downloads: list[
        tuple[UUID, AdCardMediaMetadata, IntelligenceMetaAdCardFieldsWithMediaInfo]
    ] = []
    for i, (card_id, meta_ad_id, creative_type) in enumerate(cards_to_process):
        # Heartbeat to let Temporal know we're still alive
        activity.heartbeat(f"Processing card {i + 1}/{len(cards_to_process)}")

        card_data = card_id_to_data.get(card_id)
        if card_data is None:
            logger.warning(f"No card data found for ad_card {card_id}")
            continue

        media_result = await download_and_upload_meta_ad_media(
            ad_id=meta_ad_id,
            ad_card_id=card_id,
            media_url=card_data.media_url,
            preview_url=card_data.preview_url,
            creative_type=creative_type,
        )
        if media_result is None:
            continue

        successful_downloads.append((card_id, media_result, card_data))

    if not successful_downloads:
        return []

    with managed_session():
        for card_id, media_result, _ in successful_downloads:
            update_meta_ad_card_media_fields(
                ad_card_id=card_id,
                s3_bucket=media_result.s3_bucket,
                s3_key=media_result.s3_key,
                preview_image_key=media_result.preview_image_key,
                file_size_in_kb=media_result.file_size_in_kb,
                media_processing_status=AdCardMediaProcessingStep.DOWNLOAD_AND_UPLOAD_COMPLETE,
                preview_height=media_result.preview_height,
                preview_width=media_result.preview_width,
                mime_type=media_result.mime_type,
            )

    # Build return data
    media_results = []
    for card_id, media_result, card_data in successful_downloads:
        media_results.append(
            {
                "card_id": str(card_data.card_id),
                "s3_bucket": media_result.s3_bucket,
                "s3_key": media_result.s3_key,
                "preview_image_key": media_result.preview_image_key,
                "file_size_in_kb": media_result.file_size_in_kb,
                "creative_type": card_data.creative_type,
                "native_ad_id": card_data.native_ad_id,
                "page_id": card_data.page_id,
                "meta_ad_id": str(card_data.meta_ad_id),
                "start_date_year": card_data.start_date_year,
                "start_date_quarter": card_data.start_date_quarter,
                "start_date_iso": card_data.start_date_iso,
                "is_active": card_data.is_active,
            }
        )

    return media_results


@activity.defn
@trace_temporal_activity()
async def generate_embeddings_activity(
    media_results: list[dict],
) -> list[dict]:
    """Generate embeddings for all cards.

    Uses managed_session for short-lived DB transactions to avoid holding
    connections open during long-running embedding generation.
    """

    card_id_to_media = {
        UUID(str(media_data["card_id"])): media_data for media_data in media_results
    }

    # Short transaction to load card data from DB
    with managed_session():
        ad_cards = get_meta_ad_cards_by_ids(
            card_ids=list(card_id_to_media.keys()),
            load_options=[
                selectinload(IntelligenceMetaAdCard.meta_ad),
                selectinload(IntelligenceMetaAdCard.meta_brand),
            ],
            additional_conditions=[
                IntelligenceMetaAdCard.media_processing_status
                == AdCardMediaProcessingStep.DOWNLOAD_AND_UPLOAD_COMPLETE,
            ],
        )

        # Extract all needed data before session closes
        cards_to_process: list[_CardDataForEmbedding] = [
            _CardDataForEmbedding(
                card_id=ad_card.id,
                creative_type=ad_card.creative_type,
                s3_bucket=ad_card.s3_bucket,
                s3_key=ad_card.s3_key,
                preview_image_key=ad_card.preview_image_key,
                meta_ad_id=ad_card.meta_ad_id,
                native_ad_id=ad_card.meta_ad.ad_id,
                page_id=ad_card.meta_brand.page_id,
                start_date_year=ad_card.meta_ad.start_date.year,
                start_date_quarter=(ad_card.meta_ad.start_date.month - 1) // 3 + 1,
                start_date_iso=ad_card.meta_ad.start_date.isoformat(),
                is_active=ad_card.meta_ad.is_active,
            )
            for ad_card in ad_cards
        ]

    embeddings = []
    for i, card_data in enumerate(cards_to_process):
        activity.heartbeat(f"Generating embedding {i + 1}/{len(cards_to_process)}")

        if card_data["creative_type"] == MetaAdCardCreativeType.VIDEO:
            embedding = await generate_video_embedding(
                s3_bucket=card_data["s3_bucket"],
                s3_key=card_data["s3_key"],
                ad_card_id=card_data["card_id"],
            )
        else:
            embedding = await generate_image_embedding(
                s3_bucket=card_data["s3_bucket"],
                s3_key=card_data["preview_image_key"] or card_data["s3_key"],
                ad_card_id=card_data["card_id"],
            )

        if embedding is None:
            continue

        embeddings.append(
            {
                "card_id": str(card_data["card_id"]),
                "embedding": embedding,
                "native_ad_id": card_data["native_ad_id"],
                "page_id": card_data["page_id"],
                "meta_ad_id": str(card_data["meta_ad_id"]),
                "creative_type": card_data["creative_type"].value,
                "start_date_year": card_data["start_date_year"],
                "start_date_quarter": card_data["start_date_quarter"],
                "start_date_iso": card_data["start_date_iso"],
                "is_active": card_data["is_active"],
            }
        )

    if embeddings:
        embedded_card_ids = [UUID(str(embedding["card_id"])) for embedding in embeddings]
        with managed_session():
            update_meta_ad_cards_media_processing_status(
                card_ids=embedded_card_ids,
                media_processing_status=AdCardMediaProcessingStep.GENERATE_EMBEDDING_COMPLETE,
            )

    return embeddings


@activity.defn
@trace_temporal_activity()
async def index_to_turbopuffer_activity(
    embeddings_data: list[dict],
) -> tuple[int, list[str]]:
    """Index all embeddings to Turbopuffer."""

    if not embeddings_data:
        return 0, []

    card_ids = []
    embedding_vectors = []
    attributes_list = []

    for emb_data in embeddings_data:
        card_ids.append(UUID(emb_data["card_id"]))
        embedding_vectors.append(emb_data["embedding"])
        attributes_list.append(
            MetaAdCardAttributes(
                card_id=emb_data["card_id"],
                ad_id=emb_data["meta_ad_id"],
                native_ad_id=emb_data["native_ad_id"],
                page_id=emb_data["page_id"],
                creative_type=MetaAdCardCreativeType(emb_data["creative_type"]),
                year=emb_data["start_date_year"],
                quarter=emb_data["start_date_quarter"],
                start_date=emb_data["start_date_iso"],
                is_active=emb_data["is_active"],
            )
        )

    try:
        await batch_upsert_ad_card_metadata_and_embeddings_to_turbopuffer(
            card_ids=card_ids,
            embeddings=embedding_vectors,
            attributes_list=attributes_list,
        )
        logger.info(f"Successfully indexed {len(card_ids)} cards to Turbopuffer")

        with managed_session():
            update_meta_ad_cards_media_processing_status(
                card_ids=card_ids,
                media_processing_status=AdCardMediaProcessingStep.INDEX_TO_TURBOBUFFER_COMPLETE,
            )

        return len(card_ids), []

    except Exception as e:
        logger.error(f"Failed to index to Turbopuffer: {e}", exc_info=True)
        return 0, [str(card_id) for card_id in card_ids]


@workflow.defn
class ProcessAdMediaAndEmbeddingsWorkflow:
    @workflow.run
    @trace_temporal_workflow_run()
    async def run(
        self, params: ProcessAdMediaAndEmbeddingsInput
    ) -> ProcessAdMediaAndEmbeddingsResult:
        # Build URL lookup from passed card info
        ad_card_information: dict[str, CardMediaInfo] = {str(c.ad_card_id): c for c in params.cards}
        card_ids = [c.ad_card_id for c in params.cards]

        try:
            # Load metadata from DB
            cards_data = await workflow.execute_activity(
                load_cards_by_ids_activity,
                LoadCardsActivityInput(card_ids=card_ids),
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            if not cards_data:
                return ProcessAdMediaAndEmbeddingsResult(
                    success=False,
                    intelligence_meta_ad_id=params.intelligence_meta_ad_id,
                    cards_processed=0,
                    cards_indexed=0,
                    error_message="No cards found in database",
                )

            # Merge URLs from params into cards_data
            download_and_upload_input = DownloadAndUploadMediaActivityInput(
                ad_card_data=[
                    IntelligenceMetaAdCardFieldsWithMediaInfo(
                        card_id=UUID(card_data["card_id"]),
                        meta_ad_id=UUID(card_data["meta_ad_id"]),
                        creative_type=card_data["creative_type"],
                        native_ad_id=card_data["native_ad_id"],
                        page_id=card_data["page_id"],
                        start_date_year=card_data["start_date_year"],
                        start_date_quarter=card_data["start_date_quarter"],
                        start_date_iso=card_data["start_date_iso"],
                        is_active=card_data["is_active"],
                        media_url=ad_card_information[str(card_data["card_id"])].media_url,
                        preview_url=ad_card_information[str(card_data["card_id"])].preview_url,
                    )
                    for card_data in cards_data
                ]
            )

            media_results = await workflow.execute_activity(
                download_and_upload_media_activity,
                download_and_upload_input,
                start_to_close_timeout=timedelta(minutes=20),
                heartbeat_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )

            if not media_results:
                return ProcessAdMediaAndEmbeddingsResult(
                    success=False,
                    intelligence_meta_ad_id=params.intelligence_meta_ad_id,
                    cards_processed=len(cards_data),
                    cards_indexed=0,
                    error_message="Failed to upload media",
                )

            # Trigger transcription as soon as media upload completes.
            media_analysis_enabled = await workflow.execute_activity(
                is_media_analysis_enabled_activity,
                start_to_close_timeout=timedelta(minutes=1),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
            if media_analysis_enabled:
                await workflow.start_child_workflow(
                    TranscribeIntelligenceAdWorkflow.run,
                    TranscribeIntelligenceAdWorkflowInput(ad_id=params.intelligence_meta_ad_id),
                    retry_policy=RetryPolicy(maximum_attempts=2),
                    execution_timeout=timedelta(minutes=60),
                    parent_close_policy=workflow.ParentClosePolicy.ABANDON,
                )
            else:
                workflow.logger.info(
                    "Skipping intelligence media analysis because feature flag is disabled",
                    extra={"intelligence_meta_ad_id": params.intelligence_meta_ad_id},
                )

            embeddings_data = await workflow.execute_activity(
                generate_embeddings_activity,
                media_results,
                start_to_close_timeout=timedelta(minutes=30),
                heartbeat_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )

            if not embeddings_data:
                return ProcessAdMediaAndEmbeddingsResult(
                    success=False,
                    intelligence_meta_ad_id=params.intelligence_meta_ad_id,
                    cards_processed=len(media_results),
                    cards_indexed=0,
                    error_message="Failed to generate embeddings",
                )

            # Step 4: Index to Turbopuffer
            indexed_count, failed_ids = await workflow.execute_activity(
                index_to_turbopuffer_activity,
                embeddings_data,
                start_to_close_timeout=timedelta(minutes=10),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            # Step 5: Mark cards as indexed
            success = indexed_count > 0 and len(failed_ids) == 0

            workflow.logger.info(
                f"Completed processing ad {params.intelligence_meta_ad_id}",
                extra={
                    "ad_archive_id": params.intelligence_meta_ad_id,
                    "cards_processed": len(media_results),
                    "cards_indexed": indexed_count,
                },
            )

            return ProcessAdMediaAndEmbeddingsResult(
                success=success,
                intelligence_meta_ad_id=params.intelligence_meta_ad_id,
                cards_processed=len(media_results),
                cards_indexed=indexed_count,
            )

        except Exception as exc:
            raise_if_temporal_cancellation(exc)
            workflow.logger.error(
                f"Failed to process ad {params.intelligence_meta_ad_id}",
                extra={
                    "intelligence_meta_ad_id": params.intelligence_meta_ad_id,
                    "error": str(exc),
                },
            )

            return ProcessAdMediaAndEmbeddingsResult(
                success=False,
                intelligence_meta_ad_id=params.intelligence_meta_ad_id,
                cards_processed=0,
                cards_indexed=0,
                error_message=str(exc),
            )


temporal_registry.register_workflow(
    ProcessAdMediaAndEmbeddingsWorkflow, TemporalTaskQueue.INTELLIGENCE
)
temporal_registry.register_activity(
    is_media_analysis_enabled_activity, TemporalTaskQueue.INTELLIGENCE
)
temporal_registry.register_activity(load_cards_by_ids_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(
    download_and_upload_media_activity, TemporalTaskQueue.INTELLIGENCE
)
temporal_registry.register_activity(generate_embeddings_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(index_to_turbopuffer_activity, TemporalTaskQueue.INTELLIGENCE)
