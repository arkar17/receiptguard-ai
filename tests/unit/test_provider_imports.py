"""Check cold imports without relying on modules already cached by pytest."""

import subprocess
import sys
from pathlib import Path


def test_isolated_provider_imports() -> None:
    # The subprocess has no inherited credentials. Install guards before importing the app.
    probe = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])

def guard(event, args):
    if event == 'open' and Path(str(args[0])).name == '.env':
        raise AssertionError('dotenv read')
    if event.startswith('socket.'):
        raise AssertionError('network operation')
    if event == 'import' and args[0] in ('app.config', 'google.genai', 'openai'):
        raise AssertionError('unexpected settings or vendor dependency')

sys.addaudithook(guard)
from app.providers.base import AIProvider
from app.services.provider_invocation import ProviderInvocationService
from tests.fakes.ai_provider import FakeAIProvider
assert 'app.config' not in sys.modules
import os
class Guard(dict):
    def get(self, key, default=None):
        if key.endswith(('_KEY', '_TOKEN', '_CREDENTIALS')):
            raise AssertionError('credential lookup')
        return default
    __getitem__ = get
os.environ = Guard()
import app.providers.gemini
assert 'google.genai' not in sys.modules
"""
    root = Path(__file__).resolve().parents[2]
    subprocess.run(  # noqa: S603 - fixed local interpreter and source, no shell
        [sys.executable, "-I", "-c", probe, str(root)], env={}, check=True
    )
