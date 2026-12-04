from datetime import datetime
from uuid import UUID


def get_meta_ads_namespace(year: int, quarter: int) -> str:
    if not 1 <= quarter <= 4:
        raise ValueError(f"Quarter must be 1-4, got {quarter}")
    return f"meta-ads-{year}-q{quarter}"


def get_meta_ads_namespace_from_date(date: datetime) -> str:
    year = date.year
    quarter = (date.month - 1) // 3 + 1
    return get_meta_ads_namespace(year, quarter)


def get_meta_ads_namespaces_from_date_range(
    start_after: datetime | None = None,
    start_before: datetime | None = None,
) -> list[str]:
    """Get all namespaces that span the date range. If no dates provided, returns current quarter."""
    now = datetime.now()

    # Default to current quarter if no dates provided
    if start_after is None and start_before is None:
        return [get_meta_ads_namespace_from_date(now)]

    # Use provided dates or reasonable defaults
    start = start_after or datetime(2020, 1, 1)
    end = start_before or now

    namespaces = []
    current_year = start.year
    current_quarter = (start.month - 1) // 3 + 1

    end_year = end.year
    end_quarter = (end.month - 1) // 3 + 1

    while (current_year < end_year) or (
        current_year == end_year and current_quarter <= end_quarter
    ):
        namespaces.append(get_meta_ads_namespace(year=current_year, quarter=current_quarter))

        current_quarter += 1
        if current_quarter > 4:
            current_quarter = 1
            current_year += 1

    return namespaces


def get_meta_ads_namespaces_from_date_to_current_date(start_date: datetime) -> list[str]:
    """Get all namespaces from a given start date to today."""
    return get_meta_ads_namespaces_from_date_range(
        start_after=start_date,
        start_before=datetime.now(),
    )


def generate_s3_key_for_meta_ad_card(ad_id: UUID, card_id: UUID, file_extension: str) -> str:
    """
    Generate S3 key for card media.

    Args:
        ad_id: primary key UUID of the IntelligenceMetaAd object (not to be confused with ad_id in IntelligenceMetaAd)
        card_id: UUID of the card
        file_extension: File extension including dot (e.g., ".jpg")

    Returns:
        S3 key in format: intelligence/meta/ads/{ad_id}/cards/{card_id}/original{ext}
    """
    return f"intelligence/meta/ads/{ad_id}/cards/{card_id}/original{file_extension}"


def generate_preview_s3_key_for_card(ad_id: UUID, card_id: UUID) -> str:
    """
    Generate S3 key for card preview image.

    Args:
        ad_id: primary key UUID of the IntelligenceMetaAd object
        card_id: UUID of the card

    Returns:
        S3 key in format: intelligence/meta/ads/{ad_id}/cards/{card_id}/preview.jpg
    """
    return f"intelligence/meta/ads/{ad_id}/cards/{card_id}/preview.jpg"


def generate_s3_key_for_brand_pfp(brand_id: UUID, file_extension: str) -> str:
    """
    Generate S3 key for brand profile picture.

    Args:
        brand_id: UUID of the MetaBrand
        file_extension: File extension including dot (e.g., ".jpg")

    Returns:
        S3 key in format: intelligence/meta/brand_pfps/{brand_id}/profile_picture{ext}
    """
    return f"intelligence/meta/brand_pfps/{brand_id}/profile_picture{file_extension}"
