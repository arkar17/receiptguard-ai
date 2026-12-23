"""Application-controlled processing failures, separate from assessment results."""

from enum import StrEnum


class ProcessingErrorCode(StrEnum):
    UNSUPPORTED_FILE = "UNSUPPORTED_FILE"
    PDF_UNAVAILABLE = "PDF_UNAVAILABLE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    INVALID_DOCUMENT = "INVALID_DOCUMENT"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_RESPONSE_TOO_LARGE = "PROVIDER_RESPONSE_TOO_LARGE"
    INVALID_PROVIDER_OUTPUT = "INVALID_PROVIDER_OUTPUT"
    UNAUTHORIZED_USER = "UNAUTHORIZED_USER"
    INTERNAL_ERROR = "INTERNAL_ERROR"


_MESSAGES = {
    ProcessingErrorCode.UNSUPPORTED_FILE: "File type is unsupported.",
    ProcessingErrorCode.PDF_UNAVAILABLE: "PDF processing is temporarily unavailable.",
    ProcessingErrorCode.FILE_TOO_LARGE: "File exceeds the size limit.",
    ProcessingErrorCode.INVALID_DOCUMENT: "Document is invalid.",
    ProcessingErrorCode.PROVIDER_TIMEOUT: "Provider request timed out.",
    ProcessingErrorCode.PROVIDER_RATE_LIMITED: "Provider request limit reached.",
    ProcessingErrorCode.PROVIDER_UNAVAILABLE: "Provider is unavailable.",
    ProcessingErrorCode.PROVIDER_RESPONSE_TOO_LARGE: "Provider response exceeds the size limit.",
    ProcessingErrorCode.INVALID_PROVIDER_OUTPUT: "Provider response is invalid.",
    ProcessingErrorCode.UNAUTHORIZED_USER: "Access denied.",
    ProcessingErrorCode.INTERNAL_ERROR: "Internal processing error.",
}


class ProcessingError(Exception):
    """Expose only public() to presentation code. Never forward exception objects."""

    def __init__(self, code: ProcessingErrorCode) -> None:
        if type(code) is not ProcessingErrorCode:
            raise TypeError("Expected a processing error code")
        self.code = code
        super().__init__(_MESSAGES[code])

    def public(self) -> dict[str, str]:
        return {"code": self.code.value, "message": _MESSAGES[self.code]}
