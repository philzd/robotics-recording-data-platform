"""Verify the source files and reopen every episode in a batch export."""

import argparse
import json
import subprocess
from pathlib import Path

from build_export_manifest import sha256_file
from check_aloha_episode import load_episode_timestamps
from telemetry_quality import RULESET_VERSION, check_timestamps
from verify_export import count_video_frames, verify_file


def verify_batch(manifest_path: Path) -> None:
    """Check the manifest version and read all selected telemetry and video."""
    expected_name = f"batch-export-{sha256_file(manifest_path)}.json"
    if manifest_path.name != expected_name:
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1:
        raise ValueError("The manifest schema version is unsupported.")
    if manifest["timestamp_ruleset"] != RULESET_VERSION:
        raise ValueError("The manifest uses a different timestamp ruleset.")

    episodes = manifest["episodes"]
    if not episodes:
        raise ValueError("The manifest contains no episodes.")

    # Multiple episodes share each file, so verify each checksum once.
    asset_paths = {
        asset_name: verify_file(asset)
        for asset_name, asset in manifest["assets"].items()
    }

    total_rows = 0
    total_frames = 0
    seen_episodes: set[int] = set()

    for episode in episodes:
        episode_index = episode["episode_index"]
        if episode_index in seen_episodes:
            raise ValueError(f"Episode {episode_index} appears more than once.")
        seen_episodes.add(episode_index)

        telemetry_path = asset_paths[episode["telemetry_asset"]]
        timestamps = load_episode_timestamps(telemetry_path, episode_index)
        if len(timestamps) != episode["telemetry_rows"]:
            raise ValueError(f"Unexpected telemetry row count for episode {episode_index}.")

        findings = check_timestamps(timestamps)
        if findings:
            raise ValueError(f"Episode {episode_index} has timestamp findings: {findings}")

        camera_path = asset_paths[episode["camera_asset"]]
        try:
            frame_count = count_video_frames(
                camera_path,
                episode["camera_start_seconds"],
                episode["camera_end_seconds_exclusive"],
            )
        except subprocess.CalledProcessError as error:
            raise ValueError(
                f"Video decode failed for episode {episode_index}: {error.stderr.strip()}"
            ) from error

        if frame_count != episode["video_frames"]:
            raise ValueError(f"Unexpected video frame count for episode {episode_index}.")

        total_rows += len(timestamps)
        total_frames += frame_count

    print(f"Verified {len(episodes)} episodes across {len(asset_paths)} source files.")
    print(f"Read {total_rows:,} telemetry rows and {total_frames:,} video frames.")


def main() -> None:
    """Read the batch manifest path from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    try:
        verify_batch(args.manifest)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Verification failed: {error}\n")


if __name__ == "__main__":
    main()
