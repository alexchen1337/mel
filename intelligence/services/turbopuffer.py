import logging
from collections import defaultdict
from uuid import UUID

from nagi.apps.intelligence.schemas.turbopuffer import MetaAdCardAttributes
from nagi.apps.intelligence.utils import get_meta_ads_namespace
from nagi.extensions.clients.turbopuffer.core import upsert_vectors_to_turbopuffer
from nagi.extensions.exceptions import ValidationError

logger = logging.getLogger(__name__)


async def batch_upsert_ad_card_metadata_and_embeddings_to_turbopuffer(
    card_ids: list[UUID],
    embeddings: list[list[float]],
    attributes_list: list[MetaAdCardAttributes],
) -> None:
    if not (len(card_ids) == len(embeddings) == len(attributes_list)):
        raise ValidationError(
            f"List length mismatch: {len(card_ids)} card_ids, "
            f"{len(embeddings)} embeddings, {len(attributes_list)} attributes",
            extra={
                "card_ids_count": len(card_ids),
                "embeddings_count": len(embeddings),
                "attributes_count": len(attributes_list),
            },
            log_level="error",
        )

    if not card_ids:
        logger.warning("Empty card list provided to indexing, skipping")
        return

    valid_data = [
        (card_id, embedding, attrs)
        for card_id, embedding, attrs in zip(card_ids, embeddings, attributes_list, strict=True)
        if embedding is not None
    ]

    skipped_count = len(card_ids) - len(valid_data)
    if skipped_count > 0:
        skipped_ids = [
            str(card_id)
            for card_id, embedding in zip(card_ids, embeddings, strict=True)
            if embedding is None
        ]
        logger.warning(
            "Skipping cards with missing embeddings",
            extra={
                "skipped_count": skipped_count,
                "skipped_card_ids": skipped_ids,
            },
        )

    if not valid_data:
        logger.warning("No valid embeddings provided, skipping Turbopuffer upload")
        return

    namespace_groups: dict[str, list[tuple[UUID, list[float], MetaAdCardAttributes]]] = defaultdict(
        list
    )

    for card_id, embedding, attrs in valid_data:
        namespace = get_meta_ads_namespace(year=attrs.year, quarter=attrs.quarter)
        namespace_groups[namespace].append((card_id, embedding, attrs))

    # Upsert each namespace group
    for namespace, cards in namespace_groups.items():
        card_ids_batch, embeddings_batch, attributes_batch = zip(*cards, strict=True)

        logger.info(
            "Uploading ad card metadata to Turbopuffer",
            extra={
                "ad_card_count": len(card_ids_batch),
                "namespace": namespace,
            },
        )

        await upsert_vectors_to_turbopuffer(
            namespace=namespace,
            ids=[str(card_id) for card_id in card_ids_batch],
            vectors=list(embeddings_batch),
            attributes=list(attributes_batch),
        )
