import asyncio
import logging
import mimetypes
import tempfile
from pathlib import Path
from uuid import UUID

import aiohttp
import anyio
import filetype
from botocore.exceptions import ClientError

from nagi.apps.creative.utils.video_thumbnails import extract_representative_frame_as_image_bytes
from nagi.apps.damn.utils import prepare_image_bytes_for_embedding
from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType
from nagi.apps.intelligence.schemas.meta import AdCardMediaMetadata
from nagi.apps.intelligence.utils import (
    generate_preview_s3_key_for_card,
    generate_s3_key_for_brand_pfp,
    generate_s3_key_for_meta_ad_card,
)
from nagi.extensions.clients.s3 import async_s3_put_object
from nagi.extensions.embeddings.bedrock import (
    generate_image_embedding_from_s3,
    generate_video_embedding_from_s3,
)
from nagi.extensions.environment import ENV_SETTINGS
from nagi.extensions.exceptions import ValidationError

logger = logging.getLogger(__name__)


async def generate_image_embedding(
    s3_bucket: str,
    s3_key: str,
    ad_card_id: UUID,
) -> list[float] | None:
    """Generate embedding for image card. Returns None on failure."""
    if not s3_key:
        raise ValidationError(
            f"S3 key is missing for card {ad_card_id}",
            extra={"ad_card_id": str(ad_card_id)},
            log_level="error",
        )

    logger.info(
        "Starting image embedding generation for Meta ad card",
        extra={
            "ad_card_id": str(ad_card_id),
            "s3_bucket": s3_bucket,
            "s3_key": s3_key,
        },
    )

    try:
        # Run blocking Bedrock call in thread pool to avoid blocking the event loop
        embedding = await anyio.to_thread.run_sync(
            generate_image_embedding_from_s3,
            s3_bucket,
            s3_key,
            ENV_SETTINGS.BUCKET_OWNER,
        )

        return embedding

    except (ClientError, ValidationError) as e:
        logger.warning(
            "Failed to generate image embedding for card",
            extra={
                "ad_card_id": str(ad_card_id),
                "s3_bucket": s3_bucket,
                "s3_key": s3_key,
                "error": str(e),
            },
        )
        return None


async def generate_video_embedding(
    s3_bucket: str,
    s3_key: str,
    ad_card_id: UUID,
) -> list[float] | None:
    """Generate embedding for video card. Returns None on failure."""
    logger.info(
        "Starting video embedding generation for Meta ad card",
        extra={
            "ad_card_id": str(ad_card_id),
            "s3_bucket": s3_bucket,
            "s3_key": s3_key,
        },
    )

    try:
        output_prefix = f"embeddings/{ad_card_id}"

        embedding = await generate_video_embedding_from_s3(
            s3_bucket=s3_bucket,
            s3_key=s3_key,
            bucket_owner=ENV_SETTINGS.BUCKET_OWNER,
            output_s3_bucket=s3_bucket,
            output_s3_prefix=output_prefix,
        )

        return embedding

    except (ClientError, TimeoutError, RuntimeError, ValidationError) as e:
        logger.warning(
            "Failed to generate video embedding for card",
            extra={
                "ad_card_id": str(ad_card_id),
                "s3_bucket": s3_bucket,
                "s3_key": s3_key,
                "error": str(e),
            },
        )
        return None


async def download_and_upload_meta_ad_media(
    media_url: str,
    ad_id: UUID,
    ad_card_id: UUID,
    creative_type: MetaAdCardCreativeType,
    preview_url: str | None = None,
) -> AdCardMediaMetadata | None:
    """Download media from URL and upload to S3. Returns None on failure."""
    bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME

    # Download original media
    download_result = await download_media_from_url(url=media_url)
    if download_result is None:
        return None
    media_bytes, content_type = download_result

    # Determine file extension and generate S3 key
    file_extension = detect_file_extension(
        url=media_url,
        content_type=content_type,
        media_bytes=media_bytes,
        creative_type=creative_type,
    )
    s3_key = generate_s3_key_for_meta_ad_card(
        ad_id=ad_id, card_id=ad_card_id, file_extension=file_extension
    )

    # Override useless Content-Types based on detected extension
    upload_content_type = content_type
    if content_type in ("application/octet-stream", "binary/octet-stream", ""):
        if file_extension == ".mp4":
            upload_content_type = "video/mp4"
        elif file_extension in (".jpg", ".jpeg"):
            upload_content_type = "image/jpeg"
        elif file_extension == ".png":
            upload_content_type = "image/png"

    # Upload original media
    file_size_in_kb = await upload_media_to_ad_intelligence(
        media_bytes=media_bytes,
        s3_key=s3_key,
        content_type=upload_content_type,
    )

    # Handle preview image with preprocessing
    preview_image_key: str | None = None
    preview_height: int = 0
    preview_width: int = 0

    if creative_type == MetaAdCardCreativeType.VIDEO:
        preview_s3_key = generate_preview_s3_key_for_card(ad_id=ad_id, card_id=ad_card_id)

        preview_bytes: bytes | None = None
        if preview_url:
            # Download preview from provided URL
            preview_result = await download_media_from_url(url=preview_url)
            if preview_result is not None:
                preview_bytes, _ = preview_result

        if preview_bytes is None:
            # Extract frame from video as fallback
            preview_bytes = extract_preview_from_video(video_bytes=media_bytes)

        # Preprocess the preview image (compress if needed)
        processed = prepare_image_bytes_for_embedding(preview_bytes)
        preview_height = processed.final_height
        preview_width = processed.final_width

        thumbnail_bytes = (
            processed.processed_image_bytes if processed.processed_image_bytes else preview_bytes
        )
        await upload_media_to_ad_intelligence(
            media_bytes=thumbnail_bytes,
            s3_key=preview_s3_key,
            content_type="image/jpeg",
        )

        preview_image_key = preview_s3_key

    elif creative_type == MetaAdCardCreativeType.IMAGE:
        processed = prepare_image_bytes_for_embedding(media_bytes)
        preview_height = processed.final_height
        preview_width = processed.final_width

        if processed.processed_image_bytes is not None:
            thumbnail_key = f"{s3_key}/thumbnail"
            await upload_media_to_ad_intelligence(
                media_bytes=processed.processed_image_bytes,
                s3_key=thumbnail_key,
                content_type="image/jpeg",
            )
            preview_image_key = thumbnail_key
        else:
            preview_image_key = s3_key

    return AdCardMediaMetadata(
        ad_card_id=ad_card_id,
        s3_bucket=bucket,
        s3_key=s3_key,
        preview_image_key=preview_image_key,
        file_size_in_kb=file_size_in_kb,
        creative_type=creative_type,
        preview_height=preview_height,
        preview_width=preview_width,
        mime_type=upload_content_type,
    )


async def download_and_upload_brand_pfp(
    pfp_url: str,
    brand_id: UUID,
) -> tuple[str | None, str | None]:
    """Download brand profile picture from URL and upload to S3. Returns (None, None) on failure."""
    s3_bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME

    download_result = await download_media_from_url(url=pfp_url)
    if download_result is None:
        return None, None
    pfp_bytes, content_type = download_result

    file_extension = detect_file_extension(
        url=pfp_url,
        content_type=content_type,
        media_bytes=pfp_bytes,
    )
    s3_key = generate_s3_key_for_brand_pfp(brand_id=brand_id, file_extension=file_extension)

    await upload_media_to_ad_intelligence(
        media_bytes=pfp_bytes,
        s3_key=s3_key,
        content_type=content_type,
    )

    logger.info(
        "Uploaded brand profile picture to S3",
        extra={
            "brand_id": str(brand_id),
            "s3_bucket": s3_bucket,
            "s3_key": s3_key,
        },
    )

    return s3_bucket, s3_key


_DOWNLOAD_MAX_RETRIES = 3
_DOWNLOAD_RETRY_DELAY_SECONDS = 2


async def download_media_from_url(url: str) -> tuple[bytes, str] | None:
    """Download media from URL with retry logic. Returns None on failure."""
    if not url or not url.strip():
        raise ValidationError("Media URL cannot be empty")

    if not url.startswith(("http://", "https://")):
        raise ValidationError(f"Invalid URL scheme: {url}")

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    }

    last_error: Exception | None = None

    for attempt in range(_DOWNLOAD_MAX_RETRIES):
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=300),
                headers=headers,
            ) as session:
                async with session.get(url) as response:
                    response.raise_for_status()
                    media_bytes = await response.read()
                    content_type = response.headers.get("Content-Type", "")
                    return media_bytes, content_type

        except aiohttp.ClientError as e:
            last_error = e
            if attempt < _DOWNLOAD_MAX_RETRIES - 1:
                logger.warning(
                    f"Download attempt {attempt + 1} failed, retrying: {e}",
                    extra={"url": url, "attempt": attempt + 1},
                )
                await asyncio.sleep(_DOWNLOAD_RETRY_DELAY_SECONDS * (attempt + 1))
            continue

        except Exception as e:
            logger.warning(
                f"Unexpected error downloading media from {url}: {e}",
                extra={"url": url, "error": str(e)},
            )

    logger.warning(
        f"Failed to download media after {_DOWNLOAD_MAX_RETRIES} attempts: {last_error}",
        extra={"url": url, "error": str(last_error)},
    )
    return None


async def upload_media_to_ad_intelligence(
    media_bytes: bytes,
    s3_key: str,
    content_type: str,
) -> int:
    bucket = ENV_SETTINGS.AD_INTELLIGENCE_BUCKET_NAME
    file_size_in_kb = len(media_bytes) // 1024

    await async_s3_put_object(
        bucket=bucket,
        key=s3_key,
        body=media_bytes,
        content_type=content_type or None,
    )

    return file_size_in_kb


def extract_preview_from_video(video_bytes: bytes) -> bytes:
    # Write video to temp file (required by pyav)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as temp_file:
        temp_file.write(video_bytes)
        temp_path = temp_file.name

    try:
        frame_bytes = extract_representative_frame_as_image_bytes(temp_path)
        return frame_bytes
    finally:
        Path(temp_path).unlink(missing_ok=True)


def detect_file_extension(
    url: str,
    content_type: str,
    media_bytes: bytes,
    creative_type: MetaAdCardCreativeType | None = None,
) -> str:
    clean_content_type = content_type.split(";")[0].strip().lower() if content_type else ""

    # Try to get from content type first (skip useless generic types)
    if clean_content_type and clean_content_type not in frozenset(
        {"application/octet-stream", "binary/octet-stream", "application/binary"}
    ):
        ext = mimetypes.guess_extension(type=clean_content_type)
        if ext:
            return ext

    # Magic bytes detection using filetype library
    if media_bytes:
        kind = filetype.guess(obj=media_bytes)
        if kind:
            return f".{kind.extension}"

    if clean_content_type:
        if "video" in clean_content_type:
            return ".mp4"
        elif "image" in clean_content_type:
            return ".jpg"

    if creative_type == MetaAdCardCreativeType.VIDEO:
        return ".mp4"
    elif creative_type == MetaAdCardCreativeType.IMAGE:
        return ".jpg"

    url_path = url.split("?")[0]
    path = Path(url_path)
    if path.suffix:
        return path.suffix

    return ".bin"
