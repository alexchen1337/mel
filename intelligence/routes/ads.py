import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from nagi.apps.intelligence.constants import INTELLIGENCE_HOMEPAGE_BLOCKED_BRAND_IDS
from nagi.apps.intelligence.daos.meta import (
    get_all_ad_ids_for_board_id,
    get_intelligence_ad_cards_for_download,
    get_intelligence_meta_ad_by_id,
    get_meta_ads_page,
    get_transcription_id_for_intelligence_ad,
    get_transcription_ids_for_intelligence_ad_ids,
)
from nagi.apps.intelligence.exceptions.core import NoAdsToDownload
from nagi.apps.intelligence.models.meta import IntelligenceMetaAd
from nagi.apps.intelligence.schemas.core import (
    DownloadIntelligenceAdsRequest,
    GetMetaAdsPaginatedRequest,
    GetMetaAdsPaginatedResponse,
    IntelligenceMetaAdSchema,
)
from nagi.apps.intelligence.services.ads_download import (
    generate_zip_filename,
    stream_ads_as_zip,
)
from nagi.apps.intelligence.services.cache import (
    INTELLIGENCE_ADS_PAGINATED_CACHE_TTL_SECONDS,
    build_paginated_meta_ads_cache_key,
)
from nagi.apps.profile.models import User
from nagi.extensions.auth import get_current_user
from nagi.extensions.clients.redis.sync_client import SyncRedisClient
from nagi.extensions.core import PaginationInfo

logger = logging.getLogger(__name__)

auth_intelligence_ads_ns = APIRouter(
    prefix="/intelligence/ads",
    tags=["intelligence", "ads"],
)


# nosemgrep: require-managed-transaction-write-routes
@auth_intelligence_ads_ns.post("/paginated", response_model=GetMetaAdsPaginatedResponse)
def paginated_meta_ads(
    payload: GetMetaAdsPaginatedRequest,
) -> GetMetaAdsPaginatedResponse:
    use_cache = payload.board_id is None
    cache_key = build_paginated_meta_ads_cache_key(payload=payload)
    if use_cache:
        cached_response = SyncRedisClient.get_str(key=cache_key)
        if cached_response is not None:
            try:
                return GetMetaAdsPaginatedResponse.model_validate_json(cached_response)
            except ValidationError:
                logger.warning(
                    "Failed to deserialize cached paginated intelligence ads response",
                    extra={"cache_key": cache_key},
                )

    # Translate board_id to ad_ids (includes only direct ad mappings)
    ad_ids: list[UUID] | None = list(payload.ad_ids) if payload.ad_ids else None
    if payload.board_id:
        board_ad_ids = get_all_ad_ids_for_board_id(board_id=payload.board_id)
        if ad_ids:
            # Merge with existing ad_ids from request
            ad_ids = list(set(ad_ids) | set(board_ad_ids))
        else:
            # Use board ad_ids (may be empty list, which is intentional)
            ad_ids = board_ad_ids

    excluded_brand_ids = (
        [UUID(brand_id) for brand_id in INTELLIGENCE_HOMEPAGE_BLOCKED_BRAND_IDS]
        if payload.is_homepage
        else None
    )

    page = get_meta_ads_page(
        page_size=payload.page_size,
        bookmark=payload.bookmark,
        brand_ids=payload.brand_ids,
        excluded_brand_ids=excluded_brand_ids,
        ad_ids=ad_ids,
        platforms=payload.platforms,
        creative_type=payload.creative_type,
        is_carousel=payload.is_carousel,
        cta_button_texts=payload.cta_button_texts,
        niches=payload.niches,
        start_after=payload.start_after,
        start_before=payload.start_before,
        is_active=payload.is_active,
        active_duration_min_days=payload.active_duration_min_days,
        active_duration_max_days=payload.active_duration_max_days,
        search_query=payload.search_query,
        sort_desc=payload.sort_desc,
    )

    ad_ids_for_transcriptions = [ad.id for ad in page]
    transcription_ids_by_ad_id = get_transcription_ids_for_intelligence_ad_ids(
        ad_ids=ad_ids_for_transcriptions
    )

    ad_schemas: list[IntelligenceMetaAdSchema] = []
    for ad in page:
        ad_schema = IntelligenceMetaAdSchema.model_validate(ad)
        ad_schema.transcription_id = transcription_ids_by_ad_id.get(ad.id)
        ad_schemas.append(ad_schema)

    response = GetMetaAdsPaginatedResponse(
        ads=ad_schemas,
        pagination=PaginationInfo(
            has_next=page.paging.has_next,
            has_previous=page.paging.has_previous,
            bookmark_next=page.paging.bookmark_next if page.paging.has_next else None,
            bookmark_previous=page.paging.bookmark_previous if page.paging.has_previous else None,
            current_page_size=len(ad_schemas),
        ),
    )

    if use_cache:
        SyncRedisClient.set_str(
            key=cache_key,
            value=response.model_dump_json(),
            ttl_seconds=INTELLIGENCE_ADS_PAGINATED_CACHE_TTL_SECONDS,
        )

    return response


@auth_intelligence_ads_ns.get("/{ad_id}", response_model=IntelligenceMetaAdSchema)
def get_meta_ad(ad_id: UUID) -> IntelligenceMetaAdSchema:
    ad: IntelligenceMetaAd | None = get_intelligence_meta_ad_by_id(ad_id=ad_id)

    if ad is None:
        raise HTTPException(status_code=404, detail="Meta ad not found")

    ad_schema = IntelligenceMetaAdSchema.model_validate(ad)
    ad_schema.transcription_id = get_transcription_id_for_intelligence_ad(ad_id=ad.id)
    return ad_schema


# nosemgrep: require-managed-transaction-write-routes
@auth_intelligence_ads_ns.post("/download")
async def download_ads(
    payload: DownloadIntelligenceAdsRequest,
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    ad_cards = get_intelligence_ad_cards_for_download(ad_ids=payload.ad_ids)

    if not ad_cards:
        raise NoAdsToDownload()

    filename = generate_zip_filename()

    return StreamingResponse(
        stream_ads_as_zip(ad_cards=ad_cards),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
