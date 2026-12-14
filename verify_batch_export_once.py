"""Verify a batch export by decoding each shared camera file once."""

import argparse
import json
import shutil
import subprocess
from bisect import bisect_left
from fractions import Fraction
from pathlib import Path

from build_export_manifest import sha256_file
from check_aloha_episode import load_episode_timestamps
from telemetry_quality import RULESET_VERSION, check_timestamps
from verify_export import verify_file


def read_frame_timestamps(path: Path) -> list[Fraction]:
    """Decode the camera file and return frame timestamps in seconds."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ValueError("FFmpeg is required to read the video.")

    result = subprocess.run(
        [
            ffmpeg,
            "-v", "error",
            "-xerror",
            "-nostdin",
            "-i", str(path),
            "-map", "0:v:0",
            "-fps_mode", "passthrough",
            "-f", "framemd5",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    timestamps: list[Fraction] = []
    time_base: Fraction | None = None

    for line in result.stdout.splitlines():
        if line.startswith("#tb 0:"):
            time_base = Fraction(line.split(":", 1)[1].strip())
        elif line and not line.startswith("#"):
            if time_base is None or time_base <= 0:
                raise ValueError(f"Missing or invalid video time base: {path.name}")
            fields = line.split(",")
            # The third field is the frame's presentation timestamp in time-base units.
            timestamps.append(int(fields[2].strip()) * time_base)

    if not timestamps:
        raise ValueError(f"No video frames decoded: {path.name}")

    timestamps.sort()
    return timestamps


def count_frames_in_range(
    timestamps: list[Fraction], start_seconds: float, end_seconds: float
) -> int:
    """Count frames at or after the start and before the end."""
    start = Fraction(str(start_seconds))
    end = Fraction(str(end_seconds))
    if start < 0 or end <= start:
        raise ValueError("The video time range is invalid.")

    # Using the first frame at or after each boundary keeps adjacent ranges separate.
    return bisect_left(timestamps, end) - bisect_left(timestamps, start)


def verify_batch(manifest_path: Path) -> None:
    """Check the manifest, source files, and every selected episode."""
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

    asset_paths = {
        asset_name: verify_file(asset)
        for asset_name, asset in manifest["assets"].items()
    }
    camera_timestamps: dict[Path, list[Fraction]] = {}
    seen_episodes: set[int] = set()
    total_rows = 0
    total_frames = 0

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
        if camera_path not in camera_timestamps:
            camera_timestamps[camera_path] = read_frame_timestamps(camera_path)

        frame_count = count_frames_in_range(
            camera_timestamps[camera_path],
            episode["camera_start_seconds"],
            episode["camera_end_seconds_exclusive"],
        )
        if frame_count != episode["video_frames"]:
            raise ValueError(
                f"Episode {episode_index}: expected {episode['video_frames']} "
                f"video frames, read {frame_count}."
            )

        total_rows += len(timestamps)
        total_frames += frame_count

    print(f"Verified {len(episodes)} episodes across {len(asset_paths)} source files.")
    print(f"Read {total_rows:,} telemetry rows and {total_frames:,} video frames.")
    print(f"Decoded {len(camera_timestamps)} camera file(s).")


def main() -> None:
    """Read the manifest path and run the optimized verifier."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    try:
        verify_batch(args.manifest)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"Video decode failed: {error.stderr.strip()}\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Verification failed: {error}\n")


if __name__ == "__main__":
    main()
