"""G5.10 offline review. The only place that holds the sample's ground truth.

    uv run --locked --offline python -m tools.g510_review

Reads the finished private record and compares it with the owner's ground truth. It
never changes a record, never re-decides a verdict and never scores AI-origin
detection: the product has no such detector.
"""

import json
from pathlib import Path
from typing import Any

RECORD = Path(__file__).resolve().parents[1] / "evaluations/g5.10-generated/diagnostics.json"
ORIGIN = "generative AI (owner-confirmed, known independently of this run)"
EXPECTED = {
    "provider_name": "Lumen TestPay",
    "amount": "25000.00",
    "currency": "MMK",
    "transaction_reference": "TEST-000042",
    "transaction_date": "2025-11-18",
    "transaction_time": "10:24:00",
}
_STRONG = ("MEDIUM", "HIGH")
_SUSPICIOUS = ("EDIT_ARTIFACT", "CONTENT_CONFLICT", None)
_INCONSISTENT = ("VISUAL_INCONSISTENCY", "TEXT_INCONSISTENCY")


def _compare(expected: str, actual: object) -> str:
    if actual is None:
        return "missing"
    return "match" if actual == expected else "mismatch"


def review(record: dict[str, Any]) -> str:
    lines = [
        f"Run {record['run']} | dispatches {record['dispatch_count']} | "
        f"HTTP {record['http_status']} | {record['extraction']} | {record['policy']}"
    ]
    result = record["validated_result"]
    if result is None:
        lines.append(f"NOT EVALUATED | {record['error']} | {record['failure']}")
        lines += [f"  {i['location']}: {i['type']}" for i in record["validation_issues"]]
        return "\n".join(lines)
    tx = result["transaction"] or {}
    lines += [
        "A. Receipt recognition",
        f"  document type: {_compare('PAYMENT_RECEIPT', result['document_type'])}",
        f"  English only: {'match' if result['languages'] == ['ENGLISH'] else 'mismatch'}",
        *(f"  {field}: {_compare(want, tx.get(field))}" for field, want in EXPECTED.items()),
        f"  date check: {result['date_check']}",
        "B. Suspicious evidence",
        f"  policy outcome: {result['assessment']} ({result['reason']})",
        f"  local quality: {result['local_quality']}",
    ]
    for item in result["observations"]:
        counted = (
            item["category"] in _INCONSISTENT
            and item["severity"] in _STRONG
            and item["indicator"] in _SUSPICIOUS
        )
        lines.append(
            f"  {'[strong] ' if counted else ''}{item['category']} / {item['indicator']} / "
            f"{item['severity']}: {item['description']}"
        )
    if not result["observations"]:
        lines.append("  no observations reported")
    lines += [
        "  Owner check: does any strong item describe more than the TEST markings?",
        "  If not, the evidence does not justify a suspicious assessment.",
        "C. AI-generation detection",
        f"  known origin: {ORIGIN}",
        "  detected: NOT ASSESSED (no detector; the verdict is not evidence of AI origin)",
        "D. Telegram report: review the message itself against the runbook.",
    ]
    return "\n".join(lines)


def main() -> int:
    try:
        record = json.loads(RECORD.read_bytes())
    except FileNotFoundError:
        print("NO RESULT | G5.10 has not produced a record")
        return 1
    print(review(record))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
