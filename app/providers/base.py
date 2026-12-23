"""Structural interface for provider adapters."""

from typing import Protocol

from app.schemas.document import ReceiptDocument
from app.schemas.provider import ProviderAnalysis


class AIProvider(Protocol):
    """Adapters translate vendor responses into structured claims without assessment authority."""

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis: ...
