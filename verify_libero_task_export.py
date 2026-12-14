"""Verify a saved LIBERO task export using its manifest and source files."""

import argparse
import hashlib
import json
from pathlib import Path

from export_libero_task import verify_selection
from search_episodes import LIBERO_DATASET, LIBERO_RULESET


def main() -> None:
    """Check the manifest version and reopen its selected episodes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    body = args.manifest.read_bytes()
    version = hashlib.sha256(body).hexdigest()
    if args.manifest.name != f"libero-task-export-{version}.json":
        raise ValueError("The manifest contents do not match its versioned filename.")

    manifest = json.loads(body)
    if (
        manifest["schema_version"] != 1
        or manifest["dataset"] != LIBERO_DATASET
        or manifest["timestamp_ruleset"] != LIBERO_RULESET
    ):
        raise ValueError("Unsupported LIBERO export format or ruleset.")

    episodes = manifest["episodes"]
    if not episodes:
        raise ValueError("The export contains no episodes.")
    if len({episode["episode_index"] for episode in episodes}) != len(episodes):
        raise ValueError("The export contains duplicate episode IDs.")

    verify_selection(episodes)

    rows = sum(episode["telemetry_rows"] for episode in episodes)
    frames = sum(episode["video_frames"] for episode in episodes)
    print(f"Verified {len(episodes)} episodes from the saved manifest.")
    print(f"Read {rows:,} telemetry rows and {frames:,} video frames.")


if __name__ == "__main__":
    main()
