import logging
import os
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from zipstream import ZipStream

from nagi.apps.intelligence.schemas.core import IntelligenceAdCardDownloadMetadata
from nagi.extensions.clients.s3 import async_s3_get_object

logger = logging.getLogger(__name__)

MAX_ADS_PER_DOWNLOAD = 500


def _sanitize_filename(filename: str) -> str:
    """Sanitize filename by replacing invalid characters and truncating if too long."""
    sanitized = re.sub(r'[/\\:*?"<>|]', "-", filename)
    if len(sanitized) > 200:
        name, ext = os.path.splitext(sanitized)
        sanitized = name[: 200 - len(ext)] + ext
    return sanitized


def _generate_unique_filename(base_name: str, used_names: set[str]) -> str:
    """Generate a unique filename by appending a counter if the name already exists."""
    sanitized = _sanitize_filename(base_name)
    if sanitized not in used_names:
        used_names.add(sanitized)
        return sanitized

    name_without_ext, ext = os.path.splitext(sanitized)
    counter = 1
    while True:
        unique_name = f"{name_without_ext}-{counter}{ext}"
        if unique_name not in used_names:
            used_names.add(unique_name)
            return unique_name
        counter += 1


def _get_extension_from_s3_key(s3_key: str) -> str:
    """Extract file extension from S3 key."""
    _, ext = os.path.splitext(s3_key)
    return ext if ext else ""


async def stream_ads_as_zip(
    ad_cards: list[IntelligenceAdCardDownloadMetadata],
) -> AsyncIterator[bytes]:
    """Stream ad card files as a ZIP archive.

    ZIP structure: brand_name/ad_id/card_index.ext
    """
    logger.info(
        "Starting ZIP stream generation for ads",
        extra={"ad_card_count": len(ad_cards)},
    )

    zipstream = ZipStream()
    # Track card index per ad to create numbered filenames (1.jpg, 2.mp4, etc.)
    ad_card_counters: dict[str, int] = {}

    for card in ad_cards:
        if not card.s3_bucket or not card.s3_key:
            logger.warning(
                "Ad card missing S3 data",
                extra={"card_id": str(card.id)},
            )
            continue

        # Build path: brand_name/ad_id/card_index.ext
        brand_folder = _sanitize_filename(card.brand_name)
        ad_folder = _sanitize_filename(card.ad_id)

        # Get next card index for this ad
        ad_key = f"{brand_folder}/{ad_folder}"
        card_index = ad_card_counters.get(ad_key, 0) + 1
        ad_card_counters[ad_key] = card_index

        ext = _get_extension_from_s3_key(card.s3_key)
        filename = f"{card_index}{ext}"
        file_path_in_zip = f"{brand_folder}/{ad_folder}/{filename}"

        try:
            file_content = await async_s3_get_object(
                bucket=card.s3_bucket,
                key=card.s3_key,
            )

            zipstream.add(file_content, arcname=file_path_in_zip)

        except Exception as e:
            logger.error(
                "Failed to download ad card from S3",
                extra={
                    "card_id": str(card.id),
                    "s3_bucket": card.s3_bucket,
                    "s3_key": card.s3_key,
                    "error": str(e),
                },
            )
            raise

    for chunk in zipstream.finalize():
        yield chunk


def generate_zip_filename() -> str:
    """Generate a timestamped filename for the ads ZIP download."""
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"melius-ads-{timestamp}.zip"
