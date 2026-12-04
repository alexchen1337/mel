import asyncio
import logging
from uuid import UUID, uuid4

from nagi.apps.intelligence.daos.meta import (
    assign_partner_brand_to_ad,
    create_intelligence_meta_ad,
    create_intelligence_meta_ad_card,
    create_intelligence_meta_brand,
    get_meta_ad_by_ad_id,
    get_meta_ad_by_collation_id,
    get_meta_brand_by_id,
    get_meta_brand_by_page_id,
    update_intelligence_meta_ad,
    update_intelligence_meta_brand,
)
from nagi.apps.intelligence.enums.core import SearchAPISource
from nagi.apps.intelligence.models.meta import IntelligenceMetaAd
from nagi.apps.intelligence.schemas.extraction import ParsedSearchAPIMetaAdData
from nagi.apps.intelligence.schemas.meta import MetaAdCardSchema, SearchAPIPageInfoInput
from nagi.apps.intelligence.schemas.workflows import (
    ParseAndUpsertAdCardsResult,
    UpdatePartnerBrandActivityInput,
)
from nagi.apps.intelligence.services.meta_media import download_and_upload_brand_pfp
from nagi.apps.intelligence.services.searchapi_extraction import (
    parse_searchapi_meta_ad_card_data,
    parse_searchapi_meta_ad_data,
    parse_searchapi_page_info_brand_data,
    parse_searchapi_page_search_brand_data,
)
from nagi.extensions.clients.searchapi.core import SearchAPIClient
from nagi.extensions.database import db, managed_session
from nagi.extensions.environment import ENV_SETTINGS
from nagi.extensions.exceptions import ValidationError

logger = logging.getLogger(__name__)


async def process_brand_from_searchapi(
    page_info: dict,
    source: SearchAPISource = SearchAPISource.PAGE_INFO,
) -> UUID:
    """
    Parse and upsert brand from SearchAPI page data.

    Returns brand_id.
    """
    if not page_info:
        raise ValueError("No page info provided")

    if source == SearchAPISource.PAGE_INFO:
        brand_data = parse_searchapi_page_info_brand_data(page_info)
    else:
        brand_data = parse_searchapi_page_search_brand_data(page_info)

    logger.info("Processing brand from SearchAPI", extra={"page_id": brand_data.page_id})

    existing_brand = get_meta_brand_by_page_id(page_id=brand_data.page_id)

    if existing_brand:
        brand = update_intelligence_meta_brand(
            brand=existing_brand,
            facebook_profile_uri=brand_data.facebook_profile_uri,
            category=brand_data.category,
            facebook_like_count=brand_data.facebook_like_count,
            instagram_username=brand_data.instagram_username,
            instagram_follower_count=brand_data.instagram_follower_count,
        )
    else:
        brand = create_intelligence_meta_brand(
            page_id=brand_data.page_id,
            page_name=brand_data.page_name,
            facebook_profile_uri=brand_data.facebook_profile_uri,
            category=brand_data.category,
            facebook_like_count=brand_data.facebook_like_count,
            instagram_username=brand_data.instagram_username,
            instagram_follower_count=brand_data.instagram_follower_count,
            profile_picture_s3_bucket=None,
            profile_picture_s3_key=None,
        )

    db.session.flush()

    # Download PFP if brand doesn't have one and URL is available
    if not brand.profile_picture_s3_key and brand_data.facebook_profile_photo_url:
        pfp_bucket, pfp_key = await download_and_upload_brand_pfp(
            pfp_url=brand_data.facebook_profile_photo_url,
            brand_id=brand.id,
        )
        if pfp_bucket and pfp_key:
            brand = update_intelligence_meta_brand(
                brand=brand,
                profile_picture_s3_bucket=pfp_bucket,
                profile_picture_s3_key=pfp_key,
            )

    db.session.flush()
    return brand.id


def process_ad_cards_from_searchapi(
    brand_id: UUID,
    page_id: str,
    ad_raw_data: dict,
) -> ParseAndUpsertAdCardsResult:
    """Process ad and cards from SearchAPI ad data."""
    parsed_ad_data: ParsedSearchAPIMetaAdData = parse_searchapi_meta_ad_data(
        ad_data=ad_raw_data, brand_id=brand_id
    )

    # Check for exact ad_id match first
    existing_ad: IntelligenceMetaAd | None = get_meta_ad_by_ad_id(ad_id=parsed_ad_data.ad_id)
    if existing_ad:
        _handle_existing_ad(
            existing_ad=existing_ad,
            parsed_ad_data=parsed_ad_data,
        )
        _upsert_additional_metadata(
            existing_ad=existing_ad,
            ad_raw_data=ad_raw_data,
        )
        partner_brand_update = _handle_partner_brand(
            meta_ad_id=existing_ad.id,
            ad_raw_data=ad_raw_data,
        )
        return ParseAndUpsertAdCardsResult(
            intelligence_meta_ad_id=existing_ad.id,
            ad_cards=[],
            skipped=True,
            partner_brand_update=partner_brand_update,
        )

    # Check for collation_id match (different variation of same ad)
    if parsed_ad_data.collation_id:
        existing_collation_ad = get_meta_ad_by_collation_id(
            collation_id=parsed_ad_data.collation_id,
            meta_brand_id=brand_id,
        )
        if existing_collation_ad:
            _upsert_additional_metadata(
                existing_ad=existing_collation_ad,
                ad_raw_data=ad_raw_data,
            )
            partner_brand_update = _handle_partner_brand(
                meta_ad_id=existing_collation_ad.id,
                ad_raw_data=ad_raw_data,
            )
            return ParseAndUpsertAdCardsResult(
                intelligence_meta_ad_id=existing_collation_ad.id,
                ad_cards=[],
                skipped=True,
                partner_brand_update=partner_brand_update,
            )

    if parsed_ad_data.start_date is None:
        raise ValidationError(f"start_date is required for new ad {parsed_ad_data.ad_id}")

    ad = create_intelligence_meta_ad(
        meta_brand_id=brand_id,
        ad_id=parsed_ad_data.ad_id,
        start_date=parsed_ad_data.start_date,
        end_date=parsed_ad_data.end_date,
        is_active=parsed_ad_data.is_active,
        platforms=parsed_ad_data.platforms,
        collation_id=parsed_ad_data.collation_id,
        additional_metadata=[ad_raw_data],
    )

    db.session.flush()

    partner_brand_update = _handle_partner_brand(
        meta_ad_id=ad.id,
        ad_raw_data=ad_raw_data,
    )

    cards = _create_cards_for_searchapi(
        brand_id=brand_id,
        ad=ad,
        page_id=page_id,
        ad_raw_data=ad_raw_data,
        parsed_ad_data=parsed_ad_data,
    )
    return ParseAndUpsertAdCardsResult(
        intelligence_meta_ad_id=ad.id,
        ad_cards=cards,
        skipped=False,
        partner_brand_update=partner_brand_update,
    )


def _handle_existing_ad(
    existing_ad: IntelligenceMetaAd,
    parsed_ad_data: ParsedSearchAPIMetaAdData,
) -> None:
    """Handle existing ad - update ad-level metadata only, skip media processing."""
    if not parsed_ad_data.is_active and not existing_ad.is_active:
        return

    if not parsed_ad_data.is_active and existing_ad.is_active:
        update_intelligence_meta_ad(
            ad=existing_ad,
            end_date=parsed_ad_data.end_date,
            is_active=False,
        )
        return

    update_intelligence_meta_ad(
        ad=existing_ad,
        end_date=parsed_ad_data.end_date,
        is_active=parsed_ad_data.is_active,
        platforms=parsed_ad_data.platforms,
    )


def _upsert_additional_metadata(
    existing_ad: IntelligenceMetaAd,
    ad_raw_data: dict,
) -> None:
    """Append or replace collated ad's raw data in existing ad's additional_metadata."""
    ad_archive_id = ad_raw_data.get("ad_archive_id")
    if not ad_archive_id:
        return

    # Create a copy so SQLAlchemy detects the mutation
    existing_metadata = list(existing_ad.additional_metadata or [])

    # Replace existing entry with same ad_archive_id, or append if not found
    for i, item in enumerate(existing_metadata):
        if item.get("ad_archive_id") == ad_archive_id:
            existing_metadata[i] = ad_raw_data
            existing_ad.additional_metadata = existing_metadata
            return

    existing_metadata.append(ad_raw_data)
    existing_ad.additional_metadata = existing_metadata


def _create_cards_for_searchapi(
    brand_id: UUID,
    ad: IntelligenceMetaAd,
    page_id: str,
    ad_raw_data: dict,
    parsed_ad_data: ParsedSearchAPIMetaAdData,
) -> list[MetaAdCardSchema]:
    """Create card records from SearchAPI data for media processing."""
    parsed_cards = parse_searchapi_meta_ad_card_data(ad_raw_data)
    ad_cards_to_process = []

    for parsed_card in parsed_cards:
        try:
            card = create_intelligence_meta_ad_card(
                meta_brand_id=brand_id,
                meta_ad_id=ad.id,
                creative_type=parsed_card.creative_type,
                body_copy=parsed_card.body_copy,
                cta_copy=parsed_card.cta_copy,
                cta_link_url=parsed_card.cta_link_url,
                s3_bucket=ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME,
                s3_key=str(uuid4()),
                file_size_in_kb=0,
            )
            db.session.flush()

            ad_cards_to_process.append(
                MetaAdCardSchema(
                    intelligence_meta_ad_id=ad.id,
                    ad_card_id=card.id,
                    media_url=parsed_card.media_url,
                    preview_url=parsed_card.media_preview_url,
                    creative_type=parsed_card.creative_type,
                    native_meta_ad_id=parsed_ad_data.ad_id,
                    page_id=page_id,
                    start_date=ad.start_date,
                    is_active=ad.is_active,
                )
            )
        except Exception as e:
            logger.error(f"Failed to create card: {e}", exc_info=True)
            continue

    return ad_cards_to_process


def _handle_partner_brand(
    meta_ad_id: UUID, ad_raw_data: dict
) -> UpdatePartnerBrandActivityInput | None:
    """
    Returns UpdatePartnerBrandActivityInput if the partner brand
    needs to be updated and None otherwise.
    """
    snapshot = ad_raw_data.get("snapshot", {})
    branded_content = snapshot.get("branded_content")
    if not branded_content:
        return None

    # Current brand page id
    brand_page_id = ad_raw_data.get("page_id")
    # Publisher page id from snapshot
    snapshot_page_id = snapshot.get("page_id")

    # If publisher (snapshot) is different from the current brand, then publisher is the partner
    if snapshot_page_id != brand_page_id:
        partner_page_id = snapshot_page_id
        partner_page_name = snapshot.get("page_name")
        partner_page_profile_uri = snapshot.get("page_profile_uri")
    # If current brand published the ad, then partner brand info is in branded_content
    else:
        partner_page_id = branded_content.get("page_id")
        partner_page_name = branded_content.get("page_name")
        partner_page_profile_uri = branded_content.get("page_profile_uri")

    if not partner_page_id or not partner_page_name or not partner_page_profile_uri:
        logger.warning(
            f"partner_page_id, partner_page_name, and partner_page_profile_uri are required for partnered ad {meta_ad_id}"
        )
        return None

    existing_partner_brand = get_meta_brand_by_page_id(page_id=partner_page_id)
    if existing_partner_brand:
        existing_brand_id = existing_partner_brand.id
        assign_partner_brand_to_ad(meta_ad_id=meta_ad_id, partner_brand_id=existing_brand_id)
        # Return update request if brand is missing profile picture
        if not existing_partner_brand.profile_picture_s3_key:
            return UpdatePartnerBrandActivityInput(
                brand_id=existing_brand_id,
                brand_name=partner_page_name,
            )
        return None

    partner_brand = create_intelligence_meta_brand(
        page_id=partner_page_id,
        page_name=partner_page_name,
        facebook_profile_uri=partner_page_profile_uri,
    )
    db.session.flush()

    assign_partner_brand_to_ad(meta_ad_id=meta_ad_id, partner_brand_id=partner_brand.id)

    return UpdatePartnerBrandActivityInput(
        brand_id=partner_brand.id,
        brand_name=partner_page_name,
    )


async def update_partner_brand(brand_id: UUID, brand_name: str) -> None:
    try:
        with managed_session():
            brand = get_meta_brand_by_id(id=brand_id)
            if not brand:
                logger.warning("Brand not found for updating", extra={"brand_id": str(brand_id)})
                return
            brand_page_id = brand.page_id

        page_info_input = SearchAPIPageInfoInput(page_id=brand_page_id)

        # Retry with exponential backoff for transient network errors
        result = None
        max_retries = 3
        client = SearchAPIClient()
        for attempt in range(max_retries):
            try:
                result = await client.get_page_info(input_schema=page_info_input)
                break
            except Exception as e:
                if attempt == max_retries - 1:
                    raise
                wait_time = 2**attempt
                logger.warning(
                    f"SearchAPI request failed (attempt {attempt + 1}/{max_retries}), retrying in {wait_time}s: {e}"
                )
                await asyncio.sleep(wait_time)

        if result is None:
            return

        page_info = result.get("ad_library_page_info", {}).get("page_info")
        if not page_info:
            logger.warning(
                "Partner brand not found in SearchAPI page info",
                extra={"brand_id": str(brand_id), "page_id": brand_page_id},
            )
            return

        with managed_session():
            await process_brand_from_searchapi(page_info=page_info)

    except Exception as e:
        logger.warning(
            f"Failed to update partner brand: {e}",
            extra={"brand_id": str(brand_id), "brand_name": brand_name},
        )
