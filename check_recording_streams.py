"""Check that a recording has the files required for review."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from check_aloha_episode import TELEMETRY_PATH


CAMERA_PATH = TELEMETRY_PATH.parent / "aloha_camera_000.mp4"
REQUIRED_STREAMS = ("telemetry", "camera")


@dataclass(frozen=True)
class StreamFinding:
    """Name the stream and describe the problem with its file."""

    stream: str
    rule: Literal["missing_stream", "empty_stream"]


def check_required_streams(streams: Mapping[str, Path]) -> list[StreamFinding]:
    """Report required files that are missing or empty."""
    findings: list[StreamFinding] = []

    for stream_name in REQUIRED_STREAMS:
        path = streams.get(stream_name)
        if path is None or not path.is_file():
            findings.append(StreamFinding(stream_name, "missing_stream"))
        elif path.stat().st_size == 0:
            findings.append(StreamFinding(stream_name, "empty_stream"))

    return findings


def print_results(label: str, streams: Mapping[str, Path]) -> None:
    """Print the result for one recording."""
    findings = check_required_streams(streams)
    print(f"{label}: {len(findings)} findings")

    for finding in findings:
        print(f"  {finding.rule}: {finding.stream}")


def main() -> None:
    """Compare a recording with both files to one missing its camera."""
    print_results("Both files present", {
        "telemetry": TELEMETRY_PATH,
        "camera": CAMERA_PATH,
    })
    print_results("Camera omitted", {"telemetry": TELEMETRY_PATH})


if __name__ == "__main__":
    main()
