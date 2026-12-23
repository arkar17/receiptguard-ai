"""Invoke a provider without logging or forwarding sensitive failures."""

from pydantic import ValidationError

from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.base import AIProvider
from app.schemas.document import ReceiptDocument
from app.schemas.provider import ProviderAnalysis


class ProviderInvocationService:
    """Invoke one injected provider without making an assessment."""

    def __init__(self, provider: AIProvider) -> None:
        self._provider = provider

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if not isinstance(document, ReceiptDocument):
            raise ProcessingError(ProcessingErrorCode.INVALID_DOCUMENT)
        code = ProcessingErrorCode.INVALID_DOCUMENT
        try:
            validated = ReceiptDocument.model_validate(document)
            code = ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
            result = await self._provider.analyze(validated)
            if isinstance(result, ProviderAnalysis):
                return ProviderAnalysis.model_validate(result)
        except ValidationError:
            # Keep the phase-specific code, never the raw validation details.
            pass
        except ProcessingError as error:
            # Rebuild even known failures to discard upstream args, notes and chains.
            candidate = getattr(error, "code", None)
            code = (
                candidate
                if type(candidate) is ProcessingErrorCode
                else ProcessingErrorCode.INTERNAL_ERROR
            )
        except Exception:
            # Unexpected defects remain visible as internal failures. Cancellation escapes.
            code = ProcessingErrorCode.INTERNAL_ERROR
        raise ProcessingError(code)
