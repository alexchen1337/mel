import logging
from datetime import timedelta

from temporalio.client import (
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleState,
)
from temporalio.common import RetryPolicy
from temporalio.service import RPCError, RPCStatusCode

from nagi.apps.intelligence.schemas.workflows import IntelligenceRefreshWorkflowInput
from nagi.apps.intelligence.workflows.intelligence_refresh import IntelligenceRefreshWorkflow
from nagi.extensions.clients.temporal.temporal import get_temporal_client
from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)

REFRESH_SCHEDULE_INTERVAL = timedelta(hours=24)
REFRESH_SCHEDULE_JITTER = timedelta(minutes=30)
INTELLIGENCE_REFRESH_SCHEDULE_ID = "intelligence-refresh-schedule"


def get_intelligence_refresh_schedule_id() -> str:
    return INTELLIGENCE_REFRESH_SCHEDULE_ID


async def create_intelligence_refresh_schedule(
    batch_size: int = 10,
    limit: int | None = None,
    country_code: str = "US",
) -> str:
    """Create the daily intelligence refresh schedule."""
    schedule_id = get_intelligence_refresh_schedule_id()
    workflow_id_prefix = "intelligence-refresh-scheduled"

    client = await get_temporal_client()

    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            IntelligenceRefreshWorkflow.run,
            IntelligenceRefreshWorkflowInput(
                batch_size=batch_size,
                limit=limit,
                country_code=country_code,
            ),
            id=workflow_id_prefix,
            task_queue=TemporalTaskQueue.INTELLIGENCE,
            retry_policy=RetryPolicy(maximum_attempts=3),
        ),
        spec=ScheduleSpec(
            intervals=[
                ScheduleIntervalSpec(every=REFRESH_SCHEDULE_INTERVAL),
            ],
            jitter=REFRESH_SCHEDULE_JITTER,
        ),
        state=ScheduleState(
            note="Daily refresh of ad intelligence for all tracked brands",
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )

    try:
        await client.create_schedule(schedule_id, schedule)
        logger.info(
            "Created intelligence refresh schedule",
            extra={"schedule_id": schedule_id},
        )
    except ScheduleAlreadyRunningError:
        logger.info(
            "Intelligence refresh schedule already exists",
            extra={"schedule_id": schedule_id},
        )

    return schedule_id


async def delete_intelligence_refresh_schedule() -> None:
    """Delete the daily intelligence refresh schedule."""
    schedule_id = get_intelligence_refresh_schedule_id()
    client = await get_temporal_client()

    try:
        handle = client.get_schedule_handle(schedule_id)
        await handle.delete()
        logger.info(
            "Deleted intelligence refresh schedule",
            extra={"schedule_id": schedule_id},
        )
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND:
            logger.info(
                "Intelligence refresh schedule not found, skipping delete",
                extra={"schedule_id": schedule_id},
            )
        else:
            logger.error(
                "Failed to delete intelligence refresh schedule",
                extra={"schedule_id": schedule_id, "error": str(e)},
            )
            raise
