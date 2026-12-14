"""Transfer a queued capture to a local receiver and resume partial transfers."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

from build_export_manifest import OUTPUT_DIR, sha256_file
from queue_capture import QUEUE_PATH, SITE_DIR


RECEIVER_DIR = OUTPUT_DIR / "local-receiver"
CHUNK_SIZE = 8 * 1024 * 1024


def verify_bundle(path: Path, size_bytes: int, checksum: str) -> None:
    """Check that a bundle matches the queued size and checksum."""
    if path.stat().st_size != size_bytes or sha256_file(path) != checksum:
        raise ValueError(f"Bundle does not match the queue entry: {path.name}")


def transfer_bundle(
    source_path: Path,
    partial_path: Path,
    size_bytes: int,
    interrupt_after_chunk: bool,
) -> tuple[int, int, bool]:
    """Resume from the saved offset and return the bytes written this run."""
    offset = partial_path.stat().st_size if partial_path.exists() else 0
    if offset > size_bytes:
        raise ValueError("The partial bundle is larger than the queued bundle.")

    bytes_written = 0
    with source_path.open("rb") as source, partial_path.open("ab") as destination:
        source.seek(offset)
        while offset + bytes_written < size_bytes:
            remaining = size_bytes - offset - bytes_written
            chunk = source.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                raise ValueError("The source ended before the queued size was reached.")

            destination.write(chunk)
            destination.flush()
            os.fsync(destination.fileno())
            bytes_written += len(chunk)

            if interrupt_after_chunk and offset + bytes_written < size_bytes:
                return offset, bytes_written, False

    return offset, bytes_written, True


def upload_next(connection: sqlite3.Connection, interrupt_after_chunk: bool) -> None:
    """Transfer the oldest pending bundle and mark it uploaded after verification."""
    # Lock the queue while one uploader handles the pending job.
    connection.execute("BEGIN IMMEDIATE")
    job = connection.execute("""
        SELECT bundle_sha256, bundle_path, size_bytes
        FROM uploads
        WHERE status = 'pending'
        ORDER BY rowid
        LIMIT 1
    """).fetchone()

    if job is None:
        print("No pending uploads.")
        return

    checksum, relative_path, size_bytes = job
    source_path = SITE_DIR / relative_path
    RECEIVER_DIR.mkdir(parents=True, exist_ok=True)
    final_path = RECEIVER_DIR / f"{checksum}.zip"
    partial_path = RECEIVER_DIR / f"{checksum}.zip.part"
    started = perf_counter()

    if final_path.exists():
        # Recover if the bundle was published before the queue update committed.
        verify_bundle(final_path, size_bytes, checksum)
        print("Receiver already has the verified bundle.")
    else:
        verify_bundle(source_path, size_bytes, checksum)
        offset, bytes_written, complete = transfer_bundle(
            source_path, partial_path, size_bytes, interrupt_after_chunk
        )
        print(f"Resume offset: {offset:,} bytes")
        print(f"Bytes written this run: {bytes_written:,}")

        if not complete:
            print(f"Simulated interruption. Saved {offset + bytes_written:,} bytes.")
            print("Queue status: pending")
            return

        verify_bundle(partial_path, size_bytes, checksum)
        partial_path.replace(final_path)

    connection.execute(
        "UPDATE uploads SET status = 'uploaded' WHERE bundle_sha256 = ?",
        (checksum,),
    )
    connection.commit()
    print("Receiver SHA-256 verified. Queue status: uploaded.")
    print(f"Elapsed this run: {perf_counter() - started:.2f} s")


def main() -> None:
    """Process one queued capture, with an optional simulated interruption."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interrupt-after-chunk", action="store_true")
    args = parser.parse_args()

    with closing(sqlite3.connect(f"{QUEUE_PATH.as_uri()}?mode=rw", uri=True)) as connection:
        with connection:
            upload_next(connection, args.interrupt_after_chunk)


if __name__ == "__main__":
    main()
