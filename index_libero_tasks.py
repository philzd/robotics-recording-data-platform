"""Index LIBERO episode task labels in the shared SQLite catalog."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import pyarrow.parquet as pq

from benchmark_libero import KEY, REVISION, ROOT
from search_episodes import CATALOG_PATH


DATASET = "lerobot/libero"
METADATA_PATH = ROOT / "meta" / "episodes" / "chunk-000" / "file-000.parquet"
TASKS_PATH = ROOT / "meta" / "tasks.parquet"


def load_task_rows() -> list[tuple[str, str, int, int, str]]:
    """Read one task label for each episode in the benchmark subset."""
    labels = {
        row["task_index"]: row["__index_level_0__"]
        for row in pq.read_table(TASKS_PATH).to_pylist()
    }

    episodes_by_file: dict[Path, set[int]] = defaultdict(set)
    columns = ["episode_index", "data/chunk_index", "data/file_index", f"{KEY}/file_index"]

    for row in pq.read_table(METADATA_PATH, columns=columns).to_pylist():
        # Use the same ten camera files selected by the benchmark.
        if 10 <= row[f"{KEY}/file_index"] < 20:
            path = (
                ROOT / "data" / f"chunk-{row['data/chunk_index']:03d}"
                / f"file-{row['data/file_index']:03d}.parquet"
            )
            episodes_by_file[path].add(row["episode_index"])

    rows = []
    for path, episode_ids in sorted(episodes_by_file.items()):
        task_ids_by_episode: dict[int, set[int]] = defaultdict(set)
        table = pq.read_table(path, columns=["episode_index", "task_index"])
        for row in table.to_pylist():
            if row["episode_index"] in episode_ids:
                task_ids_by_episode[row["episode_index"]].add(row["task_index"])

        for episode_id in sorted(episode_ids):
            task_ids = task_ids_by_episode[episode_id]
            if len(task_ids) != 1:
                raise ValueError(f"Expected one task label for episode {episode_id}.")

            task_id, = task_ids
            rows.append((DATASET, REVISION, episode_id, task_id, labels[task_id]))

    if len(rows) != 500 or len({row[2] for row in rows}) != 500:
        raise ValueError("Expected exactly 500 distinct LIBERO episodes.")

    return rows


def main() -> None:
    """Save the task labels and print the number of indexed episodes."""
    rows = load_task_rows()

    if not CATALOG_PATH.is_file():
        raise FileNotFoundError(f"Catalog not found: {CATALOG_PATH}")

    with closing(sqlite3.connect(CATALOG_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS episode_tasks (
                    dataset TEXT NOT NULL,
                    dataset_revision TEXT NOT NULL,
                    episode_index INTEGER NOT NULL,
                    task_index INTEGER NOT NULL,
                    task_label TEXT NOT NULL,
                    PRIMARY KEY (dataset, dataset_revision, episode_index)
                )
            """)
            connection.executemany("""
                INSERT INTO episode_tasks (
                    dataset, dataset_revision, episode_index, task_index, task_label
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (dataset, dataset_revision, episode_index)
                DO UPDATE SET
                    task_index = excluded.task_index,
                    task_label = excluded.task_label
            """, rows)

        episode_count, task_count = connection.execute("""
            SELECT COUNT(*), COUNT(DISTINCT task_index)
            FROM episode_tasks
            WHERE dataset = ? AND dataset_revision = ?
        """, (DATASET, REVISION)).fetchone()

    print(f"Indexed {episode_count} LIBERO episodes across {task_count} tasks.")


if __name__ == "__main__":
    main()
