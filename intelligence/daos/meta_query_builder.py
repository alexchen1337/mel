import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Float, Select, and_, any_, case, cast, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import selectinload
from turbopuffer import NotFoundError as TurbopufferNotFoundError

from nagi.apps.damn.services.embedding import generate_query_embedding
from nagi.apps.intelligence.constants import CATEGORY_TO_NICHE, SEMANTIC_SIMILARITY_THRESHOLD
from nagi.apps.intelligence.enums.core import (
    BrandNiche,
    MetaAdCardCreativeType,
    MetaAdCtaButtonText,
    MetaPlatformType,
)
from nagi.apps.intelligence.models.meta import (
    IntelligenceAdPartnerBrandMapping,
    IntelligenceMetaAd,
    IntelligenceMetaAdCard,
    MetaBrand,
)
from nagi.apps.intelligence.utils import get_meta_ads_namespaces_from_date_to_current_date
from nagi.extensions.clients.turbopuffer.core import query_vectors_from_turbopuffer
from nagi.extensions.core import utc_now
from nagi.extensions.database import db

logger = logging.getLogger(__name__)


class IntelligenceQueryBuilder:
    """
    Query builder for IntelligenceMetaAd queries.

    NOTE: Use .require_processed_cards() to exclude ads that have no cards with
    media_processing_status set. This ensures you don't return ads with empty
    ad_cards lists in API responses.
    """

    keyset_columns = (IntelligenceMetaAd.start_date, IntelligenceMetaAd.id)

    sort_by_columns = {
        "start_date": IntelligenceMetaAd.start_date,
    }

    def __init__(self) -> None:
        self._query: Select = select(IntelligenceMetaAd)
        self._applied_joins: set[str] = set()
        self.load_options: list = []

        # Store conditions separately for reuse in count query
        self._conditions: list[Any] = []
        self._needs_brand_join_for_count = False
        self._needs_card_join_for_count = False
        self._needs_distinct = False
        self._has_custom_ordering = False

    def _ensure_brand_join(self) -> None:
        if "brand" in self._applied_joins:
            return
        self._query = self._query.join(
            MetaBrand,
            MetaBrand.id == IntelligenceMetaAd.meta_brand_id,
        )
        self._applied_joins.add("brand")

    def _ensure_card_join(self) -> None:
        if "card" in self._applied_joins:
            return
        self._query = self._query.join(
            IntelligenceMetaAdCard,
            IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id,
        )
        self._applied_joins.add("card")

    def filter_by_brand_ids(self, brand_ids: list[UUID] | None) -> "IntelligenceQueryBuilder":
        if brand_ids:
            owned_condition = IntelligenceMetaAd.meta_brand_id == any_(array(brand_ids))
            partner_condition = exists(
                select(IntelligenceAdPartnerBrandMapping.id)
                .where(IntelligenceAdPartnerBrandMapping.meta_ad_id == IntelligenceMetaAd.id)
                .where(IntelligenceAdPartnerBrandMapping.partner_brand_id == any_(array(brand_ids)))
                .correlate(IntelligenceMetaAd)
            )
            self._conditions.append(or_(owned_condition, partner_condition))
        return self

    def filter_by_ad_ids(self, ad_ids: list[UUID] | None) -> "IntelligenceQueryBuilder":
        if ad_ids is None:
            return self
        if ad_ids:
            self._conditions.append(
                IntelligenceMetaAd.id == any_(array(ad_ids)),
            )
        else:
            # Empty list means filter to match nothing
            self._conditions.append(literal(False))
        return self

    def filter_by_excluded_brand_ids(
        self, excluded_brand_ids: list[UUID] | None
    ) -> "IntelligenceQueryBuilder":
        if excluded_brand_ids:
            self._conditions.append(IntelligenceMetaAd.meta_brand_id.notin_(excluded_brand_ids))
        return self

    def filter_by_platforms(
        self, platforms: list[MetaPlatformType] | None
    ) -> "IntelligenceQueryBuilder":
        if platforms:
            platform_values = [p.value for p in platforms]
            self._conditions.append(
                IntelligenceMetaAd.platforms.op("&&")(array(platform_values)),
            )
        return self

    def filter_by_date_range(
        self, start_after: datetime | None = None, start_before: datetime | None = None
    ) -> "IntelligenceQueryBuilder":
        if start_after:
            self._conditions.append(IntelligenceMetaAd.start_date >= start_after)
        if start_before:
            self._conditions.append(IntelligenceMetaAd.start_date <= start_before)
        return self

    def filter_by_active_status(self, is_active: bool | None) -> "IntelligenceQueryBuilder":
        if is_active is not None:
            self._conditions.append(IntelligenceMetaAd.is_active == is_active)
        return self

    def filter_by_creative_type(
        self, creative_type: MetaAdCardCreativeType | None
    ) -> "IntelligenceQueryBuilder":
        if creative_type is not None:
            self._conditions.append(IntelligenceMetaAdCard.creative_type == creative_type)
            self._needs_card_join_for_count = True
            self._needs_distinct = True

            # Exclude ads that have any processed card with a different creative type
            self._conditions.append(
                ~exists(
                    select(literal(1))
                    .where(IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
                    .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
                    .where(IntelligenceMetaAdCard.creative_type != creative_type)
                    .correlate(IntelligenceMetaAd)
                )
            )
        return self

    def filter_by_is_carousel(self, is_carousel: bool | None) -> "IntelligenceQueryBuilder":
        if is_carousel is None:
            return self

        has_multiple_cards = exists(
            select(literal(1))
            .where(IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
            .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
            .correlate(IntelligenceMetaAd)
            .offset(1)
            .limit(1)
        )
        if is_carousel:
            self._conditions.append(has_multiple_cards)
        else:
            self._conditions.append(~has_multiple_cards)
        return self

    def filter_by_cta_button_texts(
        self, cta_button_texts: list[MetaAdCtaButtonText] | None
    ) -> "IntelligenceQueryBuilder":
        if not cta_button_texts:
            return self
        lowered_values = [cta.value.lower() for cta in cta_button_texts]
        self._conditions.append(
            exists(
                select(literal(1))
                .where(IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
                .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
                .where(func.lower(IntelligenceMetaAdCard.cta_copy).in_(lowered_values))
                .correlate(IntelligenceMetaAd)
            )
        )
        return self

    def filter_by_niches(self, niches: list[BrandNiche] | None) -> "IntelligenceQueryBuilder":
        if not niches:
            return self
        niche_set = set(niches)
        matching_categories = [
            category for category, niche in CATEGORY_TO_NICHE.items() if niche in niche_set
        ]
        if BrandNiche.OTHER in niche_set:
            self._conditions.append(
                IntelligenceMetaAd.meta_brand_id.in_(
                    select(MetaBrand.id).where(
                        or_(
                            func.lower(MetaBrand.category).in_(matching_categories),
                            func.lower(MetaBrand.category).notin_(list(CATEGORY_TO_NICHE.keys())),
                            MetaBrand.category.is_(None),
                        )
                    )
                )
            )
        else:
            self._conditions.append(
                IntelligenceMetaAd.meta_brand_id.in_(
                    select(MetaBrand.id).where(
                        func.lower(MetaBrand.category).in_(matching_categories)
                    )
                )
            )
        return self

    def require_processed_cards(self) -> "IntelligenceQueryBuilder":
        """Only include ads that have at least one card with media_processing_status set."""
        self._conditions.append(
            exists(
                select(IntelligenceMetaAdCard.id)
                .where(IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id)
                .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
                .correlate(IntelligenceMetaAd)
            )
        )
        return self

    def filter_by_active_duration(
        self, active_duration_min_days: int | None, active_duration_max_days: int | None
    ) -> "IntelligenceQueryBuilder":
        if active_duration_min_days is None and active_duration_max_days is None:
            return self

        now = func.now()
        active_duration = func.extract("day", now - IntelligenceMetaAd.start_date)
        inactive_duration = func.extract(
            "day", IntelligenceMetaAd.end_date - IntelligenceMetaAd.start_date
        )

        is_active = IntelligenceMetaAd.is_active.is_(True)

        active_conditions: list[Any] = [is_active]
        inactive_conditions: list[Any] = [~is_active]

        if active_duration_min_days is not None:
            active_conditions.append(active_duration >= active_duration_min_days)
            inactive_conditions.append(inactive_duration >= active_duration_min_days)

        if active_duration_max_days is not None:
            active_conditions.append(active_duration <= active_duration_max_days)
            inactive_conditions.append(inactive_duration <= active_duration_max_days)

        self._conditions.append(or_(and_(*active_conditions), and_(*inactive_conditions)))
        return self

    def filter_by_text_search(self, search_query: str) -> "IntelligenceQueryBuilder":
        """Store text search condition (requires joins for both main and count query)."""
        search_pattern = f"%{search_query}%"
        self._conditions.append(
            or_(
                MetaBrand.page_name.ilike(search_pattern),
                IntelligenceMetaAdCard.body_copy.ilike(search_pattern),
                IntelligenceMetaAdCard.cta_copy.ilike(search_pattern),
            )
        )
        self._needs_brand_join_for_count = True
        self._needs_card_join_for_count = True
        self._needs_distinct = True
        return self

    def apply_unified_search(
        self,
        search_query: str,
        earliest_date: datetime,
        turbopuffer_ad_ids: list[UUID] | None = None,
    ) -> "IntelligenceQueryBuilder":
        """
        Apply unified search that prioritizes exact brand name matches first,
        then semantic matches ordered by similarity score.

        Combines text search (ILIKE on brand name) with semantic search (Turbopuffer).
        Orders results by text match priority (brand matches first), then by semantic
        similarity score, then by date.

        Args:
            search_query: Text query to search for
            earliest_date: Earliest ad start date (used to determine namespace range)
            turbopuffer_ad_ids: Optional list of ad IDs to filter results (e.g., from board filtering)
        """
        self._ensure_brand_join()

        search_pattern = f"%{search_query}%"
        brand_name_match_condition = MetaBrand.page_name.ilike(search_pattern)

        query_embedding = generate_query_embedding(query=search_query)

        # Build turbopuffer filter if ad_ids are provided
        turbopuffer_filters: list | None = None
        if turbopuffer_ad_ids:
            # Filter by ad_id in turbopuffer (ad_id is stored as string)
            turbopuffer_filters = ["ad_id", "In", [str(ad_id) for ad_id in turbopuffer_ad_ids]]
            logger.info(
                f"Filtering Turbopuffer query by {len(turbopuffer_ad_ids)} ad_ids",
                extra={"ad_count": len(turbopuffer_ad_ids)},
            )

        # Collect card IDs and their similarity scores from Turbopuffer
        card_id_to_score: dict[UUID, float] = {}

        namespaces = get_meta_ads_namespaces_from_date_to_current_date(start_date=earliest_date)
        logger.info(
            f"Querying {len(namespaces)} Turbopuffer namespaces",
            extra={
                "namespaces": namespaces,
                "earliest_date": str(earliest_date),
                "min_similarity": SEMANTIC_SIMILARITY_THRESHOLD,
                "has_ad_filter": turbopuffer_filters is not None,
            },
        )

        for namespace in namespaces:
            try:
                results = query_vectors_from_turbopuffer(
                    namespace=namespace,
                    query_vector=query_embedding,
                    top_k=50,
                    filters=turbopuffer_filters,
                    min_similarity=SEMANTIC_SIMILARITY_THRESHOLD,
                )
                for result in results:
                    card_id = UUID(result.id)
                    # Keep the highest score if card appears in multiple namespaces
                    if (
                        card_id not in card_id_to_score
                        or result.similarity_score > card_id_to_score[card_id]
                    ):
                        card_id_to_score[card_id] = result.similarity_score

            except TurbopufferNotFoundError:
                continue
            except Exception as e:
                logger.warning(
                    f"Failed to query Turbopuffer namespace {namespace}: {e}",
                    extra={"namespace": namespace, "error": str(e)},
                )
                continue

        # Map card IDs to ad IDs, keeping the max score per ad
        ad_id_to_score: dict[UUID, float] = {}
        if card_id_to_score:
            card_to_ad_query = select(
                IntelligenceMetaAdCard.id,
                IntelligenceMetaAdCard.meta_ad_id,
            ).where(IntelligenceMetaAdCard.id == any_(array(list(card_id_to_score.keys()))))

            for card_id, ad_id in db.session.execute(card_to_ad_query).all():
                card_score = card_id_to_score.get(card_id, 0.0)
                if ad_id not in ad_id_to_score or card_score > ad_id_to_score[ad_id]:
                    ad_id_to_score[ad_id] = card_score

        logger.info(
            f"Mapped to {len(ad_id_to_score)} unique ads",
            extra={"ad_count": len(ad_id_to_score)},
        )

        # Build semantic match condition
        if ad_id_to_score:
            semantic_match_condition = IntelligenceMetaAd.id.in_(list(ad_id_to_score.keys()))
        else:
            semantic_match_condition = IntelligenceMetaAd.id.in_([])

        # Combined condition: brand name OR semantic match
        combined_condition = brand_name_match_condition | semantic_match_condition
        self._conditions.append(combined_condition)

        # Text match priority: 0 = brand match, 1 = semantic only
        text_match_priority = case(
            (brand_name_match_condition, literal(0)),
            else_=literal(1),
        ).label("text_match_priority")

        # Semantic score: map ad_id to similarity score, cast to Float for proper bookmark encoding
        if ad_id_to_score:
            semantic_score_case = case(
                *[
                    (IntelligenceMetaAd.id == ad_id, literal(score))
                    for ad_id, score in ad_id_to_score.items()
                ],
                else_=literal(0.0),
            )
            semantic_score = cast(semantic_score_case, Float).label("semantic_score")
        else:
            semantic_score = cast(literal(0.0), Float).label("semantic_score")

        # Duration in days: for active ads use now()-start_date, for inactive use end_date-start_date
        # Use COALESCE to default to now() if end_date is NULL
        # Extract epoch (seconds) and convert to days for sqlakeyset compatibility
        ad_duration_days = cast(
            func.extract(
                "epoch",
                case(
                    (IntelligenceMetaAd.is_active, func.now() - IntelligenceMetaAd.start_date),
                    else_=func.coalesce(IntelligenceMetaAd.end_date, func.now())
                    - IntelligenceMetaAd.start_date,
                ),
            )
            / 86400,  # Convert seconds to days
            Float,
        ).label("ad_duration_days")

        self._query = self._query.add_columns(text_match_priority, semantic_score, ad_duration_days)
        self._query = self._query.order_by(
            text_match_priority.asc(),
            semantic_score.desc(),
            IntelligenceMetaAd.is_active.desc(),  # Active ads first
            ad_duration_days.desc(),  # Longest running first
            IntelligenceMetaAd.id.desc(),
        )

        self._has_custom_ordering = True
        self._needs_brand_join_for_count = True

        return self

    def apply_default_ordering(self, sort_desc: bool = True) -> "IntelligenceQueryBuilder":
        if sort_desc:
            self._query = self._query.order_by(
                IntelligenceMetaAd.start_date.desc(),
                IntelligenceMetaAd.id.desc(),
            )
        else:
            self._query = self._query.order_by(
                IntelligenceMetaAd.start_date.asc(),
                IntelligenceMetaAd.id.desc(),
            )
        return self

    def with_brand_and_cards(self) -> "IntelligenceQueryBuilder":
        self.load_options.append(selectinload(IntelligenceMetaAd.meta_brand))
        self.load_options.append(selectinload(IntelligenceMetaAd.meta_ad_cards))
        self.load_options.append(selectinload(IntelligenceMetaAd.partner_brands))
        return self

    def get_count(self) -> int:
        """Build lean count query using only stored conditions."""
        if self._needs_distinct:
            count_query = select(func.count(IntelligenceMetaAd.id.distinct())).select_from(
                IntelligenceMetaAd
            )
        else:
            count_query = select(func.count()).select_from(IntelligenceMetaAd)

        # Add joins only if needed for text search
        if self._needs_brand_join_for_count:
            count_query = count_query.join(
                MetaBrand,
                MetaBrand.id == IntelligenceMetaAd.meta_brand_id,
            )
        if self._needs_card_join_for_count:
            count_query = count_query.join(
                IntelligenceMetaAdCard,
                IntelligenceMetaAdCard.meta_ad_id == IntelligenceMetaAd.id,
            )

        if self._conditions:
            count_query = count_query.where(*self._conditions)

        return db.session.execute(count_query).scalar() or 0

    def apply_conditions(self) -> "IntelligenceQueryBuilder":
        """Apply stored conditions and necessary joins to the main query."""
        # Add joins if text search requires them
        if self._needs_brand_join_for_count:
            self._ensure_brand_join()
        if self._needs_card_join_for_count:
            self._ensure_card_join()

        if self._conditions:
            self._query = self._query.where(*self._conditions)

        if self._needs_distinct:
            self._query = self._query.distinct()

        return self

    def build_query(
        self,
        brand_ids: list[UUID] | None = None,
        excluded_brand_ids: list[UUID] | None = None,
        platforms: list[MetaPlatformType] | None = None,
        creative_type: MetaAdCardCreativeType | None = None,
        is_carousel: bool | None = None,
        cta_button_texts: list[MetaAdCtaButtonText] | None = None,
        niches: list[BrandNiche] | None = None,
        start_after: datetime | None = None,
        start_before: datetime | None = None,
        is_active: bool | None = None,
        active_duration_min_days: int | None = None,
        active_duration_max_days: int | None = None,
        search_query: str | None = None,
        earliest_ad_date: datetime | None = None,
        sort_desc: bool = True,
        ad_ids: list[UUID] | None = None,
    ) -> Select:
        self.require_processed_cards()
        self.filter_by_brand_ids(brand_ids=brand_ids)
        self.filter_by_excluded_brand_ids(excluded_brand_ids=excluded_brand_ids)
        self.filter_by_ad_ids(ad_ids=ad_ids)
        self.filter_by_platforms(platforms=platforms)
        self.filter_by_creative_type(creative_type=creative_type)
        self.filter_by_is_carousel(is_carousel=is_carousel)
        self.filter_by_cta_button_texts(cta_button_texts=cta_button_texts)
        self.filter_by_niches(niches=niches)
        self.filter_by_date_range(start_after=start_after, start_before=start_before)
        self.filter_by_active_status(is_active=is_active)
        self.filter_by_active_duration(
            active_duration_min_days=active_duration_min_days,
            active_duration_max_days=active_duration_max_days,
        )

        if search_query:
            if earliest_ad_date is None:
                # Just default to the last year of ads if no date provided
                earliest_ad_date = utc_now() - timedelta(days=365)

            self.apply_unified_search(
                search_query=search_query,
                earliest_date=earliest_ad_date,
                turbopuffer_ad_ids=ad_ids,
            )

        self.apply_conditions()

        # Only apply default ordering if unified search hasn't set custom ordering
        if not self._has_custom_ordering:
            self.apply_default_ordering(sort_desc=sort_desc)

        self.with_brand_and_cards()

        return self._query.options(*self.load_options)


class MetaBrandQueryBuilder:
    """Simple query builder for paginated meta brand queries with search."""

    def __init__(self) -> None:
        self._query: Select = select(MetaBrand)
        self._conditions: list[Any] = []
        self._ad_count_subquery: Any = None

    def filter_by_search(self, search_query: str | None) -> "MetaBrandQueryBuilder":
        if search_query:
            search_pattern = f"%{search_query}%"
            self._conditions.append(MetaBrand.page_name.ilike(search_pattern))
        return self

    def get_count(self) -> int:
        count_query = select(func.count()).select_from(MetaBrand)
        if self._conditions:
            count_query = count_query.where(*self._conditions)
        return db.session.execute(count_query).scalar() or 0

    def build_query(
        self,
        search_query: str | None = None,
        sort_by: str = "number_of_ads",
        sort_desc: bool = True,
    ) -> Select:
        self.filter_by_search(search_query=search_query)

        if self._conditions:
            self._query = self._query.where(*self._conditions)

        processed_ad_ids = (
            select(IntelligenceMetaAdCard.meta_ad_id.label("meta_ad_id"))
            .where(IntelligenceMetaAdCard.media_processing_status.isnot(None))
            .distinct()
            .subquery("processed_ad_ids")
        )

        owned_brand_counts = (
            select(
                IntelligenceMetaAd.meta_brand_id.label("brand_id"),
                func.count(IntelligenceMetaAd.id).label("ad_count"),
            )
            .join(processed_ad_ids, processed_ad_ids.c.meta_ad_id == IntelligenceMetaAd.id)
            .group_by(IntelligenceMetaAd.meta_brand_id)
        )

        partner_brand_counts = (
            select(
                IntelligenceAdPartnerBrandMapping.partner_brand_id.label("brand_id"),
                func.count(IntelligenceAdPartnerBrandMapping.meta_ad_id).label("ad_count"),
            )
            .join(
                processed_ad_ids,
                processed_ad_ids.c.meta_ad_id == IntelligenceAdPartnerBrandMapping.meta_ad_id,
            )
            .group_by(IntelligenceAdPartnerBrandMapping.partner_brand_id)
        )

        brand_ad_counts_union = owned_brand_counts.union_all(partner_brand_counts).subquery(
            "brand_ad_counts_union"
        )
        brand_ad_counts = (
            select(
                brand_ad_counts_union.c.brand_id,
                func.sum(brand_ad_counts_union.c.ad_count).label("number_of_ads"),
            )
            .group_by(brand_ad_counts_union.c.brand_id)
            .subquery("brand_ad_counts")
        )

        self._ad_count_subquery = brand_ad_counts.c.number_of_ads
        self._query = self._query.join(brand_ad_counts, brand_ad_counts.c.brand_id == MetaBrand.id)
        self._query = self._query.add_columns(self._ad_count_subquery)

        if sort_desc:
            self._query = self._query.order_by(self._ad_count_subquery.desc(), MetaBrand.id.desc())
        else:
            self._query = self._query.order_by(self._ad_count_subquery.asc(), MetaBrand.id.asc())

        return self._query
