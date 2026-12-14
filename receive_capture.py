"""Verify a received capture and record one receipt per bundle."""

import argparse
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import verify_export
from build_export_manifest import sha256_file
from upload_capture import RECEIVER_DIR


CATALOG_PATH = RECEIVER_DIR / "received_captures.sqlite3"


def verify_bundle(bundle_path: Path) -> None:
    """Verify the bundle checksum and read back the episode from unpacked files."""
    if bundle_path.name != f"{sha256_file(bundle_path)}.zip":
        raise ValueError("The received bundle does not match its checksum filename.")

    with TemporaryDirectory(prefix="capture-readback-") as directory:
        restore_root = Path(directory).resolve()

        with ZipFile(bundle_path) as archive:
            body = archive.read("manifest.json")
            manifest = json.loads(body)
            manifest_path = restore_root / f"export-{sha256_file_bytes(body)}.json"
            manifest_path.write_bytes(body)

            for stream_name in ("telemetry", "camera"):
                member = manifest["streams"][stream_name]["path"]
                destination = (restore_root / member).resolve()
                if not destination.is_relative_to(restore_root):
                    raise ValueError(f"Invalid bundle path: {member}")

                # Copy only the files referenced by the manifest.
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)

        # Reuse the verifier's CLI against the files restored from the bundle.
        with patch.object(verify_export, "PROJECT_ROOT", restore_root):
            with patch.object(sys, "argv", ["verify_export.py", str(manifest_path)]):
                verify_export.main()


def sha256_file_bytes(body: bytes) -> str:
    """Return the SHA-256 checksum of the manifest bytes."""
    import hashlib

    return hashlib.sha256(body).hexdigest()


def record_receipt(bundle_path: Path) -> tuple[bool, int]:
    """Record a verified bundle once and return the receipt count."""
    with closing(sqlite3.connect(CATALOG_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS received_captures (
                    bundle_sha256 TEXT PRIMARY KEY,
                    bundle_name TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL
                )
            """)
            result = connection.execute(
                """
                INSERT INTO received_captures (bundle_sha256, bundle_name, size_bytes)
                VALUES (?, ?, ?)
                ON CONFLICT (bundle_sha256) DO NOTHING
                """,
                (bundle_path.stem, bundle_path.name, bundle_path.stat().st_size),
            )
            count, = connection.execute(
                "SELECT COUNT(*) FROM received_captures"
            ).fetchone()

    return result.rowcount == 1, count


def main() -> None:
    """Verify a received ZIP and record its receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()

    verify_bundle(args.bundle)
    inserted, count = record_receipt(args.bundle)
    print("Recorded new receipt." if inserted else "Receipt already exists.")
    print(f"Receiver catalog entries: {count}")


if __name__ == "__main__":
    main()
