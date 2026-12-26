"""Errors that callers are expected to handle."""


class OntyviaError(Exception):
    """Base class. `code` is stable and safe to show to API clients."""

    code = "error"
    http_status = 400


class NotFound(OntyviaError):
    code = "not_found"
    http_status = 404


class Forbidden(OntyviaError):
    code = "forbidden"
    http_status = 403


class Conflict(OntyviaError):
    code = "conflict"
    http_status = 409


class InvalidRequest(OntyviaError):
    code = "invalid_request"


class QueryTooBroad(OntyviaError):
    """The query cannot be answered correctly within the scan limit."""

    code = "query_too_broad"
    http_status = 422


class SourceUnavailable(OntyviaError):
    code = "source_unavailable"
    http_status = 503


class ValidationFailed(OntyviaError):
    code = "validation_failed"
    http_status = 422

    def __init__(self, message, issues):
        super().__init__(message)
        self.issues = issues
