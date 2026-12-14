"""Build a quality report for one ALOHA episode and two test cases."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path

from check_aloha_episode import (
    EPISODE_INDEX,
    GAP_START,
    GAP_STOP,
    TELEMETRY_PATH,
    load_episode_timestamps,
)
from check_recording_streams import CAMERA_PATH, check_required_streams
from telemetry_quality import RULESET_VERSION, check_timestamps


DATASET_NAME = "lerobot/aloha_sim_transfer_cube_human"
DATASET_REVISION = "6a43d500f101255823a9d2b9dc244eeb01a2cd31"


def assess_case(
    name: str,
    streams: Mapping[str, Path],
    timestamps: Sequence[float | None],
) -> dict[str, object]:
    """Run both quality checks and record whether the case can proceed to export."""
    stream_findings = check_required_streams(streams)
    timestamp_findings = check_timestamps(timestamps)

    return {
        "case": name,
        "sample_count": len(timestamps),
        "eligible_for_export": not stream_findings and not timestamp_findings,
        "stream_findings": [asdict(finding) for finding in stream_findings],
        "timestamp_findings": [asdict(finding) for finding in timestamp_findings],
    }


def main() -> None:
    """Print a report for the original episode and both test cases."""
    timestamps = load_episode_timestamps(TELEMETRY_PATH, EPISODE_INDEX)
    if len(timestamps) <= GAP_STOP:
        raise ValueError("The episode needs samples on both sides of the injected gap.")

    streams = {"telemetry": TELEMETRY_PATH, "camera": CAMERA_PATH}

    # Keep the timestamps on either side so the checker can measure the gap.
    timestamps_with_gap = timestamps[:GAP_START] + timestamps[GAP_STOP:]

    report = {
        "dataset": DATASET_NAME,
        "dataset_revision": DATASET_REVISION,
        "episode_index": EPISODE_INDEX,
        "timestamp_ruleset": RULESET_VERSION,
        "cases": [
            assess_case("original", streams, timestamps),
            assess_case("injected_gap", streams, timestamps_with_gap),
            assess_case("camera_omitted", {"telemetry": TELEMETRY_PATH}, timestamps),
        ],
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
