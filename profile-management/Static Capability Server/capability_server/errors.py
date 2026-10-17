class ServerError(Exception):
    status = 500
    code = "INTERNAL_ERROR"
    retryable = False
    cause_code = None
    reason_code = None

    def as_dict(self, request_id=None):
        error = {"code": self.code, "message": str(self), "retryable": self.retryable}
        if self.cause_code:
            error["cause_code"] = self.cause_code
        if self.reason_code:
            error["reason_code"] = self.reason_code
        return {"request_id": request_id, "status": self.code, "error": error}


class InvalidRequest(ServerError):
    status = 400
    code = "INVALID_REQUEST"


class InvalidToolIdentity(ServerError):
    status = 422
    code = "INVALID_TOOL_IDENTITY"


class ToolNotFound(ServerError):
    status = 404
    code = "PROFILE_NOT_FOUND"


class SchemaMismatch(ServerError):
    status = 409
    code = "SCHEMA_MISMATCH"


class UnsupportedProfileSchema(ServerError):
    status = 422
    code = "UNSUPPORTED_PROFILE_SCHEMA"


class ProfileExpired(ServerError):
    status = 410
    code = "PROFILE_EXPIRED"
    retryable = True


class ServiceUnavailable(ServerError):
    status = 503
    code = "PROFILE_SERVICE_UNAVAILABLE"
    retryable = True


class MetadataSourceError(ServiceUnavailable):
    cause_code = "METADATA_SOURCE_ERROR"

    def __init__(self, message, *, reason_code="METADATA_INVALID_FORMAT"):
        super().__init__(message)
        self.reason_code = reason_code


class ClassificationError(ServiceUnavailable):
    cause_code = "CLASSIFICATION_ERROR"


class RepositoryError(ServiceUnavailable):
    cause_code = "REPOSITORY_ERROR"
