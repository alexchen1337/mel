import asyncio
import logging
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from nagi.apps.intelligence.schemas.meta import SearchAPIAdStatus
from nagi.apps.intelligence.schemas.workflows import (
    BatchSyncIntelligenceWorkflowInput,
    BatchSyncIntelligenceWorkflowResult,
    IntelligencePerBrandResult,
    ProcessSingleBrandWorkflowInput,
)
from nagi.apps.intelligence.workflows.process_single_brand import (
    ProcessSingleBrandWorkflow,
)
from nagi.extensions.clients.temporal import temporal_registry
from nagi.extensions.clients.temporal.temporal import (
    get_temporal_client,
    start_workflow_with_tracing,
)
from nagi.extensions.clients.temporal.utils import raise_if_temporal_cancellation
from nagi.extensions.core import utc_now
from nagi.extensions.tracing import trace_temporal_workflow_run
from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)


@workflow.defn
class BatchSyncIntelligenceWorkflow:
    """Batch workflow that orchestrates ad intelligence sync for multiple brands."""

    @workflow.run
    @trace_temporal_workflow_run()
    async def run(
        self, params: BatchSyncIntelligenceWorkflowInput
    ) -> BatchSyncIntelligenceWorkflowResult:
        page_ids = params.page_ids
        results: list[IntelligencePerBrandResult] = []

        workflow.logger.info(
            "Processing all brands concurrently",
            extra={"brand_count": len(page_ids)},
        )

        handles = []
        for brand_index, page_id in enumerate(page_ids):
            child_input = ProcessSingleBrandWorkflowInput(
                page_id=page_id,
                limit=params.limit,
                active_status=params.active_status,
                start_date=params.start_date,
                end_date=params.end_date,
                country_code=params.country_code,
            )

            handle = await workflow.start_child_workflow(
                ProcessSingleBrandWorkflow.run,
                child_input,
                id=f"brand-{brand_index}-{page_id[:8]}",
                retry_policy=RetryPolicy(maximum_attempts=2),
                execution_timeout=timedelta(minutes=180),
                task_timeout=timedelta(minutes=5),
            )
            handles.append((handle, page_id))

        batch_results = await asyncio.gather(*[h[0] for h in handles], return_exceptions=True)

        for (_, page_id), child_result in zip(handles, batch_results):
            if isinstance(child_result, BaseException):
                raise_if_temporal_cancellation(child_result)
                workflow.logger.warning(
                    f"Brand processing failed: {page_id}",
                    extra={"page_id": page_id, "error": str(child_result)},
                )
                results.append(
                    IntelligencePerBrandResult(
                        page_id=page_id,
                        success=False,
                        brand_id=None,
                        ads_created=0,
                        cards_created=0,
                        ads_skipped=0,
                        failed_ads=[],
                        error_message=str(child_result),
                    )
                )
            else:
                results.append(child_result)

        total_brands_processed = sum(1 for r in results if r.success)
        total_ads_created = sum(r.ads_created for r in results)
        total_cards_created = sum(r.cards_created for r in results)
        total_ads_skipped = sum(r.ads_skipped for r in results)
        failed_page_ids = [r.page_id for r in results if not r.success]

        workflow.logger.info(
            "Processing complete",
            extra={
                "brands_processed": total_brands_processed,
                "brands_failed": len(failed_page_ids),
                "total_ads_created": total_ads_created,
                "total_cards_created": total_cards_created,
                "total_ads_skipped": total_ads_skipped,
            },
        )

        return BatchSyncIntelligenceWorkflowResult(
            results=results,
            total_brands_processed=total_brands_processed,
            total_ads_created=total_ads_created,
            total_cards_created=total_cards_created,
            total_ads_skipped=total_ads_skipped,
            failed_page_ids=failed_page_ids,
        )


temporal_registry.register_workflow(BatchSyncIntelligenceWorkflow, TemporalTaskQueue.INTELLIGENCE)


async def start_intelligence_workflow(
    page_ids: list[str],
    limit: int | None = None,
    country_code: str | None = "US",
    active_status: SearchAPIAdStatus | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    workflow_id = f"intelligence-brands-{utc_now().strftime('%Y%m%d-%H%M%S')}"

    client = await get_temporal_client()

    try:
        await start_workflow_with_tracing(
            client=client,
            workflow=BatchSyncIntelligenceWorkflow.run,
            arg=BatchSyncIntelligenceWorkflowInput(
                page_ids=page_ids,
                limit=limit,
                country_code=country_code,
                active_status=active_status,
                start_date=start_date,
                end_date=end_date,
            ),
            id=workflow_id,
            task_queue=TemporalTaskQueue.INTELLIGENCE,
            retry_policy=RetryPolicy(maximum_attempts=1),
            task_timeout=timedelta(seconds=120),
        )

        logger.info(
            "Started intelligence workflow",
            extra={
                "workflow_id": workflow_id,
                "brand_count": len(page_ids),
            },
        )

    except WorkflowAlreadyStartedError:
        logger.warning("Workflow already started", extra={"workflow_id": workflow_id})

    return workflow_id
