# ADR-0001: Python 3.13 with uv for environment and dependency management

- **Status:** Accepted (G1.1) — subject to engineering review
- **Date:** 2026-12-14

## Context

ReceiptGuard AI needs a reproducible Python environment on the owner's Apple
Silicon Mac (system Python 3.14.6) and, later, in a deployment target. The AI
and Telegram ecosystems (Pydantic, google-genai, python-telegram-bot) are
Python-first. The system Python must not be modified.

## Decision

1. Use **Python 3.13**, pinned with `.python-version` (`3.13`) and
   `requires-python = ">=3.13,<3.14"`.
2. Use **uv** for interpreter provisioning, the project-local `.venv`,
   dependency resolution and command execution (`uv run`).
3. Commit **`uv.lock`**; install with `uv sync --locked` and verify with
   `uv lock --check`.
4. Declare dependencies with lower bounds at the verified versions and upper
   bounds at the next major version (Ruff: next minor, since it is pre-1.0 and
   adds rules in minor releases). Exact versions live in `uv.lock`.
5. Build/install the `app` package with the `uv_build` backend so imports work
   under `uv run` without `PYTHONPATH` changes.
6. Development tools live in a PEP 735 `dev` dependency group (installed by
   default by `uv sync`).

## Alternatives considered

| Alternative | Why not chosen |
| --- | --- |
| Python 3.14 (system) | Newest release; third-party wheel availability for future AI/PDF/image dependencies is less certain. Revisit later. |
| Python 3.12 | Works, but 3.13 is supported by all current foundation dependencies and has a longer support window. |
| pip + venv + requirements.txt | No integrated lockfile or interpreter management; more manual steps. |
| Poetry / PDM | Capable, but uv is faster, manages Python itself, and is already installed. |
| `src/` layout | Prompt-specified `app/` layout kept; `uv_build` supports it with `module-root = ""`. |

## Rationale

uv provides a single tool for Python version, venv, locking and running, with
a cross-platform lockfile. Python 3.13 support was verified from PyPI metadata
for every foundation dependency and confirmed locally by installing and running
the test suite.

## Consequences

- Contributors need uv installed; `uv sync --locked` reproduces the environment.
- Raising the Python version later means updating `.python-version`,
  `requires-python`, Ruff/mypy targets and re-locking.
- The installed top-level package is named `app`, a generic name; acceptable
  inside an isolated venv for an application (not a published library).

## Known limitations

- Reproducibility depends on the package index remaining available; no
  private mirror or vendored wheels.
- `uv_build` is pinned to `<0.14.0`, matching uv 0.13.x; upgrading uv may
  require bumping this bound.
