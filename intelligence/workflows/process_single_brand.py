import asyncio
import json
import logging
import sys
from datetime import timedelta
from uuid import UUID

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from nagi.apps.intelligence.daos.meta import (
        get_meta_brand_by_id,
        mark_unseen_active_ads_inactive,
    )
    from nagi.apps.intelligence.schemas.meta import (
        MetaAdCardSchema,
        SearchAPIAdStatus,
        SearchAPIMetaAdLibraryInput,
        SearchAPIPageInfoInput,
    )
    from nagi.apps.intelligence.schemas.workflows import (
        CardMediaInfo,
        FetchAdsActivityInput,
        FetchAdsActivityResult,
        IntelligenceParseAndUpsertAdCardsActivityInput,
        IntelligencePerBrandResult,
        IntelligenceProcessBrandActivityInput,
        MarkUnseenAdsInactiveActivityInput,
        ParseAndUpsertAdCardsResult,
        ProcessAdMediaAndEmbeddingsInput,
        ProcessSingleBrandWorkflowInput,
        SearchBrandActivityInput,
        SearchBrandActivityResult,
        UpdatePartnerBrandActivityInput,
    )
    from nagi.apps.intelligence.services.searchapi_entity_processing import (
        process_ad_cards_from_searchapi,
        process_brand_from_searchapi,
        update_partner_brand,
    )
    from nagi.apps.intelligence.workflows.media_and_embeddings import (
        ProcessAdMediaAndEmbeddingsWorkflow,
    )
    from nagi.extensions.clients.s3 import async_s3_get_object, async_s3_put_object
    from nagi.extensions.clients.searchapi.core import SearchAPIClient
    from nagi.extensions.clients.temporal import temporal_registry
    from nagi.extensions.clients.temporal.utils import raise_if_temporal_cancellation
    from nagi.extensions.core import utc_now
    from nagi.extensions.database import managed_transaction
    from nagi.extensions.environment import ENV_SETTINGS
    from nagi.extensions.tracing import trace_temporal_activity, trace_temporal_workflow_run
    from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)

# Hard cap on ads per brand to prevent memory issues
MAX_ADS_PER_BRAND = 250

# Batch size for controlled concurrency
MAX_CONCURRENT_PARSE_AND_UPSERT_CARDS_ACTIVITIES = 100

# Threshold for S3 fallback (1.5MB to stay well under 2MB Temporal limit)
S3_FALLBACK_THRESHOLD_BYTES = 1_500_000


def _get_searchapi_s3_key(page_id: str) -> str:
    timestamp_no_slash = utc_now().strftime("%Y%m%d-%H%M%S")
    return f"searchapi/{page_id}/{timestamp_no_slash}.json"


@activity.defn
@trace_temporal_activity()
async def search_brand_searchapi_activity(
    activity_input: SearchBrandActivityInput,
) -> SearchBrandActivityResult:
    page_info_input = SearchAPIPageInfoInput(page_id=activity_input.page_id)
    result = await SearchAPIClient().get_page_info(input_schema=page_info_input)

    page_info = result.get("ad_library_page_info", {}).get("page_info")
    if not page_info:
        logger.warning(
            "No page info found",
            extra={"page_id": activity_input.page_id},
        )
        return SearchBrandActivityResult(
            success=False,
            error_message=f"No page info found for page_id '{activity_input.page_id}'",
        )

    return SearchBrandActivityResult(
        success=True,
        page_info=page_info,
        page_id=activity_input.page_id,
    )


@activity.defn
@trace_temporal_activity()
async def fetch_ads_searchapi_activity(
    activity_input: FetchAdsActivityInput,
) -> FetchAdsActivityResult:
    """Fetch ads from SearchAPI Ad Library with pagination."""
    ad_library_input = SearchAPIMetaAdLibraryInput(
        page_id=activity_input.page_id,
        country_code=activity_input.country_code,
        active_status=SearchAPIAdStatus(activity_input.active_status)
        if activity_input.active_status
        else None,
        start_date=activity_input.start_date,
        end_date=activity_input.end_date,
    )

    # Calculate max_pages (30 ads per page), None means fetch all
    limit = activity_input.limit
    max_pages = ((limit + 29) // 30) if limit else None

    ads = await SearchAPIClient().fetch_ad_library(
        input_schema=ad_library_input,
        max_pages=max_pages,
    )

    # Enforce limit if set
    if limit and len(ads) > limit:
        ads = ads[:limit]

    if not ads:
        logger.warning(
            "No ads found for page",
            extra={"page_id": activity_input.page_id},
        )
        return FetchAdsActivityResult(
            ads=[],
            ad_count=0,
            s3_key=None,
        )

    is_active_only = activity_input.active_status == SearchAPIAdStatus.ACTIVE
    native_ad_ids: list[str] | None = None
    if is_active_only:
        native_ad_ids = [str(ad_id) for ad in ads if (ad_id := ad.get("ad_archive_id"))]

    # Check payload size for S3 fallback
    payload_json = json.dumps(ads)
    payload_size = sys.getsizeof(payload_json)

    if payload_size > S3_FALLBACK_THRESHOLD_BYTES:
        s3_key = _get_searchapi_s3_key(activity_input.page_id)
        bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME

        await async_s3_put_object(
            bucket=bucket,
            key=s3_key,
            body=payload_json.encode("utf-8"),
            content_type="application/json",
        )

        logger.info("Stored SearchAPI data in S3", extra={"s3_key": s3_key})

        return FetchAdsActivityResult(
            ads=[],
            ad_count=len(ads),
            s3_key=s3_key,
            native_ad_ids=native_ad_ids,
        )

    logger.info(
        "Fetched ads",
        extra={"page_id": activity_input.page_id, "ad_count": len(ads)},
    )

    return FetchAdsActivityResult(
        ads=ads,
        ad_count=len(ads),
        s3_key=None,
        native_ad_ids=native_ad_ids,
    )


@activity.defn
@trace_temporal_activity()
@managed_transaction
async def process_brand_activity(
    activity_input: IntelligenceProcessBrandActivityInput,
) -> UUID:
    if not activity_input.page_info:
        raise ValueError("No page info provided")

    return await process_brand_from_searchapi(page_info=activity_input.page_info)


@activity.defn
@trace_temporal_activity()
@managed_transaction
async def parse_and_upsert_cards_activity(
    activity_input: IntelligenceParseAndUpsertAdCardsActivityInput,
) -> ParseAndUpsertAdCardsResult:
    if not activity_input.brand_id:
        raise ValueError("No brand ID provided")

    brand = get_meta_brand_by_id(id=activity_input.brand_id)
    if not brand:
        raise ValueError(f"Brand not found for ID {activity_input.brand_id}")

    if activity_input.s3_key and activity_input.ad_index is not None:
        bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME
        data = await async_s3_get_object(bucket=bucket, key=activity_input.s3_key)
        ads = json.loads(data.decode("utf-8"))
        ad_data = ads[activity_input.ad_index]
    else:
        ad_data = activity_input.ad_data

    return process_ad_cards_from_searchapi(
        brand_id=brand.id,
        page_id=brand.page_id,
        ad_raw_data=ad_data,
    )


@activity.defn
@trace_temporal_activity()
async def update_partner_brand_activity(
    activity_input: UpdatePartnerBrandActivityInput,
) -> None:
    await update_partner_brand(
        brand_id=activity_input.brand_id,
        brand_name=activity_input.brand_name,
    )


@activity.defn
@trace_temporal_activity()
@managed_transaction
async def mark_unseen_ads_inactive_activity(
    activity_input: MarkUnseenAdsInactiveActivityInput,
) -> int:
    return mark_unseen_active_ads_inactive(
        brand_id=activity_input.brand_id,
        seen_native_ad_ids=activity_input.seen_native_ad_ids,
    )


@workflow.defn
class ProcessSingleBrandWorkflow:
    """
    Process a single brand's ads using SearchAPI.

    Workflow stages:
    1. Fetch ads from SearchAPI
    2. Search for brand info
    3. Create/update brand record
    4. Parse and create ad/card records
    5. Fire child workflows for media/embedding
    6. Return immediately with counts
    """

    @workflow.run
    @trace_temporal_workflow_run()
    async def run(self, params: ProcessSingleBrandWorkflowInput) -> IntelligencePerBrandResult:
        page_id = params.page_id

        try:
            # STAGE 1: Fetch ads from SearchAPI
            fetch_result: FetchAdsActivityResult = await workflow.execute_activity(
                fetch_ads_searchapi_activity,
                FetchAdsActivityInput(
                    page_id=page_id,
                    limit=params.limit,
                    start_date=params.start_date,
                    end_date=params.end_date,
                    active_status=params.active_status.value if params.active_status else None,
                    country_code=params.country_code,
                ),
                start_to_close_timeout=timedelta(minutes=15),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )

            ads = fetch_result.ads
            num_of_ads = fetch_result.ad_count if fetch_result.ad_count is not None else 0
            s3_key = fetch_result.s3_key

            if num_of_ads == 0:
                return IntelligencePerBrandResult(
                    page_id=page_id,
                    success=False,
                    brand_id=None,
                    ads_created=0,
                    cards_created=0,
                    ads_skipped=0,
                    failed_ads=[],
                    error_message="No ads found for this page",
                )

            # STAGE 2: Fetch brand info by page_id
            search_result: SearchBrandActivityResult = await workflow.execute_activity(
                search_brand_searchapi_activity,
                SearchBrandActivityInput(
                    page_id=page_id,
                ),
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            if not search_result.success:
                return IntelligencePerBrandResult(
                    page_id=page_id,
                    success=False,
                    brand_id=None,
                    ads_created=0,
                    cards_created=0,
                    ads_skipped=0,
                    failed_ads=[],
                    error_message=search_result.error_message or "Brand search failed",
                )

            page_info = search_result.page_info

            if not page_info:
                return IntelligencePerBrandResult(
                    page_id=page_id,
                    success=False,
                    brand_id=None,
                    ads_created=0,
                    cards_created=0,
                    ads_skipped=0,
                    failed_ads=[],
                    error_message="Page info not found in search results",
                )

            # STAGE 3: Process brand
            workflow.logger.info("Processing brand record")
            brand_id: UUID = await workflow.execute_activity(
                process_brand_activity,
                IntelligenceProcessBrandActivityInput(page_info=page_info),
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            # STAGE 4.1: Parse and upsert cards for all ads in batches, where all workflows within a batch are parallel
            workflow.logger.info("Parsing and upserting cards for all ads")

            total_num_of_ads_to_process = num_of_ads if s3_key else len(ads) if ads else 0

            # Build activity inputs for all ads
            activity_inputs: list[IntelligenceParseAndUpsertAdCardsActivityInput] = []
            for i in range(total_num_of_ads_to_process):
                if i > 0 and i % 50 == 0:
                    await workflow.sleep(0)
                if s3_key:
                    activity_inputs.append(
                        IntelligenceParseAndUpsertAdCardsActivityInput(
                            brand_id=brand_id,
                            s3_key=s3_key,
                            ad_index=i,
                        )
                    )
                elif ads:
                    activity_inputs.append(
                        IntelligenceParseAndUpsertAdCardsActivityInput(
                            brand_id=brand_id,
                            ad_data=ads[i],
                        )
                    )

            logger.info(
                f"Created {len(activity_inputs)} activity inputs",
                extra={"count": len(activity_inputs)},
            )

            # Process in batches of MAX_CONCURRENT_AD_PARSING
            parse_results: list[ParseAndUpsertAdCardsResult | BaseException] = []
            for batch_start in range(
                0, len(activity_inputs), MAX_CONCURRENT_PARSE_AND_UPSERT_CARDS_ACTIVITIES
            ):
                batch_end = min(
                    batch_start + MAX_CONCURRENT_PARSE_AND_UPSERT_CARDS_ACTIVITIES,
                    len(activity_inputs),
                )
                batch_inputs = activity_inputs[batch_start:batch_end]

                batch_tasks = [
                    workflow.execute_activity(
                        parse_and_upsert_cards_activity,
                        activity_input,
                        start_to_close_timeout=timedelta(minutes=5),
                        retry_policy=RetryPolicy(maximum_attempts=2),
                    )
                    for activity_input in batch_inputs
                ]

                batch_results = await asyncio.gather(*batch_tasks, return_exceptions=True)
                parse_results.extend(batch_results)

            all_cards: list[MetaAdCardSchema] = []
            ad_cards_map: dict[str, list[CardMediaInfo]] = {}
            failed_ads: list[str] = []
            skipped_ads = 0
            partner_brand_updates: list[UpdatePartnerBrandActivityInput] = []

            for i, result in enumerate(parse_results):
                if i > 0 and i % 50 == 0:
                    await workflow.sleep(0)
                # Get ad_archive_id - need to handle S3 case differently
                if s3_key:
                    ad_archive_id = f"ad-{i}"
                elif ads:
                    ad_archive_id = ads[i].get("ad_archive_id", f"unknown-{i}")
                else:
                    ad_archive_id = f"unknown-{i}"

                if isinstance(result, BaseException):
                    raise_if_temporal_cancellation(result)
                    workflow.logger.error(f"Parse failed for ad {ad_archive_id}: {result}")
                    failed_ads.append(ad_archive_id)
                    continue

                # Collect partner brand updates for later processing
                if result.partner_brand_update:
                    partner_brand_updates.append(result.partner_brand_update)

                if result.skipped:
                    skipped_ads += 1
                    continue

                if not result.ad_cards:
                    workflow.logger.warning(f"No cards parsed for ad {ad_archive_id}")
                    failed_ads.append(ad_archive_id)
                    continue

                all_cards.extend(result.ad_cards)
                ad_cards_map[str(result.intelligence_meta_ad_id)] = [
                    CardMediaInfo(
                        ad_card_id=card.ad_card_id,
                        media_url=card.media_url,
                        preview_url=card.preview_url,
                        creative_type=card.creative_type,
                    )
                    for card in result.ad_cards
                ]

            # STAGE 4.2: Process partner brand updates (fire-and-forget, don't block main flow)
            if partner_brand_updates:
                seen_brand_ids: set[UUID] = set()
                unique_updates: list[UpdatePartnerBrandActivityInput] = []
                for update in partner_brand_updates:
                    if update.brand_id not in seen_brand_ids:
                        seen_brand_ids.add(update.brand_id)
                        unique_updates.append(update)

                workflow.logger.info(
                    "Processing partner brand updates",
                    extra={"count": len(unique_updates)},
                )

                partner_tasks = [
                    workflow.execute_activity(
                        update_partner_brand_activity,
                        update,
                        start_to_close_timeout=timedelta(minutes=2),
                        retry_policy=RetryPolicy(maximum_attempts=2),
                    )
                    for update in unique_updates
                ]
                partner_results = await asyncio.gather(*partner_tasks, return_exceptions=True)
                for partner_result in partner_results:
                    if isinstance(partner_result, BaseException):
                        raise_if_temporal_cancellation(partner_result)

            # STAGE 4.3: Mark unseen active ads as inactive (only for active-only scrapes)
            native_ad_ids = fetch_result.native_ad_ids
            if native_ad_ids and brand_id:
                ads_marked_inactive = await workflow.execute_activity(
                    mark_unseen_ads_inactive_activity,
                    MarkUnseenAdsInactiveActivityInput(
                        brand_id=brand_id,
                        seen_native_ad_ids=native_ad_ids,
                    ),
                    start_to_close_timeout=timedelta(minutes=2),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
                if ads_marked_inactive:
                    workflow.logger.info(
                        "Marked unseen ads as inactive",
                        extra={"count": ads_marked_inactive},
                    )

            # STAGE 5: Fire-and-forget media/embedding child workflows
            if ad_cards_map:
                workflow.logger.info(
                    "Starting fire-and-forget child workflows for media/embedding",
                    extra={"total_ads": len(ad_cards_map)},
                )

                for meta_ad_id_str, card_infos in ad_cards_map.items():
                    await workflow.start_child_workflow(
                        ProcessAdMediaAndEmbeddingsWorkflow.run,
                        ProcessAdMediaAndEmbeddingsInput(
                            intelligence_meta_ad_id=UUID(meta_ad_id_str),
                            cards=card_infos,
                        ),
                        id=f"ad-media-{meta_ad_id_str}",
                        retry_policy=RetryPolicy(maximum_attempts=3),
                        execution_timeout=timedelta(minutes=60),
                        task_timeout=timedelta(minutes=20),
                        parent_close_policy=workflow.ParentClosePolicy.ABANDON,
                    )

            workflow.logger.info(
                "Processing complete",
                extra={
                    "page_id": page_id,
                    "ads_created": len(ad_cards_map),
                    "cards_created": len(all_cards),
                    "ads_skipped": skipped_ads,
                    "ads_failed": len(failed_ads),
                },
            )

            return IntelligencePerBrandResult(
                page_id=page_id,
                success=True,
                brand_id=brand_id,
                ads_created=len(ad_cards_map),
                cards_created=len(all_cards),
                ads_skipped=skipped_ads,
                failed_ads=failed_ads,
            )

        except Exception as exc:
            raise_if_temporal_cancellation(exc)
            workflow.logger.error(
                "Processing failed",
                extra={
                    "page_id": page_id,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                },
            )
            return IntelligencePerBrandResult(
                page_id=page_id,
                success=False,
                brand_id=None,
                ads_created=0,
                cards_created=0,
                ads_skipped=0,
                failed_ads=[],
                error_message=str(exc),
            )


temporal_registry.register_workflow(ProcessSingleBrandWorkflow, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(search_brand_searchapi_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(fetch_ads_searchapi_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(process_brand_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(parse_and_upsert_cards_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(update_partner_brand_activity, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(
    mark_unseen_ads_inactive_activity, TemporalTaskQueue.INTELLIGENCE
)
