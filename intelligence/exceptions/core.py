from nagi.extensions.exceptions import APIException


class AdCardNotFound(APIException):
    status_code = 404
    message = "Ad card not found"


class AdCardNotImage(APIException):
    status_code = 400
    message = "Variation generation only supports image ad cards"


class AssetVersionNotFound(APIException):
    status_code = 404
    message = "Asset version not found"


class NoAdsToDownload(APIException):
    status_code = 400
    message = "No ads available to download"


class BrandSearchFailed(APIException):
    status_code = 400
    message = "Something went wrong. Please try again"
