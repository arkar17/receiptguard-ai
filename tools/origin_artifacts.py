"""Verify the pinned G5.11 artifacts, or fetch them on explicit request.

    uv run --locked --offline python -m tools.origin_artifacts          # verify, offline
    uv run --locked --offline python -m tools.origin_artifacts --fetch  # public download

The application never downloads. A fetched file is stored only if its size and
SHA-256 match the pins in app/origin/artifacts.py.
"""

import sys
import urllib.request
from hashlib import sha256

from app.origin.artifacts import DETECTRA, TRUST_LIST, Artifact, LocalCheckError


def fetch(artifact: Artifact) -> None:
    if not artifact.url.startswith("https://"):
        raise SystemExit("REFUSED | HTTPS only")
    with urllib.request.urlopen(artifact.url, timeout=60) as response:  # noqa: S310 - pinned HTTPS
        data = response.read(artifact.size + 1)
    if len(data) != artifact.size or sha256(data).hexdigest() != artifact.digest:
        raise SystemExit(f"REFUSED | {artifact.name} does not match its pin")
    artifact.path.parent.mkdir(parents=True, exist_ok=True)
    artifact.path.write_bytes(data)


def main(arguments: list[str]) -> int:
    if arguments not in ([], ["--fetch"]):
        print("usage: python -m tools.origin_artifacts [--fetch]")
        return 2
    ready = True
    for artifact in (DETECTRA, TRUST_LIST):
        try:
            artifact.read()
        except LocalCheckError as error:
            if arguments:
                fetch(artifact)
                artifact.read()
            else:
                ready = False
                print(f"{error.failure} | {artifact.name}")
                continue
        print(f"VERIFIED | {artifact.name} | {artifact.size:,} bytes | {artifact.digest}")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
