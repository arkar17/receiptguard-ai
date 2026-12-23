"""Exercise the real invocation boundary with synthetic documents only."""

import asyncio
import logging
from decimal import Decimal
from typing import cast

import pytest
from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.base import AIProvider
from app.providers.parsing import parse_provider_response
from app.schemas.document import ReceiptDocument
from app.schemas.enums import DocumentFormat, DocumentQuality, DocumentType, ReceiptLanguage
from app.schemas.provider import ProviderAnalysis
from app.schemas.transaction import ExtractedTransaction
from app.services.provider_invocation import ProviderInvocationService
from pydantic import ValidationError

from tests.fakes.ai_provider import FakeAIProvider


@pytest.fixture
def document() -> ReceiptDocument:
    return ReceiptDocument(format=DocumentFormat.PNG, content=b"SYNTHETIC_RECEIPT_BYTES")


@pytest.fixture
def result() -> ProviderAnalysis:
    return ProviderAnalysis(
        document_type=DocumentType.PAYMENT_RECEIPT,
        languages=(ReceiptLanguage.BURMESE, ReceiptLanguage.ENGLISH),
        quality=DocumentQuality.PARTIALLY_READABLE,
        transaction=ExtractedTransaction(
            sender_name="မောင်မောင် Test",
            amount=Decimal("1200.0100"),
            original_amount_text="၁၂၀၀ ကျပ်",
        ),
        limitations=("SYNTHETIC_PROVIDER_TEXT",),
    )


class UnreadableProvider:
    """Second structural implementation with no shared base or state."""

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        return ProviderAnalysis(
            document_type=DocumentType.UNKNOWN,
            languages=(ReceiptLanguage.UNKNOWN,),
            quality=DocumentQuality.UNREADABLE,
        )


def test_switch_providers(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    fake = FakeAIProvider(result)
    provider: AIProvider = fake
    first = ProviderInvocationService(provider)
    second = ProviderInvocationService(UnreadableProvider())
    received = asyncio.run(first.analyze(document))
    assert received == result
    assert received is not result
    assert received.transaction is not None
    assert received.transaction.recipient_name is None
    assert received.transaction.original_amount_text == "၁၂၀၀ ကျပ်"
    assert str(received.transaction.amount) == "1200.0100"
    assert asyncio.run(second.analyze(document)).quality == DocumentQuality.UNREADABLE
    assert fake.document_ids == [document.document_id]


def test_concurrent_invocations(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    async def run() -> None:
        release = asyncio.Event()
        other = ReceiptDocument(format=DocumentFormat.JPEG, content=b"second")
        a = FakeAIProvider(result, release=release)
        b = FakeAIProvider(result, release=release)
        first = ProviderInvocationService(a)
        second = ProviderInvocationService(b)
        tasks = [
            asyncio.create_task(first.analyze(document)),
            asyncio.create_task(second.analyze(other)),
        ]
        await asyncio.gather(a.started.wait(), b.started.wait())
        assert all(not task.done() for task in tasks)
        release.set()
        assert await asyncio.gather(*tasks) == [result, result]
        assert a.document_ids == [document.document_id]
        assert b.document_ids == [other.document_id]

    asyncio.run(run())


def test_cancellation(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    async def run() -> None:
        fake = FakeAIProvider(result, release=asyncio.Event())
        service = ProviderInvocationService(fake)
        task = asyncio.create_task(service.analyze(document))
        await fake.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled()
        assert fake.document_ids == [document.document_id]

    asyncio.run(run())


class ProviderFailureError(Exception):
    """Synthetic provider failure."""

    def __init__(self) -> None:
        super().__init__("SYNTHETIC_PROVIDER_FAILURE")


def test_exception_translated_once(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    fake = FakeAIProvider(result, error=ProviderFailureError)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(fake).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INTERNAL_ERROR
    assert fake.document_ids == [document.document_id]


def test_invalid_document_never_reaches_provider(
    document: ReceiptDocument, result: ProviderAnalysis
) -> None:
    fake = FakeAIProvider(result)
    invalid = document.model_copy(update={"content": b""})
    with pytest.raises(ValidationError, match="content"):
        ReceiptDocument.model_validate(invalid)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(fake).analyze(invalid))
    assert failure.value.code is ProcessingErrorCode.INVALID_DOCUMENT
    assert fake.document_ids == []


@pytest.mark.parametrize("field", ["payment_verified", "payment_approved", "assessment_status"])
def test_injected_authority(
    document: ReceiptDocument, result: ProviderAnalysis, field: str
) -> None:
    invalid = result.model_copy(update={field: True})
    with pytest.raises(ValidationError) as caught:
        ProviderAnalysis.model_validate(invalid)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(FakeAIProvider(invalid)).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
    error = caught.value.errors()[0]
    assert error["loc"] == (field,)
    assert error["type"] == "extra_forbidden"


def test_constructed_result(document: ReceiptDocument) -> None:
    invalid = ProviderAnalysis.model_construct(
        document_type=DocumentType.UNKNOWN,
        languages=(ReceiptLanguage.UNKNOWN, ReceiptLanguage.BURMESE),
        quality=DocumentQuality.UNREADABLE,
    )
    with pytest.raises(ValidationError, match="unknown language must stand alone"):
        ProviderAnalysis.model_validate(invalid)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(FakeAIProvider(invalid)).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


def test_nested_copy(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    assert result.transaction is not None
    bad = result.transaction.model_copy(update={"amount": Decimal("-5")})
    invalid = result.model_copy(update={"transaction": bad})
    with pytest.raises(ValidationError) as caught:
        ProviderAnalysis.model_validate(invalid)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(FakeAIProvider(invalid)).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
    assert caught.value.errors()[0]["loc"] == ("transaction", "amount")


class BrokenProvider:
    def __init__(self, value: object) -> None:
        self.value = value

    async def analyze(self, document: ReceiptDocument) -> object:
        return self.value


def test_wrong_types(document: ReceiptDocument, result: ProviderAnalysis) -> None:
    for value in (result.model_dump(), None, document):
        # Simulate an adapter violating its annotation at runtime, only in this negative test.
        service = ProviderInvocationService(cast(AIProvider, BrokenProvider(value)))
        with pytest.raises(ProcessingError) as failure:
            asyncio.run(service.analyze(document))
        assert failure.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT


def test_no_sensitive_output(
    document: ReceiptDocument, result: ProviderAnalysis, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    service = ProviderInvocationService(FakeAIProvider(result))
    asyncio.run(service.analyze(document))
    bad = result.model_copy(update={"SYNTHETIC_UNKNOWN_KEY": True})
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(FakeAIProvider(bad)).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INVALID_PROVIDER_OUTPUT
    failing = FakeAIProvider(result, error=ProviderFailureError)
    with pytest.raises(ProcessingError) as failure:
        asyncio.run(ProviderInvocationService(failing).analyze(document))
    assert failure.value.code is ProcessingErrorCode.INTERNAL_ERROR
    output = repr(service) + str(service) + caplog.text
    for marker in (
        "SYNTHETIC_RECEIPT_BYTES",
        "SYNTHETIC_PROVIDER_TEXT",
        "မောင်မောင်",
        "SYNTHETIC_UNKNOWN_KEY",
        "SYNTHETIC_PROVIDER_FAILURE",
    ):
        assert marker not in output


def test_burmese_only_partial_result(document: ReceiptDocument) -> None:
    result = ProviderAnalysis.model_validate_json(
        '{"document_type":"PAYMENT_RECEIPT","languages":["BURMESE"],'
        '"quality":"PARTIALLY_READABLE","transaction":{"sender_name":"မမြ",'
        '"original_amount_text":"၁?၀ ကျပ်"}}'  # noqa: RUF001 - intentional Myanmar zero
    )
    service = ProviderInvocationService(FakeAIProvider(result))
    received = asyncio.run(service.analyze(document))
    assert received.model_dump_json() == result.model_dump_json()
    assert received.transaction is not None
    assert received.transaction.amount is None


def test_adapter_parses_then_service_revalidates(document: ReceiptDocument) -> None:
    class ParsingProvider:
        async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
            return parse_provider_response(
                '{"document_type":"PAYMENT_RECEIPT","languages":["BURMESE","ENGLISH"],'
                '"quality":"READABLE","transaction":{"sender_name":"မမြ Test","amount":"1.2300"}}'
            )

    result = asyncio.run(ProviderInvocationService(ParsingProvider()).analyze(document))
    assert result.transaction is not None
    assert result.transaction.sender_name == "မမြ Test"
    assert str(result.transaction.amount) == "1.2300"
