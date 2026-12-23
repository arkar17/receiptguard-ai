"""Bounded child process without network access, credentials or a shell.

The operating-system sandbox denies networking and file writes. The child checks
the network block itself and refuses to touch the image without it, so a missing
sandbox makes the check unavailable instead of silently weaker.
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from app.origin.artifacts import LocalCheckError
from app.schemas.enums import DocumentFormat
from app.schemas.origin import LocalFailure

SANDBOX = Path("/usr/bin/sandbox-exec")
PROFILE = "(version 1)(allow default)(deny network*)(deny file-write*)"
# sandbox-exec exit status when a profile cannot be applied, as inside another sandbox.
_SANDBOX_REFUSED = 71
MAX_INPUT = 20 * 1024 * 1024
MAX_OUTPUT = 64 * 1024
# ONNX Runtime wheels send usage telemetry unless this is set before import.
ENVIRONMENT = {"ORT_DISABLE_TELEMETRY": "1", "LC_ALL": "C.UTF-8", "PATH": "/usr/bin:/bin"}


def _execute(command: list[str], data: bytes, timeout: float) -> tuple[int, bytes]:
    process = subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=ENVIRONMENT,
        cwd="/",
        start_new_session=True,
    )
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:
        raise LocalCheckError(LocalFailure.PROCESS_FAILED)
    expired = threading.Event()

    def stop() -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)

    def expire() -> None:
        expired.set()
        stop()

    def feed() -> None:
        with contextlib.suppress(OSError):
            stdin.write(data)
        with contextlib.suppress(OSError):
            stdin.close()

    timer = threading.Timer(timeout, expire)
    writer = threading.Thread(target=feed, daemon=True)
    timer.start()
    writer.start()
    try:
        output = stdout.read(MAX_OUTPUT + 1)
        if len(output) > MAX_OUTPUT:
            raise LocalCheckError(LocalFailure.OUTPUT_LIMIT)
        status = process.wait()
    finally:
        timer.cancel()
        if process.poll() is None:
            stop()
        process.wait()
        writer.join()
        stdout.close()
    if expired.is_set():
        raise LocalCheckError(LocalFailure.TIMEOUT)
    return status, output


def _reject_constant(_value: str) -> Any:
    raise ValueError("non-finite number")


def run_worker(
    task: str,
    image: bytes,
    fmt: DocumentFormat,
    artifact: tuple[Path, int, str],
    timeout: float,
    *,
    module: str = "app.origin.worker",
) -> dict[str, Any]:
    """Run one task. Only the image bytes and format describe the sample."""
    if not image or len(image) > MAX_INPUT or fmt not in (DocumentFormat.PNG, DocumentFormat.JPEG):
        raise LocalCheckError(LocalFailure.IMAGE_REJECTED)
    if not SANDBOX.is_file():
        raise LocalCheckError(LocalFailure.ISOLATION_UNAVAILABLE)
    path, size, digest = artifact
    child = [sys.executable, "-I", "-m", module, task, fmt.value, str(path), str(size), digest]
    try:
        status, output = _execute([str(SANDBOX), "-p", PROFILE, *child], image, timeout)
        if status == _SANDBOX_REFUSED and not output:
            # Already sandboxed. The child still refuses unless networking is blocked.
            status, output = _execute(child, image, timeout)
    except OSError:
        raise LocalCheckError(LocalFailure.PROCESS_FAILED) from None
    if status != 0:
        raise LocalCheckError(LocalFailure.PROCESS_FAILED)
    try:
        result = json.loads(output, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise LocalCheckError(LocalFailure.MALFORMED_OUTPUT) from None
    if not isinstance(result, dict):
        raise LocalCheckError(LocalFailure.MALFORMED_OUTPUT)
    if "failure" in result:
        try:
            failure = LocalFailure(result["failure"])
        except ValueError:
            failure = LocalFailure.MALFORMED_OUTPUT
        raise LocalCheckError(failure)
    return result
