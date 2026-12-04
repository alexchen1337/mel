from nagi.extensions.exceptions import APIException


class GoogleOAuthError(APIException):
    status_code = 400
    message = "Google OAuth error"


class TokenExchangeError(APIException):
    status_code = 400
    message = "Failed to exchange authorization code for tokens"


class UserInfoError(APIException):
    status_code = 400
    message = "Failed to fetch user info from Google"


class StateValidationError(APIException):
    status_code = 400
    message = "Failed to validate OAuth state"


class GoTrueAdminError(APIException):
    status_code = 500
    message = "Failed to communicate with GoTrue admin API"
