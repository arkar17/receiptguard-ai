"""G5.8.1 offline preview of the restricted Telegram demonstration. No network, no model.

Drives the real PinnedDemo (admission, pin checks, attempt ledger, G5.6-v3 policy,
local quality screen and renderer) through local fakes for Telegram and Gemini.
The provider responses are FICTIONAL and assigned by dispatch order, not by
image: they are not predictions of what the model will say in the live demo.
Sample names are deliberately not shown next to outcomes.

    uv run --locked --offline python -m tools.demo_preview
"""

import asyncio
import json
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from app.bot.demo import PINS, AttemptLedger, PinnedDemo
from app.config import AppSettings
from app.errors import ProcessingError
from app.errors import ProcessingErrorCode as Code
from app.providers.base import AIProvider
from app.schemas.document import ReceiptDocument
from app.schemas.provider import ProviderAnalysis
from pydantic import SecretStr
from telegram import Message

from tools.dataset import OUTPUT
from tools.telegram_preview import _claims

BANNER = "🧪 OFFLINE PREVIEW — fictional example, NOT live model output."

_TOKEN = SecretStr("1:offline-preview-not-a-token")
_EDIT = {
    "category": "VISUAL_INCONSISTENCY",
    "severity": "HIGH",
    "indicator": "EDIT_ARTIFACT",
    "description": "Fictional preview observation.",
}


class _Bot:
    """Collect replies. Nothing leaves the process."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def send_message(self, *, chat_id: int, text: str, **_: Any) -> None:
        self.texts.append(text)


class _Stream(httpx.AsyncByteStream):
    def __init__(self, data: bytes) -> None:
        self._data = data

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._data


def _files(images: dict[str, bytes]) -> httpx.MockTransport:
    """Local stand-in for Telegram getFile and the file download."""

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            file_id = request.content.decode().removeprefix("file_id=")
            info = {"file_id": file_id, "file_path": f"documents/{file_id}.png"}
            return httpx.Response(
                200, stream=_Stream(json.dumps({"ok": True, "result": info}).encode())
            )
        file_id = request.url.path.rsplit("/", 1)[-1].removesuffix(".png")
        return httpx.Response(200, stream=_Stream(images[file_id]))

    return httpx.MockTransport(respond)


class _Fictional:
    def __init__(self, outcome: ProviderAnalysis | Code) -> None:
        self._outcome = outcome

    async def analyze(self, document: ReceiptDocument) -> ProviderAnalysis:
        if isinstance(self._outcome, Code):
            raise ProcessingError(self._outcome)
        return self._outcome


def _message(update_id: int, **fields: Any) -> Message:
    data = {
        "message_id": update_id,
        "date": 1700000000,
        "chat": {"id": 1, "type": "private"},
        "from": {"id": 1, "is_bot": False, "first_name": "Preview"},
        **fields,
    }
    return Message.de_json(data, None)


def _document(update_id: int, pin_index: int | None, name: str | None = None) -> Message:
    if pin_index is None:
        file_id, size = "other", 1234
    else:
        pin = PINS[pin_index]
        file_id, size, name = f"pin{pin_index}", pin.size, name or pin.file_name
    document = {"file_id": file_id, "file_unique_id": file_id, "file_name": name, "file_size": size}
    return _message(update_id, document={**document, "mime_type": "image/png"})


async def _session(
    folder: Path, steps: list[tuple[str, Message]], outcomes: list[ProviderAnalysis | Code]
) -> list[tuple[str, list[str]]]:
    images = {f"pin{i}": (OUTPUT / p.file_name).read_bytes() for i, p in enumerate(PINS)}
    images["other"] = b"\x89PNG\r\n\x1a\n" + b"\x00" * 1226
    queue = list(outcomes)

    @asynccontextmanager
    async def provider() -> AsyncIterator[AIProvider]:
        yield _Fictional(queue.pop(0))

    settings = AppSettings(_env_file=None, telegram_bot_token=_TOKEN)
    demo = PinnedDemo(settings, provider, lambda: _files(images), AttemptLedger(folder))
    bot = _Bot()
    shown: list[tuple[str, list[str]]] = []
    for update_id, (title, item) in enumerate(steps, start=1):
        before = len(bot.texts)
        await demo.handle(bot, update_id, item)  # type: ignore[arg-type]
        shown.append((title, bot.texts[before:]))
    return shown


def previews() -> list[tuple[str, list[str]]]:
    complete = _claims([])
    edited = _claims([_EDIT])
    first = [
        ("/start", _message(1, text="/start")),
        ("A photo (rejected, never analyzed)", _message(2, photo=[_photo()])),
        ("An unapproved PNG file (rejected, never analyzed)", _document(3, None, "receipt.png")),
        ("A PDF (rejected)", _document(4, None, "statement.pdf")),
        ("Approved file 1 — fictional edit observation", _document(5, 0)),
        ("Approved file 1 again (duplicate, never re-sent)", _document(6, 0)),
        ("Approved file 2 — fictional response: complete, no observations", _document(7, 1)),
        (
            "Approved file 3 — fictional response with local image quality check",
            _document(8, 2),
        ),
        ("Any message after the allowance", _message(9, text="/help")),
    ]
    other = ProviderAnalysis.model_validate_json(
        '{"document_type":"OTHER_DOCUMENT","languages":["UNKNOWN"],'
        '"quality":"READABLE","observations":[]}'
    )
    second = [
        ("Approved file — fictional service failure", _document(1, 1)),
        ("Missing provider name — fictional extraction", _document(2, 0)),
        ("Receipt not recognized — fictional classification", _document(3, 2)),
    ]
    with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
        shown = asyncio.run(_session(Path(one) / "ledger", first, [edited, complete, complete]))
        shown += asyncio.run(
            _session(
                Path(two) / "ledger",
                second,
                [Code.PROVIDER_UNAVAILABLE, _claims([], provider_name=None), other],
            )
        )
    return shown


def _photo() -> dict[str, object]:
    return {"file_id": "photo", "file_unique_id": "photo", "width": 800, "height": 600}


def markdown() -> str:
    parts = [
        "# G5.8.1 — English Telegram previews",
        "",
        "Generated by `python -m tools.demo_preview` with two isolated mock sessions.",
        "**Fictional examples only.** The second session begins at the service failure.",
        "The first line in each block labels the preview and is never sent to Telegram.",
        "Telegram displays `<b>` as bold and `<code>` as fixed-width text. Myanmar script",
        "appears only in extracted values. These examples do not reproduce live outcomes.",
    ]
    for title, texts in previews():
        parts += ["", f"## {title}", ""]
        if not texts:
            parts.append("_(no reply)_")
        for text in texts:
            parts += ["```text", BANNER, "", text, "```"]
    return "\n".join(parts) + "\n"


def main(argv: list[str]) -> int:
    if argv:
        print("DISABLED")
        return 2
    sys.stdout.write(markdown())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
