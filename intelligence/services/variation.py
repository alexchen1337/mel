import logging
from uuid import UUID

from nagi.apps.creative.daos.batch import create_batch
from nagi.apps.creative.daos.generation import create_generated_assets, create_generation_job
from nagi.apps.creative.enums import AssetGenerationType
from nagi.apps.damn.daos.asset_version import get_asset_version_by_id
from nagi.apps.damn.enums.core import AssetFileType, AssetVersionSource
from nagi.apps.intelligence.exceptions.core import AssetVersionNotFound
from nagi.apps.intelligence.models.meta import IntelligenceMetaAdCard
from nagi.apps.intelligence.prompts.variation import build_image_variation_prompt
from nagi.apps.intelligence.schemas.variation import (
    GenerateImageVariationRequest,
    GenerateImageVariationResponse,
)
from nagi.apps.intelligence.workflows.variation import start_image_variation_workflow
from nagi.extensions.database import db, enqueue_after_commit

logger = logging.getLogger(__name__)


def create_image_variation_request(
    *,
    workspace_id: UUID,
    user_id: UUID,
    ad_card: IntelligenceMetaAdCard,
    request: GenerateImageVariationRequest,
) -> GenerateImageVariationResponse:
    asset_version = get_asset_version_by_id(
        workspace_id=workspace_id,
        asset_version_id=request.asset_version_id,
    )
    if not asset_version:
        logger.error(
            "Asset version not found",
            extra={
                "asset_version_id": str(request.asset_version_id),
                "workspace_id": str(workspace_id),
            },
        )
        raise AssetVersionNotFound()

    batch = create_batch(
        workspace_id=workspace_id,
        name=f"Intelligence Image Ad Variation - {ad_card.id}",
    )
    db.session.flush()

    prompt = _build_variation_prompt(ad_card=ad_card, request=request)

    job = create_generation_job(
        workspace_id=workspace_id,
        batch_id=batch.id,
        generation_type=AssetGenerationType.IMAGE,
        description=prompt[:500],
        num_variations=1,
    )
    db.session.flush()

    generated_assets_metadata = create_generated_assets(
        job=job,
        batch_id=batch.id,
        batch_name=batch.name,
        user_id=user_id,
        file_type=AssetFileType.IMAGE_JPEG,
        generation_type=AssetGenerationType.IMAGE,
        source=AssetVersionSource.INTELLIGENCE_AI_VARIATION,
    )
    db.session.flush()

    generated_asset_metadata = generated_assets_metadata[0]
    workflow_id = f"intelligence-image-variation-{generated_asset_metadata.asset_version_id}"

    original_ad_image_url = ad_card.presigned_url
    product_asset_image_url = asset_version.presigned_url

    reference_ad_link = ad_card.cta_link_url if ad_card.cta_link_url else None

    enqueue_after_commit(
        lambda: start_image_variation_workflow(
            workspace_id=workspace_id,
            job_id=job.id,
            batch_id=batch.id,
            asset_version_id=generated_asset_metadata.asset_version_id,
            original_ad_image_url=original_ad_image_url,
            product_asset_image_url=product_asset_image_url,
            prompt=prompt,
            workflow_id=workflow_id,
            reference_ad_link=reference_ad_link,
            content_instructions=request.content_instructions,
        )
    )

    logger.info(
        "[Intelligence Image Ad Variation] Created variation request",
        extra={
            "batch_id": str(batch.id),
            "job_id": str(job.id),
            "asset_version_id": str(generated_asset_metadata.asset_version_id),
            "workflow_id": workflow_id,
            "ad_card_id": str(ad_card.id),
            "source_asset_version_id": str(request.asset_version_id),
            "workspace_id": str(workspace_id),
        },
    )

    return GenerateImageVariationResponse(
        batch_id=batch.id,
        job_id=job.id,
        asset_version_id=generated_asset_metadata.asset_version_id,
        workflow_id=workflow_id,
        message="Image variation generation started",
    )


def _build_variation_prompt(
    ad_card: IntelligenceMetaAdCard,
    request: GenerateImageVariationRequest,
) -> str:
    """Build Gemini prompt based on what user liked about the original ad."""
    inspirations = []

    if ad_card.body_copy:
        inspirations.append(
            f'The user loved the original ad\'s body copy: "{ad_card.body_copy}". '
            f"Let this messaging style, tone, and urgency inspire the visual direction of the new image."
        )

    if ad_card.cta_copy:
        inspirations.append(
            f'The user liked the original ad\'s call-to-action: "{ad_card.cta_copy}". '
            f"Consider how this action-oriented messaging could influence the visual composition."
        )

    inspirations.append(
        "The user liked the headline style of the original ad. "
        "Generate a compelling visual that would pair well with an attention-grabbing headline."
    )

    inspiration_text = "\n\n".join(inspirations)

    return build_image_variation_prompt(
        inspiration_text=inspiration_text,
        content_instructions=request.content_instructions,
    )
