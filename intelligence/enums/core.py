from enum import StrEnum
from functools import total_ordering


class MetaPlatformType(StrEnum):
    FACEBOOK = "FACEBOOK"
    INSTAGRAM = "INSTAGRAM"
    WHATSAPP = "WHATSAPP"
    AUDIENCE_NETWORK = "AUDIENCE_NETWORK"
    THREADS = "THREADS"


class MetaAdCardCreativeType(StrEnum):
    IMAGE = "IMAGE"
    VIDEO = "VIDEO"


class SearchAPISource(StrEnum):
    PAGE_SEARCH = "PAGE_SEARCH"
    PAGE_INFO = "PAGE_INFO"


class MetaAdCtaButtonText(StrEnum):
    APPLY_NOW = "Apply now"
    BOOK_NOW = "Book now"
    BUY_NOW = "Buy now"
    BUY_TICKETS = "Buy tickets"
    CALL_NOW = "Call now"
    CONTACT_US = "Contact us"
    DONATE_NOW = "Donate now"
    DOWNLOAD = "Download"
    GET_DIRECTIONS = "Get directions"
    GET_OFFER = "Get offer"
    GET_PROMOTIONS = "Get promotions"
    GET_QUOTE = "Get quote"
    GET_SHOWTIMES = "Get showtimes"
    GET_UPDATES = "Get updates"
    INSTALL_NOW = "Install now"
    LEARN_MORE = "Learn more"
    LIKE_PAGE = "Like Page"
    LISTEN_NOW = "Listen now"
    OPEN_LINK = "Open link"
    ORDER_NOW = "Order now"
    PLAY_GAME = "Play game"
    REQUEST_TIME = "Request time"
    SAVE = "Save"
    SEE_MENU = "See menu"
    SEND_MESSAGE = "Send message"
    SEND_WHATSAPP_MESSAGE = "Send WhatsApp message"
    SHOP_NOW = "Shop now"
    SIGN_UP = "Sign up"
    SUBSCRIBE = "Subscribe"
    USE_APP = "Use app"
    VIEW_EVENT = "View event"
    VISIT_INSTAGRAM_PROFILE = "Visit Instagram profile"
    WATCH_MORE = "Watch more"


class BrandNiche(StrEnum):
    AUTOMOTIVE_AND_TRANSPORTATION = "Automotive & Transportation"
    BUSINESS_AND_PROFESSIONAL_SERVICES = "Business & Professional Services"
    EDUCATION_AND_TRAINING = "Education & Training"
    FAMILY_AND_KIDS = "Family & Kids"
    FASHION_AND_APPAREL = "Fashion & Apparel"
    FINANCE_AND_INSURANCE = "Finance & Insurance"
    FOOD_BEVERAGE_AND_RESTAURANTS = "Food, Beverage & Restaurants"
    HEALTH_AND_WELLNESS = "Health & Wellness"
    HOME_GARDEN_AND_DIY = "Home, Garden & DIY"
    MEDIA_ARTS_AND_ENTERTAINMENT = "Media, Arts & Entertainment"
    NONPROFIT_AND_COMMUNITY = "Nonprofit & Community"
    PETS_AND_ANIMALS = "Pets & Animals"
    PUBLIC_FIGURES_AND_CREATORS = "Public Figures & Creators"
    REAL_ESTATE_AND_CONSTRUCTION = "Real Estate & Construction"
    SHOPPING_AND_RETAIL = "Shopping & Retail"
    SPORTS_AND_FITNESS = "Sports & Fitness"
    TECHNOLOGY_AND_ELECTRONICS = "Technology & Electronics"
    TRAVEL_TOURISM_AND_HOSPITALITY = "Travel, Tourism & Hospitality"
    OTHER = "Other"


class AdPlatformType(StrEnum):
    META = "META"


@total_ordering
class AdCardMediaProcessingStep(StrEnum):
    DOWNLOAD_AND_UPLOAD_COMPLETE = "DOWNLOAD_AND_UPLOAD_COMPLETE"
    GENERATE_EMBEDDING_COMPLETE = "GENERATE_EMBEDDING_COMPLETE"
    INDEX_TO_TURBOBUFFER_COMPLETE = "INDEX_TO_TURBOBUFFER_COMPLETE"
    MEDIA_ANALYSIS_COMPLETE = "MEDIA_ANALYSIS_COMPLETE"

    def __lt__(self, other: object) -> bool:
        if other is None:
            return False
        if not isinstance(other, AdCardMediaProcessingStep):
            return NotImplemented
        order = list(self.__class__)
        return order.index(self) < order.index(other)
