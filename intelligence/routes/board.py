from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from nagi.apps.intelligence.daos.meta import (
    assign_ads_to_boards,
    assign_brand_to_boards,
    create_intelligence_board,
    delete_intelligence_boards_in_workspace_ids,
    get_intelligence_board_by_id_and_workspace_ids,
    get_intelligence_boards_by_ids_and_workspace_ids,
    get_intelligence_boards_by_workspace_ids,
    get_intelligence_meta_ads_by_ids,
    get_meta_brand_by_id,
    get_meta_brands_by_ids,
    remove_ads_from_board,
    update_intelligence_board,
)
from nagi.apps.intelligence.schemas.board import (
    AssignAdsToBoardsRequest,
    AssignBrandToBoardsRequest,
    AssignBrandToBoardsResponse,
    CreateIntelligenceBoardRequest,
    DeleteBoardsRequest,
    GetIntelligenceBoardsResponse,
    IntelligenceBoardDetailSchema,
    IntelligenceBoardSchema,
    RemoveAdsFromBoardRequest,
    ShareBoardRequest,
    ShareBoardResponse,
    UpdateIntelligenceBoardRequest,
)
from nagi.apps.intelligence.services.board_access import get_intelligence_board_in_workspace_ids
from nagi.apps.magic_link.daos.view_record import create_magic_link_view_record
from nagi.apps.magic_link.enums import MagicLinkViewType
from nagi.apps.magic_link.views.core import get_magic_link_view
from nagi.apps.profile.models import User
from nagi.extensions.auth import get_current_user
from nagi.extensions.database import managed_transaction

auth_intelligence_board_ns = APIRouter(
    prefix="/intelligence/boards",
    tags=["intelligence", "boards"],
    dependencies=[Depends(get_current_user)],
)


@auth_intelligence_board_ns.get("", response_model=GetIntelligenceBoardsResponse)
def get_intelligence_boards(
    current_user: User = Depends(get_current_user),
) -> GetIntelligenceBoardsResponse:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    boards = get_intelligence_boards_by_workspace_ids(workspace_ids=in_workspace_ids)
    board_schemas = [IntelligenceBoardSchema.model_validate(board) for board in boards]
    return GetIntelligenceBoardsResponse(boards=board_schemas)


@auth_intelligence_board_ns.get("/{board_id}", response_model=IntelligenceBoardDetailSchema)
def get_intelligence_board(
    board_id: UUID,
    current_user: User = Depends(get_current_user),
) -> IntelligenceBoardDetailSchema:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    board = get_intelligence_board_by_id_and_workspace_ids(
        board_id=board_id,
        workspace_ids=in_workspace_ids,
    )
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")

    return IntelligenceBoardDetailSchema(
        id=board.id,
        name=board.name,
        description=board.description,
        ad_ids=[ad.id for ad in board.ads],
        brand_ids=[brand.id for brand in board.brands],
        created_at=board.created_at,
        updated_at=board.updated_at,
    )


@auth_intelligence_board_ns.post("/{board_id}/share", response_model=ShareBoardResponse)
@managed_transaction
def share_board(
    board_id: UUID,
    request: ShareBoardRequest,
    current_user: User = Depends(get_current_user),
) -> ShareBoardResponse:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    board = get_intelligence_board_by_id_and_workspace_ids(
        board_id=board_id,
        workspace_ids=in_workspace_ids,
    )
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")

    view = get_magic_link_view(view_type=MagicLinkViewType.INTELLIGENCE_BOARD)
    if not view:
        raise HTTPException(status_code=500, detail="Intelligence board view not configured")

    view_config = view.build_view_config(resource_id=str(board_id), board_name=board.name)

    record = create_magic_link_view_record(
        workspace_id=board.workspace_id,
        view_type=MagicLinkViewType.INTELLIGENCE_BOARD,
        view_config=view_config,
        created_by_user_id=current_user.id,
        expires_at=request.expires_at,
    )

    return ShareBoardResponse(
        id=record.id,
        shareable_url=f"https://{request.hostname}/share/{record.id}",
        expires_at=record.expires_at,
    )


@auth_intelligence_board_ns.patch("/assign-brand", response_model=AssignBrandToBoardsResponse)
@managed_transaction
def assign_brand_to_boards_route(
    request: AssignBrandToBoardsRequest,
    current_user: User = Depends(get_current_user),
) -> AssignBrandToBoardsResponse:
    brand = get_meta_brand_by_id(id=request.meta_brand_id)
    if brand is None:
        raise HTTPException(status_code=404, detail="Meta brand not found")

    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    boards = get_intelligence_boards_by_ids_and_workspace_ids(
        board_ids=request.board_ids,
        workspace_ids=in_workspace_ids,
    )

    if len(boards) != len(request.board_ids):
        raise HTTPException(
            status_code=404,
            detail="Boards not found or do not belong to workspace",
        )

    assign_brand_to_boards(meta_brand_id=request.meta_brand_id, boards=boards)

    return AssignBrandToBoardsResponse(success=True, board_ids=request.board_ids)


@auth_intelligence_board_ns.patch("/assign-ads-to-boards", status_code=204)
@managed_transaction
def assign_ads_to_boards_route(
    request: AssignAdsToBoardsRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    ads = get_intelligence_meta_ads_by_ids(ad_ids=request.meta_ad_ids)
    if len(ads) != len(request.meta_ad_ids):
        raise HTTPException(status_code=404, detail="One or more meta ads not found")

    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    boards = get_intelligence_boards_by_ids_and_workspace_ids(
        board_ids=request.board_ids,
        workspace_ids=in_workspace_ids,
    )

    if len(boards) != len(request.board_ids):
        raise HTTPException(status_code=404, detail="One or more boards not found")

    assign_ads_to_boards(meta_ad_ids=request.meta_ad_ids, boards=boards)

    return Response(status_code=204)


@auth_intelligence_board_ns.post("", response_model=IntelligenceBoardSchema)
@managed_transaction
def create_board(
    request: CreateIntelligenceBoardRequest,
    current_user: User = Depends(get_current_user),
) -> IntelligenceBoardSchema:
    if request.meta_brand_ids:
        brands = get_meta_brands_by_ids(brand_ids=request.meta_brand_ids)
        if len(brands) != len(request.meta_brand_ids):
            raise HTTPException(status_code=404, detail="One or more meta brands not found")

    board = create_intelligence_board(
        workspace_id=current_user.workspace_id,
        name=request.name,
        description=request.description,
        meta_brand_ids=request.meta_brand_ids,
    )
    return IntelligenceBoardSchema.model_validate(board)


@auth_intelligence_board_ns.patch("/{board_id}", response_model=IntelligenceBoardSchema)
@managed_transaction
def update_board(
    board_id: UUID,
    request: UpdateIntelligenceBoardRequest,
    current_user: User = Depends(get_current_user),
) -> IntelligenceBoardSchema:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    board = get_intelligence_board_by_id_and_workspace_ids(
        board_id=board_id,
        workspace_ids=in_workspace_ids,
    )
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")

    if request.meta_brand_ids is not None:
        brands = get_meta_brands_by_ids(brand_ids=request.meta_brand_ids)
        if len(brands) != len(request.meta_brand_ids):
            raise HTTPException(status_code=404, detail="One or more meta brands not found")

    if request.ad_ids is not None:
        ads = get_intelligence_meta_ads_by_ids(ad_ids=request.ad_ids)
        if len(ads) != len(request.ad_ids):
            raise HTTPException(status_code=404, detail="One or more meta ads not found")

    updated_board = update_intelligence_board(
        board=board,
        name=request.name,
        description=request.description,
        meta_brand_ids=request.meta_brand_ids,
        ad_ids=request.ad_ids,
    )

    return IntelligenceBoardSchema.model_validate(updated_board)


@auth_intelligence_board_ns.post("/{board_id}/remove-ads", status_code=204)
@managed_transaction
def remove_ads_from_board_route(
    board_id: UUID,
    request: RemoveAdsFromBoardRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    board = get_intelligence_board_by_id_and_workspace_ids(
        board_id=board_id,
        workspace_ids=in_workspace_ids,
    )
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")

    remove_ads_from_board(board_id=board_id, ad_ids=request.ad_ids)
    return Response(status_code=204)


@auth_intelligence_board_ns.post("/delete", status_code=204)
@managed_transaction
def post_delete_boards(
    request: DeleteBoardsRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    in_workspace_ids = get_intelligence_board_in_workspace_ids(user=current_user)
    delete_intelligence_boards_in_workspace_ids(
        board_ids=request.board_ids,
        workspace_ids=in_workspace_ids,
    )

    return Response(status_code=204)
