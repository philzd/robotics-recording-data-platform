"""Save verified LIBERO episode results in the SQLite catalog."""

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from fractions import Fraction
from pathlib import Path

import pyarrow.parquet as pq

from benchmark_libero import KEY, REVISION, ROOT, checksum, verify
from index_libero_tasks import DATASET, METADATA_PATH
from search_episodes import CATALOG_PATH


RULESET = "libero-10hz-v1"


def validate_catalog_episodes(episode_ids: set[int]) -> list[tuple]:
    """Verify the indexed episodes and prepare rows for SQLite."""
    groups = defaultdict(list)
    for item in pq.read_table(METADATA_PATH).to_pylist():
        episode_index = item["episode_index"]
        if episode_index not in episode_ids:
            continue

        video = (
            ROOT / KEY
            / f"chunk-{item[f'{KEY}/chunk_index']:03d}"
            / f"file-{item[f'{KEY}/file_index']:03d}.mp4"
        )
        telemetry = (
            ROOT / "data" / f"chunk-{item['data/chunk_index']:03d}"
            / f"file-{item['data/file_index']:03d}.parquet"
        )
        start = Fraction(str(round(item[f"{KEY}/from_timestamp"], 6)))
        end = Fraction(str(round(item[f"{KEY}/to_timestamp"], 6)))
        groups[video].append((episode_index, telemetry, item["length"], start, end))

    digests: dict[Path, str] = {}
    rows = []
    for video, episodes in sorted(groups.items()):
        paths = {video} | {episode[1] for episode in episodes}
        for path in paths:
            if path not in digests:
                digests[path] = checksum(path)

        verified = dict(verify((video, episodes, {path: digests[path] for path in paths})))
        for episode_index, telemetry, _, start, end in episodes:
            count = verified[episode_index]
            details = {
                "camera_path": video.relative_to(Path.cwd().resolve()).as_posix(),
                "camera_sha256": digests[video],
                "telemetry_path": telemetry.relative_to(Path.cwd().resolve()).as_posix(),
                "telemetry_sha256": digests[telemetry],
            }
            rows.append((
                DATASET, REVISION, RULESET, episode_index, 1,
                float(start), float(end), count, count,
                json.dumps(details, sort_keys=True),
            ))

        print(f"Verified {len(verified)} episodes in {video.name}.", flush=True)

    if len(rows) != len(episode_ids) or {row[3] for row in rows} != episode_ids:
        raise ValueError("The verified episodes do not match the catalog selection.")

    return rows


def main() -> None:
    """Save the validation results after the entire batch passes."""
    with closing(sqlite3.connect(f"{CATALOG_PATH.as_uri()}?mode=rw", uri=True)) as db:
        episode_ids = {
            episode_id
            for (episode_id,) in db.execute(
                """
                SELECT episode_index
                FROM episode_tasks
                WHERE dataset = ? AND dataset_revision = ?
                """,
                (DATASET, REVISION),
            )
        }
        if len(episode_ids) != 500:
            raise ValueError(f"Expected 500 indexed LIBERO episodes, found {len(episode_ids)}.")

        rows = validate_catalog_episodes(episode_ids)

        with db:
            db.executemany("""
                INSERT INTO episode_checks (
                    dataset, dataset_revision, timestamp_ruleset, episode_index,
                    passed, camera_start_seconds, camera_end_seconds,
                    telemetry_rows, video_frames, result_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (
                    dataset, dataset_revision, timestamp_ruleset, episode_index
                )
                DO UPDATE SET
                    passed = excluded.passed,
                    camera_start_seconds = excluded.camera_start_seconds,
                    camera_end_seconds = excluded.camera_end_seconds,
                    telemetry_rows = excluded.telemetry_rows,
                    video_frames = excluded.video_frames,
                    result_json = excluded.result_json
            """, rows)

    print(f"Saved {len(rows)} passing LIBERO results under {RULESET}.")


if __name__ == "__main__":
    main()
