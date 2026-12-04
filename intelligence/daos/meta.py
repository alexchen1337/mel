from datetime import datetime
from typing import Any
from uuid import UUID

from sqlakeyset import Page, Paging, select_page
from sqlalchemy import (
    ColumnElement,
    any_,
    case,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import array, insert
from sqlalchemy.orm.strategy_options import _AbstractLoad

from nagi.apps.intelligence.daos.meta_query_builder import (
    IntelligenceQueryBuilder,
    MetaBrandQueryBuilder,
)
from nagi.apps.intelligence.enums.core import (
    AdCardMediaProcessingStep,
    AdPlatformType,
    BrandNiche,
    MetaAdCardCreativeType,
    MetaAdCtaButtonText,
    MetaPlatformType,
)
from nagi.apps.intelligence.models.meta import (
    IntelligenceAdPartnerBrandMapping,
    IntelligenceBoard,
    IntelligenceBoardAdMapping,
    IntelligenceBoardBrandMapping,
    IntelligenceBrandRequest,
    IntelligenceMetaAd,
    IntelligenceMetaAdCard,
    MetaBrand,
)
from nagi.apps.intelligence.schemas.core import (
    IntelligenceAdCardDownloadMetadata,
)
from nagi.apps.transcription.enums.core import TranscriptionEntity
from nagi.apps.transcription.models import Transcription
from nagi.extensions.core import utc_now
from nagi.extensions.database import db


def create_intelligence_meta_brand(
    page_id: str,
    page_name: str,
    facebook_profile_uri: str,
    category: str | None = None,
    facebook_like_count: int | None = None,
    instagram_username: str | None = None,
    instagram_follower_count: int | None = None,
    profile_picture_s3_bucket: str | None = None,
    profile_picture_s3_key: str | None = None,
) -> MetaBrand:
    brand = MetaBrand(
        page_id=page_id,
        page_name=page_name,
        facebook_profile_uri=facebook_profile_uri,
        category=category,
        facebook_like_count=facebook_like_count,
        instagram_username=instagram_username,
        instagram_follower_count=instagram_follower_count,
        profile_picture_s3_bucket=profile_picture_s3_bucket,
        profile_picture_s3_key=profile_picture_s3_key,
    )
    db.session.add(brand)
    return brand


def update_intelligence_meta_brand(
    brand: MetaBrand,
    facebook_profile_uri: str | None = None,
    category: str | None = None,
    facebook_like_count: int | None = None,
    instagram_username: str | None = None,
    instagram_follower_count: int | None = None,
    profile_picture_s3_bucket: str | None = None,
    profile_picture_s3_key: str | None = None,
) -> MetaBrand:
    if facebook_profile_uri is not None:
        brand.facebook_profile_uri = facebook_profile_uri
    if category is not None:
        brand.category = category
    if facebook_like_count is not None:
        brand.facebook_like_count = facebook_like_count
    if instagram_username is not None:
        brand.instagram_username = instagram_username
    if instagram_follower_count is not None:
        brand.instagram_follower_count = instagram_follower_count
    if profile_picture_s3_bucket is not None:
        brand.profile_picture_s3_bucket = profile_picture_s3_bucket
    if profile_picture_s3_key is not None:
        brand.profile_picture_s3_key = profile_picture_s3_key
    return brand


def create_intelligence_meta_ad(
    meta_brand_id: UUID,
    ad_id: str,
    start_date: datetime,
    is_active: bool,
    platforms: list[MetaPlatformType],
    end_date: datetime | None = None,
    collation_id: str | None = None,
    additional_metadata: list[dict[Any, Any]] | None = None,
) -> IntelligenceMetaAd:
    ad = IntelligenceMetaAd(
        meta_brand_id=meta_brand_id,
        ad_id=ad_id,
        start_date=start_date,
        end_date=end_date,
        is_active=is_active,
        platforms=platforms,
        collation_id=collation_id,
        additional_metadata=additional_metadata,
    )
    db.session.add(ad)
    return ad


def update_intelligence_meta_ad(
    ad: IntelligenceMetaAd,
    end_date: datetime | None = None,
    is_active: bool | None = None,
    platforms: list[MetaPlatformType] | None = None,
) -> IntelligenceMetaAd:
    if end_date is not None:
        ad.end_date = end_date
    if is_active is not None:
        ad.is_active = is_active
    if platforms is not None:
        ad.platforms = platforms
    return ad


def get_meta_brand_by_page_id(page_id: str) -> MetaBrand | None:
    query = select(MetaBrand).where(MetaBrand.page_id == page_id)
    return db.session.execute(query).scalar_one_or_none()


def get_existing_meta_brand_page_ids(page_ids: list[str]) -> set[str]:
    if not page_ids:
        return set()

    query = select(MetaBrand.page_id).where(MetaBrand.page_id.in_(page_ids))
    return set(db.session.execute(query).scalars().all())


def get_brand_request_by_page_id(page_id: str) -> IntelligenceBrandRequest | None:
    query = select(IntelligenceBrandRequest).where(IntelligenceBrandRequest.page_id == page_id)
    return db.session.execute(query).scalar_one_or_none()


def create_brand_request(page_id: str, brand_name: str) -> IntelligenceBrandRequest:
    brand_request = IntelligenceBrandRequest(
        page_id=page_id,
        brand_name=brand_name,
        request_count=1,
    )
    db.session.add(brand_request)
    return brand_request


def increment_brand_request(
    brand_request: IntelligenceBrandRequest,
) -> IntelligenceBrandRequest:
    brand_request.request_count += 1
    return brand_request


def get_meta_ad_by_ad_id(ad_id: str) -> IntelligenceMetaAd | None:
    query = select(IntelligenceMetaAd).where(IntelligenceMetaAd.ad_id == ad_id)
    return db.session.execute(query).scalar_one_or_none()


def get_meta_ad_by_collation_id(
    collation_id: str, meta_brand_id: UUID
) -> IntelligenceMetaAd | None:
    query = select(IntelligenceMetaAd).where(
        IntelligenceMetaAd.collation_id == collation_id,
        IntelligenceMetaAd.meta_brand_id == meta_brand_id,
    )
    return db.session.execute(query).scalar_one_or_none()


def create_intelligence_meta_ad_card(
    meta_brand_id: UUID,
    meta_ad_id: UUID,
    creative_type: MetaAdCardCreativeType,
    body_copy: str,
    cta_copy: str,
    cta_link_url: str,
    s3_bucket: str,
    s3_key: str,
    file_size_in_kb: int,
    preview_image_key: str | None = None,
    s3_upload_id: str | None = None,
) -> IntelligenceMetaAdCard:
    card = IntelligenceMetaAdCard(
        meta_brand_id=meta_brand_id,
        meta_ad_id=meta_ad_id,
        creative_type=creative_type,
        body_copy=body_copy,
        cta_copy=cta_copy,
        cta_link_url=cta_link_url,
        s3_bucket=s3_bucket,
        s3_key=s3_key,
        file_size_in_kb=file_size_in_kb,
        preview_image_key=preview_image_key,
        s3_upload_id=s3_upload_id,
    )
    db.session.add(card)
    return card


def get_meta_ads_page(
    page_size: int = 20,
    bookmark: str | None = None,
    brand_ids: list[UUID] | None = None,
    excluded_brand_ids: list[UUID] | None = None,
    platforms: list[MetaPlatformType] | None = None,
    creative_type: MetaAdCardCreativeType | None = None,
    is_carousel: bool | None = None,
    cta_button_texts: list[MetaAdCtaButtonText] | None = None,
    niches: list[BrandNiche] | None = None,
    start_after: datetime | None = None,
    start_before: datetime | None = None,
    is_active: bool | None = None,
    active_duration_min_days: int | None = None,
    active_duration_max_days: int | None = None,
    search_query: str | None = None,
    sort_desc: bool = True,
    ad_ids: list[UUID] | None = None,
) -> Page[Any]:
    # For search queries, check if any ads exist before building query
    earliest_ad_date: datetime | None = None
    if search_query:
        earliest_ad_date = get_earliest_meta_ad_start_date()
        if earliest_ad_date is None:
            # No ads in database, return empty results immediately
            empty_paging: Paging[Any] = Paging(
                rows=[],
                per_page=page_size,
                backwards=False,
                current_place=None,
                places=[],
            )
            return Page([], paging=empty_paging)

    builder = IntelligenceQueryBuilder()
    query = builder.build_query(
        brand_ids=brand_ids,
        excluded_brand_ids=excluded_brand_ids,
        platforms=platforms,
        creative_type=creative_type,
        is_carousel=is_carousel,
        cta_button_texts=cta_button_texts,
        niches=niches,
        start_after=start_after,
        start_before=start_before,
        is_active=is_active,
        active_duration_min_days=active_duration_min_days,
        active_duration_max_days=active_duration_max_days,
        search_query=search_query,
        earliest_ad_date=earliest_ad_date,
        sort_desc=sort_desc,
        ad_ids=ad_ids,
    )

    raw_page: Page[Any] = select_page(
        s=db.session,
        selectable=query,
        per_page=page_size,
        page=bookmark,
    )

    ads = [row[0] for row in raw_page]

    return Page(ads, paging=raw_page.paging)


def get_intelligence_meta_ad_by_id(ad_id: UUID) -> IntelligenceMetaAd | None:
    query = select(IntelligenceMetaAd).where(IntelligenceMetaAd.id == ad_id)
    return db.session.execute(query).scalar_one_or_none()


def get_transcription_ids_for_intelligence_ad_ids(*, ad_ids: list[UUID]) -> dict[UUID, UUID]:
    if not ad_ids:
        return {}

    query = select(
        Transcription.entity_id,
        Transcription.id,
    ).where(
        Transcription.entity_type == TranscriptionEntity.INTELLIGENCE_AD,
        Transcription.entity_id.in_(ad_ids),
    )
    rows = db.session.execute(query).all()
    return {row.entity_id: row.id for row in rows}


def get_transcription_id_for_intelligence_ad(*, ad_id: UUID) -> UUID | None:
    return get_transcription_ids_for_intelligence_ad_ids(ad_ids=[ad_id]).get(ad_id)


def get_meta_brand_by_id(id: UUID) -> MetaBrand | None:
    query = select(MetaBrand).where(MetaBrand.id == id)
    return db.session.execute(query).scalar_one_or_none()


def get_processed_ad_count_for_brand(brand_id: UUID) -> int:
    """Count ads for a brand that have at least one processed card. Includes partner ads."""
    processed_cards_check = exists(
        select(IntelligenceMetaAdCard.id)
        .where(IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
        .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
        .correlate(IntelligenceMetaAd)
    )

    owned_condition = IntelligenceMetaAd.meta_brand_id == brand_id

    partner_condition = exists(
        select(IntelligenceAdPartnerBrandMapping.id)
        .where(IntelligenceAdPartnerBrandMapping.meta_ad_id == IntelligenceMetaAd.id)
        .where(IntelligenceAdPartnerBrandMapping.partner_brand_id == brand_id)
        .correlate(IntelligenceMetaAd)
    )
    brand_filter = or_(owned_condition, partner_condition)

    query = (
        select(func.count(IntelligenceMetaAd.id)).where(brand_filter).where(processed_cards_check)
    )
    return db.session.execute(query).scalar() or 0


def get_meta_ad_card_by_id(card_id: UUID) -> IntelligenceMetaAdCard | None:
    query = select(IntelligenceMetaAdCard).where(IntelligenceMetaAdCard.id == card_id)
    return db.session.execute(query).scalar_one_or_none()


def get_primary_ad_card_for_ad(*, ad_id: UUID) -> IntelligenceMetaAdCard | None:
    query = (
        select(IntelligenceMetaAdCard)
        .where(IntelligenceMetaAdCard.meta_ad_id == ad_id)
        .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
        .order_by(
            case(
                (
                    IntelligenceMetaAdCard.media_processing_status
                    == AdCardMediaProcessingStep.MEDIA_ANALYSIS_COMPLETE,
                    0,
                ),
                else_=1,
            ),
            IntelligenceMetaAdCard.created_at.desc(),
        )
        .limit(1)
    )
    return db.session.execute(query).scalar_one_or_none()


def get_meta_ad_cards_by_ids(
    card_ids: list[UUID],
    load_options: list[_AbstractLoad] | None = None,
    additional_conditions: list[ColumnElement] | None = None,
) -> list[IntelligenceMetaAdCard]:
    query = select(IntelligenceMetaAdCard).where(IntelligenceMetaAdCard.id.in_(card_ids))

    if additional_conditions:
        query = query.where(*additional_conditions)

    if load_options:
        query = query.options(*load_options)

    return list(db.session.execute(query).scalars().all())


def get_earliest_meta_ad_start_date() -> datetime | None:
    """Get the earliest start date of any ad in the database."""
    query = select(func.min(IntelligenceMetaAd.start_date))
    return db.session.execute(query).scalar()


def update_meta_ad_card_media_fields(
    ad_card_id: UUID,
    s3_bucket: str | None = None,
    s3_key: str | None = None,
    preview_image_key: str | None = None,
    file_size_in_kb: int | None = None,
    media_processing_status: AdCardMediaProcessingStep | None = None,
    preview_height: int | None = None,
    preview_width: int | None = None,
    mime_type: str | None = None,
) -> None:
    values: dict[str, Any] = {}
    if s3_bucket is not None:
        values["s3_bucket"] = s3_bucket
    if s3_key is not None:
        values["s3_key"] = s3_key
    if preview_image_key is not None:
        values["preview_image_key"] = preview_image_key
    if file_size_in_kb is not None:
        values["file_size_in_kb"] = file_size_in_kb
    if media_processing_status is not None:
        values["media_processing_status"] = media_processing_status
    if preview_height is not None:
        values["preview_height"] = preview_height
    if preview_width is not None:
        values["preview_width"] = preview_width
    if mime_type is not None:
        values["mime_type"] = mime_type

    if not values:
        return None

    db.session.execute(
        update(IntelligenceMetaAdCard).where(IntelligenceMetaAdCard.id == ad_card_id).values(values)
    )

    return None


def update_meta_ad_cards_media_processing_status(
    card_ids: list[UUID],
    media_processing_status: AdCardMediaProcessingStep,
) -> None:
    if not card_ids:
        return

    db.session.execute(
        update(IntelligenceMetaAdCard)
        .where(IntelligenceMetaAdCard.id == any_(array(card_ids)))
        .values(
            media_processing_status=media_processing_status,
        )
    )


def get_intelligence_boards_by_workspace_id(workspace_id: UUID) -> list[IntelligenceBoard]:
    return get_intelligence_boards_by_workspace_ids(workspace_ids=[workspace_id])


def get_intelligence_boards_by_workspace_ids(workspace_ids: list[UUID]) -> list[IntelligenceBoard]:
    if not workspace_ids:
        return []

    query = select(IntelligenceBoard).where(IntelligenceBoard.workspace_id.in_(workspace_ids))
    return list(db.session.execute(query).scalars().all())


def get_intelligence_boards_by_ids(
    board_ids: list[UUID], workspace_id: UUID
) -> list[IntelligenceBoard]:
    return get_intelligence_boards_by_ids_and_workspace_ids(
        board_ids=board_ids,
        workspace_ids=[workspace_id],
    )


def get_intelligence_boards_by_ids_and_workspace_ids(
    board_ids: list[UUID],
    workspace_ids: list[UUID],
) -> list[IntelligenceBoard]:
    if not board_ids:
        return []

    if not workspace_ids:
        return []

    query = select(IntelligenceBoard).where(
        IntelligenceBoard.id.in_(board_ids),
        IntelligenceBoard.workspace_id.in_(workspace_ids),
    )
    return list(db.session.execute(query).scalars().all())


def assign_brand_to_boards(meta_brand_id: UUID, boards: list[IntelligenceBoard]) -> None:
    brand = get_meta_brand_by_id(id=meta_brand_id)
    if not brand:
        return

    if not boards:
        brand.boards = []
    else:
        brand.boards = boards

    db.session.flush()


def assign_ads_to_boards(meta_ad_ids: list[UUID], boards: list[IntelligenceBoard]) -> None:
    if not boards or not meta_ad_ids:
        return

    board_ids = [board.id for board in boards]

    existing_mappings = set(
        db.session.execute(
            select(
                IntelligenceBoardAdMapping.ad_id,
                IntelligenceBoardAdMapping.board_id,
            ).where(
                IntelligenceBoardAdMapping.ad_id.in_(meta_ad_ids),
                IntelligenceBoardAdMapping.board_id.in_(board_ids),
            )
        ).all()
    )

    new_mappings = [
        IntelligenceBoardAdMapping(
            board_id=board.id,
            ad_id=ad_id,
            platform=AdPlatformType.META,
        )
        for ad_id in meta_ad_ids
        for board in boards
        if (ad_id, board.id) not in existing_mappings
    ]

    if new_mappings:
        db.session.add_all(new_mappings)
        db.session.flush()


def create_intelligence_board(
    workspace_id: UUID,
    name: str,
    description: str | None = None,
    meta_brand_ids: list[UUID] | None = None,
) -> IntelligenceBoard:
    board = IntelligenceBoard(workspace_id=workspace_id, name=name, description=description or "")
    db.session.add(board)
    db.session.flush()

    if meta_brand_ids:
        brands = get_meta_brands_by_ids(brand_ids=meta_brand_ids)
        board.brands = brands

    db.session.flush()
    return board


def get_meta_brands_by_ids(brand_ids: list[UUID]) -> list[MetaBrand]:
    query = select(MetaBrand).where(MetaBrand.id.in_(brand_ids))
    return list(db.session.execute(query).scalars().all())


def get_intelligence_meta_ads_by_ids(ad_ids: list[UUID]) -> list[IntelligenceMetaAd]:
    query = select(IntelligenceMetaAd).where(IntelligenceMetaAd.id.in_(ad_ids))
    return list(db.session.execute(query).scalars().all())


def get_intelligence_board_by_id(board_id: UUID, workspace_id: UUID) -> IntelligenceBoard | None:
    return get_intelligence_board_by_id_and_workspace_ids(
        board_id=board_id,
        workspace_ids=[workspace_id],
    )


def get_intelligence_board_by_id_and_workspace_ids(
    board_id: UUID,
    workspace_ids: list[UUID],
) -> IntelligenceBoard | None:
    if not workspace_ids:
        return None

    query = select(IntelligenceBoard).where(
        IntelligenceBoard.id == board_id,
        IntelligenceBoard.workspace_id.in_(workspace_ids),
    )
    return db.session.execute(query).scalar_one_or_none()


def get_intelligence_board_by_id_only(board_id: UUID) -> IntelligenceBoard | None:
    query = select(IntelligenceBoard).where(IntelligenceBoard.id == board_id)
    return db.session.execute(query).scalar_one_or_none()


def get_intelligence_ad_ids_by_board_id(board_id: UUID) -> list[UUID]:
    return list(
        db.session.execute(
            select(IntelligenceBoardAdMapping.ad_id).where(
                IntelligenceBoardAdMapping.board_id == board_id
            )
        )
        .scalars()
        .all()
    )


def get_intelligence_brand_ids_by_board_id(board_id: UUID) -> list[UUID]:
    return list(
        db.session.execute(
            select(IntelligenceBoardBrandMapping.meta_brand_id).where(
                IntelligenceBoardBrandMapping.board_id == board_id
            )
        )
        .scalars()
        .all()
    )


def get_all_ad_ids_for_board_id(board_id: UUID) -> list[UUID]:
    """Get all ad IDs for a board, including only direct mappings."""
    return list(
        db.session.execute(
            select(IntelligenceBoardAdMapping.ad_id).where(
                IntelligenceBoardAdMapping.board_id == board_id
            )
        )
        .scalars()
        .all()
    )


def delete_intelligence_board_ad_mappings(board_id: UUID) -> None:
    db.session.execute(
        delete(IntelligenceBoardAdMapping).where(  # nosemgrep:no-db-session-delete
            IntelligenceBoardAdMapping.board_id == board_id,
        )
    )


def remove_ads_from_board(board_id: UUID, ad_ids: list[UUID]) -> None:
    if not ad_ids:
        return

    db.session.execute(
        delete(IntelligenceBoardAdMapping).where(  # nosemgrep:no-db-session-delete
            IntelligenceBoardAdMapping.board_id == board_id,
            IntelligenceBoardAdMapping.ad_id.in_(ad_ids),
        )
    )


def update_intelligence_board(
    board: IntelligenceBoard,
    name: str | None = None,
    description: str | None = None,
    meta_brand_ids: list[UUID] | None = None,
    ad_ids: list[UUID] | None = None,
) -> IntelligenceBoard:
    if name is not None:
        board.name = name

    if description is not None:
        board.description = description

    if meta_brand_ids is not None:
        brands = get_meta_brands_by_ids(brand_ids=meta_brand_ids)
        board.brands = brands

    if ad_ids is not None:
        delete_intelligence_board_ad_mappings(board_id=board.id)

        if ad_ids:
            mappings = [
                IntelligenceBoardAdMapping(
                    board_id=board.id,
                    ad_id=ad_id,
                    # For now this is hardcoded, but eventually we should allow different platforms
                    platform=AdPlatformType.META,
                )
                for ad_id in ad_ids
            ]
            db.session.add_all(mappings)

    db.session.flush()
    return board


def delete_intelligence_boards(board_ids: list[UUID], workspace_id: UUID) -> None:
    delete_intelligence_boards_in_workspace_ids(
        board_ids=board_ids,
        workspace_ids=[workspace_id],
    )


def delete_intelligence_boards_in_workspace_ids(
    board_ids: list[UUID],
    workspace_ids: list[UUID],
) -> None:
    boards = get_intelligence_boards_by_ids_and_workspace_ids(
        board_ids=board_ids,
        workspace_ids=workspace_ids,
    )
    if not boards:
        return

    board_ids_to_delete: list[UUID] = [board.id for board in boards]

    db.session.execute(
        delete(IntelligenceBoard).where(  # nosemgrep:no-db-session-delete
            IntelligenceBoard.id.in_(board_ids_to_delete),
            IntelligenceBoard.workspace_id.in_(workspace_ids),
        )
    )


def get_meta_brands_page(
    page_size: int = 20,
    bookmark: str | None = None,
    search_query: str | None = None,
    sort_by: str = "number_of_ads",
    sort_desc: bool = True,
) -> Page[Any]:
    builder = MetaBrandQueryBuilder()
    query = builder.build_query(
        search_query=search_query,
        sort_by=sort_by,
        sort_desc=sort_desc,
    )

    raw_page: Page[Any] = select_page(
        s=db.session,
        selectable=query,
        per_page=page_size,
        page=bookmark,
    )

    brands = []
    for row in raw_page:
        brand = row[0]
        ad_count = row[1]
        brand.number_of_ads = ad_count
        brands.append(brand)

    return Page(brands, paging=raw_page.paging)


def mark_unseen_active_ads_inactive(brand_id: UUID, seen_native_ad_ids: list[str]) -> int:
    now = utc_now()
    result = db.session.execute(
        update(IntelligenceMetaAd)
        .where(
            IntelligenceMetaAd.meta_brand_id == brand_id,
            IntelligenceMetaAd.is_active.is_(True),
            IntelligenceMetaAd.ad_id.notin_(seen_native_ad_ids),
        )
        .values(is_active=False, end_date=now)
    )
    return result.rowcount  # type: ignore[attr-defined]


def assign_partner_brand_to_ad(meta_ad_id: UUID, partner_brand_id: UUID) -> None:
    stmt = (
        insert(IntelligenceAdPartnerBrandMapping)
        .values(
            meta_ad_id=meta_ad_id,
            partner_brand_id=partner_brand_id,
        )
        .on_conflict_do_nothing(constraint="uq_ad_partner_brand_mapping")
    )
    db.session.execute(stmt)


def get_intelligence_ad_cards_for_download(
    ad_ids: list[UUID],
) -> list[IntelligenceAdCardDownloadMetadata]:
    query = (
        select(
            IntelligenceMetaAdCard.id,
            IntelligenceMetaAd.ad_id,
            MetaBrand.page_name.label("brand_name"),
            IntelligenceMetaAdCard.s3_bucket,
            IntelligenceMetaAdCard.s3_key,
            IntelligenceMetaAdCard.mime_type,
            IntelligenceMetaAdCard.creative_type,
        )
        .join(IntelligenceMetaAd, IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
        .join(MetaBrand, IntelligenceMetaAdCard.meta_brand_id == MetaBrand.id)
        .where(
            IntelligenceMetaAdCard.meta_ad_id.in_(ad_ids),
            IntelligenceMetaAdCard.media_processing_status.isnot(None),
        )
    )

    rows = db.session.execute(query).all()

    return [IntelligenceAdCardDownloadMetadata.model_validate(row) for row in rows]
