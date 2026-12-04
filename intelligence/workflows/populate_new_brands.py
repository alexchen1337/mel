import logging
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from sqlalchemy import select

    from nagi.apps.intelligence.models.meta import MetaBrand
    from nagi.apps.intelligence.schemas.workflows import (
        BatchSyncIntelligenceWorkflowInput,
        PopulateNewBrandsInput,
        PopulateNewBrandsResult,
        RetrieveBrandPageIdsResult,
    )
    from nagi.apps.intelligence.workflows.intelligence_brands import (
        BatchSyncIntelligenceWorkflow,
    )
    from nagi.extensions.clients.s3 import async_s3_get_object, async_s3_put_object
    from nagi.extensions.clients.temporal import temporal_registry
    from nagi.extensions.clients.temporal.utils import raise_if_temporal_cancellation
    from nagi.extensions.database import db, managed_session
    from nagi.extensions.environment import ENV_SETTINGS
    from nagi.extensions.tracing import trace_temporal_activity, trace_temporal_workflow_run
    from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)

ADSPO_PAGE_IDS_S3_KEY = "populate_new_brands/page_ids.txt"


@activity.defn
@trace_temporal_activity()
async def retrieve_brand_page_ids_activity(batch_size: int) -> RetrieveBrandPageIdsResult:
    """Read page_ids from S3, dedupe against DB, return the first batch_size, and write remainder back."""
    bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME

    try:
        data = await async_s3_get_object(bucket=bucket, key=ADSPO_PAGE_IDS_S3_KEY)
        content = data.decode("utf-8")
    except Exception:
        logger.error("Failed to read page IDs from S3", extra={"key": ADSPO_PAGE_IDS_S3_KEY})
        return RetrieveBrandPageIdsResult(page_ids=[], remaining=0)

    all_page_ids = [line.strip() for line in content.splitlines() if line.strip()]

    if not all_page_ids:
        return RetrieveBrandPageIdsResult(page_ids=[], remaining=0)

    # Dedupe against existing brands in DB
    with managed_session():
        query = select(MetaBrand.page_id).where(MetaBrand.page_id.in_(all_page_ids))
        existing = set(db.session.execute(query).scalars().all())

    new_page_ids = [pid for pid in all_page_ids if pid not in existing]

    if existing:
        logger.info(
            "Deduped existing brands from S3 page IDs",
            extra={"total": len(all_page_ids), "existing": len(existing), "new": len(new_page_ids)},
        )

    batch = new_page_ids[:batch_size]
    remaining = new_page_ids[batch_size:]

    # Write back only the non-existing page_ids that weren't retrieved
    updated_content = "\n".join(remaining) + "\n" if remaining else ""
    await async_s3_put_object(
        bucket=bucket,
        key=ADSPO_PAGE_IDS_S3_KEY,
        body=updated_content.encode("utf-8"),
        content_type="text/plain",
    )

    logger.info(
        "Retrieved brand page IDs from S3",
        extra={"Retrieved": len(batch), "remaining": len(remaining)},
    )

    return RetrieveBrandPageIdsResult(page_ids=batch, remaining=len(remaining))


@workflow.defn
class PopulateNewBrandsIntelligence:
    """Hourly workflow to onboard new brands from adspo scrape."""

    @workflow.run
    @trace_temporal_workflow_run()
    async def run(self, params: PopulateNewBrandsInput) -> PopulateNewBrandsResult:
        try:
            result = await workflow.execute_activity(
                retrieve_brand_page_ids_activity,
                params.batch_size,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )

            if not result.page_ids:
                workflow.logger.info("All brands onboarded")
                return PopulateNewBrandsResult(
                    brands_remaining=0,
                    brands_queued=0,
                    all_onboarded=True,
                )

            workflow.logger.info(
                "Starting brand sync",
                extra={
                    "brands_queued": len(result.page_ids),
                    "brands_remaining": result.remaining,
                },
            )

            await workflow.execute_child_workflow(
                BatchSyncIntelligenceWorkflow.run,
                BatchSyncIntelligenceWorkflowInput(
                    page_ids=result.page_ids,
                    country_code=params.country_code,
                ),
                id=f"populate-new-brands-batch-{workflow.info().workflow_id}",
                retry_policy=RetryPolicy(maximum_attempts=2),
                execution_timeout=timedelta(minutes=120),
                task_timeout=timedelta(minutes=30),
            )

            return PopulateNewBrandsResult(
                brands_remaining=result.remaining,
                brands_queued=len(result.page_ids),
                all_onboarded=result.remaining == 0,
            )

        except Exception as exc:
            raise_if_temporal_cancellation(exc)
            workflow.logger.error(
                "Populate new brands workflow failed",
                extra={"error": str(exc)},
            )
            raise


temporal_registry.register_workflow(PopulateNewBrandsIntelligence, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(
    retrieve_brand_page_ids_activity, TemporalTaskQueue.INTELLIGENCE
)
