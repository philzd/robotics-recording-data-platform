"""Check timestamps from one ALOHA episode."""

from pathlib import Path

import pyarrow.parquet as parquet

from telemetry_quality import RULESET_VERSION, check_timestamps


TELEMETRY_PATH = Path(__file__).resolve().parent / "data" / "aloha_file_000.parquet"
EPISODE_INDEX = 0
GAP_START = 100
GAP_STOP = 110


def load_episode_timestamps(path: Path, episode_index: int) -> list[float | None]:
    """Read one episode's timestamps in frame order."""
    table = parquet.read_table(
        path,
        columns=["frame_index", "timestamp"],
        filters=[("episode_index", "=", episode_index)],
    )

    if table.num_rows == 0:
        raise ValueError(f"Episode {episode_index} was not found in {path}.")

    # Use frame order so a timestamp that goes backward stays visible.
    ordered_table = table.sort_by("frame_index")
    return ordered_table["timestamp"].to_pylist()


def print_results(label: str, timestamps: list[float | None]) -> None:
    """Print the sample count and the timestamp findings."""
    findings = check_timestamps(timestamps)
    print(f"{label} — {len(timestamps)} samples, {len(findings)} findings")

    for finding in findings:
        if finding.rule == "timestamp_gap":
            print(
                f"  {finding.rule} at sample {finding.sample_index}: "
                f"{finding.previous_seconds:.3f} s to {finding.current_seconds:.3f} s"
            )
        else:
            print(f"  {finding.rule} at sample {finding.sample_index}")


def main() -> None:
    """Compare the original episode with a copy that has missing samples."""
    timestamps = load_episode_timestamps(TELEMETRY_PATH, EPISODE_INDEX)
    if len(timestamps) <= GAP_STOP:
        raise ValueError("The episode needs samples on both sides of the injected gap.")

    # Remove ten samples from the copy and keep the original timestamp values.
    timestamps_with_gap = timestamps[:GAP_START] + timestamps[GAP_STOP:]

    print(f"ALOHA episode {EPISODE_INDEX} | Ruleset {RULESET_VERSION}")
    print_results("Original", timestamps)
    print_results("Injected gap", timestamps_with_gap)


if __name__ == "__main__":
    main()
