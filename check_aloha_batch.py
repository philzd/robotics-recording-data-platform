"""Check telemetry and video for every episode in the ALOHA recording."""

import json
import subprocess
from dataclasses import asdict

import pyarrow.parquet as parquet

from build_episode_report import DATASET_NAME, DATASET_REVISION
from check_aloha_episode import load_episode_timestamps
from check_recording_streams import CAMERA_PATH
from list_aloha_episodes import CAMERA_KEY, COLUMNS, METADATA_PATH
from telemetry_quality import RULESET_VERSION, check_timestamps
from verify_export import count_video_frames


def check_episode(episode: dict[str, int | float]) -> dict[str, object]:
    """Check one episode using the file indexes and video range in its metadata."""
    episode_index = int(episode["episode_index"])
    expected_samples = int(episode["length"])
    start_seconds = float(episode[f"{CAMERA_KEY}/from_timestamp"])
    end_seconds = float(episode[f"{CAMERA_KEY}/to_timestamp"])

    # The local filenames match the files we downloaded for this dataset revision.
    if (
        episode["data/chunk_index"] != 0
        or episode[f"{CAMERA_KEY}/chunk_index"] != 0
        or episode[f"{CAMERA_KEY}/file_index"] != 0
    ):
        raise ValueError(f"Episode {episode_index} refers to an unexpected source file.")

    telemetry_file_index = int(episode["data/file_index"])
    telemetry_path = METADATA_PATH.parent / f"aloha_file_{telemetry_file_index:03d}.parquet"

    timestamps = load_episode_timestamps(telemetry_path, episode_index)
    findings = check_timestamps(timestamps)
    video_frames = count_video_frames(CAMERA_PATH, start_seconds, end_seconds)

    return {
        "episode_index": episode_index,
        "camera_start_seconds": start_seconds,
        "camera_end_seconds": end_seconds,
        "expected_samples": expected_samples,
        "telemetry_rows": len(timestamps),
        "video_frames": video_frames,
        "timestamp_findings": [asdict(finding) for finding in findings],
        "passed": (
            not findings
            and len(timestamps) == expected_samples
            and video_frames == expected_samples
        ),
    }


def main() -> None:
    """Print a JSON report with the result for each episode."""
    table = parquet.read_table(METADATA_PATH, columns=[*COLUMNS, "length"])
    episodes = table.sort_by("episode_index").to_pylist()
    if not episodes:
        raise ValueError("The metadata contains no episodes.")

    results = []
    for episode in episodes:
        try:
            results.append(check_episode(episode))
        except subprocess.CalledProcessError as error:
            results.append({
                "episode_index": episode["episode_index"],
                "passed": False,
                "error": f"Video decode failed: {error.stderr.strip()}",
            })
        except (OSError, ValueError) as error:
            results.append({
                "episode_index": episode["episode_index"],
                "passed": False,
                "error": str(error),
            })

    passed = sum(result["passed"] for result in results)
    report = {
        "dataset": DATASET_NAME,
        "dataset_revision": DATASET_REVISION,
        "timestamp_ruleset": RULESET_VERSION,
        "episodes_checked": len(results),
        "episodes_passed": passed,
        "episodes_failed": len(results) - passed,
        "episodes": results,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
