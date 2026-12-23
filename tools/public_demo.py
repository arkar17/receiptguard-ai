"""Safe offline demo for a fresh clone. No network, credentials or private files.

    uv run --locked --offline python -m tools.public_demo

Runs the real G5.12-v5 policy and the real Telegram renderer on fictional receipt
values and simulated provenance states. Nothing here is model output.
"""

import sys

from app.bot.combined_report import render_combined

from tools.g512_evaluate import simulated_outcomes

BANNER = "OFFLINE DEMO | fictional receipts, simulated provenance | not live model output"


def demo() -> str:
    parts = [BANNER]
    for number, item in enumerate(simulated_outcomes(), 1):
        parts += [
            "",
            f"=== {number}. {item.title}",
            f"[{item.origin_source} | {item.receipt_source}]",
            "",
            render_combined(item.result),
        ]
    return "\n".join(parts) + "\n"


def main(arguments: list[str]) -> int:
    if arguments:
        print("usage: python -m tools.public_demo")
        return 2
    sys.stdout.write(demo())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
