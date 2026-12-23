"""The public demo must work in a fresh clone, without private inputs or a model."""

import subprocess
import sys
from pathlib import Path

import pytest
from tools import public_demo

ROOT = Path(__file__).resolve().parents[2]


def test_demo_is_labelled_and_never_confirms_payment() -> None:
    text = public_demo.demo()
    assert text.startswith(public_demo.BANNER)
    assert text.count("=== ") == text.count("Payment remains unverified") == 7
    assert "REAL" not in text
    assert "HISTORICAL" not in text


def test_demo_reads_no_evaluation_or_model_file() -> None:
    probe = """
import sys
sys.path.insert(0, sys.argv[1])
def guard(event, args):
    if event.startswith("socket.connect"):
        raise RuntimeError(event)
    if event == "open" and isinstance(args[0], str):
        if args[0].startswith((sys.argv[1] + "/evaluations", sys.argv[1] + "/models")):
            raise RuntimeError(args[0])
sys.addaudithook(guard)
from tools import public_demo
raise SystemExit(public_demo.main([]))
"""
    done = subprocess.run(  # noqa: S603 - fixed local probe
        [sys.executable, "-I", "-c", probe, str(ROOT)], capture_output=True, check=False
    )
    assert done.returncode == 0, done.stderr.decode()


def test_demo_rejects_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert public_demo.main(["--live"]) == 2
    assert capsys.readouterr().out.startswith("usage")
