"""Exercise the one-use R3 path only with generated images and mock transports."""

import asyncio
import json
from unittest.mock import patch

import httpx2
import pytest
from app import telegram_kbzpay as runner
from app.errors import ProcessingError
from app.kbzpay_records import Records
from app.providers.gemini_schema import PROMPT_V4

from tests.unit.test_g59_kbzpay import Run, doc
from tests.unit.test_g59_kbzpay import image as image
from tests.unit.test_g59_kbzpay import records as records
from tests.unit.test_g59_r2 import history as history
from tests.unit.test_g59_r2 import launch, snapshot
from tests.unit.test_telegram import TOKEN


@pytest.fixture
def failed_r2(history: Records, image: bytes, monkeypatch: pytest.MonkeyPatch) -> Records:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    test = Run(history, image, doc(image))
    test.gemini.responses[0] = lambda: httpx2.Response(503)
    with pytest.raises(ProcessingError):
        launch(test)
    return history


def recover(test: Run) -> None:
    asyncio.run(
        runner._session(
            test.request, lambda: test.files, test.gemini, root=test.db.root, seconds=4, r3=True
        )
    )


@pytest.mark.parametrize("unavailable", [False, True])
def test_r3_only_once(failed_r2: Records, image: bytes, unavailable: bool) -> None:
    root = failed_r2.root
    prior = snapshot(root)
    prior.update({p: p.read_bytes() for p in (root / "g5.9-r2").iterdir()})
    assert runner.main(["--check-r2"]) == 1
    assert runner.main(["--check-r3"]) == 0
    folder = root / "g5.9-r3"
    assert not folder.exists()
    test = Run(failed_r2, image, doc(image), doc(image))
    if unavailable:
        test.gemini.responses[0] = lambda: httpx2.Response(503)
        with pytest.raises(ProcessingError):
            recover(test)
        assert "No assessment was performed" in test.api.texts[-1]
    else:
        recover(test)
        assert "Payment remains unverified" in test.api.texts[-1]
    (client,) = test.gemini.clients
    (request,) = client.requests
    assert json.loads(request.content)["systemInstruction"]["parts"] == [{"text": PROMPT_V4}]
    for name in ("reserved.json", "diagnostics.json"):
        record = json.loads((folder / name).read_bytes())
        assert record["run"] == "G5.9-R3"
        assert record["policy"] == "G5.6-v3"
        assert record["extraction"] == "extraction-v4"
    report = json.loads((folder / "diagnostics.json").read_bytes())
    assert report["dispatch_count"] == 1
    assert report["http_status"] == (503 if unavailable else 200)
    assert runner.main(["--check-r3"]) == 1
    with pytest.raises(FileExistsError):
        recover(test)
    assert len(client.requests) == 1
    assert {p: p.read_bytes() for p in prior} == prior


@pytest.mark.parametrize("name", ["reserved.json", "diagnostics.json"])
def test_recovery_requires_exact_r2(failed_r2: Records, image: bytes, name: str) -> None:
    (failed_r2.root / "g5.9-r2" / name).write_bytes(b"{}")
    with (
        patch.object(runner, "restricted_settings") as settings,
        pytest.raises(ValueError, match=r"^$"),
    ):
        recover(Run(failed_r2, image))
    settings.assert_not_called()


def test_r3_requires_separate_flag() -> None:
    with patch.object(runner, "_session") as session:
        assert runner.main([runner._AUTHORIZE_R3, "extra"]) == 2
        session.assert_not_called()
