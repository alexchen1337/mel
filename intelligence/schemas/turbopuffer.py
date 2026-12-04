from typing import Any

from pydantic import BaseModel

from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType


class MetaAdCardAttributes(BaseModel):
    card_id: str
    ad_id: str
    native_ad_id: str
    page_id: str
    creative_type: MetaAdCardCreativeType
    year: int
    quarter: int
    start_date: str
    is_active: bool

    def to_dict(self) -> dict[str, Any]:
        # This ensures that we input a simple dict into Turbopuffer
        # Turbopuffer requires all values to be JSON-serializable (strings, numbers, booleans)
        return {
            "card_id": self.card_id,
            "ad_id": self.ad_id,
            "native_ad_id": self.native_ad_id,
            "page_id": self.page_id,
            "creative_type": self.creative_type.value,
            "year": self.year,
            "quarter": self.quarter,
            "start_date": self.start_date,
            "is_active": self.is_active,
        }
