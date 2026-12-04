import logging

from fastapi import APIRouter, Depends

from nagi.apps.intelligence.schemas.internal import (
    ClearAdIntelligenceBucketResponse,
    DeleteTurbopufferNamespacesRequest,
    DeleteTurbopufferNamespacesResponse,
    ListTurbopufferNamespacesResponse,
    StartIntelligenceWorkflowRequest,
    StartIntelligenceWorkflowResponse,
)
from nagi.apps.intelligence.workflows.intelligence_brands import start_intelligence_workflow
from nagi.extensions.auth import RetoolOperator, require_retool_operator
from nagi.extensions.clients.s3 import s3_delete_objects, s3_list_objects
from nagi.extensions.clients.turbopuffer.core import (
    delete_turbopuffer_namespace,
    list_turbopuffer_namespaces,
)
from nagi.extensions.core import utc_now
from nagi.extensions.database import enqueue_after_commit, managed_transaction
from nagi.extensions.environment import ENV_SETTINGS

logger = logging.getLogger(__name__)

internal_intelligence_ns = APIRouter(
    prefix="/intelligence",
    tags=["Internal"],
    dependencies=[Depends(require_retool_operator)],
)


@internal_intelligence_ns.get(
    "/turbopuffer/namespaces", response_model=ListTurbopufferNamespacesResponse
)
def list_namespaces(
    operator: RetoolOperator = Depends(require_retool_operator),
) -> ListTurbopufferNamespacesResponse:
    """List all turbopuffer namespaces."""
    logger.info("Listing turbopuffer namespaces", extra={"operator": operator.email})

    namespaces = list_turbopuffer_namespaces()

    return ListTurbopufferNamespacesResponse(namespaces=namespaces, count=len(namespaces))


@internal_intelligence_ns.delete(
    "/turbopuffer/namespaces", response_model=DeleteTurbopufferNamespacesResponse
)
def delete_namespaces(
    request: DeleteTurbopufferNamespacesRequest,
    operator: RetoolOperator = Depends(require_retool_operator),
) -> DeleteTurbopufferNamespacesResponse:
    """Delete all documents within the specified turbopuffer namespaces."""
    logger.info(
        "Deleting turbopuffer namespaces",
        extra={"operator": operator.email, "namespaces": request.namespaces},
    )

    deleted: list[str] = []
    failed: list[str] = []

    for namespace in request.namespaces:
        try:
            delete_turbopuffer_namespace(namespace=namespace)
            deleted.append(namespace)
        except Exception as e:
            logger.error(
                "Failed to delete namespace",
                extra={"namespace": namespace, "error": str(e)},
            )
            failed.append(namespace)

    return DeleteTurbopufferNamespacesResponse(deleted=deleted, failed=failed)


@internal_intelligence_ns.delete("/bucket/clear", response_model=ClearAdIntelligenceBucketResponse)
def clear_ad_intelligence_bucket(
    dry_run: bool = True,
    operator: RetoolOperator = Depends(require_retool_operator),
) -> ClearAdIntelligenceBucketResponse:
    """Clear the entire ad intelligence bucket. Use dry_run=true to get count without deleting."""
    bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME

    logger.info(
        "Clearing ad intelligence bucket",
        extra={"operator": operator.email, "bucket": bucket, "dry_run": dry_run},
    )

    keys = s3_list_objects(bucket=bucket)

    if dry_run:
        return ClearAdIntelligenceBucketResponse(deleted_count=len(keys), dry_run=True)

    deleted_count = s3_delete_objects(bucket=bucket, keys=keys)

    return ClearAdIntelligenceBucketResponse(deleted_count=deleted_count, dry_run=False)


@internal_intelligence_ns.post(
    "/workflows/brands", response_model=StartIntelligenceWorkflowResponse
)
@managed_transaction
async def start_brands_workflow(
    request: StartIntelligenceWorkflowRequest,
    operator: RetoolOperator = Depends(require_retool_operator),
) -> StartIntelligenceWorkflowResponse:
    logger.info(
        "Starting Intelligence workflow",
        extra={
            "operator": operator.email,
            "page_id_count": len(request.page_ids),
            "country_code": request.country_code,
            "limit": request.limit,
        },
    )

    enqueue_after_commit(
        lambda: start_intelligence_workflow(
            page_ids=request.page_ids,
            country_code=request.country_code,
            limit=request.limit,
        )
    )

    return StartIntelligenceWorkflowResponse(timestamp=utc_now())
