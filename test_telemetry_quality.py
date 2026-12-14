"""Test the telemetry timestamp checks."""

import unittest

from telemetry_quality import QualityFinding, check_timestamps


class TestTelemetryQuality(unittest.TestCase):
    """Test common cases for telemetry timestamps."""

    def test_regular_50_hz_samples_pass(self) -> None:
        """Check that samples 20 ms apart pass."""
        self.assertEqual(check_timestamps([0.0, 0.02, 0.04, 0.06]), [])

    def test_gap_reports_its_bounds(self) -> None:
        """Check that a gap reports the timestamps on both sides."""
        self.assertEqual(
            check_timestamps([0.0, 0.02, 0.08]),
            [QualityFinding("timestamp_gap", 2, 0.02, 0.08)],
        )

    def test_gap_at_limit_passes(self) -> None:
        """Check that a 30 ms gap passes."""
        self.assertEqual(check_timestamps([0.02, 0.05]), [])

    def test_repeated_and_decreasing_timestamps_are_reported(self) -> None:
        """Check that repeated timestamps and timestamps that go backward are flagged."""
        self.assertEqual(
            check_timestamps([0.02, 0.02, 0.0]),
            [
                QualityFinding("timestamp_order", 1, 0.02, 0.02),
                QualityFinding("timestamp_order", 2, 0.02, 0.0),
            ],
        )

    def test_invalid_sample_breaks_the_interval(self) -> None:
        """Check that we skip measuring a gap across an invalid timestamp."""
        for invalid in (None, -0.02, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                self.assertEqual(
                    check_timestamps([0.0, invalid, 0.08]),
                    [QualityFinding("invalid_timestamp", 1)],
                )

    def test_fewer_than_two_samples_is_insufficient(self) -> None:
        """Check that zero or one sample is reported as too few."""
        for timestamps in ([], [0.0]):
            with self.subTest(timestamps=timestamps):
                self.assertEqual(
                    check_timestamps(timestamps),
                    [QualityFinding("insufficient_samples")],
                )
