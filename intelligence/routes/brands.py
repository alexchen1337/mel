import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from httpx import HTTPStatusError

from nagi.apps.intelligence.daos.meta import (
    get_existing_meta_brand_page_ids,
    get_meta_brand_by_id,
    get_meta_brands_page,
    get_processed_ad_count_for_brand,
)
from nagi.apps.intelligence.exceptions.core import BrandSearchFailed
from nagi.apps.intelligence.schemas.core import (
    MetaBrandWithAdCountSchema,
    PostMetaBrandsPaginatedRequest,
    PostMetaBrandsPaginatedResponse,
    PostSearchAPIMetaBrandsFindRequest,
    PostSearchAPIMetaBrandsFindResponse,
    RequestIntelligenceBrandsResponse,
    RequestIntelligenceBrandsSchema,
    SearchAPIMetaBrandSchema,
)
from nagi.apps.intelligence.schemas.meta import SearchAPIPageSearchInput
from nagi.apps.intelligence.services.searchapi_extraction import (
    parse_searchapi_page_search_brand_data,
)
from nagi.apps.intelligence.workflows.intelligence_brands import start_intelligence_workflow
from nagi.extensions.auth import get_current_user
from nagi.extensions.clients.searchapi.core import SearchAPIClient
from nagi.extensions.core import PaginationInfo
from nagi.extensions.database import enqueue_after_commit, managed_transaction
from nagi.extensions.exceptions import ValidationError

logger = logging.getLogger(__name__)

auth_intelligence_brands_ns = APIRouter(
    prefix="/intelligence/brands",
    tags=["intelligence", "brands"],
    dependencies=[Depends(get_current_user)],
)


# nosemgrep: require-managed-transaction-write-routes
@auth_intelligence_brands_ns.post("/paginated", response_model=PostMetaBrandsPaginatedResponse)
def paginated_meta_brands(
    payload: PostMetaBrandsPaginatedRequest,
) -> PostMetaBrandsPaginatedResponse:
    """Returns paginated meta brands sorted by number of ads (descending by default). Only brands with at least 1 ad are returned."""
    page = get_meta_brands_page(
        page_size=payload.page_size,
        bookmark=payload.bookmark,
        search_query=payload.search_query,
        sort_by=payload.sort_by,
        sort_desc=payload.sort_desc,
    )

    brand_schemas = [MetaBrandWithAdCountSchema.model_validate(brand) for brand in page]

    return PostMetaBrandsPaginatedResponse(
        brands=brand_schemas,
        pagination=PaginationInfo(
            has_next=page.paging.has_next,
            has_previous=page.paging.has_previous,
            bookmark_next=page.paging.bookmark_next if page.paging.has_next else None,
            bookmark_previous=page.paging.bookmark_previous if page.paging.has_previous else None,
            current_page_size=len(brand_schemas),
        ),
    )


# nosemgrep: require-managed-transaction-write-routes
@auth_intelligence_brands_ns.post(
    "/find",
    response_model=PostSearchAPIMetaBrandsFindResponse,
)
async def find_searchapi_meta_brands(
    payload: PostSearchAPIMetaBrandsFindRequest,
) -> PostSearchAPIMetaBrandsFindResponse:
    search_input = SearchAPIPageSearchInput(
        brand_name=payload.query,
    )
    try:
        result = await SearchAPIClient().search_pages(input_schema=search_input)
    except HTTPStatusError:
        raise BrandSearchFailed

    parsed_brands = []
    for page_data in result.get("page_results", []):
        try:
            parsed_brands.append(parse_searchapi_page_search_brand_data(page_data=page_data))
        except ValidationError:
            logger.warning(
                "Skipping invalid SearchAPI page search result", extra={"page_data": page_data}
            )

    existing_page_ids = get_existing_meta_brand_page_ids(
        page_ids=[brand.page_id for brand in parsed_brands],
    )
    existing_page_ids_set = set(existing_page_ids)
    brands = [
        SearchAPIMetaBrandSchema(
            page_id=brand.page_id,
            page_name=brand.page_name,
            already_tracked=brand.page_id in existing_page_ids_set,
            is_verified=brand.verification_status == "BLUE_VERIFIED",
            category=brand.category,
            facebook_profile_uri=brand.facebook_profile_uri,
            facebook_profile_photo_url=brand.facebook_profile_photo_url,
            facebook_like_count=brand.facebook_like_count,
            instagram_username=brand.instagram_username,
            instagram_follower_count=brand.instagram_follower_count,
        )
        for brand in parsed_brands
    ]

    return PostSearchAPIMetaBrandsFindResponse(
        brands=brands,
    )


@auth_intelligence_brands_ns.post("/request", response_model=RequestIntelligenceBrandsResponse)
@managed_transaction
async def create_intelligence_brand_request(
    payload: RequestIntelligenceBrandsSchema,
) -> RequestIntelligenceBrandsResponse:
    all_page_ids = [request.page_id for request in payload.requests]
    pre_existing_page_ids = get_existing_meta_brand_page_ids(page_ids=all_page_ids)

    page_ids_to_process = [
        page_id for page_id in all_page_ids if page_id not in pre_existing_page_ids
    ]

    if page_ids_to_process:
        enqueue_after_commit(
            lambda: start_intelligence_workflow(
                page_ids=page_ids_to_process,
                country_code=None,
            )
        )

    # In the future, we would add an IntelligenceBrandRequest object into the intelligence.brand_requests table
    # but for now we are just launching the intelligence work flow for each of the page ids that were sent
    # from the FE.

    return RequestIntelligenceBrandsResponse(
        queued_page_ids=page_ids_to_process,
        already_tracked_page_ids=[
            page_id for page_id in all_page_ids if page_id in pre_existing_page_ids
        ],
    )


@auth_intelligence_brands_ns.get("/{brand_id}", response_model=MetaBrandWithAdCountSchema)
def get_meta_brand(
    brand_id: UUID,
) -> MetaBrandWithAdCountSchema:
    """Get a single brand by ID with its ad count."""
    brand = get_meta_brand_by_id(id=brand_id)
    if brand is None:
        raise HTTPException(status_code=404, detail="Brand not found")

    ad_count = get_processed_ad_count_for_brand(brand_id=brand_id)

    return MetaBrandWithAdCountSchema(
        id=brand.id,
        page_id=brand.page_id,
        page_name=brand.page_name,
        facebook_profile_uri=brand.facebook_profile_uri,
        facebook_like_count=brand.facebook_like_count,
        instagram_username=brand.instagram_username,
        instagram_follower_count=brand.instagram_follower_count,
        profile_picture_presigned_url=brand.profile_picture_presigned_url,
        number_of_ads=ad_count,
    )
