"""Check public projections and ordinary exception paths with synthetic canaries."""

import asyncio
import logging
import traceback
from typing import cast

import pytest
from app.errors import ProcessingError, ProcessingErrorCode
from app.providers.parsing import MAX_RESPONSE_BYTES, parse_provider_response
from app.schemas.document import ReceiptDocument
from app.schemas.enums import AssessmentStatus, DocumentFormat
from app.schemas.provider import ProviderAnalysis
from app.services.provider_invocation import ProviderInvocationService

PAYLOAD = (
    '{"document_type":"PAYMENT_RECEIPT","quality":"READABLE","languages":["ENGLISH"],'
    '"transaction":{"sender_name":"CANARY_SENDER","recipient_name":"CANARY_RECIPIENT",'
    '"transaction_reference":"CANARY_REFERENCE"},"CANARY_FIELD":"CANARY_RAW_RESPONSE"}'
)


def test_public_vocabulary() -> None:
    expected = set(
        [
            "UNSUPPORTED_FILE",
            "PDF_UNAVAILABLE",
            "FILE_TOO_LARGE",
            "INVALID_DOCUMENT",
            "PROVIDER_TIMEOUT",
            "PROVIDER_RATE_LIMITED",
            "PROVIDER_UNAVAILABLE",
            "PROVIDER_RESPONSE_TOO_LARGE",
            "INVALID_PROVIDER_OUTPUT",
            "UNAUTHORIZED_USER",
            "INTERNAL_ERROR",
        ]
    )
    assert {code.value for code in ProcessingErrorCode} == expected
    assert expected.isdisjoint(AssessmentStatus)
    for code in ProcessingErrorCode:
        error = ProcessingError(code)
        assert error.public() == {"code": code.value, "message": str(error)}
        assert error.args == (str(error),)
        assert str(error)
    with pytest.raises(TypeError, match="Expected a processing error code"):
        ProcessingError(cast(ProcessingErrorCode, "CANARY_UNTRUSTED"))


def _check_detached(error: ProcessingError, code: ProcessingErrorCode) -> None:
    assert type(error) is ProcessingError
    assert error.code is code
    assert error.__cause__ is None
    assert error.__context__ is None
    assert vars(error) == {"code": code}
    assert error.public() == ProcessingError(code).public()
    record = logging.LogRecord(
        "test",
        logging.ERROR,
        __file__,
        0,
        "processing failed",
        (),
        (type(error), error, error.__traceback__),
    )
    representations = (
        str(error),
        repr(error),
        repr(error.args),
        repr(vars(error)),
        repr(error.public()),
        "".join(traceback.format_exception(error)),
        logging.Formatter().format(record),
    )
    for text in representations:
        assert "CANARY_" not in text


@pytest.mark.parametrize(
    "raw",
    [
        PAYLOAD,
        '{"CANARY_DUPLICATE":1,"CANARY_DUPLICATE":2}',
        '{"CANARY_RAW_RESPONSE":',
        b"CANARY_ENCODING\xff",
    ],
)
def test_parser_detaches_errors(raw: str | bytes) -> None:
    with pytest.raises(ProcessingError) as caught:
        parse_provider_response(raw)
    _check_detached(caught.value, ProcessingErrorCode.INVALID_PROVIDER_OUTPUT)


class FailingProvider:
    def __init__(self, scenario: str) -> None:
        self.scenario = scenario

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if self.scenario == "adapter_validation":
            return ProviderAnalysis.model_validate_json(PAYLOAD)
        if self.scenario == "parser":
            return parse_provider_response(PAYLOAD)
        if self.scenario == "size":
            return parse_provider_response("CANARY_RAW_RESPONSE" + " " * MAX_RESPONSE_BYTES)
        if self.scenario == "timeout":
            raise TimeoutError("CANARY_UNKNOWN_TIMEOUT")
        if self.scenario == "classified_timeout":
            raise ProcessingError(ProcessingErrorCode.PROVIDER_TIMEOUT)
        if self.scenario == "invalid_code":
            invalid = ProcessingError(ProcessingErrorCode.PROVIDER_TIMEOUT)
            invalid.code = cast(ProcessingErrorCode, "CANARY_INVALID_CODE")
            raise invalid
        if self.scenario == "known":
            error = ProcessingError(ProcessingErrorCode.PROVIDER_RATE_LIMITED)
            error.args = ("CANARY_RAW_MESSAGE",)
            error.add_note("CANARY_NOTE")
            raise error from ValueError("CANARY_API_KEY")
        raise RuntimeError("CANARY_INTERNAL CANARY_API_KEY")


@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        ("adapter_validation", ProcessingErrorCode.INVALID_PROVIDER_OUTPUT),
        ("parser", ProcessingErrorCode.INVALID_PROVIDER_OUTPUT),
        ("size", ProcessingErrorCode.PROVIDER_RESPONSE_TOO_LARGE),
        ("timeout", ProcessingErrorCode.INTERNAL_ERROR),
        ("known", ProcessingErrorCode.PROVIDER_RATE_LIMITED),
        ("classified_timeout", ProcessingErrorCode.PROVIDER_TIMEOUT),
        ("invalid_code", ProcessingErrorCode.INTERNAL_ERROR),
        ("unexpected", ProcessingErrorCode.INTERNAL_ERROR),
    ],
)
def test_service_detaches_errors(
    scenario: str, code: ProcessingErrorCode, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    service = ProviderInvocationService(FailingProvider(scenario))
    document = ReceiptDocument(format=DocumentFormat.PNG, content=b"CANARY_RECEIPT")
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(service.analyze(document))
    _check_detached(caught.value, code)
    assert "CANARY_" not in caplog.text


def test_wrong_input_type() -> None:
    service = ProviderInvocationService(FailingProvider("unexpected"))
    with pytest.raises(ProcessingError) as caught:
        asyncio.run(service.analyze(cast(ReceiptDocument, {"content": b"synthetic"})))
    _check_detached(caught.value, ProcessingErrorCode.INVALID_DOCUMENT)


def test_caller_owned_context() -> None:
    async def run() -> None:
        service = ProviderInvocationService(FailingProvider("known"))
        document = ReceiptDocument(format=DocumentFormat.PNG, content=b"synthetic")
        caller = LookupError("caller-owned")
        try:
            raise caller
        except LookupError:
            with pytest.raises(ProcessingError) as parsed:
                parse_provider_response(PAYLOAD)
            with pytest.raises(ProcessingError) as invoked:
                await service.analyze(document)
        for error in (parsed.value, invoked.value):
            assert error.__context__ is caller
            assert error.__cause__ is None
            assert "caller-owned" not in str(error.public())
            assert "CANARY_" not in "".join(traceback.format_exception(error))

    asyncio.run(run())
