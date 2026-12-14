"""Per-role metrics for a local JSONL dataset."""

import json
from pathlib import Path

from .classifier import ROLES, classify


def evaluate(path: Path) -> dict:
    counts = {role: {"support": 0, "predicted": 0, "true_positive": 0} for role in ROLES}
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                expected, message = row["role"], row["text"]
                if expected not in counts or not isinstance(message, str) or not message.strip():
                    raise ValueError
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{number}: expected a role and non-empty text") from exc
            predicted = classify(message).role
            counts[expected]["support"] += 1
            counts[predicted]["predicted"] += 1
            if predicted == expected:
                counts[predicted]["true_positive"] += 1
    for stats in counts.values():
        stats["precision"] = round(stats["true_positive"] / stats["predicted"], 3) if stats["predicted"] else None
        stats["recall"] = round(stats["true_positive"] / stats["support"], 3) if stats["support"] else None
    return counts
