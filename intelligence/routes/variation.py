from uuid import UUID

from fastapi import APIRouter, Depends

from nagi.apps.intelligence.daos.meta import get_meta_ad_card_by_id
from nagi.apps.intelligence.enums.core import MetaAdCardCreativeType
from nagi.apps.intelligence.exceptions.core import AdCardNotFound, AdCardNotImage
from nagi.apps.intelligence.schemas.variation import (
    GenerateImageVariationRequest,
    GenerateImageVariationResponse,
)
from nagi.apps.intelligence.services.variation import create_image_variation_request
from nagi.apps.profile.models import User
from nagi.extensions.auth import get_current_user
from nagi.extensions.database import managed_transaction

auth_intelligence_variation_ns = APIRouter(
    prefix="/intelligence",
    tags=["intelligence"],
    dependencies=[Depends(get_current_user)],
)


@auth_intelligence_variation_ns.post(
    "/ads/cards/{card_id}/variations",
    response_model=GenerateImageVariationResponse,
)
@managed_transaction
async def generate_image_variation(
    card_id: UUID,
    payload: GenerateImageVariationRequest,
    current_user: User = Depends(get_current_user),
) -> GenerateImageVariationResponse:
    ad_card = get_meta_ad_card_by_id(card_id=card_id)

    if ad_card is None:
        raise AdCardNotFound()

    if ad_card.creative_type != MetaAdCardCreativeType.IMAGE:
        raise AdCardNotImage()

    return create_image_variation_request(
        workspace_id=current_user.workspace_id,
        user_id=current_user.id,
        ad_card=ad_card,
        request=payload,
    )
