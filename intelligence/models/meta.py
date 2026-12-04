from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    and_,
    case,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nagi.apps.intelligence.enums.core import (
    AdCardMediaProcessingStep,
    AdPlatformType,
    MetaAdCardCreativeType,
    MetaPlatformType,
)
from nagi.apps.workspace.models import Workspace
from nagi.extensions.base_model import BaseModel, UpdatedAtMixin
from nagi.extensions.clients.s3 import get_s3_client
from nagi.extensions.db_fields import TextEnum
from nagi.extensions.mixins import S3Mixin


class MetaBrand(BaseModel, UpdatedAtMixin):
    """
    Workspace-agnostic representation of a Meta brand page.

    This model will store unique brand pages of companies on Meta for the purpose of ad intelligence.
    """

    __tablename__ = "meta_brand"
    __table_args__ = (
        Index("uq_meta_brand_page_id", "page_id", unique=True),
        {"schema": "intelligence"},
    )

    page_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_name: Mapped[str] = mapped_column(Text, nullable=False)

    facebook_profile_uri: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    facebook_like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    instagram_username: Mapped[str | None] = mapped_column(Text, nullable=True)
    instagram_follower_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    category: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Profile picture S3 storage, these can be null
    profile_picture_s3_bucket: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    profile_picture_s3_key: Mapped[str | None] = mapped_column(
        Text, nullable=True, unique=True, index=True
    )

    boards: Mapped[list["IntelligenceBoard"]] = relationship(
        "IntelligenceBoard",
        secondary="intelligence.board_brand_mapping",
        back_populates="brands",
    )

    @property
    def profile_picture_presigned_url(self) -> str | None:
        if not (self.profile_picture_s3_bucket and self.profile_picture_s3_key):
            return None

        client = get_s3_client()
        return client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.profile_picture_s3_bucket,
                "Key": self.profile_picture_s3_key,
            },
            ExpiresIn=3600,
        )


class IntelligenceBrandRequest(BaseModel, UpdatedAtMixin):
    __tablename__ = "brand_request"
    __table_args__ = (
        UniqueConstraint("page_id", name="uq_brand_request_page_id"),
        {"schema": "intelligence"},
    )

    page_id: Mapped[str] = mapped_column(Text, nullable=False)
    brand_name: Mapped[str] = mapped_column(Text, nullable=False)
    request_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )


class IntelligenceMetaAdCard(BaseModel, UpdatedAtMixin, S3Mixin):
    __tablename__ = "meta_ad_card"
    __table_args__ = ({"schema": "intelligence"},)

    meta_brand_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("intelligence.meta_brand.id"), nullable=False, index=True
    )

    meta_brand: Mapped[MetaBrand] = relationship(
        MetaBrand,
        primaryjoin=lambda: IntelligenceMetaAdCard.meta_brand_id == MetaBrand.id,
        lazy="select",
        viewonly=True,
    )

    meta_ad_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("intelligence.meta_ad.id"), nullable=False, index=True
    )

    meta_ad: Mapped["IntelligenceMetaAd"] = relationship(
        "IntelligenceMetaAd",
        primaryjoin=lambda: IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id,
        lazy="select",
        viewonly=True,
    )

    # enum would be nice, but not totally sure what MIME types we'll be seeing or even string really
    # from the SearchAPI output.
    mime_type: Mapped[str | None] = mapped_column(Text, nullable=True)

    creative_type: Mapped[MetaAdCardCreativeType] = mapped_column(
        TextEnum(MetaAdCardCreativeType), nullable=False
    )

    body_copy: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    cta_copy: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    cta_link_url: Mapped[str] = mapped_column(Text, nullable=False, server_default="")

    media_processing_status: Mapped[AdCardMediaProcessingStep | None] = mapped_column(
        TextEnum(AdCardMediaProcessingStep), nullable=True
    )

    preview_height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    preview_width: Mapped[int | None] = mapped_column(Integer, nullable=True)


class IntelligenceMetaAd(BaseModel, UpdatedAtMixin):
    """
    Workspace-agnostic representation of a Meta ad.

    This model will store unique ads from Meta for the purpose of ad intelligence.
    """

    __tablename__ = "meta_ad"
    __table_args__ = (
        Index("uq_meta_ad_ad_id", "ad_id", unique=True),
        UniqueConstraint("meta_brand_id", "collation_id", name="uq_meta_ad_brand_collation"),
        {"schema": "intelligence"},
    )

    ad_id: Mapped[str] = mapped_column(Text, nullable=False)

    collation_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    meta_brand_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("intelligence.meta_brand.id"), nullable=False, index=True
    )

    start_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # End date is optional, but it can be scheduled for the future while the ad is active
    end_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    platforms: Mapped[list[MetaPlatformType]] = mapped_column(
        ARRAY(TextEnum(MetaPlatformType)),
        default=[],
        nullable=False,
    )

    # Contains data for collated ads as well - all fields + any fields we don't persist on this model right now
    additional_metadata: Mapped[list[dict[Any, Any]] | None] = mapped_column(JSONB, nullable=True)

    meta_brand: Mapped[MetaBrand] = relationship(
        MetaBrand,
        primaryjoin=lambda: IntelligenceMetaAd.meta_brand_id == MetaBrand.id,
        lazy="select",
        viewonly=True,
    )

    meta_ad_cards: Mapped[list[IntelligenceMetaAdCard]] = relationship(
        IntelligenceMetaAdCard,
        primaryjoin=lambda: and_(
            IntelligenceMetaAd.id == IntelligenceMetaAdCard.meta_ad_id,
            IntelligenceMetaAdCard.media_processing_status.isnot(None),
        ),
        order_by=(
            case(
                (
                    IntelligenceMetaAdCard.media_processing_status
                    == AdCardMediaProcessingStep.MEDIA_ANALYSIS_COMPLETE,
                    0,
                ),
                else_=1,
            ),
            IntelligenceMetaAdCard.created_at.desc(),
        ),
        lazy="select",
        viewonly=True,
    )

    boards: Mapped[list["IntelligenceBoard"]] = relationship(
        "IntelligenceBoard",
        secondary="intelligence.board_ad_mapping",
        primaryjoin="IntelligenceMetaAd.id == IntelligenceBoardAdMapping.ad_id",
        secondaryjoin="IntelligenceBoardAdMapping.board_id == IntelligenceBoard.id",
        back_populates="ads",
        viewonly=True,
    )

    partner_brands: Mapped[list["MetaBrand"]] = relationship(
        "MetaBrand",
        secondary="intelligence.ad_partner_brand_mapping",
        primaryjoin="IntelligenceMetaAd.id == IntelligenceAdPartnerBrandMapping.meta_ad_id",
        secondaryjoin="IntelligenceAdPartnerBrandMapping.partner_brand_id == MetaBrand.id",
        viewonly=True,
    )


class IntelligenceBoard(BaseModel, UpdatedAtMixin):
    __tablename__ = "board"
    __table_args__ = ({"schema": "intelligence"},)

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("workspace.workspace.id"), nullable=False, index=True
    )

    workspace: Mapped["Workspace"] = relationship("Workspace")

    name: Mapped[str] = mapped_column(Text, nullable=False)

    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")

    brands: Mapped[list["MetaBrand"]] = relationship(
        "MetaBrand",
        secondary="intelligence.board_brand_mapping",
        back_populates="boards",
    )

    ads: Mapped[list["IntelligenceMetaAd"]] = relationship(
        "IntelligenceMetaAd",
        secondary="intelligence.board_ad_mapping",
        primaryjoin="IntelligenceBoard.id == IntelligenceBoardAdMapping.board_id",
        secondaryjoin="IntelligenceBoardAdMapping.ad_id == IntelligenceMetaAd.id",
        back_populates="boards",
        viewonly=True,
    )


class IntelligenceBoardBrandMapping(BaseModel):
    __tablename__ = "board_brand_mapping"
    __table_args__ = (
        UniqueConstraint("board_id", "meta_brand_id", name="uq_board_brand"),
        {"schema": "intelligence"},
    )

    board_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("intelligence.board.id", ondelete="CASCADE"), nullable=False, index=True
    )

    meta_brand_id: Mapped[UUID] = mapped_column(
        PG_UUID,
        ForeignKey("intelligence.meta_brand.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class IntelligenceBoardAdMapping(BaseModel):
    __tablename__ = "board_ad_mapping"
    __table_args__ = (
        UniqueConstraint("board_id", "ad_id", "platform", name="uq_board_ad_platform"),
        {"schema": "intelligence"},
    )

    board_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("intelligence.board.id", ondelete="CASCADE"), nullable=False, index=True
    )

    ad_id: Mapped[UUID] = mapped_column(PG_UUID, nullable=False, index=True)

    platform: Mapped[AdPlatformType] = mapped_column(
        TextEnum(AdPlatformType),
        nullable=False,
        index=True,
    )


class IntelligenceAdPartnerBrandMapping(BaseModel):
    """Many-to-many relationship between Meta ads and their partner brands."""

    __tablename__ = "ad_partner_brand_mapping"
    __table_args__ = (
        UniqueConstraint("meta_ad_id", "partner_brand_id", name="uq_ad_partner_brand_mapping"),
        {"schema": "intelligence"},
    )

    meta_ad_id: Mapped[UUID] = mapped_column(
        PG_UUID,
        ForeignKey("intelligence.meta_ad.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    partner_brand_id: Mapped[UUID] = mapped_column(
        PG_UUID,
        ForeignKey("intelligence.meta_brand.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
