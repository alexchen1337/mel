from nagi.extensions.exceptions import APIException


class HistoryNotFound(APIException):
    status_code = 404
    message = "Could not find the history for this entity"
