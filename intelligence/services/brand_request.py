from nagi.apps.intelligence.daos.meta import (
    create_brand_request,
    get_brand_request_by_page_id,
    increment_brand_request,
)
from nagi.apps.intelligence.models.meta import IntelligenceBrandRequest


def request_brand(page_id: str, brand_name: str) -> IntelligenceBrandRequest:
    existing_brand_request = get_brand_request_by_page_id(page_id=page_id)
    if existing_brand_request is None:
        return create_brand_request(page_id=page_id, brand_name=brand_name)

    return increment_brand_request(brand_request=existing_brand_request)
