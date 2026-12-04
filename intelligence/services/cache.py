import hashlib
import json

from nagi.apps.intelligence.schemas.core import GetMetaAdsPaginatedRequest

INTELLIGENCE_ADS_PAGINATED_CACHE_KEY_PREFIX = "intelligence:ads:paginated"
INTELLIGENCE_ADS_PAGINATED_CACHE_TTL_SECONDS = 30 * 60


def build_paginated_meta_ads_cache_key(payload: GetMetaAdsPaginatedRequest) -> str:
    serialized_payload = json.dumps(
        payload.model_dump(mode="json"),
        separators=(",", ":"),
        sort_keys=True,
    )
    payload_hash = hashlib.sha256(serialized_payload.encode("utf-8")).hexdigest()
    return f"{INTELLIGENCE_ADS_PAGINATED_CACHE_KEY_PREFIX}:{payload_hash}"
