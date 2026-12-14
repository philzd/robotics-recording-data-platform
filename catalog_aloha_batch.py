"""Store ALOHA batch results in a searchable SQLite catalog."""

import json
import sqlite3
from pathlib import Path
from typing import Any


OUTPUT_DIR = Path(__file__).resolve().parent / "demo-output"
REPORT_PATH = OUTPUT_DIR / "batch_report.json"
CATALOG_PATH = OUTPUT_DIR / "episode_catalog.sqlite3"


def store_batch(connection: sqlite3.Connection, report: dict[str, Any]) -> None:
    """Store one result per dataset revision, ruleset, and episode."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS episode_checks (
            dataset TEXT NOT NULL,
            dataset_revision TEXT NOT NULL,
            timestamp_ruleset TEXT NOT NULL,
            episode_index INTEGER NOT NULL,
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            camera_start_seconds REAL,
            camera_end_seconds REAL,
            telemetry_rows INTEGER,
            video_frames INTEGER,
            result_json TEXT NOT NULL,
            PRIMARY KEY (
                dataset, dataset_revision, timestamp_ruleset, episode_index
            )
        )
    """)

    rows = [
        (
            report["dataset"],
            report["dataset_revision"],
            report["timestamp_ruleset"],
            episode["episode_index"],
            int(episode["passed"]),
            episode.get("camera_start_seconds"),
            episode.get("camera_end_seconds"),
            episode.get("telemetry_rows"),
            episode.get("video_frames"),
            json.dumps(episode, sort_keys=True),
        )
        for episode in report["episodes"]
    ]

    # Update the existing result when we import the same episode again.
    connection.executemany("""
        INSERT INTO episode_checks (
            dataset, dataset_revision, timestamp_ruleset, episode_index,
            passed, camera_start_seconds, camera_end_seconds,
            telemetry_rows, video_frames, result_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (dataset, dataset_revision, timestamp_ruleset, episode_index)
        DO UPDATE SET
            passed = excluded.passed,
            camera_start_seconds = excluded.camera_start_seconds,
            camera_end_seconds = excluded.camera_end_seconds,
            telemetry_rows = excluded.telemetry_rows,
            video_frames = excluded.video_frames,
            result_json = excluded.result_json
    """, rows)


def main() -> None:
    """Import a batch report and list the first passing episodes."""
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    batch_key = (
        report["dataset"],
        report["dataset_revision"],
        report["timestamp_ruleset"],
    )

    connection = sqlite3.connect(CATALOG_PATH)
    try:
        with connection:
            store_batch(connection, report)

        total, passed = connection.execute("""
            SELECT COUNT(*), COALESCE(SUM(passed), 0)
            FROM episode_checks
            WHERE dataset = ? AND dataset_revision = ? AND timestamp_ruleset = ?
        """, batch_key).fetchone()

        print(f"Catalog contains {total} episodes for this batch.")
        print(f"Passed: {passed} | Failed: {total - passed}")
        print("First five passing episodes:")

        for episode_index, start, end in connection.execute("""
            SELECT episode_index, camera_start_seconds, camera_end_seconds
            FROM episode_checks
            WHERE dataset = ? AND dataset_revision = ? AND timestamp_ruleset = ?
              AND passed = 1
            ORDER BY episode_index
            LIMIT 5
        """, batch_key):
            print(f"  Episode {episode_index:02d}: {start:.3f} to {end:.3f} s")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
