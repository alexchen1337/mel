import logging
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from nagi.apps.intelligence.enums.core import (
    MetaAdCardCreativeType,
    MetaAdCtaButtonText,
    MetaPlatformType,
)
from nagi.apps.intelligence.schemas.extraction import (
    ParsedSearchAPIMetaAdCardData,
    ParsedSearchAPIMetaAdData,
    ParsedSearchAPIMetaBrandData,
)
from nagi.extensions.exceptions import ValidationError

logger = logging.getLogger(__name__)

_CTA_LOOKUP: dict[str, str] = {cta.value.lower(): cta.value for cta in MetaAdCtaButtonText}


def _normalize_cta(cta_copy: str) -> str:
    """Normalize CTA to canonical enum casing. Returns original if no match."""
    return _CTA_LOOKUP.get(cta_copy.lower(), cta_copy)


def parse_searchapi_page_search_brand_data(
    page_data: dict[str, Any],
) -> ParsedSearchAPIMetaBrandData:
    """
    Extract brand information from SearchAPI Page Search response.

    This is used when we search for a brand by name to get page_id and brand info.
    """
    page_id = page_data.get("page_id")
    page_name = page_data.get("name")
    page_alias = page_data.get("page_alias")
    category = page_data.get("category")
    raw_verification_status = page_data.get("verification") or page_data.get(
        "verification_status",
    )
    verification_status: Literal["NOT_VERIFIED", "BLUE_VERIFIED"]
    normalized_verification_status = (
        str(raw_verification_status).upper() if raw_verification_status is not None else ""
    )
    if normalized_verification_status == "BLUE_VERIFIED":
        verification_status = "BLUE_VERIFIED"
    else:
        verification_status = "NOT_VERIFIED"
    image_uri = page_data.get("image_uri")
    likes = page_data.get("likes")
    ig_username = page_data.get("ig_username")
    ig_followers = page_data.get("ig_followers")

    # Validate required fields
    if not page_id:
        raise ValidationError("page_id should not be None from SearchAPI page search")
    if not page_name:
        raise ValidationError("page_name should not be None from SearchAPI page search")

    # Construct facebook_profile_uri from page_alias or page_id
    if page_alias:
        facebook_profile_uri = f"https://www.facebook.com/{page_alias}"
    else:
        facebook_profile_uri = f"https://www.facebook.com/{page_id}"

    return ParsedSearchAPIMetaBrandData(
        page_id=page_id,
        page_name=page_name,
        category=category,
        verification_status=verification_status,
        facebook_profile_uri=facebook_profile_uri,
        facebook_profile_photo_url=image_uri,
        facebook_like_count=likes,
        instagram_username=ig_username,
        instagram_follower_count=ig_followers,
    )


def parse_searchapi_page_info_brand_data(
    page_info: dict[str, Any],
) -> ParsedSearchAPIMetaBrandData:
    """Extract brand information from SearchAPI Page Info response (ad_library_page_info.page_info)."""
    page_id = page_info.get("page_id")
    page_name = page_info.get("page_name")
    page_alias = page_info.get("page_alias")
    category = page_info.get("page_category")
    raw_verification_status = page_info.get("page_verification")
    verification_status: Literal["NOT_VERIFIED", "BLUE_VERIFIED"]
    normalized_verification_status = (
        str(raw_verification_status).upper() if raw_verification_status is not None else ""
    )
    if normalized_verification_status == "BLUE_VERIFIED":
        verification_status = "BLUE_VERIFIED"
    else:
        verification_status = "NOT_VERIFIED"
    profile_photo = page_info.get("profile_photo")
    likes = page_info.get("likes")
    ig_username = page_info.get("ig_username")
    ig_followers = page_info.get("ig_followers")

    if not page_id:
        raise ValidationError("page_id should not be None from SearchAPI page info")
    if not page_name:
        raise ValidationError("page_name should not be None from SearchAPI page info")

    # page_profile_uri is provided directly by this API; fall back to construction
    facebook_profile_uri = page_info.get("page_profile_uri")
    if not facebook_profile_uri:
        if page_alias:
            facebook_profile_uri = f"https://www.facebook.com/{page_alias}"
        else:
            facebook_profile_uri = f"https://www.facebook.com/{page_id}"

    return ParsedSearchAPIMetaBrandData(
        page_id=page_id,
        page_name=page_name,
        category=category,
        verification_status=verification_status,
        facebook_profile_uri=facebook_profile_uri,
        facebook_profile_photo_url=profile_photo,
        facebook_like_count=likes,
        instagram_username=ig_username,
        instagram_follower_count=ig_followers,
    )


def parse_searchapi_meta_ad_data(
    ad_data: dict[str, Any], brand_id: UUID
) -> ParsedSearchAPIMetaAdData:
    """
    Extract ad-level metadata from SearchAPI ad data.

    SearchAPI uses ISO 8601 dates instead of Unix timestamps.
    """
    ad_id = ad_data.get("ad_archive_id", "")

    # Parse ISO 8601 dates
    start_date_str = ad_data.get("start_date")
    end_date_str = ad_data.get("end_date")

    start_date = _parse_iso_date(start_date_str) if start_date_str else None
    end_date = _parse_iso_date(end_date_str) if end_date_str else None

    is_active = ad_data.get("is_active", False)

    # Parse platforms (uppercase values in SearchAPI)
    raw_platforms = ad_data.get("publisher_platform", [])
    platforms = _map_searchapi_platforms(raw_platforms)

    # Validate required fields
    if not ad_id or not ad_id.strip():
        raise ValidationError("ad_id should not be None from SearchAPI data")
    if start_date is None:
        raise ValidationError("start_date should not be None from SearchAPI data")

    # Parse collation_id
    collation_id = ad_data.get("collation_id")

    return ParsedSearchAPIMetaAdData(
        ad_id=ad_id,
        meta_brand_id=brand_id,
        start_date=start_date,
        end_date=end_date,
        is_active=is_active,
        platforms=platforms,
        collation_id=collation_id,
    )


def parse_searchapi_meta_ad_card_data(
    ad_data: dict[str, Any],
) -> list[ParsedSearchAPIMetaAdCardData]:
    """
    Extract creative/card data from SearchAPI ad data.

    Handles three formats:
    1. Carousel ads: snapshot.cards[] array
    2. Single video ads: snapshot.videos[]
    3. Single image ads: snapshot.images[]
    """
    snapshot = ad_data.get("snapshot", {})
    cards: list[ParsedSearchAPIMetaAdCardData] = []
    ad_archive_id = ad_data.get("ad_archive_id", "unknown")

    # Get ad-level copy (needed for videos[] and images[] which don't have text data)
    body = snapshot.get("body", {})
    ad_body_copy = body.get("text", "") if isinstance(body, dict) else ""
    ad_cta_text = snapshot.get("cta_text") or ""
    ad_link_url = snapshot.get("link_url") or ""

    # Try cards array first (carousel ads - each card has its own text data)
    if snapshot.get("cards"):
        for i, card in enumerate(snapshot["cards"]):
            video_url = card.get("video_hd_url") or card.get("video_sd_url")
            creative_type = (
                MetaAdCardCreativeType.VIDEO if video_url else MetaAdCardCreativeType.IMAGE
            )
            media_url = video_url or card.get("original_image_url", "")
            media_preview_url = card.get("video_preview_image_url") or card.get("resized_image_url")

            if not media_url or not media_url.strip():
                logger.warning(
                    "Skipping SearchAPI carousel card without media URL",
                    extra={"ad_id": ad_archive_id, "card_index": i},
                )
                continue

            cards.append(
                ParsedSearchAPIMetaAdCardData(
                    creative_type=creative_type,
                    body_copy=card.get("body", ""),
                    cta_copy=_normalize_cta(card.get("cta_text", "")),
                    cta_link_url=card.get("link_url", ""),
                    media_url=media_url,
                    media_preview_url=media_preview_url,
                )
            )

    # Fallback to videos array
    elif snapshot.get("videos"):
        for i, video in enumerate(snapshot["videos"]):
            media_url = video.get("video_hd_url") or video.get("video_sd_url") or ""
            media_preview_url = video.get("video_preview_image_url")

            if not media_url or not media_url.strip():
                logger.warning(
                    "Skipping SearchAPI video without media URL",
                    extra={"ad_id": ad_archive_id, "video_index": i},
                )
                continue

            cards.append(
                ParsedSearchAPIMetaAdCardData(
                    creative_type=MetaAdCardCreativeType.VIDEO,
                    body_copy=ad_body_copy,
                    cta_copy=_normalize_cta(ad_cta_text),
                    cta_link_url=ad_link_url,
                    media_url=media_url,
                    media_preview_url=media_preview_url,
                )
            )

    # Fallback to images array
    elif snapshot.get("images"):
        for i, image in enumerate(snapshot["images"]):
            media_url = image.get("resized_image_url", "")
            media_preview_url = image.get("resized_image_url")

            if not media_url or not media_url.strip():
                logger.warning(
                    "Skipping SearchAPI image without media URL",
                    extra={"ad_id": ad_archive_id, "image_index": i},
                )
                continue

            cards.append(
                ParsedSearchAPIMetaAdCardData(
                    creative_type=MetaAdCardCreativeType.IMAGE,
                    body_copy=ad_body_copy,
                    cta_copy=_normalize_cta(ad_cta_text),
                    cta_link_url=ad_link_url,
                    media_url=media_url,
                    media_preview_url=media_preview_url,
                )
            )

    if not cards:
        logger.warning(
            "No cards extracted from SearchAPI ad",
            extra={
                "ad_id": ad_archive_id,
                "has_cards": bool(snapshot.get("cards")),
                "has_videos": bool(snapshot.get("videos")),
                "has_images": bool(snapshot.get("images")),
            },
        )

    return cards


def _parse_iso_date(date_str: str) -> datetime | None:
    """Parse ISO 8601 date string to datetime."""
    try:
        if "T" in date_str:
            return datetime.fromisoformat(date_str)
        else:
            return datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC)
    except (ValueError, TypeError):
        return None


def _map_searchapi_platforms(platforms: list[str]) -> list[MetaPlatformType]:
    """Map SearchAPI platform names to MetaPlatformType enum."""
    result = []
    for p in platforms:
        # SearchAPI returns uppercase platform names (FACEBOOK, INSTAGRAM, etc.)
        if p in MetaPlatformType.__members__:
            platform = MetaPlatformType(p)
            if platform not in result:
                result.append(platform)
    return result
