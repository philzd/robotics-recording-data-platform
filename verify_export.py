"""Verify and reopen the episode selected by an export manifest."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from build_export_manifest import PROJECT_ROOT, sha256_file
from check_aloha_episode import load_episode_timestamps
from telemetry_quality import RULESET_VERSION, check_timestamps


def verify_file(stream: dict[str, str | int | float]) -> Path:
    """Check the file size and checksum recorded in the manifest."""
    path = (PROJECT_ROOT / str(stream["path"])).resolve()
    if not path.is_relative_to(PROJECT_ROOT):
        raise ValueError(f"File is outside the project folder: {path}")

    if path.stat().st_size != stream["size_bytes"]:
        raise ValueError(f"File size changed: {path.name}")

    if sha256_file(path) != stream["sha256"]:
        raise ValueError(f"File checksum changed: {path.name}")

    return path


def count_video_frames(path: Path, start_seconds: float, end_seconds: float) -> int:
    """Decode the selected video segment and count its frames."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ValueError("FFmpeg is required to read the video.")

    duration_seconds = end_seconds - start_seconds
    if start_seconds < 0 or duration_seconds <= 0:
        raise ValueError("The video time range is invalid.")

    # FFmpeg writes one framemd5 row for each decoded frame.
    result = subprocess.run(
        [
            ffmpeg,
            "-v", "error",
            "-xerror",
            "-nostdin",
            "-ss", str(start_seconds),
            "-i", str(path),
            "-t", str(duration_seconds),
            "-map", "0:v:0",
            "-f", "framemd5",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    return sum(
        1
        for line in result.stdout.splitlines()
        if line and not line.startswith("#")
    )


def verify_export(manifest_path: Path) -> None:
    """Verify the manifest and read back the selected episode."""
    expected_name = f"export-{sha256_file(manifest_path)}.json"
    if manifest_path.name != expected_name:
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1:
        raise ValueError("The manifest schema version is unsupported.")
    if manifest["timestamp_ruleset"] != RULESET_VERSION:
        raise ValueError("The manifest uses a different timestamp ruleset.")

    streams = manifest["streams"]
    telemetry_path = verify_file(streams["telemetry"])
    camera_path = verify_file(streams["camera"])

    episode_index = manifest["episode_index"]
    timestamps = load_episode_timestamps(telemetry_path, episode_index)
    findings = check_timestamps(timestamps)
    if findings:
        raise ValueError(f"Telemetry failed the timestamp check: {findings}")

    camera = streams["camera"]
    frame_count = count_video_frames(
        camera_path,
        camera["start_seconds"],
        camera["end_seconds_exclusive"],
    )

    # This ALOHA episode has one camera frame per telemetry sample.
    if frame_count != len(timestamps):
        raise ValueError(
            f"Expected {len(timestamps)} video frames, but read {frame_count}."
        )

    print(f"Verified episode {episode_index}")
    print("Parquet and MP4 checksums match the manifest.")
    print(f"Read {len(timestamps)} telemetry rows and {frame_count} video frames.")


def main() -> None:
    """Read the manifest path from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    try:
        verify_export(args.manifest)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"Video readback failed: {error.stderr.strip()}\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Verification failed: {error}\n")


if __name__ == "__main__":
    main()
