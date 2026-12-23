"""Deterministic provider for offline tests."""

from asyncio import Event
from uuid import UUID

from app.schemas.document import ReceiptDocument
from app.schemas.provider import ProviderAnalysis


class FakeAIProvider:
    def __init__(
        self,
        result: ProviderAnalysis,
        *,
        error: type[Exception] | None = None,
        release: Event | None = None,
    ) -> None:
        self._result = result
        self._error = error
        self._release = release
        self.started = Event()
        self.document_ids: list[UUID] = []

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        self.document_ids.append(document.document_id)
        self.started.set()
        if self._release is not None:
            await self._release.wait()
        if self._error is not None:
            raise self._error()
        return self._result
