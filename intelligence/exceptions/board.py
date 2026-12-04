from nagi.extensions.exceptions import APIException


class IntelligenceBoardNotFound(APIException):
    status_code = 404
    message = "Board was not found"
