"""Build a versioned export manifest from passing ALOHA catalog entries."""

import hashlib
import json
import sqlite3
from tempfile import NamedTemporaryFile

import pyarrow.parquet as parquet

from build_episode_report import DATASET_NAME, DATASET_REVISION
from build_export_manifest import OUTPUT_DIR, describe_file, sha256_file
from catalog_aloha_batch import CATALOG_PATH
from check_recording_streams import CAMERA_PATH
from list_aloha_episodes import COLUMNS, METADATA_PATH
from telemetry_quality import RULESET_VERSION


def load_passing_episodes(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    """Read passing episodes for this dataset revision and ruleset."""
    connection.row_factory = sqlite3.Row
    return connection.execute(
        """
        SELECT episode_index, camera_start_seconds, camera_end_seconds,
               telemetry_rows, video_frames
        FROM episode_checks
        WHERE dataset = ? AND dataset_revision = ? AND timestamp_ruleset = ?
          AND passed = 1
        ORDER BY episode_index
        """,
        (DATASET_NAME, DATASET_REVISION, RULESET_VERSION),
    ).fetchall()


def build_manifest(rows: list[sqlite3.Row]) -> dict[str, object]:
    """Match each passing episode to its source files and video range."""
    if not rows:
        raise ValueError("The catalog has no passing episodes to export.")

    metadata = parquet.read_table(METADATA_PATH, columns=COLUMNS).to_pylist()
    metadata_by_episode = {episode["episode_index"]: episode for episode in metadata}

    assets = {"camera-000": describe_file(CAMERA_PATH)}
    episodes = []

    for row in rows:
        episode_index = row["episode_index"]
        source = metadata_by_episode[episode_index]
        file_index = source["data/file_index"]
        telemetry_key = f"telemetry-{file_index:03d}"

        # Several episodes share a telemetry file, so calculate its checksum once.
        if telemetry_key not in assets:
            telemetry_path = METADATA_PATH.parent / f"aloha_file_{file_index:03d}.parquet"
            assets[telemetry_key] = describe_file(telemetry_path)

        episodes.append({
            "episode_index": episode_index,
            "telemetry_asset": telemetry_key,
            "camera_asset": "camera-000",
            "camera_start_seconds": row["camera_start_seconds"],
            "camera_end_seconds_exclusive": row["camera_end_seconds"],
            "telemetry_rows": row["telemetry_rows"],
            "video_frames": row["video_frames"],
        })

    return {
        "schema_version": 1,
        "dataset": DATASET_NAME,
        "dataset_revision": DATASET_REVISION,
        "timestamp_ruleset": RULESET_VERSION,
        "episode_metadata_sha256": sha256_file(METADATA_PATH),
        "assets": assets,
        "episodes": episodes,
    }


def main() -> None:
    """Write the batch manifest with a version based on its contents."""
    connection = sqlite3.connect(f"{CATALOG_PATH.as_uri()}?mode=ro", uri=True)
    try:
        rows = load_passing_episodes(connection)
    finally:
        connection.close()

    manifest = build_manifest(rows)
    content = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    version = hashlib.sha256(content).hexdigest()
    output_path = OUTPUT_DIR / f"batch-export-{version}.json"

    # Move the file into place after writing the complete manifest.
    with NamedTemporaryFile(dir=OUTPUT_DIR, delete=False) as temporary_file:
        temporary_path = OUTPUT_DIR / temporary_file.name
        try:
            temporary_file.write(content)
            temporary_file.close()
            temporary_path.replace(output_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    print(f"Exported {len(rows)} episodes using {len(manifest['assets'])} source files.")
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
