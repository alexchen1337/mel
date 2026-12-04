import asyncio
import logging
import os
import tempfile
from datetime import timedelta
from uuid import UUID

import aiofiles
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from nagi.apps.creative.constants import ASSETS_BUCKET_NAME
from nagi.apps.creative.daos.generation import (
    get_generated_asset_metadata_by_asset_version_id,
    get_generation_job_by_id,
    update_asset_version,
    update_generated_asset_metadata,
    update_job_status,
)
from nagi.apps.creative.enums import AssetGenerationStatus
from nagi.apps.creative.schemas.workflows.image_generation import (
    ImageGenerationJobStatusUpdateInput,
    ImageGenerationMarkAssetsFailedInput,
)
from nagi.apps.creative.schemas.workflows.video_generation import BatchStatusUpdateInput
from nagi.apps.creative.services.fal_service import poll_fal_image_job, submit_image_edit_job
from nagi.apps.creative.utils.file_utils import (
    download_and_convert_to_data_url,
    download_asset_to_path,
)
from nagi.apps.creative.workflows.image_ad_activities import (
    mark_image_assets_failed_activity,
    update_image_job_status_activity,
)
from nagi.apps.creative.workflows.video_ad_activities import update_batch_status_activity
from nagi.apps.damn.daos.asset_version import get_asset_version_by_id
from nagi.apps.damn.enums.history import AssetHistoryEventType
from nagi.apps.damn.services.assets import (
    generate_s3_key_for_asset_version,
    mark_asset_version_upload_complete,
)
from nagi.apps.damn.services.history import create_asset_history_event
from nagi.apps.damn.workflows.embedding import start_asset_embedding_workflow
from nagi.apps.intelligence.schemas.workflows import (
    FinalizeVariationActivityInput,
    GenerateVariationActivityInput,
    GenerateVariationActivityOutput,
    ImageVariationWorkflowInput,
)
from nagi.extensions.clients.s3 import async_s3_put_object
from nagi.extensions.clients.temporal import temporal_registry
from nagi.extensions.clients.temporal.temporal import (
    get_temporal_client,
    start_workflow_with_tracing,
)
from nagi.extensions.core import utc_now
from nagi.extensions.database import enqueue_after_commit, managed_session, managed_transaction
from nagi.extensions.tracing import trace_temporal_activity, trace_temporal_workflow_run
from nagi.workers.enums import TemporalTaskQueue

logger = logging.getLogger(__name__)

STATUS_COMPLETED = "COMPLETED"
STATUS_FAILED = "FAILED"


@activity.defn
@trace_temporal_activity()
async def generate_intelligence_image_variation_activity(
    params: GenerateVariationActivityInput,
) -> GenerateVariationActivityOutput:
    with managed_session():
        metadata = get_generated_asset_metadata_by_asset_version_id(params.asset_version_id)
        if metadata:
            update_generated_asset_metadata(metadata, status=AssetGenerationStatus.PROCESSING)

    temp_files: list[str] = []
    image_urls: list[str] = []

    try:
        original_data_url = await download_and_convert_to_data_url(
            params.original_ad_image_url, temp_files=temp_files
        )
        if original_data_url:
            image_urls.append(original_data_url)
            logger.info("[Intelligence Image Ad Variation] Converted original ad image to data URL")

        product_data_url = await download_and_convert_to_data_url(
            params.product_asset_image_url, temp_files=temp_files
        )
        if product_data_url:
            image_urls.append(product_data_url)
            logger.info(
                "[Intelligence Image Ad Variation] Converted product asset image to data URL"
            )

        if len(image_urls) < 2:
            raise ValueError(
                f"Failed to download images. Got {len(image_urls)} of 2 required images."
            )

        request_id, model_id = await submit_image_edit_job(
            image_urls=image_urls,
            # TODO: support aspect ratio from intelligence card passed in from FE
            aspect_ratio="1:1",
            prompt=params.prompt,
        )

        logger.info(
            "[Intelligence Image Ad Variation] Submitted image variation job",
            extra={
                "asset_version_id": str(params.asset_version_id),
                "request_id": request_id,
                "model": model_id,
            },
        )

        while True:
            result = await poll_fal_image_job(model=model_id, request_id=request_id)
            status = result.get("status", "").upper()

            if status == STATUS_COMPLETED:
                image_url = result.get("image_url")
                if not image_url:
                    raise ValueError("Image variation completed but returned no image URL")

                logger.info(
                    "[Intelligence Image Ad Variation] Successfully generated image variation",
                    extra={
                        "asset_version_id": str(params.asset_version_id),
                        "request_id": request_id,
                    },
                )
                return GenerateVariationActivityOutput(image_url=image_url)

            elif status == STATUS_FAILED:
                error = result.get("error", "Unknown error")
                raise ValueError(f"Image variation failed: {error}")

            await asyncio.sleep(1)

    finally:
        for temp_file in temp_files:
            try:
                os.unlink(temp_file)
            except Exception:
                pass


@activity.defn
@managed_transaction
@trace_temporal_activity()
async def finalize_intelligence_image_variation_activity(
    params: FinalizeVariationActivityInput,
) -> None:
    image_temp_file: str | None = None

    try:
        image_temp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        image_temp_file = image_temp.name
        image_temp.close()

        image_path = await download_asset_to_path(params.image_url, image_temp_file)

        asset_version = get_asset_version_by_id(
            workspace_id=params.workspace_id,
            asset_version_id=params.asset_version_id,
        )

        if not asset_version:
            raise ValueError(f"Asset version not found: {params.asset_version_id}")

        s3_key = generate_s3_key_for_asset_version(
            asset_id=asset_version.asset_id,
            workspace_id=params.workspace_id,
        )

        async with aiofiles.open(image_path, "rb") as f:
            image_data = await f.read()

        await async_s3_put_object(
            bucket=ASSETS_BUCKET_NAME,
            key=s3_key,
            body=image_data,
            content_type="image/jpeg",
        )

        file_size_bytes = os.path.getsize(image_path)
        file_size_in_kb = max(1, int(file_size_bytes / 1024))

        update_asset_version(
            asset_version,
            s3_bucket=ASSETS_BUCKET_NAME,
            s3_key=s3_key,
            file_size_in_kb=file_size_in_kb,
        )

        mark_asset_version_upload_complete(
            asset_version=asset_version,
            upload_completed_at=utc_now(),
        )

        secondary_text_parts = []
        if params.reference_ad_link:
            secondary_text_parts.append(f"Ad Link: {params.reference_ad_link}")
        if params.content_instructions:
            secondary_text_parts.append(f'Prompt: "{params.content_instructions}"')

        if secondary_text_parts:
            create_asset_history_event(
                asset=asset_version.asset,
                event_type=AssetHistoryEventType.IMAGE_GENERATED_FROM_REFERENCE_AD,
                acting_user_id=asset_version.uploaded_by_user_id,
                secondary_text="\n\n".join(secondary_text_parts),
            )

        generated_asset_metadata = get_generated_asset_metadata_by_asset_version_id(
            params.asset_version_id
        )
        if generated_asset_metadata:
            update_generated_asset_metadata(
                generated_asset_metadata, status=AssetGenerationStatus.COMPLETED
            )

        enqueue_after_commit(
            lambda: start_asset_embedding_workflow(
                workspace_id=params.workspace_id,
                asset_id=asset_version.asset_id,
                asset_version_id=params.asset_version_id,
            )
        )

        logger.info(
            "[Intelligence Image Ad Variation] Finalized image variation",
            extra={
                "asset_version_id": str(params.asset_version_id),
                "s3_key": s3_key,
            },
        )

    finally:
        if image_temp_file and os.path.exists(image_temp_file):
            os.unlink(image_temp_file)


@workflow.defn
class IntelligenceImageVariationWorkflow:
    @workflow.run
    @trace_temporal_workflow_run()
    async def run(self, params: ImageVariationWorkflowInput) -> None:
        workflow.logger.info(
            "[Intelligence Image Ad Variation] Starting workflow",
            extra={
                "job_id": str(params.job_id),
                "asset_version_id": str(params.asset_version_id),
            },
        )

        try:
            generation_result = await workflow.execute_activity(
                generate_intelligence_image_variation_activity,
                GenerateVariationActivityInput(
                    workspace_id=params.workspace_id,
                    asset_version_id=params.asset_version_id,
                    original_ad_image_url=params.original_ad_image_url,
                    product_asset_image_url=params.product_asset_image_url,
                    prompt=params.prompt,
                ),
                start_to_close_timeout=timedelta(minutes=10),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=10),
                    maximum_interval=timedelta(seconds=60),
                    maximum_attempts=3,
                    backoff_coefficient=2.0,
                ),
            )

            await workflow.execute_activity(
                finalize_intelligence_image_variation_activity,
                FinalizeVariationActivityInput(
                    workspace_id=params.workspace_id,
                    asset_version_id=params.asset_version_id,
                    image_url=generation_result.image_url,
                    reference_ad_link=params.reference_ad_link,
                    content_instructions=params.content_instructions,
                ),
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            await workflow.execute_activity(
                update_image_job_status_activity,
                ImageGenerationJobStatusUpdateInput(
                    job_id=params.job_id,
                    workspace_id=params.workspace_id,
                    status=AssetGenerationStatus.COMPLETED.value,
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            await workflow.execute_activity(
                update_batch_status_activity,
                BatchStatusUpdateInput(
                    batch_id=params.batch_id,
                    workspace_id=params.workspace_id,
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            workflow.logger.info(
                "[Intelligence Image Ad Variation] Workflow completed successfully",
                extra={"asset_version_id": str(params.asset_version_id)},
            )

        except Exception as exc:
            workflow.logger.error(
                "[Intelligence Image Ad Variation] Workflow failed, marking as failed",
                extra={
                    "job_id": str(params.job_id),
                    "asset_version_id": str(params.asset_version_id),
                    "error": str(exc),
                },
            )

            await workflow.execute_activity(
                mark_image_assets_failed_activity,
                ImageGenerationMarkAssetsFailedInput(
                    asset_version_ids=[params.asset_version_id],
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            await workflow.execute_activity(
                update_image_job_status_activity,
                ImageGenerationJobStatusUpdateInput(
                    job_id=params.job_id,
                    workspace_id=params.workspace_id,
                    status=AssetGenerationStatus.FAILED.value,
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            await workflow.execute_activity(
                update_batch_status_activity,
                BatchStatusUpdateInput(
                    batch_id=params.batch_id,
                    workspace_id=params.workspace_id,
                ),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )

            raise


temporal_registry.register_workflow(IntelligenceImageVariationWorkflow, TemporalTaskQueue.STANDARD)
temporal_registry.register_activity(
    generate_intelligence_image_variation_activity, TemporalTaskQueue.STANDARD
)
temporal_registry.register_activity(
    finalize_intelligence_image_variation_activity, TemporalTaskQueue.STANDARD
)


async def start_image_variation_workflow(
    *,
    workspace_id: UUID,
    job_id: UUID,
    batch_id: UUID,
    asset_version_id: UUID,
    original_ad_image_url: str,
    product_asset_image_url: str,
    prompt: str,
    workflow_id: str,
    reference_ad_link: str | None = None,
    content_instructions: str | None = None,
) -> None:
    job = get_generation_job_by_id(workspace_id=workspace_id, job_id=job_id)

    if not job:
        logger.warning(
            "[Intelligence Image Ad Variation] Generation job not found for workflow start",
            extra={"job_id": str(job_id), "workspace_id": str(workspace_id)},
        )
        raise ValueError(f"Generation job not found for workflow start: {job_id}")

    update_job_status(
        job=job,
        status=AssetGenerationStatus.PROCESSING,
        temporal_workflow_id=workflow_id,
    )

    client = await get_temporal_client()

    try:
        await start_workflow_with_tracing(
            client=client,
            workflow=IntelligenceImageVariationWorkflow.run,
            arg=ImageVariationWorkflowInput(
                workspace_id=workspace_id,
                job_id=job_id,
                batch_id=batch_id,
                asset_version_id=asset_version_id,
                original_ad_image_url=original_ad_image_url,
                product_asset_image_url=product_asset_image_url,
                prompt=prompt,
                reference_ad_link=reference_ad_link,
                content_instructions=content_instructions,
            ),
            id=workflow_id,
            task_queue=TemporalTaskQueue.STANDARD,
            retry_policy=RetryPolicy(maximum_attempts=1),
        )

        logger.info(
            "[Intelligence Image Ad Variation] Started workflow",
            extra={"workflow_id": workflow_id, "job_id": str(job_id)},
        )

    except WorkflowAlreadyStartedError:
        logger.warning(
            "[Intelligence Image Ad Variation] Workflow already started",
            extra={"workflow_id": workflow_id},
        )
