import logging
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from nagi.apps.intelligence.schemas.meta import SearchAPIAdStatus

with workflow.unsafe.imports_passed_through():
    from sqlalchemy import exists, or_, select

    from nagi.apps.intelligence.models.meta import (
        IntelligenceMetaAd,
        MetaBrand,
    )
    from nagi.apps.intelligence.schemas.workflows import (
        BatchSyncIntelligenceWorkflowInput,
        GetAllBrandPageIdsActivityResult,
        IntelligenceRefreshWorkflowInput,
        IntelligenceRefreshWorkflowResult,
    )
    from nagi.apps.intelligence.workflows.intelligence_brands import (
        BatchSyncIntelligenceWorkflow,
    )
    from nagi.extensions.clients.temporal import temporal_registry
    from nagi.extensions.clients.temporal.temporal import (
        get_temporal_client,
        start_workflow_with_tracing,
    )
    from nagi.extensions.clients.temporal.utils import raise_if_temporal_cancellation
    from nagi.extensions.core import utc_now
    from nagi.extensions.database import db, managed_transaction
    from nagi.extensions.tracing import trace_temporal_activity, trace_temporal_workflow_run
    from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)


@activity.defn
@trace_temporal_activity()
@managed_transaction
async def get_all_brand_page_ids_activity() -> GetAllBrandPageIdsActivityResult:
    """Fetch brand page_ids that should be processed in the daily sync.

    Only returns brands that own at least one ad OR were created within the last 24 hours.
    This avoids repeatedly processing partner brands (often just people) that have no ads of their own.
    """
    time_range = utc_now() - timedelta(hours=24)

    query = select(MetaBrand.page_id).where(
        or_(
            exists(
                select(IntelligenceMetaAd.id).where(
                    IntelligenceMetaAd.meta_brand_id == MetaBrand.id
                )
            ),
            MetaBrand.created_at >= time_range,
        )
    )
    result = db.session.execute(query).scalars().all()
    page_ids = list(result)

    return GetAllBrandPageIdsActivityResult(
        page_ids=page_ids,
        total_count=len(page_ids),
    )


@workflow.defn
class IntelligenceRefreshWorkflow:
    """Daily workflow to refresh Meta brand intelligence data using SearchAPI."""

    @workflow.run
    @trace_temporal_workflow_run()
    async def run(
        self, params: IntelligenceRefreshWorkflowInput
    ) -> IntelligenceRefreshWorkflowResult:
        started_at = utc_now()
        parent_workflow_id = workflow.info().workflow_id

        brand_data = await workflow.execute_activity(
            get_all_brand_page_ids_activity,
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
        db_page_ids = set(brand_data.page_ids)

        # If extra page_ids provided, add only those not already in DB
        if params.extra_page_ids:
            new_page_ids = [pid for pid in params.extra_page_ids if pid not in db_page_ids]
            page_ids = list(db_page_ids) + new_page_ids
        else:
            page_ids = list(db_page_ids)

        total_brands = len(page_ids)

        if total_brands == 0:
            return IntelligenceRefreshWorkflowResult(
                total_brands=0,
                total_batches=0,
                successful_batches=0,
                failed_batches=0,
                total_ads_created=0,
                total_cards_created=0,
                started_at=started_at,
                completed_at=utc_now(),
            )

        batch_size = params.batch_size
        batches: list[list[str]] = []
        for i in range(0, total_brands, batch_size):
            batch = page_ids[i : i + batch_size]
            batches.append(batch)

        total_batches = len(batches)
        workflow.logger.info(
            f"Processing {total_brands} brands in {total_batches} batches of up to {batch_size}",
            extra={"total_batches": total_batches, "batch_size": batch_size},
        )

        successful_batches = 0
        failed_batches = 0
        total_ads_created = 0
        total_cards_created = 0

        for batch_index, batch_page_ids in enumerate(batches):
            child_workflow_id = f"{parent_workflow_id}-batch-{batch_index}"

            try:
                child_result = await workflow.execute_child_workflow(
                    BatchSyncIntelligenceWorkflow.run,
                    BatchSyncIntelligenceWorkflowInput(
                        page_ids=batch_page_ids,
                        limit=params.limit,
                        country_code=params.country_code,
                        active_status=params.active_status,
                    ),
                    id=child_workflow_id,
                    retry_policy=RetryPolicy(maximum_attempts=2),
                    execution_timeout=timedelta(minutes=240),
                    task_timeout=timedelta(minutes=45),
                )
                successful_batches += 1
                total_ads_created += child_result.total_ads_created
                total_cards_created += child_result.total_cards_created

            except Exception as e:
                raise_if_temporal_cancellation(e)
                workflow.logger.error(
                    "Batch failed",
                    extra={
                        "batch_index": batch_index,
                        "child_workflow_id": child_workflow_id,
                        "error_type": type(e).__name__,
                        "error_message": str(e),
                    },
                )
                failed_batches += 1

            if batch_index < len(batches) - 1:
                await workflow.sleep(20)

        completed_at = utc_now()

        workflow.logger.info(
            "Refresh completed",
            extra={
                "total_brands": total_brands,
                "successful_batches": successful_batches,
                "failed_batches": failed_batches,
                "total_ads_created": total_ads_created,
                "total_cards_created": total_cards_created,
            },
        )

        return IntelligenceRefreshWorkflowResult(
            total_brands=total_brands,
            total_batches=total_batches,
            successful_batches=successful_batches,
            failed_batches=failed_batches,
            total_ads_created=total_ads_created,
            total_cards_created=total_cards_created,
            started_at=started_at,
            completed_at=completed_at,
        )


temporal_registry.register_workflow(IntelligenceRefreshWorkflow, TemporalTaskQueue.INTELLIGENCE)
temporal_registry.register_activity(get_all_brand_page_ids_activity, TemporalTaskQueue.INTELLIGENCE)


async def start_intelligence_refresh_workflow(
    batch_size: int = 10,
    limit: int | None = None,
    country_code: str = "US",
    extra_page_ids: list[str] | None = None,
    active_status: SearchAPIAdStatus = SearchAPIAdStatus.ACTIVE,
) -> str:
    """Start the intelligence refresh workflow.

    Refreshes all brands in the database. If extra_page_ids is provided,
    those will also be refreshed (deduped against existing DB brands).
    """
    workflow_id = f"intelligence-sync-{utc_now().strftime('%Y%m%d-%H%M%S')}"

    client = await get_temporal_client()

    try:
        await start_workflow_with_tracing(
            client=client,
            workflow=IntelligenceRefreshWorkflow.run,
            arg=IntelligenceRefreshWorkflowInput(
                batch_size=batch_size,
                limit=limit,
                country_code=country_code,
                extra_page_ids=extra_page_ids,
                active_status=active_status,
            ),
            id=workflow_id,
            task_queue=TemporalTaskQueue.INTELLIGENCE,
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        logger.info(
            "Started intelligence refresh workflow",
            extra={
                "workflow_id": workflow_id,
                "extra_page_ids_count": len(extra_page_ids) if extra_page_ids else 0,
            },
        )
    except WorkflowAlreadyStartedError:
        logger.warning(
            "Intelligence refresh workflow already started",
            extra={"workflow_id": workflow_id},
        )

    return workflow_id
