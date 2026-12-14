"""Search the episode catalog by task label and recording quality."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


CATALOG_PATH = (
    Path(__file__).resolve().parent / "demo-output" / "episode_catalog.sqlite3"
)
ALOHA_DATASET = "lerobot/aloha_sim_transfer_cube_human"
LIBERO_DATASET = "lerobot/libero"
LIBERO_RULESET = "libero-10hz-v1"


def search_episodes(
    connection: sqlite3.Connection,
    dataset: str,
    quality: str,
) -> list[sqlite3.Row]:
    """Return catalog entries that match the recording quality filter."""
    connection.row_factory = sqlite3.Row
    sql = """
        SELECT dataset_revision, timestamp_ruleset, episode_index, passed,
               camera_start_seconds, camera_end_seconds
        FROM episode_checks
        WHERE dataset = ?
    """
    parameters: list[str | int] = [dataset]

    if quality != "all":
        sql += " AND passed = ?"
        parameters.append(int(quality == "passed"))

    sql += " ORDER BY dataset_revision, timestamp_ruleset, episode_index"
    return connection.execute(sql, parameters).fetchall()


def search_tasks(
    connection: sqlite3.Connection,
    dataset: str,
    task_index: int | None,
    task_query: str | None,
    quality: str = "all",
    ruleset: str = LIBERO_RULESET,
) -> list[sqlite3.Row]:
    """Return episodes that match the task and optional quality filters."""
    connection.row_factory = sqlite3.Row
    sql = """
        SELECT t.dataset_revision, t.episode_index, t.task_index, t.task_label
        FROM episode_tasks AS t
        WHERE t.dataset = ?
    """
    parameters: list[str | int] = [dataset]

    if task_index is not None:
        sql += " AND t.task_index = ?"
        parameters.append(task_index)

    if task_query is not None:
        sql += " AND instr(lower(t.task_label), lower(?)) > 0"
        parameters.append(task_query)

    if quality != "all":
        # A task match must have a validation record under the requested ruleset.
        sql += """
            AND EXISTS (
                SELECT 1
                FROM episode_checks AS c
                WHERE c.dataset = t.dataset
                  AND c.dataset_revision = t.dataset_revision
                  AND c.episode_index = t.episode_index
                  AND c.timestamp_ruleset = ?
                  AND c.passed = ?
            )
        """
        parameters.extend((ruleset, int(quality == "passed")))

    sql += " ORDER BY t.dataset_revision, t.episode_index"
    return connection.execute(sql, parameters).fetchall()


def print_quality_matches(rows: list[sqlite3.Row], dataset: str) -> None:
    """Print the quality status and camera range of each matching episode."""
    print(f"Matched {len(rows)} episodes for {dataset}.")
    for row in rows:
        status = "passed" if row["passed"] else "failed"
        start = row["camera_start_seconds"]
        end = row["camera_end_seconds"]
        camera_range = (
            f"{start:.3f} to {end:.3f} s"
            if start is not None and end is not None
            else "unavailable"
        )
        print(
            f"Episode {row['episode_index']:02d} | {status} | "
            f"camera: {camera_range} | "
            f"revision: {row['dataset_revision'][:8]} | "
            f"ruleset: {row['timestamp_ruleset']}"
        )


def print_task_matches(rows: list[sqlite3.Row], dataset: str) -> None:
    """Print the task label for each matching episode."""
    print(f"Matched {len(rows)} episodes for {dataset}.")
    for row in rows:
        print(
            f"Episode {row['episode_index']:02d} | "
            f"task {row['task_index']}: {row['task_label']} | "
            f"revision: {row['dataset_revision'][:8]}"
        )


def main() -> None:
    """Parse search filters and print matching catalog entries."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset")
    parser.add_argument("--quality", choices=["passed", "failed", "all"])
    parser.add_argument("--task-index", type=int)
    parser.add_argument("--task-query")
    args = parser.parse_args()

    if args.task_query is not None and not args.task_query.strip():
        parser.error("--task-query requires nonempty text.")
    if not CATALOG_PATH.is_file():
        parser.error(f"Catalog not found: {CATALOG_PATH}")

    has_task_filter = args.task_index is not None or args.task_query is not None
    dataset = args.dataset or (LIBERO_DATASET if has_task_filter else ALOHA_DATASET)
    quality = args.quality or "all"
    search_by_task = has_task_filter or (
        dataset == LIBERO_DATASET and args.quality is None
    )

    catalog_uri = f"{CATALOG_PATH.as_uri()}?mode=ro"
    with closing(sqlite3.connect(catalog_uri, uri=True)) as connection:
        if search_by_task:
            rows = search_tasks(
                connection, dataset, args.task_index, args.task_query, quality
            )
            print_task_matches(rows, dataset)
        else:
            rows = search_episodes(connection, dataset, quality)
            print_quality_matches(rows, dataset)


if __name__ == "__main__":
    main()
