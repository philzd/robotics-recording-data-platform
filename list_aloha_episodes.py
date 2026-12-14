"""List the telemetry file and video range for each ALOHA episode."""

from pathlib import Path

import pyarrow.parquet as parquet


METADATA_PATH = Path(__file__).resolve().parent / "data" / "aloha_episodes.parquet"
CAMERA_KEY = "videos/observation.images.top"

COLUMNS = [
    "episode_index",
    "data/chunk_index",
    "data/file_index",
    f"{CAMERA_KEY}/chunk_index",
    f"{CAMERA_KEY}/file_index",
    f"{CAMERA_KEY}/from_timestamp",
    f"{CAMERA_KEY}/to_timestamp",
]


def main() -> None:
    """Print the source files and time range for every episode."""
    table = parquet.read_table(METADATA_PATH, columns=COLUMNS)
    episodes = table.sort_by("episode_index").to_pylist()

    print(f"Found {len(episodes)} episodes.")
    for episode in episodes:
        telemetry_file = (
            f"chunk-{episode['data/chunk_index']:03d}/"
            f"file-{episode['data/file_index']:03d}.parquet"
        )
        camera_file = (
            f"chunk-{episode[f'{CAMERA_KEY}/chunk_index']:03d}/"
            f"file-{episode[f'{CAMERA_KEY}/file_index']:03d}.mp4"
        )
        start_seconds = episode[f"{CAMERA_KEY}/from_timestamp"]
        end_seconds = episode[f"{CAMERA_KEY}/to_timestamp"]

        print(
            f"Episode {episode['episode_index']:02d} | "
            f"telemetry {telemetry_file} | "
            f"camera {camera_file} | "
            f"{start_seconds:.3f} to {end_seconds:.3f} s"
        )


if __name__ == "__main__":
    main()
