"""Validate elapsed timestamps in a single telemetry stream."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import isclose, isfinite
from typing import Literal


RULESET_VERSION = "telemetry-v1"
MAX_GAP_SECONDS = 0.030
GAP_TOLERANCE_SECONDS = 1e-9


@dataclass(frozen=True)
class QualityFinding:
    """Record which rule failed and, when applicable, which samples were involved."""

    rule: Literal[
        "insufficient_samples", "invalid_timestamp", "timestamp_order", "timestamp_gap"
    ]
    sample_index: int | None = None
    previous_seconds: float | None = None
    current_seconds: float | None = None


def check_timestamps(timestamps: Sequence[float | None]) -> list[QualityFinding]:
    """Check elapsed seconds in recording order for invalid values and timing issues.

    Report streams with fewer than two samples, invalid timestamps, repeated or
    decreasing timestamps, and gaps that exceed the allowed interval.
    """
    findings: list[QualityFinding] = []
    if len(timestamps) < 2:
        findings.append(QualityFinding("insufficient_samples"))

    previous_seconds: float | None = None
    for sample_index, current_seconds in enumerate(timestamps):
        if (
            current_seconds is None
            or not isfinite(current_seconds)
            or current_seconds < 0
        ):
            findings.append(QualityFinding("invalid_timestamp", sample_index))
            # Clear the previous timestamp so we skip measuring across the invalid sample.
            previous_seconds = None
            continue

        if previous_seconds is not None:
            elapsed_seconds = current_seconds - previous_seconds
            if elapsed_seconds <= 0:
                findings.append(
                    QualityFinding(
                        "timestamp_order", sample_index, previous_seconds, current_seconds
                    )
                )
            # Allow for floating-point rounding at the gap limit.
            elif elapsed_seconds > MAX_GAP_SECONDS and not isclose(
                elapsed_seconds,
                MAX_GAP_SECONDS,
                rel_tol=0.0,
                abs_tol=GAP_TOLERANCE_SECONDS,
            ):
                findings.append(
                    QualityFinding(
                        "timestamp_gap", sample_index, previous_seconds, current_seconds
                    )
                )

        previous_seconds = current_seconds

    return findings
