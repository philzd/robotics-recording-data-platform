"""Export and verify passing LIBERO episodes that match a task search."""

import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile

from benchmark_libero import REVISION, verify
from search_episodes import CATALOG_PATH, LIBERO_DATASET, LIBERO_RULESET, search_tasks


PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = CATALOG_PATH.parent


def load_selection(db: sqlite3.Connection, task_query: str) -> list[dict]:
    """Read the matching episodes and their saved validation evidence."""
    matches = search_tasks(db, LIBERO_DATASET, None, task_query, "passed")
    episodes = []

    for match in matches:
        if match["dataset_revision"] != REVISION:
            raise ValueError("The search matched an unexpected LIBERO revision.")

        check = db.execute("""
            SELECT camera_start_seconds, camera_end_seconds,
                   telemetry_rows, video_frames, result_json
            FROM episode_checks
            WHERE dataset = ? AND dataset_revision = ? AND timestamp_ruleset = ?
              AND episode_index = ? AND passed = 1
        """, (
            LIBERO_DATASET, REVISION, LIBERO_RULESET, match["episode_index"]
        )).fetchone()

        episodes.append({
            "episode_index": match["episode_index"],
            "task_index": match["task_index"],
            "task_label": match["task_label"],
            "camera_start_seconds": check["camera_start_seconds"],
            "camera_end_seconds_exclusive": check["camera_end_seconds"],
            "telemetry_rows": check["telemetry_rows"],
            "video_frames": check["video_frames"],
            "sources": json.loads(check["result_json"]),
        })

    if not episodes:
        raise ValueError(f"No passing episodes matched {task_query!r}.")

    return episodes


def source_path(relative_path: str) -> Path:
    """Resolve a catalog path inside the project folder."""
    path = (PROJECT_ROOT / relative_path).resolve()
    if not path.is_relative_to(PROJECT_ROOT):
        raise ValueError(f"Source path is outside the project: {relative_path}")
    return path


def verify_selection(episodes: list[dict]) -> None:
    """Read back every selected episode against its catalog checksums."""
    jobs = defaultdict(list)
    digests: dict[Path, str] = {}

    for episode in episodes:
        sources = episode["sources"]
        camera = source_path(sources["camera_path"])
        telemetry = source_path(sources["telemetry_path"])

        for path, digest in (
            (camera, sources["camera_sha256"]),
            (telemetry, sources["telemetry_sha256"]),
        ):
            if digests.setdefault(path, digest) != digest:
                raise ValueError(f"Conflicting catalog checksums for {path.name}.")

        if episode["telemetry_rows"] != episode["video_frames"]:
            raise ValueError(f"Count mismatch for episode {episode['episode_index']}.")

        jobs[camera].append((
            episode["episode_index"],
            telemetry,
            episode["telemetry_rows"],
            Fraction(str(round(episode["camera_start_seconds"], 6))),
            Fraction(str(round(episode["camera_end_seconds_exclusive"], 6))),
        ))

    for camera, camera_episodes in sorted(jobs.items()):
        paths = {camera} | {episode[1] for episode in camera_episodes}
        verify((camera, camera_episodes, {path: digests[path] for path in paths}))


def write_manifest(task_query: str, episodes: list[dict]) -> Path:
    """Write the verified selection to a content-versioned manifest."""
    manifest = {
        "schema_version": 1,
        "dataset": LIBERO_DATASET,
        "dataset_revision": REVISION,
        "timestamp_ruleset": LIBERO_RULESET,
        "selection": {"task_query": task_query, "quality": "passed"},
        "episodes": episodes,
    }
    body = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    version = hashlib.sha256(body).hexdigest()
    destination = OUTPUT_DIR / f"libero-task-export-{version}.json"

    with NamedTemporaryFile(dir=OUTPUT_DIR, delete=False) as output:
        temporary_path = Path(output.name)
        try:
            output.write(body)
            output.close()
            temporary_path.replace(destination)
        finally:
            temporary_path.unlink(missing_ok=True)

    return destination


def main() -> None:
    """Search the catalog, verify the selected recordings, and export them."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-query", required=True)
    args = parser.parse_args()
    task_query = args.task_query.strip()
    if not task_query:
        parser.error("--task-query requires nonempty text.")

    catalog_uri = f"{CATALOG_PATH.as_uri()}?mode=ro"
    with closing(sqlite3.connect(catalog_uri, uri=True)) as db:
        episodes = load_selection(db, task_query)

    print(f"Matched {len(episodes)} passing episodes. Verifying readback.", flush=True)
    verify_selection(episodes)
    destination = write_manifest(task_query, episodes)

    total_rows = sum(episode["telemetry_rows"] for episode in episodes)
    total_frames = sum(episode["video_frames"] for episode in episodes)
    print(f"Verified {total_rows:,} telemetry rows and {total_frames:,} video frames.")
    print(f"Wrote {destination.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
